"""Write source melody, a foreground reduction, and a coordinated SATB accompaniment."""

from bisect import bisect_right
from collections import Counter
from functools import lru_cache
from itertools import product

from .arrange import measured_groove, source_spans, whistle_register
from .music import (
    DRUMS,
    GRID,
    PARTS,
    RANGES,
    TPQ,
    defining_pcs,
    empty_score,
    fill_rests,
    note,
    seconds_to_tick,
    singing_range,
    tick_to_seconds,
)

CHOIR = ("Soprano", "Alto", "Tenor", "Bass")
HOME = (67, 61, 55, 45)


def event(pitch, role, velocity, syllable="", sources=(), confidence=0.5):
    return note(pitch, 0, GRID, role, sources, velocity, syllable, confidence)


def source_lines(e, cells, whistle_min_confidence=0.8):
    registrations = whistle_register(e["notes"], whistle_min_confidence)
    for a, b, n in sorted(source_spans(e), key=lambda row: (row[0], -row[2]["confidence"])):
        if n["role"] == "lead":
            part, p, role = "Lead", n["pitch"], "lead"
        elif n["id"] in registrations:
            part, p, role = "Whistle", registrations[n["id"]], "flute"
        else:
            continue
        lo, hi = RANGES[part]
        while p < lo:
            p += 12
        while p > hi:
            p -= 12
        ev = event(
            p,
            role,
            82 if part == "Lead" else 75,
            n.get("syllable", ""),
            [n["id"]],
            n["confidence"],
        )
        for i in range(max(0, a // GRID), min(len(cells[part]), b // GRID)):
            if cells[part][i] is None:
                cells[part][i] = ev


def notated_motif(e, first_bar):
    """Keep a reduced line's attacks within a sixteenth of the sound that supports them."""
    motif = e["ensemble_phrasing"]["motifs"].get(str(first_bar), {})
    if not motif.get("material"):
        return motif
    notes = {n["id"]: n for n in e["notes"]}
    material = []
    for item in motif["material"]:
        start, end = item["start_tick"], item["end_tick"]
        first, last = tick_to_seconds(e, start), tick_to_seconds(e, end)
        sources = [
            n for key in item["source_ids"] if (n := notes.get(key)) is not None
            and n["pitch"] % 12 == item["pitch"] % 12 and n["start"] < last and n["end"] > first
        ]
        # A pitch can win an eighth-note analysis cell by sounding only in its second half.
        # Snap that observed attack on the finer score grid, leaving room for its successor.
        attack = min((n["start"] for n in sources), default=first)
        if attack > tick_to_seconds(e, start + GRID):
            start = min(end - GRID, round(seconds_to_tick(e, attack) / GRID) * GRID)
        material.append(dict(item, start_tick=start))
    return dict(motif, material=material)


def cast_motif(motif, preference):
    material = motif["material"]
    if not material:
        return preference, []
    weights = Counter()
    for n in material:
        weights[n["pitch"]] += n["end_tick"] - n["start_tick"]

    def cost(candidate):
        voice, shift = candidate
        lo, hi = singing_range(voice)
        center = HOME[CHOIR.index(voice)]
        return (
            sum(
                d * (6 * max(0, lo - p - shift, p + shift - hi) + 0.12 * abs(center - p - shift))
                for p, d in weights.items()
            )
            / sum(weights.values())
            + 0.23 * abs(shift) / 12
            + 0.45 * (voice != preference)
        )

    owner, shift = min(product(CHOIR[:3], range(-48, 49, 12)), key=cost)
    lo, hi = singing_range(owner)
    result = []
    previous = HOME[CHOIR.index(owner)]
    for n in material:
        p = min(
            (k for k in range(lo, hi + 1) if (k - n["pitch"]) % 12 == 0),
            key=lambda k: abs(k - n["pitch"] - shift) + 0.25 * abs(k - previous),
        )
        result.append(dict(n, written=p))
        previous = p
    return owner, result


@lru_cache(maxsize=1024)
def voicings(pcs, bass, fixed):
    """Enumerate vertically ordered positions once per chord, with room for a phrase carrier."""
    choices = []
    for i, p in enumerate(CHOIR):
        low, high = singing_range(p)
        values = [v for v in range(low, high + 1) if (v % 12 == bass if p == "Bass" else v % 12 in pcs)]
        constrained = dict(fixed).get(i)
        choices.append([constrained] if constrained is not None else values)
    rows = []
    # A solo carrier may sit well above its pad. Forcing the next singer into
    # close position can cost that singer an octave at the following chord.
    carrier_indices = dict(fixed)
    soprano_gap = 21 if 0 in carrier_indices else 15
    alto_gap = 19 if 1 in carrier_indices else 14
    for s, a, t, b in product(*choices):
        if not (s > a > t > b) or s - a > soprano_gap or a - t > alto_gap or t - b > 23:
            continue
        rows.append((s, a, t, b))
    return rows


def harmonize(chord, previous, active, fixed, solo, recorded_backing=(), carrier_register=None):
    pcs = tuple(chord["pcs"])
    options = voicings(pcs, chord["bass_pc"], fixed)
    if not options:
        # A line at the extreme of a part can temporarily cross its usual neighbour.
        # Leave that neighbouring staff silent, still score the bass and the carrier.
        options = voicings(pcs, chord["bass_pc"], ())
    if not options:
        raise ValueError(f"No ordered choir position for {chord['symbol']}")
    active_indices = [i for i, p in enumerate(CHOIR) if p in active]
    required = defining_pcs(chord)

    def cost(v):
        present = {v[i] % 12 for i in active_indices}
        present.update(p % 12 for i, p in fixed)
        movement = 0.0
        for i in range(4):
            step = abs(v[i] - previous[i])
            movement += (0.78 * step + 0.65 * max(0, step - 4) + 0.32 * abs(v[i] - HOME[i])) * (
                1 if i in active_indices else 0.24
            )
        clash = sum(
            w
            * (
                22
                if abs(v[i] - p) in (1, 13)
                else 9
                if abs(v[i] - p) == 11
                else 77
                if v[i] == p
                else 6
                if abs(v[i] - p) == 12
                else 0
            )
            for p, w in solo.items()
            for i in active_indices
            if i < 3 and i not in dict(fixed)
        )
        spacing = (
            0.65 * max(0, v[0] - v[1] - 9)
            + 0.65 * max(0, v[1] - v[2] - 8)
            + 0.60 * max(0, 5 - (v[2] - v[3]))
        )
        doublings = sum(v[j] - v[k] == 12 for j in active_indices for k in active_indices if j < k < 3)
        clearance = 0.0
        if carrier_register:
            carrier, low, high = carrier_register
            for i in active_indices:
                if i < carrier:
                    clearance += 8 * max(0, high + 2 - v[i])
                elif i > carrier:
                    clearance += 8 * max(0, v[i] - (low - 2))
        return (
            clearance
            + 36 * len(required - present)
            + 7 * len(set(pcs) - present)
            + movement
            + clash
            + spacing
            + 3.8 * doublings
            + sum(
                9 * weight
                for pitch, weight in recorded_backing
                if all(v[i] != pitch for i in active_indices if i < 3)
            )
        )

    return min(options, key=cost)


def put(cells, a, b, ev, join=False):
    if b <= a:
        return
    old = cells[a - 1] if a else None
    if (
        join
        and old
        and old["role"] == ev["role"]
        and old["pitch"] == ev["pitch"]
        and old["syllable"] == ev["syllable"]
    ):
        ev = old
    cells[a:b] = [ev] * (b - a)


def place_groove(bar, row, direction, cells, level):
    if direction["percussion"] == "rest" or not row.get("audible"):
        return
    hits = measured_groove(bar, row, "sparse")
    if not hits:
        return
    base = bar["start_tick"] // GRID
    beats = bar["duration_ticks"] // TPQ
    accents = {h["offset"]: h for h in hits}
    if beats in (3, 4) and bar["denominator"] == 4:
        if not any(h["pitch"] == DRUMS["K"] and h["offset"] < TPQ for h in hits):
            accents[0] = event(DRUMS["K"], "vp_editorial", 69, "K")
        if not any(h["pitch"] in (DRUMS["pf"], DRUMS["ka"]) and h["offset"] < 2 * TPQ for h in hits):
            accents[TPQ] = event(DRUMS["pf"], "vp_editorial", 57, "pf")
    offsets = sorted(accents)
    for k, t in enumerate(offsets):
        h = accents[t]
        stop = min(
            t + min(h["duration"], 2 * GRID),
            offsets[k + 1] if k + 1 < len(offsets) else bar["duration_ticks"],
        )
        ev = dict(h, velocity=round(h["velocity"] * (0.76 + 0.15 * min(1, level))))
        put(cells, base + t // GRID, base + stop // GRID, ev)


def inner_response(cells, part, pitches, chord, x, z):
    """Two metrical syllables answering a real solo rest, from inside the current voicing."""
    if z - x < 4 or not x or not cells["Lead"][x - 1] or any(cells["Lead"][x:z]):
        return
    i = CHOIR.index(part)
    ceil = pitches[i - 1] if i else singing_range(part)[1] + 1
    floor = pitches[i + 1]
    p = pitches[i]
    choices = [
        q
        for q in range(max(floor + 1, p - 5), min(ceil, p + 6))
        if q != p and q % 12 in chord["pcs"] and singing_range(part)[0] <= q <= singing_range(part)[1]
    ]
    if choices:
        landing = min(choices, key=lambda q: abs(q - p))
        put(cells[part], x + 2, min(z, x + 4), event(landing, "editorial", 67, "du"))


def breaths(e, cells, bounds, max_seconds):
    for index, part in enumerate(CHOIR):
        row = cells[part]
        start = None
        for i in range(0, len(row) - 1, 2):
            if not row[i] or not row[i + 1]:
                start = None
                continue
            if start is None:
                start = i
            length = tick_to_seconds(e, (i + 2) * GRID) - tick_to_seconds(e, start * GRID)
            cadence = i + 2 in bounds and length > 2.0 and index == bounds[i + 2] % 4
            if not cadence and length < max_seconds * (0.66 + 0.055 * index):
                continue
            if (
                row[i] is row[i + 1]
                and (
                    row[i]["role"] == "harmonic_support"
                    or (
                        row[i]["role"] in ("instrumental_line", "piano") and len(row[i]["source_ids"]) > 1
                    )
                )
                and i > start
                and row[i] is row[i - 1]
            ):
                row[i : i + 2] = [None, None]
                start = None


def write_staves(score, cells):
    for part in PARTS:
        row = cells[part]
        for bi, bar in enumerate(score["bars"]):
            a = bar["start_tick"] // GRID
            end = a + bar["duration_ticks"] // GRID
            events = []
            i = a
            while i < end:
                ev = row[i]
                j = i + 1
                while j < end and row[j] is ev:
                    j += 1
                if ev:
                    n = dict(ev, offset=(i - a) * GRID, duration=(j - i) * GRID)
                    if i and row[i - 1] is ev:
                        n["tie_stop"] = True
                    if j < len(row) and row[j] is ev:
                        n["tie_start"] = True
                    events.append(n)
                i = j
            score["score"][part][bi] = fill_rests(events, bar["duration_ticks"])


def realize_ensemble(e, plan, title, max_seconds=10):
    sections = e["performance_sections"]
    if [r["section"] for r in plan] != list(range(1, len(sections) + 1)):
        raise ValueError("The cast must cover the measured phrases in order")
    s = empty_score(e, title)
    n = e["timing"]["anchors"][-1]["tick"] // GRID
    cells = {p: [None] * n for p in PARTS}
    source_lines(e, cells)
    backing = [
        (a // GRID, b // GRID, n)
        for a, b, n in source_spans(e)
        if n["role"] in ("backing", "backing_candidate")
        and not n.get("phrase_feature")
        and n["confidence"] >= (0.48 if n["role"] == "backing" else 0.60)
        and b - a >= TPQ
    ]
    previous = HOME
    chord_ends = [h["end_tick"] for h in e["harmonies"]]
    phrase_ends = {}
    s["section_directions"] = {}
    for index, (section, dr) in enumerate(zip(sections, plan)):
        first, last = section["bars"]
        motive = notated_motif(e, first)
        exposed = section["role"] in ("instrumental", "vocalise")
        owner, material = cast_motif(motive or {"material": []}, dr["singer"])
        for m in material:
            role = {
                "piano": "piano",
                "guitar": "piano",
                "vocalise": "vocal_backing",
            }.get(motive["source"], "instrumental_line")
            p = m["written"]
            put(
                cells[owner],
                m["start_tick"] // GRID,
                m["end_tick"] // GRID,
                event(p, role, 74, "", m["source_ids"], 0.72),
            )
        level = section["relative_level"]
        width = {"duet": 2, "trio": 3, "full": 4}[dr["voicing"]]
        if not exposed and level > 0.16:
            width = max(3, width)
        ostinato = motive.get("ostinato", [])
        pulse_voice = "Alto" if owner == "Tenor" else "Tenor"
        pulse_cells = {}
        for ost in ostinato:
            for i in range(ost["start_tick"] // GRID, ost["end_tick"] // GRID):
                pulse_cells[i] = ost
        # Extended chords and inversions need sufficient independent pitches.
        core = [owner] if exposed and material else ["Alto"]
        order = list(dict.fromkeys(core + ["Tenor", "Alto", "Soprano"]))
        s["section_directions"][str(first)] = dict(
            bars=[first, last],
            foreground=owner if exposed else "Whistle" if section["role"] == "flute" else "Lead",
            texture=dr["motion"],
            voicing=dr["voicing"],
            development=dr["development"],
        )
        for bar in s["bars"][first - 1 : last]:
            bi = bar["number"]
            base = bar["start_tick"] // GRID
            end = base + bar["duration_ticks"] // GRID
            groove = e.get("groove_bars", {}).get(str(bi), {})
            place_groove(bar, groove, dr, cells["VP"], level)
            cuts = {base, end}
            cuts.update(t // GRID for t in chord_ends if base * GRID < t < end * GRID)
            if not exposed and end - base >= 3 * TPQ // GRID:
                midpoint = base + ((end - base) // (2 * (TPQ // GRID))) * (TPQ // GRID)
                if base < midpoint < end and cells["Lead"][base:midpoint] != cells["Lead"][midpoint:end]:
                    cuts.add(midpoint)
            if exposed and material:
                for i in range(base + 1, end):
                    if cells[owner][i] is not cells[owner][i - 1]:
                        cuts.add(i)
            for tick in range(base + 1, end):
                if pulse_cells.get(tick) is not pulse_cells.get(tick - 1):
                    cuts.add(tick)
            edges = sorted(cuts)
            for a, b in zip(edges, edges[1:]):
                chord = e["harmonies"][bisect_right(chord_ends, a * GRID)]["candidates"][0]
                length = b - a
                fixed = []
                active = {"Bass"}
                reserved = set()
                if exposed and material:
                    reserved.add(owner)
                    lead_cell = cells[owner][a]
                    if lead_cell:
                        fixed.append((CHOIR.index(owner), lead_cell["pitch"]))
                        active.add(owner)
                if ostinato:
                    reserved.add(pulse_voice)
                    ost = pulse_cells.get(a)
                    if ost:
                        j = CHOIR.index(pulse_voice)
                        low, high = singing_range(pulse_voice)
                        opts = [
                            v
                            for v in range(low, high + 1)
                            if v % 12 == ost["pc"]
                            and all((j < k and v > q) or (j > k and v < q) for k, q in fixed)
                        ]
                        if opts:
                            p = min(
                                opts,
                                key=lambda k: abs(k - HOME[j]) + 0.50 * abs(k - previous[j]),
                            )
                            fixed.append((j, p))
                            active.add(pulse_voice)
                            put(
                                cells[pulse_voice],
                                a,
                                b,
                                event(p, "editorial", 63, "du"),
                                join=a * GRID != ost["start_tick"],
                            )
                represented = {p % 12 for k, p in fixed} | {chord["bass_pc"]}
                needed = defining_pcs(chord) - represented
                available = [p for p in order if p not in reserved]
                count = max(len(needed), width - len(active))
                for singer in available[:count]:
                    active.add(singer)
                # If both foreground singers use a non-defining note, the remaining
                # inner voice can state the third. A resting reserved staff may help.
                if len(available) < len(needed):
                    for singer in order:
                        if singer not in active and singer in reserved:
                            reserved.discard(singer)
                            active.add(singer)
                            if len([p for p in active if p != "Bass" and p not in reserved]) >= len(
                                needed
                            ):
                                break
                fixed = tuple(fixed)
                other = "Whistle" if section["role"] == "flute" else "Lead"
                sung = Counter(v["pitch"] for v in cells[other][a:b] if v)
                solo = {p: w / length for p, w in sung.items()}
                heard = [
                    (max(a, start), min(b, stop), n)
                    for start, stop, n in backing
                    if not exposed
                    and min(b, stop) - max(a, start) >= 2
                    and n["pitch"] % 12 in chord["pcs"]
                ]
                preferences = [(n["pitch"], n["confidence"] * (hi - lo) / length) for lo, hi, n in heard]
                register = None
                if exposed and material:
                    # Allow the next sung contour room to land; the other voices need
                    # not escape an octave when the carrier reaches a lower note.
                    near = [
                        m["written"]
                        for m in material
                        if m["end_tick"] > a * GRID and m["start_tick"] < b * GRID + bar["duration_ticks"]
                    ]
                    if near:
                        register = (CHOIR.index(owner), min(near), max(near))
                pitches = harmonize(chord, previous, active, fixed, solo, preferences, register)
                previous = pitches
                for j, part in enumerate(CHOIR):
                    if part not in active or part in reserved:
                        continue
                    p = pitches[j]
                    if any((j < k and p <= q) or (j > k and p >= q) for k, q in fixed):
                        continue
                    velocity = round((54 if part != "Bass" else 61) + min(1, level) * 10)
                    syllable = "dm" if part == "Bass" else "oo"
                    ev = event(p, "harmonic_support", velocity, syllable)
                    put(cells[part], a, b, ev, join=True)
                    if j < 3:
                        for lo, hi, source in heard:
                            if source["pitch"] != p:
                                continue
                            # Backing observations may sustain through a chord edge.
                            # Give them an eighth-note mouth rhythm while preserving their source.
                            lo = max(a, round((lo - base) / 2) * 2 + base)
                            hi = min(b, round((hi - base) / 2) * 2 + base)
                            if hi - lo >= 2:
                                put(
                                    cells[part],
                                    lo,
                                    hi,
                                    event(
                                        p,
                                        "vocal_backing",
                                        velocity,
                                        "oo",
                                        [source["id"]],
                                        source["confidence"],
                                    ),
                                )
                    # A moving part takes a recurring metrical position; all other singers can hold.
                    if part == "Bass" and dr["bass"] == "pulse" and groove.get("audible"):
                        for hit in groove.get("hits", []):
                            i = base + hit["offset"] // GRID
                            if hit["kind"] == "K" and a + 2 <= i <= b - 2 and cells[part][i - 1]:
                                cells[part][i - 2 : i] = [None, None]
                                put(
                                    cells[part],
                                    i,
                                    b,
                                    event(p, "harmonic_support", velocity + 3, "dm"),
                                )
                    if (
                        not exposed
                        and dr["motion"] == "offbeat"
                        and part == (dr["singer"] if dr["singer"] in active else order[0])
                        and length >= 8
                    ):
                        for beat in range(base + 2, end, 8):
                            if a + 2 <= beat <= b - 3:
                                cells[part][beat - 2 : beat] = [None, None]
                                put(
                                    cells[part],
                                    beat,
                                    b,
                                    event(p, "harmonic_support", velocity + 3, "da"),
                                )
                if (dr["motion"] == "echo" or dr["accompaniment"] == "answers") and not exposed:
                    singer = dr["singer"]
                    if singer in active:
                        for i in range(a, b - 3):
                            if i % 2 == base % 2 and not cells["Lead"][i] and i and cells["Lead"][i - 1]:
                                z = next((k for k in range(i, b) if cells["Lead"][k]), b)
                                inner_response(cells, singer, pitches, chord, i, z)
        phrase_ends[end] = index
    breaths(e, cells, phrase_ends, max_seconds)
    write_staves(s, cells)
    s["arranged_bars"] = [b["number"] for b in s["bars"]]
    s["performance_cast"] = plan
    s["revision"] = 1
    s["decisions"].append(
        dict(
            tool="realize_ensemble",
            method="single exposed line, joint ordered voicings and phrase-level articulation",
        )
    )
    return s
