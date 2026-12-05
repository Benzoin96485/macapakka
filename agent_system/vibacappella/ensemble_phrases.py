"""Listen for phrase breaks and reduce exposed pitched accompaniment to one vocal line."""

from bisect import bisect_right
from collections import Counter

import numpy as np

from .music import GRID, TPQ, seconds_to_tick, tick_to_seconds
from .recording_sections import levels_by_bar


def select_motif(e, start, end):
    """Compare separated instruments, then trace fundamentals inside the chosen stream."""
    ticks = list(range(start, end, 2 * GRID))
    boundaries = [tick_to_seconds(e, t) for t in [*ticks, end]]
    streams = {}
    for n in e["notes"]:
        if n.get("phrase_feature") == "vocalise":
            source = "vocalise"
        else:
            source = n["source"]
        if (
            source not in ("piano", "guitar", "other", "mix", "accompaniment", "vocalise")
            or n.get("estimator") == "mixture_transients"
            or n["role"] in ("lead", "flute")
            or n["start"] >= boundaries[-1]
            or n["end"] <= boundaries[0]
            or n["confidence"] < 0.40
            or not 43 <= n["pitch"] <= 92
        ):
            continue
        streams.setdefault(source, []).append(n)
    candidates = []
    for source, notes in sorted(streams.items()):
        frames = []
        for a, b in zip(boundaries, boundaries[1:]):
            pitches = {}
            for n in notes:
                overlap = min(b, n["end"]) - max(a, n["start"])
                if overlap <= 0:
                    continue
                weight = n["confidence"] * min(1.0, overlap / (b - a))
                if weight > pitches.get(n["pitch"], (0, None))[0]:
                    pitches[n["pitch"]] = (weight, n)
            frames.append(pitches)
        coverage = sum(max((s for s, n in f.values()), default=0) for f in frames) / len(frames)
        polyphony = np.mean([max(0, sum(v > 0.3 for v, n in f.values()) - 1) for f in frames])
        reliability = (
            coverage / (1 + 0.10 * polyphony) * (1.20 if source in ("piano", "guitar", "vocalise") else 1)
        )
        # A bass pedal or strum can occupy more frames than the foreground melody.
        # Compare the contour of distinct, adequately voiced fundamentals as well.
        prominent = sorted(
            (n for n in notes if n["confidence"] >= 0.50 and n["end"] - n["start"] >= 0.18),
            key=lambda n: n["start"],
        )
        steps = [
            abs(right["pitch"] - left["pitch"])
            for left, right in zip(prominent, prominent[1:])
            if right["start"] - left["start"] > 0.09
        ]
        moving = sum(1 <= delta <= 7 for delta in steps) / max(1, len(steps))
        variety = len({n["pitch"] % 12 for n in prominent})
        continuity = min(1, len(prominent) / 5)
        reliability *= 1 + continuity * (0.85 * moving + 0.19 * min(4, max(0, variety - 2))) / (
            1 + polyphony
        )
        if source == "vocalise":
            reliability += 1.0
        candidates.append((float(reliability), source, frames))
    if not candidates:
        return dict(source=None, material=[], alternatives={})
    _, source, frames = max(candidates, key=lambda v: v[0])
    alternatives = {s: round(r, 3) for r, s, f in candidates}
    # For a single articulated line follow real attacks, including its lowest
    # pickup. Sustained sample tails are allowed to overlap the next articulation.
    row = sorted(streams[source], key=lambda n: n["start"])
    quarter = float(np.median(np.diff(boundaries))) * 2
    clear = [n for n in row if n["confidence"] >= 0.46 and n["end"] - n["start"] >= 0.25 * quarter]
    overlapping = sum(
        a["end"] > b["start"] + 0.80 * quarter or b["start"] - a["start"] < 0.22 * quarter
        for a, b in zip(clear, clear[1:])
    )
    if (
        len(clear) >= 3
        and len({n["pitch"] % 12 for n in clear}) >= 3
        and overlapping <= 0.20 * (len(clear) - 1)
        and np.median([abs(a["pitch"] - b["pitch"]) for a, b in zip(clear, clear[1:])]) <= 6
    ):
        material = []
        for n in clear:
            lo = max(start, round(seconds_to_tick(e, n["start"]) / (2 * GRID)) * 2 * GRID)
            hi = min(end, max(lo + 2 * GRID, round(seconds_to_tick(e, n["end"]) / (2 * GRID)) * 2 * GRID))
            if lo >= hi or (material and lo <= material[-1]["start_tick"]):
                continue
            if material and material[-1]["end_tick"] > lo:
                material[-1]["end_tick"] = lo
            material.append(dict(start_tick=lo, end_tick=hi, pitch=n["pitch"], source_ids=[n["id"]]))
        return dict(source=source, material=material, alternatives=alternatives)
    endings = [h["end_tick"] for h in e["harmonies"]]
    costs = {None: 0.0}
    paths = []
    for i, (t, f) in enumerate(zip(ticks, frames)):
        chord = e["harmonies"][min(len(endings) - 1, bisect_right(endings, t))]["candidates"][0]
        scores, parents = {}, {}
        options = {p: weight for p, (weight, n) in f.items() if weight >= 0.20}
        for pitch, power in list(options.items()) + [(None, 0.0)]:
            if pitch is None:
                local = 0.15 if not options else max(-0.70, 0.30 - max(options.values()) * 1.3)
            else:
                local = (
                    1.7 * power
                    + 0.10 * (pitch % 12 in chord["pcs"])
                    - 0.018 * max(0, abs(pitch - 67) - 10)
                )

            def transition(last):
                if pitch == last:
                    return 0.0
                if pitch is None or last is None:
                    return 0.25
                leap = abs(pitch - last)
                return 0.25 + 0.028 * leap + 0.12 * max(0, leap - 5) + 0.32 * (last in options)

            parent = max(costs, key=lambda p: costs[p] - transition(p))
            parents[pitch] = parent
            scores[pitch] = local + costs[parent] - transition(parent)
        costs = scores
        paths.append(parents)
    pitch = max(costs, key=costs.get)
    trace = []
    for parents in reversed(paths):
        trace.append(pitch)
        pitch = parents[pitch]
    trace.reverse()
    # Keep a genuinely re-attacked ostinato with repeated, metrically supported attacks.
    attacks = Counter()
    for t, p, f in zip(ticks, trace, frames):
        if p is not None:
            n = f[p][1]
            attack = seconds_to_tick(e, n["start"])
            if abs(attack - t) < GRID * 0.7 and n["confidence"] > 0.60:
                attacks[(t - start) % TPQ] += 1
    cut = set()
    for i, (t, p, f) in enumerate(zip(ticks, trace, frames)):
        if p is None or not i or p != trace[i - 1] or (t - start) % TPQ or i + 1 == len(trace):
            continue
        n = f[p][1]
        if (
            attacks[(t - start) % TPQ] >= 3
            and abs(seconds_to_tick(e, n["start"]) - t) < GRID * 0.65
            and p in frames[i - 1]
            and frames[i - 1][p][1]["end"] + 0.085 < n["start"]
        ):
            cut.add(i)
    groups = []
    for i, p in enumerate(trace):
        if not i or p != trace[i - 1] or i in cut:
            groups.append([])
        groups[-1].append(i)
    material = []
    for group in groups:
        i, j = group[0], group[-1]
        p = trace[i]
        if p is None:
            continue
        ids = list(dict.fromkeys(frames[k][p][1]["id"] for k in group))
        material.append(
            dict(
                start_tick=ticks[i],
                end_tick=ticks[j + 1] if j + 1 < len(ticks) else end,
                pitch=p,
                source_ids=ids,
            )
        )
    return dict(
        source=source,
        material=material,
        alternatives=alternatives,
    )


