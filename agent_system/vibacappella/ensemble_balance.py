"""Measure layer balance on a shared amplitude scale and locate musical handovers."""

from bisect import bisect_right
from collections import Counter
from itertools import pairwise
from statistics import median

from .harmonic_reading import INTERVALS, parse
from .music import GRID, TPQ, tick_to_seconds


def _layer_levels(path, times):
    import numpy as np
    import soundfile as sf

    pcm, rate = sf.read(path, dtype="float32", always_2d=True)
    power = np.mean(pcm * pcm, axis=1)
    total = np.concatenate(([0.0], np.cumsum(power, dtype=np.float64)))
    edges = np.clip(np.rint(np.asarray(times) * rate).astype(int), 0, len(pcm))
    mean = np.maximum(0, np.diff(total[edges])) / np.maximum(1, np.diff(edges))
    return np.round(10 * np.log10(np.maximum(1e-10, mean)), 1)


def _attack_shape(path, start, end):
    import numpy as np
    from scipy import signal
    from .melody_features import RATE, waveform

    y = waveform(path, start, end).mean(axis=1)
    size = max(32, round(0.093 * RATE))
    hop = max(1, round(0.010 * RATE))
    if len(y) < size or np.max(np.abs(y)) < 1e-5:
        return dict(tonal_focus=0.0, attack_contrast=0.0, attacks_per_second=0.0)
    hz, _, frames = signal.stft(
        y, RATE, nperseg=size, noverlap=size - hop, boundary=None
    )
    magnitude = abs(frames[(hz > 110) & (hz < 4000)])
    level = magnitude.sum(axis=0)
    focus = np.sort(magnitude, axis=0)[-8:].sum(axis=0) / np.maximum(level, 1e-9)
    rises = np.maximum(0, np.diff(magnitude, axis=1)).sum(axis=0) / np.maximum(
        level[1:], 1e-9
    )
    active = level > max(1e-7, np.max(level) * 0.04)
    attacks = signal.find_peaks(rises, height=0.135, prominence=0.08, distance=8)[0]
    return dict(
        tonal_focus=round(float(np.median(focus[active])), 3),
        attack_contrast=round(float(np.quantile(rises[active[1:]], 0.95)), 3)
        if active[1:].any()
        else 0.0,
        attacks_per_second=round(
            sum(active[i + 1] for i in attacks) / max(0.1, end - start), 2
        ),
    )


def opening_reading(lanes, shape):
    """Distinguish a pitched, struck roll from an independent tune or diffuse texture."""
    top = [n["pitch"] for n in lanes.get("top", [])]
    moves = [abs(b - a) for a, b in pairwise(top) if a != b]
    if not (lanes.get("inner") or lanes.get("foot")):
        return "exposed line" if top else "atmospheric texture"
    chord_intervals = sum(3 <= step <= 12 for step in moves)
    if (
        len(moves) >= 3
        and chord_intervals >= 0.45 * len(moves)
        and shape["tonal_focus"] >= 0.52
        and shape["attack_contrast"] >= 0.17
        and shape["attacks_per_second"] >= 1.25
    ):
        return "rolled harmony"
    if shape["tonal_focus"] < 0.48 and shape["attack_contrast"] < 0.19:
        return "atmospheric texture"
    return "layered instrumental phrase"


def _guide_at(guides, start, end):
    readings = {}
    for view, sequence in guides.items():
        duration = Counter()
        for left, right, label in sequence:
            overlap = min(right, end) - max(left, start)
            if overlap > 0 and label not in ("N", "X"):
                root, _, quality = label.partition(":")
                if quality in ("maj", "min"):
                    duration[root + ("m" if quality == "min" else "")] += overlap
        if duration:
            symbol, time = duration.most_common(1)[0]
            if time >= 0.60 * (end - start):
                readings[view] = symbol
    return readings


