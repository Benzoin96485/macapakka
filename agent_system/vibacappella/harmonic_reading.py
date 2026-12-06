"""Turn measured register evidence and phrase-level chord readings into a replayable chart."""

import re
from bisect import bisect_right

from .music import GRID, NAMES, QUALITIES

FORMAT = "recording-score/2"
SHARPS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
INTERVALS = dict(QUALITIES, **{"5": (0, 7)})
LETTER = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def chord_name(root, quality, bass, names=NAMES):
    return names[root] + quality + ("/" + names[bass] if bass != root else "")


def chord(root, quality, bass, names):
    pcs = [(root + d) % 12 for d in INTERVALS[quality]]
    return dict(
        root=root,
        quality=quality,
        pcs=pcs,
        bass_pc=bass,
        required_pcs=[p for p in pcs if (p - root) % 12 not in (0, 7)],
        symbol=chord_name(root, quality, bass, names),
    )


def parse(symbol):
    match = re.fullmatch(
        r"([A-G])([#b]?)([^/]*)(?:/([A-G])([#b]?))?", symbol.strip().replace("♭", "b").replace("♯", "#")
    )
    if not match:
        raise ValueError(f"Use a chord symbol in concert pitch: {symbol}")

    def pc(name, accidental):
        return (LETTER[name] + (accidental == "#") - (accidental == "b")) % 12

    root = pc(match[1], match[2])
    q = {"maj": "", "min": "m", "M7": "maj7", "sus": "sus4"}.get(match[3], match[3])
    if q not in INTERVALS:
        raise ValueError(f"Unknown chord quality {q}")
    bass = pc(match[4], match[5]) if match[4] else root
    return root, q, bass


def rank_triads(frames):
    if not frames:
        return []
    profiles = [[sum(f[v][p] for f in frames) / len(frames) for p in range(12)] for v in range(4)]
    low, middle, piano, bass = profiles
    treble = [0.48 * m + 0.52 * k for m, k in zip(middle, piano)]
    ranks = []
    for root in range(12):
        for quality in ("", "m", "sus4", "sus2"):
            third, fifth = [(root + d) % 12 for d in INTERVALS[quality][1:]]
            other = (root + (3 if quality == "" else 4)) % 12
            score = (
                0.58 * low[root]
                + 0.19 * bass[root]
                + 0.66 * treble[root]
                + 0.74 * treble[third]
                + 0.48 * treble[fifth]
                - 0.12 * treble[other]
                - (15 if quality.startswith("sus") else 0)
            )
            ranks.append((score, root, quality))
    return [(root, q) for _, root, q in sorted(ranks, reverse=True)[:4]]


def pedal_movements(frames, piano):
    """Propose changing inner degrees over a recurring low pitch. Keep the observed attack positions."""
    from itertools import groupby
    from statistics import mean

    if len(frames) < 3:
        return []
    roots = sorted(range(12), key=lambda pc: sum(f[0][pc] + f[3][pc] for f in frames), reverse=True)[:3]
    attacks = {}
    for at, pc in piano:
        attacks.setdefault(at, set()).add(pc)
    candidates = []
    for root in roots:
        low = sum(max(f[0][root] / max(1, max(f[0])), f[3][root] / max(1, max(f[3]))) >= 0.75 for f in frames)
        if low * 2 < len(frames):
            continue
        degrees = (2, 3, 4, 5)
        pitches = [(root + n) % 12 for n in degrees]

        def level(frame, pc):
            return 0.65 * frame[2][pc] + 0.35 * frame[1][pc]

        background = {pc: min(level(f, pc) for f in frames) for pc in pitches}
        observed = []
        for at, frame in enumerate(frames):
            energy = [
                (level(frame, pc) - 0.65 * background[pc] + 18 * (pc in attacks.get(at, ())), d)
                for d, pc in zip(degrees, pitches)
            ]
            strength, degree = max(energy)
            observed.append((at, degree, strength, (root + degree) % 12 in attacks.get(at, ())))
        groups = []
        for degree, items in groupby(observed, key=lambda v: v[1]):
            notes = list(items)
            if len(notes) < 2 and not any(v[3] for v in notes):
                continue
            if mean(v[2] for v in notes) < 45 or (groups and groups[-1][1] == degree):
                continue
            groups.append([notes[0][0], degree])
        if len(groups) >= 2 and any(d in (3, 4) for _, d in groups) and any(d in (2, 5) for _, d in groups):
            candidates.append(
                dict(bass=NAMES[root], inner=" ".join(f"{at}:{NAMES[(root + d) % 12]}" for at, d in groups))
            )
    return candidates