def lower_ostinato(e, motif, x, y):
    """Find a recurring middle-register rhythm below a largely stationary foreground."""
    bars = e["bars"][x:y]
    line = motif["material"]
    total = sum(n["end_tick"] - n["start_tick"] for n in line)
    held = sum(
        n["end_tick"] - n["start_tick"] for n in line if n["end_tick"] - n["start_tick"] >= 2 * TPQ
    )
    if len(bars) < 2 or not total or held / total < 0.64:
        return []
    ceiling = int(np.median([n["pitch"] for n in line])) - 5
    starts = [bar["start_tick"] for bar in bars]
    stop = starts[-1] + bars[-1]["duration_ticks"]
    notes = []
    for n in e["notes"]:
        if (
            n["source"] not in ("piano", "guitar", "other", "mix")
            or not ceiling - 23 <= n["pitch"] <= ceiling
            or n["confidence"] < 0.30
            or n["end"] - n["start"] < 0.10
        ):
            continue
        t = seconds_to_tick(e, n["start"])
        ix = bisect_right(starts, t) - 1
        if ix < 0 or t >= stop:
            continue
        # Fit repeatable metrical phases across complete measures, irrespective of a pickup.
        phase = (t - starts[ix]) / TPQ
        notes.append((ix, phase, n))
    # A quiet fifth can recur clearly even when each individual estimate is weak.
    recurring = {}
    for i, _, n in notes:
        recurring.setdefault(n["pitch"] % 12, set()).add(i)
    notes = [
        (i, ph, n)
        for i, ph, n in notes
        if n["confidence"] >= 0.42 or len(recurring[n["pitch"] % 12]) >= 3
    ]
    if len({i for i, _, _ in notes}) < 2:
        return []
    strongest = max(b["duration_ticks"] for b in bars) / TPQ
    slots = [s * 0.5 for s in range(int(strongest * 2))]
    strengths = {}
    for phase in slots:
        hits = {
            i: max([n["confidence"] for ix, p, n in notes if ix == i and abs(phase - p) < 0.35] or [0])
            for i in range(len(bars))
        }
        strengths[phase] = sum(hits.values())
    patterns = [(p,) for p in slots] + [
        (p, q) for p in slots for q in slots if 1 <= q - p <= strongest - 1
    ]

    def merit(phases):
        return (
            sum(strengths[p] for p in phases)
            - 0.28 * len(phases)
            + 0.22 * sum(p.is_integer() for p in phases)
        )

    pattern = max(patterns, key=merit)
    if max(strengths[p] for p in pattern) < 0.85:
        return []
    starts_at = min(starts[i] + phase * TPQ for i, phase, n in notes)
    changes = []
    endings = [h["end_tick"] for h in e["harmonies"]]
    for i, bar in enumerate(bars):
        for phase in pattern:
            t = bar["start_tick"] + round(phase * TPQ)
            if (
                t < starts_at - 0.24 * TPQ
                or t >= bar["start_tick"] + bar["duration_ticks"]
                or t + 2 * GRID > stop
            ):
                continue
            c = e["harmonies"][bisect_right(endings, t)]["candidates"][0]
            observations = {}
            ids = {}
            for ix, onset, n in notes:
                if abs(ix - i) > 1 or abs(onset - phase) > 0.82:
                    continue
                pc = n["pitch"] % 12
                if pc not in c["pcs"]:
                    continue
                w = (1 if ix == i else 0.46) * n["confidence"] / (0.65 + abs(onset - phase))
                bin_key = (ix, round(onset * 2), pc)
                observations[bin_key] = max(w, observations.get(bin_key, 0))
                ids.setdefault(pc, []).append(n["id"])
            evidence = Counter()
            for (_, _, pc), weight in observations.items():
                evidence[pc] += weight
            if not evidence:
                continue
            pc = max(evidence, key=evidence.get)
            if changes and changes[-1]["pc"] == pc:
                others = [p for p in evidence if p != pc and evidence[p] >= 0.32 * evidence[pc]]
                if others:
                    pc = max(others, key=evidence.get)
            changes.append(
                dict(
                    start_tick=t,
                    end_tick=min(t + TPQ, bar["start_tick"] + bar["duration_ticks"]),
                    pc=pc,
                    source_ids=ids[pc],
                )
            )
    for a, b in zip(changes, changes[1:]):
        a["end_tick"] = min(a["end_tick"], b["start_tick"])
    return changes if len(changes) >= 3 else []