def measure_balance(e, paths, mix, keyboard):
    import numpy as np

    last = e["bars"][-1]
    stop = last["start_tick"] + last["duration_ticks"]
    times = [tick_to_seconds(e, t) for t in range(0, stop + 1, GRID)]
    views = {
        k: v
        for k, v in paths.items()
        if k in ("bass", "guitar", "other", "piano", "drums", "vocals")
    }
    views["accompaniment"] = paths.get("accompaniment", mix)
    levels = {k: _layer_levels(path, times) for k, path in views.items()}
    guides = e.get("provenance", {}).get("chord_guides", {})
    rows = []
    for bar in e["bars"]:
        a = bar["start_tick"] // GRID
        z = a + bar["duration_ticks"] // GRID
        beat = max(1, 4 * TPQ // bar["denominator"] // GRID)
        if (
            bar["denominator"] == 8
            and bar["numerator"] >= 6
            and bar["numerator"] % 3 == 0
        ):
            beat *= 3
        offsets = list(range(a, z, beat))
        db = {
            k: [
                round(
                    float(10 * np.log10(np.mean(10 ** (v[i : min(z, i + beat)] / 10)))),
                    1,
                )
                for i in offsets
            ]
            for k, v in levels.items()
        }
        guide = [_guide_at(guides, times[i], times[min(z, i + beat)]) for i in offsets]
        rows.append(dict(at=[i - a for i in offsets], dbfs=db, chord_readers=guide))
    textures = {}
    for section in e["performance_sections"]:
        first, last = section["bars"]
        if section["role"] != "instrumental":
            continue
        a = e["bars"][first - 1]["start_tick"] // GRID
        end = e["bars"][last - 1]
        z = (end["start_tick"] + end["duration_ticks"]) // GRID
        shape = _attack_shape(views["accompaniment"], times[a], times[z])
        textures[str(first)] = dict(
            reading=opening_reading(keyboard.get(str(first), {}), shape), **shape
        )
    return dict(bars=rows, instrumental=textures)


def structural_windows(e):
    """Keep every key change as its own commission, including both sides of the arrival."""
    bars = len(e["bars"])
    sections = e["performance_sections"]
    textures = e["score_material"]["balance"]["instrumental"]
    keys = [
        m["bar"] for m in e.get("rehearsal_marks", []) if "fifths" in m and m["bar"] > 1
    ]
    result = []
    for j, section in enumerate(sections):
        entry, last = section["bars"]
        if j == 0 and section["role"] == "instrumental":
            result.append(
                dict(
                    entry=entry,
                    first=entry,
                    last=min(last, entry + 7),
                    kind=textures.get(str(entry), {}).get(
                        "reading", "instrumental opening"
                    ),
                )
            )
        elif j and all(abs(entry - k) > 1 for k in keys):
            result.append(
                dict(
                    entry=entry,
                    first=max(1, entry - 2),
                    last=min(bars, entry + 1),
                    kind="phrase handover",
                )
            )
    result.extend(
        dict(entry=k, first=max(1, k - 2), last=min(bars, k + 2), kind="modulation")
        for k in keys
    )
    return result


def balance_brief(e, num):
    row = e["score_material"]["balance"]["bars"][num - 1]
    means = {
        k: median(v)
        for k, v in row["dbfs"].items()
        if k not in ("accompaniment", "vocals")
    }
    audible = sorted(means, key=means.get, reverse=True)
    return dict(
        bar=num,
        offsets=row["at"],
        accompaniment_dbfs=row["dbfs"]["accompaniment"],
        leading_layers_dbfs={
            k: row["dbfs"][k]
            for k in audible[:3]
            if means[k] >= max(means.values()) - 18
        },
        vocal_dbfs=row["dbfs"].get("vocals", []),
        chord_readers=row["chord_readers"],
    )


def upper_prominence(e, num):
    """Name foreground pitches and their measured contrast in the physically loudest upper stem."""
    from math import log10
    from .registered_lines import FIRST_PITCH

    row = e["score_material"]["balance"]["bars"][num - 1]
    registers = e["score_material"]["registers"][num - 1]
    views = [
        k for k in ("other", "piano", "guitar") if k in registers and k in row["dbfs"]
    ]
    pulse = max(1, round(16 / e["bars"][num - 1]["denominator"]))
    result = []
    for beat, at in enumerate(row["at"]):
        if not views:
            break
        view = max(views, key=lambda k: row["dbfs"][k][beat])
        if row["dbfs"][view][beat] < row["dbfs"]["accompaniment"][beat] - 22:
            continue
        frames = registers[view]
        frame = frames[min(len(frames) - 1, at // pulse + 1)]
        peaks = sorted(
            (
                (v, i + FIRST_PITCH)
                for i, v in enumerate(frame)
                if 48 <= i + FIRST_PITCH <= 84
                and v >= 0.18
                and v >= max(frame[max(0, i - 1) : i + 2])
            ),
            reverse=True,
        )[:3]
        if peaks:
            result.append(
                dict(
                    at=at,
                    layer=view,
                    pitches_and_db_below_peak=[
                        [p, round(20 * log10(v / peaks[0][0]), 1)] for v, p in peaks
                    ],
                )
            )
    return result


def agreed_triad(row, at, frames=None):
    index = bisect_right(row["at"], at) - 1
    votes = [
        {parse(v)[:2] for v in reading.values()} for reading in row["chord_readers"]
    ]

    def direct(i):
        return (
            next(iter(votes[i]))
            if len(row["chord_readers"][i]) >= 2 and len(votes[i]) == 1
            else None
        )

    consensus = direct(index)
    if consensus or index != 0 or len(votes) < 3:
        return consensus
    # Independent readers can straddle a downbeat. Bridge only the first beat,
    # with a partial agreeing vote or a stable new bass and two later agreements.
    arrival = direct(1)
    if arrival is None or direct(2) != arrival:
        return None
    if votes[0]:
        return arrival if votes[0] == {arrival} else None
    if frames:
        first = frames[: row["at"][1]]
        root = arrival[0]
        if all(f[3][root] > 0 and f[3][root] >= 0.85 * max(f[3]) for f in first):
            return arrival
    return None


def color_is_audible(e, num, at, notes, third):
    """Check the color in the sounding accompaniment and an audible upper layer, excluding bass harmonics."""
    from .registered_lines import FIRST_PITCH

    balance = e["score_material"]["balance"]["bars"][num - 1]
    beat = bisect_right(balance["at"], at) - 1
    levels = balance["dbfs"]
    registers = e["score_material"]["registers"][num - 1]
    upper = [x for x in ("other", "piano", "guitar") if x in registers and x in levels]
    if "accompaniment" not in registers or not upper:
        return False
    strongest = max(upper, key=lambda k: levels[k][beat])

    def prominent(view):
        pulse = max(1, round(16 / e["bars"][num - 1]["denominator"]))
        frame = registers[view][min(at // pulse + 1, len(registers[view]) - 1)]

        def energy(pc):
            return max(
                (
                    v
                    for i, v in enumerate(frame)
                    if (i + FIRST_PITCH) % 12 == pc and 53 <= i + FIRST_PITCH <= 82
                ),
                default=0,
            )

        peak = max(frame, default=0)
        return any(
            energy(n) >= max(0.18, 0.12 * peak, 1.25 * energy(third)) for n in notes
        )

    return levels[strongest][beat] >= levels["accompaniment"][beat] - 22 and all(
        prominent(k) for k in ("accompaniment", strongest)
    )


def structural_chords(e, num, chords):
    """Adjudicate octave-related bass hypotheses and weak extensions against independent harmonic guides."""
    from .harmonic_reading import chord_name

    row = e["score_material"]["balance"]["bars"][num - 1]
    frames = e["score_material"]["frames"][num - 1]
    proposed = {c["at"]: c["symbol"] for c in chords}
    times = sorted(set(proposed).union(row["at"]))
    result = []
    for at in times:
        symbol = proposed[max(t for t in proposed if t <= at)]
        consensus = agreed_triad(row, at, frames)
        if consensus:
            root, quality, bass = parse(symbol)
            home, mode = consensus
            pcs = {(home + k) % 12 for k in INTERVALS[mode]}
            third = (home + INTERVALS[mode][1]) % 12
            extra = {(root + k) % 12 for k in INTERVALS[quality]} - pcs
            if root != home or (
                quality != mode
                and (not extra or not color_is_audible(e, num, at, extra, third))
            ):
                root, quality = home, mode
            beat = bisect_right(row["at"], at) - 1
            end = row["at"][beat + 1] if beat + 1 < len(row["at"]) else len(frames)
            readings = frames[row["at"][beat] : end]
            levels = row["dbfs"]
            audible_bass = (
                "bass" in levels
                and levels["bass"][beat] >= levels["accompaniment"][beat] - 16
            )

            def low_vote(pc):
                return (
                    audible_bass
                    and sum(
                        f[3][pc] >= 0.82 * max(f[3]) and f[0][pc] >= 0.6 * max(f[0])
                        for f in readings
                    )
                    > len(readings) * 0.6
                )

            # An inversion within the independently heard triad can explain an apparent new root.
            if bass not in pcs or (bass != root and not low_vote(bass)):
                bass = root
            symbol = chord_name(root, quality, bass)
        if not result or parse(result[-1]["symbol"]) != parse(symbol):
            result.append(dict(at=at, symbol=symbol))
    return result


def supported_figures(e, num, row):
    """Let weak passing notes resolve by step; expose an unsupported accented color to the voicing pass."""
    changes = row["chords"]
    starts = [c["at"] for c in changes]
    beat = max(1, 4 * TPQ // e["bars"][num - 1]["denominator"] // GRID)
    result = []
    for figure in row.get("figures", []):
        notes = figure["notes"]
        kept = []
        for j, note in enumerate(notes):
            at, p = note["at"], note["pitch"]
            root, quality, _ = parse(changes[bisect_right(starts, at) - 1]["symbol"])
            pcs = {(root + i) % 12 for i in INTERVALS[quality]}
            resolution = (
                j + 1 < len(notes)
                and abs(notes[j + 1]["pitch"] - p) <= 2
                and notes[j + 1]["pitch"] % 12 in pcs
            )
            passing = resolution and at % beat and note["length"] <= max(1, beat // 2)
            if (
                p % 12 in pcs
                or passing
                or agreed_triad(
                    e["score_material"]["balance"]["bars"][num - 1],
                    at,
                    e["score_material"]["frames"][num - 1],
                )
                is None
                or color_is_audible(
                    e, num, at, {p % 12}, (root + INTERVALS[quality][1]) % 12
                )
            ):
                kept.append(note)
        if kept:
            result.append(dict(figure, notes=kept))
    return result
