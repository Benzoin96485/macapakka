"""Measure the recording before choosing chord functions, vocal attacks or their singers."""

from collections import defaultdict
from itertools import pairwise
from statistics import median

import numpy as np


from .acoustic_attacks import probe
from .lead_review import detector_consensus, written_lead
from .melody_features import RATE, waveform
from .music import GRID, seconds_to_tick, tick_to_seconds
from .recording_harmony import spectra


def native_measurements(value):
    """Convert numeric detector scalars before saving the recording measurements."""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {key: native_measurements(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [native_measurements(item) for item in value]
    return value


def register_frames(e, paths, mix):
    """Keep absolute keyboard peaks as well as four independent register profiles per sixteenth."""
    accompaniment = paths.get("accompaniment", mix)
    keyboard = paths.get("piano", paths.get("guitar", accompaniment))
    bass = paths.get("bass", accompaniment)
    files = [accompaniment, keyboard, bass]
    views = {p: spectra(p) for p in dict.fromkeys(files)}
    pitches = np.arange(len(views[accompaniment])) + 24
    bands = [(accompaniment, 29, 54), (accompaniment, 48, 78), (keyboard, 48, 78), (bass, 29, 54)]
    frames = []
    final = e["timing"]["anchors"][-1]["tick"]
    times = [tick_to_seconds(e, t) for t in range(0, final + 1, GRID)]
    for a, b in pairwise(times):
        trim = min(0.02, (b - a) * 0.12)
        lo, hi = (round(sec * 11025 / 256) for sec in (a + trim, b - trim))
        energy = {p: v[:, min(lo, v.shape[1] - 1) : max(lo + 1, hi)].mean(axis=1) for p, v in views.items()}
        row = []
        for path, low, high in bands:
            keep = (pitches >= low) & (pitches <= high)
            profile = np.bincount(pitches[keep] % 12, weights=energy[path][keep], minlength=12)
            row.append(np.rint(1000 * profile / max(1e-8, profile.sum())).astype(int).tolist())
        frames.append(row)
    return [
        frames[b["start_tick"] // GRID : (b["start_tick"] + b["duration_ticks"]) // GRID] for b in e["bars"]
    ]


def relatives(rows):
    """Find a transposed recurrence from the bar and both neighbours, independently of chord names."""
    signatures = []
    for row in rows:
        block = np.asarray(row, dtype=float)
        profiles = block[:, 1] + block[:, 2] + 0.7 * block[:, 0]
        phases = np.minimum(len(row) - 1, np.arange(4) * len(row) // 4)
        profiles = profiles[phases] - profiles[phases].mean(axis=1, keepdims=True)
        signatures.append(profiles / np.maximum(1, np.linalg.norm(profiles, axis=1, keepdims=True)))
    bank = np.asarray(signatures)
    best = [[] for _ in rows]
    indices = np.arange(len(rows))
    for semitones in range(-5, 7):
        rolled = np.roll(bank, semitones, axis=2)
        scores = np.einsum("iap,jap->ij", bank, rolled, optimize=True) / 4
        fit = scores.copy()
        weights = np.ones_like(fit)
        for step in (-1, 1):
            dest = slice(1, None) if step < 0 else slice(None, -1)
            ref = slice(None, -1) if step < 0 else slice(1, None)
            fit[dest, dest] += 0.5 * scores[ref, ref]
            weights[dest, dest] += 0.5
        fit /= weights
        for i, curve in enumerate(fit):
            viable = (abs(indices - i) > 2) & (curve > 0.76) & (scores[i] > 0.78)
            for j in np.flatnonzero(viable):
                if len(rows[i]) == len(rows[j]):
                    best[i].append((round(float(curve[j]), 3), int(j + 1), semitones))
    return [sorted(options, reverse=True)[:2] for options in best]


def bass_fundamental(pcm, time, pitch):
    """Cross-check a separated bass note against the fundamental in the accompaniment."""
    rate = RATE
    first = max(0, round((time + 0.025) * rate))
    window = pcm[first : first + round(0.16 * rate)]
    if len(window) < 0.075 * rate:
        return False
    mag = np.abs(np.fft.rfft(window * np.hanning(len(window))[:, None], n=8192, axis=0)).mean(axis=1)
    bins = np.fft.rfftfreq(8192, 1 / rate)
    frequencies = 440 * 2 ** ((np.arange(29, 61) - 69) / 12)
    energy = np.interp(frequencies, bins, mag)
    cutoff = max(0.28 * float(energy.max()), 0.06 * float(mag.max()), 1e-5)
    return float(np.interp(440 * 2 ** ((pitch - 69) / 12), bins, mag)) >= cutoff


def exposed_layers(e, section, recording):
    """Collect independent attacks and distribute them between a top line, inner movement and bass."""
    first, last = section["bars"]
    start = e["bars"][first - 1]["start_tick"]
    stop = e["bars"][last - 1]["start_tick"] + e["bars"][last - 1]["duration_ticks"]
    a, b = (tick_to_seconds(e, t) for t in (start, stop))
    origin = max(0, a - 0.16)
    pcm = waveform(recording, origin, b + 0.16)
    detected = probe(pcm, RATE, (36, 92))
    traces = []
    for hit in detected:
        time = origin + hit["seconds"]
        if not a <= time < b or not hit["candidates"]:
            continue
        for reading in hit["candidates"][:2]:
            if reading["relative_energy"] < 0.50 or reading["attack_fraction"] < 0.13:
                continue
            pitch = reading["pitch"]
            traces.append(
                dict(
                    id=f"keyboard-attack:{first}:{round(time * 1000)}:{pitch}",
                    source="accompaniment",
                    instrument="pitched accompaniment",
                    role="candidate",
                    estimator="mixture_transients",
                    pitch=pitch,
                    start=time,
                    end=min(b, time + 0.21),
                    confidence=round(0.43 + 0.30 * reading["relative_energy"], 3),
                )
            )
    notes = [
        n
        for n in e["notes"]
        if n["source"] in ("piano", "guitar", "other", "mix", "accompaniment")
        and a - 0.035 <= n["start"] < b
        and n["end"] - n["start"] >= 0.065
        and n["confidence"] >= 0.36
    ]
    bass_ids = set()
    for n in e["notes"]:
        if (
            n["source"] == "bass"
            and 29 <= n["pitch"] <= 60
            and a - 0.035 <= n["start"] < b
            and n["confidence"] >= 0.4
            and n["end"] - n["start"] >= 0.075
            and bass_fundamental(pcm, n["start"] - origin, n["pitch"])
        ):
            notes.append(n)
            bass_ids.add(n["id"])
    buckets = defaultdict(lambda: defaultdict(list))
    for n in notes + traces:
        pos = max(start, round(seconds_to_tick(e, n["start"]) / GRID) * GRID)
        if pos < stop:
            buckets[pos][n["pitch"]].append(n)
    observed = []
    for pos, by_pitch in sorted(buckets.items()):
        pitches = []
        for pitch, obs in by_pitch.items():
            sources = {n["source"] for n in obs}
            conf = max(n["confidence"] for n in obs)
            weight = conf + 0.23 * (len(sources) > 1) + 0.12 * ("piano" in sources)
            if any(n["id"] in bass_ids for n in obs):
                weight += 0.16
            if weight < 0.54 or pitch < 29 or pitch > 92:
                continue
            end = round(seconds_to_tick(e, max(n["end"] for n in obs)) / GRID) * GRID
            pitches.append(
                dict(
                    start_tick=pos,
                    end_tick=min(stop, max(pos + GRID, end)),
                    pitch=pitch,
                    strength=round(weight, 3),
                    source_ids=[n["id"] for n in obs],
                )
            )
        if pitches:
            observed.append(sorted(pitches, key=lambda n: n["pitch"]))
    layers = {"top": [], "inner": [], "foot": []}
    for i, group in enumerate(observed):
        nearby = [bucket[-1]["pitch"] for bucket in observed[max(0, i - 3) : i + 4]]
        ceiling = median(nearby)
        eligible = [n for n in group if n["strength"] >= max(v["strength"] for v in group) - 0.29]
        lowest = group[0]
        separated_bass = bool(bass_ids.intersection(lowest["source_ids"]))
        spread_chord = (
            len(group) >= 3 and group[-1]["pitch"] - lowest["pitch"] >= 10 and lowest["strength"] >= 0.68
        )
        foot = (
            lowest
            if lowest["pitch"] <= 52 or (lowest["pitch"] <= 60 and (separated_bass or spread_chord))
            else None
        )
        if foot:
            layers["foot"].append(foot)
        upper = eligible[-1]
        top = upper if upper is not foot and (upper["pitch"] >= ceiling - 7 or upper["pitch"] >= 66) else None
        if top:
            layers["top"].append(top)
        inside = next(
            (n for n in reversed(group) if n is not top and n is not foot and n["pitch"] > 52), None
        )
        if inside:
            layers["inner"].append(inside)
    # A repeating keyboard figure can span a weakly detected attack. Require local matching evidence.
    lookup = {n["id"]: n for n in notes}
    inner = {n["start_tick"]: n for n in layers["inner"]}
    for ost in e["ensemble_phrasing"]["motifs"].get(str(first), {}).get("ostinato", []):
        t = ost["start_tick"]
        if t in inner or any(n["start_tick"] == t and n["pitch"] % 12 == ost["pc"] for n in layers["top"]):
            continue
        local = [
            lookup[k]
            for k in ost["source_ids"]
            if k in lookup and lookup[k]["start"] - 0.06 <= tick_to_seconds(e, t) <= lookup[k]["end"] + 0.03
        ]
        if local:
            n = max(local, key=lambda v: v["confidence"])
            inner[t] = dict(
                start_tick=t,
                end_tick=ost["end_tick"],
                pitch=n["pitch"],
                strength=n["confidence"],
                source_ids=[n["id"]],
            )
    layers["inner"] = sorted(inner.values(), key=lambda n: n["start_tick"])
    for lane in layers.values():
        for left, right in pairwise(lane):
            left["end_tick"] = min(left["end_tick"], right["start_tick"])
    return layers, traces


def vocal_evidence(e, paths):
    """Gather independent re-articulation, pitch, and missing-attack evidence across the entire line."""
    from .lead_audio import measurements
    from .lead_review import make_cases

    written = written_lead(e)
    views = {}
    for name in ("lead", "vocals", "vocals_alt"):
        if name in paths and paths[name] not in [paths[k] for k in views]:
            views[name] = measurements(paths[name], written)
    if not written or not views:
        return {"attacks": {}, "proposals": [], "views": list(views)}
    consensus = detector_consensus(e)
    attacks = {}
    for ix, note in enumerate(written):
        t = note["start"]
        rows = [v["notes"][ix] for v in views.values()]
        transients = [
            r["nearest_pitched_transient"] for r in rows if r["nearest_pitched_transient"] is not None
        ]
        nearby = [d for d in consensus if abs(d["start"] - t) <= 0.085 and d["pitch"] == note["pitch"]]
        raw = [
            n
            for n in e["notes"]
            if n.get("detector_attribution", {}).get("role") == "lead"
            and n["pitch"] == note["pitch"]
            and abs(n["start"] - t) <= 0.085
        ]
        attacks[note["id"]] = dict(
            pitched_entries={name: v["notes"][ix]["independent_entry"]["attack"] for name,v in views.items()
                             if v["notes"][ix].get("independent_entry")},
            transient=int(sum(abs(v - t) <= 0.065 for v in transients)),
            continuous=sum(bool(r["sustained_across_attack"]) for r in rows),
            game=bool(raw),
            paired=bool(nearby),
        )
    cases, _ = make_cases(e, written, views)
    for case in cases:
        pitch = case.get("candidate_pitch")
        if case["kind"] not in ("pitch", "missing") or pitch is None:
            continue
        paired = case.get("paired_detectors", {})
        segments = [
            s
            for view in case["views"].values()
            for s in ([view] if "pitch" in view else view.get("nearby_stable_segments", []))
            if s.get("pitch") == pitch
        ]
        if paired:
            a, b = paired["start"], paired["end"]
        elif segments:
            a, b = median(s["start"] for s in segments), median(s["end"] for s in segments)
        elif case["kind"] == "pitch":
            a, b = case["time"], case["written_end"]
        else:
            continue
        if b <= a:
            continue
        ident = "vocal-measurement:" + case["id"]
        e["notes"].append(
            dict(
                id=ident,
                source="vocals",
                role="candidate",
                instrument="vocals",
                estimator="independent_vocal_measurement",
                pitch=int(pitch),
                start=float(a),
                end=float(b),
                confidence=0.75 if paired or len(segments) > 1 else 0.55,
            )
        )
        case["measured_source"] = ident
    return native_measurements({"attacks": attacks, "proposals": cases, "views": list(views)})


def recording_material(e, paths, mix):
    from .rehearsal_clock import notation_alignment, notation_view
    from .ensemble_balance import measure_balance

    alignment = notation_alignment(e, follow_exposed_beats=True)
    observed_count = len(e["notes"])
    aligned = notation_view(e, alignment, preserve_vocal_attacks=True)
    bands = register_frames(aligned, paths, mix)
    keyboard = {}
    for section in e["performance_sections"]:
        if section["role"] == "instrumental":
            lanes, traces = exposed_layers(aligned, section, paths.get("accompaniment", mix))
            keyboard[str(section["bars"][0])] = lanes
            aligned["notes"].extend(traces)
    print("Measuring sung attacks against the recording views", flush=True)
    voice = vocal_evidence(aligned, paths)
    from .registered_lines import measure_registers
    registers = measure_registers(aligned, paths, mix)
    balance = measure_balance(aligned, paths, mix, keyboard)
    # A normalised spectral profile from a nearly silent stem is mostly leakage.
    for frames, row in zip(bands, balance["bars"], strict=True):
        for j, start in enumerate(row["at"]):
            stop = row["at"][j+1] if j+1 < len(row["at"]) else len(frames)
            for layer, channel in (("piano", 2), ("bass", 3)):
                if layer in row["dbfs"]:
                    difference = row["dbfs"][layer][j] - row["dbfs"]["accompaniment"][j]
                    weight = min(1., 10 ** ((difference + 14) / 20))
                    for frame in frames[start:stop]:
                        frame[channel] = [round(v*weight) for v in frame[channel]]
    e["notes"].extend(aligned["notes"][observed_count:])
    return dict(
        version=10,
        balance=balance,
        registers=registers,
        frames=bands,
        relatives=relatives(bands),
        keyboard=keyboard,
        voice=voice,
        notation_timing=alignment,
        views=[str(n) for n in ("accompaniment", "piano", "bass", "vocals", "vocals_alt") if n in paths],
    )