def phrase_bounds(first, last, breaks):
    """Partition at a breath or a change of dynamics; leave short musical units intact."""
    if last - first <= 7:
        return [first, last]
    best = {first: (0, [])}
    for end in range(first + 3, last + 1):
        options = []
        for start in range(max(first, end - 8), end - 2):
            if start in best:
                length = end - start
                cost = 0.18 * min((length - 4) ** 2, (length - 8) ** 2 + 3)
                options.append(
                    (
                        best[start][0] + cost + (0.75 - breaks[end] if end < last else 0),
                        best[start][1] + [end],
                    )
                )
        if options:
            best[end] = min(options)
    return [first, *best[last][1]]


def analyze_ensemble(e, mix, key_marks):
    bars = e["bars"]
    ticks = [b["start_tick"] for b in bars] + [bars[-1]["start_tick"] + bars[-1]["duration_ticks"]]
    times = [tick_to_seconds(e, t) for t in ticks]
    spans = list(zip(times, times[1:]))
    levels = levels_by_bar(mix, spans)
    reference = max(1e-7, float(np.quantile(levels, 0.90)))
    lead = [n for n in e["notes"] if n["role"] == "lead"]
    breaks = np.zeros(len(ticks))
    for i in range(1, len(bars)):
        window = 0.30 * (times[i + 1] - times[i])
        near = [n for n in lead if n["end"] > times[i] - window and n["start"] < times[i] + window]
        silences = [
            max(0, min(times[i] + window, b["start"]) - max(times[i] - window, a["end"]))
            for a, b in zip(near, near[1:])
        ]
        breaks[i] = (
            min(1.4, max(silences, default=0) / 0.55) + 0.6 * abs(levels[i] - levels[i - 1]) / reference
        )
    sections = []
    signatures = []
    motifs = {}
    marks = {}
    for region in e["performance_sections"]:
        first, last = region["bars"][0] - 1, region["bars"][1]
        bounds = phrase_bounds(first, last, breaks)
        for x, y in zip(bounds, bounds[1:]):
            role = region["role"]
            active = sorted(
                (n for n in lead if n["start"] < times[y] and n["end"] > times[x]),
                key=lambda n: n["start"],
            )
            tessitura = round(float(np.median([n["pitch"] for n in active]))) if active else None
            level = round(min(1.3, float(np.mean(levels[x:y])) / reference), 2)
            occupancy = sum(min(n["end"], times[y]) - max(n["start"], times[x]) for n in active) / (
                times[y] - times[x]
            )
            # Compare the opening contour of each sung phrase after removing transposition.
            signature = [
                int(np.clip(b["pitch"] - a["pitch"], -7, 7)) for a, b in zip(active, active[1:])
            ][:12]
            similar = None
            if len(signature) >= 8:
                for k, old in enumerate(signatures):
                    length = min(len(old), len(signature))
                    if (
                        length >= 8
                        and np.mean(np.abs(np.array(old[:length]) - signature[:length]) <= 1) >= 0.80
                    ):
                        similar = k + 1
                        break
            signatures.append(signature)
            ix = len(sections) + 1
            kind = {
                "instrumental": "Instrumental",
                "flute": "Flute",
                "voice": "Solo",
                "layered voices": "Layered voices",
                "vocalise": "Vocalise",
            }[role]
            name = f"{chr(65 + (ix - 1) % 26)} · {kind}"
            rows = dict(
                region,
                name=name,
                bars=[x + 1, y],
                relative_level=level,
                vocal_occupation=round(min(1, occupancy), 2),
                melody_center=tessitura,
                related_phrase=similar,
            )
            if role in ("instrumental", "vocalise"):
                motif = select_motif(e, ticks[x], ticks[y])
                motif["ostinato"] = lower_ostinato(e, motif, x, y)
                motifs[str(x + 1)] = motif
                rows["exposed_source"] = motif["source"]
                rows["exposed_attacks"] = len(motif["material"])
            sections.append(rows)
            for bar in bars[x:y]:
                bar["section"] = name
            marks[x + 1] = dict(bar=x + 1, text=name)
    for bar, key in key_marks.items():
        marks.setdefault(bar, dict(bar=bar, text="")).update(key)
    e["rehearsal_marks"] = [marks[i] for i in sorted(marks)]
    e["performance_sections"] = sections
    e["ensemble_phrasing"] = dict(version=1, motifs=motifs)