def check_reading(bars, rows):
    if [r["bar"] for r in rows] != [b["number"] for b in bars]:
        raise ValueError("Provide each requested bar in order")
    for bar, row in zip(bars, rows):
        limit = bar["duration_ticks"] // GRID
        times = [h["at"] for h in row["chords"]]
        if not times or times[0] != 0 or sorted(set(times)) != times or times[-1] >= limit:
            raise ValueError(
                f"Bar {bar['number']} must start at 0 and change at increasing offsets below {limit}"
            )
        for h in row["chords"]:
            parse(h["symbol"])


def written_key_marks(e, rows):
    """Keep a brief tonicization in the existing signature unless the score asserts the new tonic."""
    marks = e.get("rehearsal_marks", [])
    if e.get("score_material", {}).get("version", 1) < 6:
        return marks
    tonal = [m for m in marks if "fifths" in m]
    withheld = set()
    accepted = None
    for i, mark in enumerate(tonal):
        start = mark["bar"] - 1
        stop = tonal[i + 1]["bar"] - 1 if i + 1 < len(tonal) else len(rows)
        signature = mark["fifths"]
        minor = mark.get("mode") == "minor"
        tonic = (7 * signature + (9 if minor else 0)) % 12
        path = [parse(h["symbol"])[:2] for row in rows[max(0,start-1):stop] for h in row["chords"]]
        def home(chord):
            return chord[0] == tonic and (chord[1].startswith("m") if minor else chord[1] in ("", "maj7", "6", "add9"))
        cadence = any(a[0] == (tonic + 7) % 12 and home(b) for a,b in zip(path,path[1:]))
        tonic_bars = sum(any(home(parse(h["symbol"])[:2]) for h in row["chords"]) for row in rows[start:stop])
        returns = i + 1 == len(tonal) or tonal[i+1]["fifths"] == accepted
        temporary = stop-start <= 5 and returns and not cadence and tonic_bars * 2 < stop-start
        if i and (signature == accepted or temporary):
            withheld.add(mark["bar"])
        else:
            accepted = signature
    return [{k:v for k,v in m.items() if m["bar"] not in withheld or k not in ("fifths","mode")} for m in marks]


def chart(e, rows):
    """Retain the submitted path, independent alternatives and each locked source interval."""
    check_reading(e["bars"], rows)
    raw = e["harmonies"]
    ends = [h["end_tick"] for h in raw]
    marks = {m["bar"]: m["fifths"] for m in written_key_marks(e, rows) if "fifths" in m}
    fifths, chart_rows = 0, []
    for bar, row, frames in zip(e["bars"], rows, e["score_material"]["frames"], strict=True):
        base, span = bar["start_tick"], bar["duration_ticks"] // GRID
        fifths = marks.get(bar["number"], fifths)
        names = SHARPS if fifths > 0 else NAMES
        cuts = {c["at"]: parse(c["symbol"]) for c in row["chords"]}
        locked = {
            ((t - base) // GRID)
            for h in raw
            if h.get("locked")
            for t in (h["start_tick"], h["end_tick"])
            if base < t < base + span * GRID
        }
        edges = sorted(set(cuts) | locked | {span})
        for a, b in zip(edges, edges[1:]):
            t, z = base + a * GRID, base + b * GRID
            source = raw[bisect_right(ends, t)]
            if source.get("locked"):
                if not chart_rows or chart_rows[-1]["id"] != source["id"]:
                    chart_rows.append(dict(source))
                continue
            root, q, bass = cuts[max(i for i in cuts if i <= a)]
            local = frames[a:b]
            if bass != root:
                votes = sum(f[3][bass] >= 0.8 * max(f[3]) and f[0][bass] >= 0.55 * max(f[0]) for f in local)
                if votes * 2 < len(local):
                    bass = root
            options = [chord(root, q, bass, names), source["candidates"][0]]
            options.extend(chord(p, quality, p, names) for p, quality in rank_triads(local))
            distinct = []
            for c in options:
                signature = (c["root"], c["quality"], c["bass_pc"])
                if all((x["root"], x["quality"], x["bass_pc"]) != signature for x in distinct):
                    distinct.append(c)
            if (
                chart_rows
                and not chart_rows[-1].get("locked")
                and chart_rows[-1]["candidates"][0]["symbol"] == distinct[0]["symbol"]
            ):
                chart_rows[-1]["end_tick"] = z
                continue
            chart_rows.append(
                dict(
                    id=f"reading:{t}",
                    start_tick=t,
                    end_tick=z,
                    confidence="provisional",
                    locked=False,
                    candidates=distinct,
                    basis="phrase reading of registered acoustic views",
                )
            )
    return chart_rows
