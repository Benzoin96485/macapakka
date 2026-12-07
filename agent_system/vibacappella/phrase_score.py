"""Compile authored, relative phrase scores into concert-pitch parts, starting from an empty score."""

from bisect import bisect_right
from collections import Counter
from itertools import product

from .arrange import source_spans
from .composition import FORMAT, USE, freedom, library, literal_pitch
from .ensemble_score import CHOIR, HOME, breaths, event, notated_motif, source_lines, write_staves
from .music import DRUMS, GRID, PARTS, TPQ, contour_octave, defining_pcs, empty_score, singing_range
from .rehearsal_clock import make_clock

DYNAMICS = {"p": 51, "mp": 60, "mf": 69, "f": 78}
SCALE = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10)}


def key_scale(e, bar):
    key = next(
        (k for k in reversed(e.get("rehearsal_marks", [])) if "fifths" in k and k["bar"] <= bar), None
    )
    if key:
        minor = key.get("mode") == "minor"
        tonic = (7 * key["fifths"] + (9 if minor else 0)) % 12
    else:
        chord = e["harmonies"][0]["candidates"][0]
        tonic, minor = chord["root"], chord["quality"] in ("m", "m7", "m6", "madd9")
    return tuple((tonic + x) % 12 for x in SCALE["minor" if minor else "major"])


def chord_degree(chord, number):
    root = chord["root"]
    wanted = {"1": 0, "3": 4, "5": 7, "7": 10}[number]
    pcs = chord["pcs"]
    return min(
        pcs, key=lambda p: (min((p - root - wanted) % 12, (root + wanted - p) % 12), (p - root) % 12)
    )


def laid_out(bar, op, patterns):
    length = bar["duration_ticks"] // GRID
    nominal = bar["numerator"] * 16 // bar["denominator"]
    if op in ("pad", "rest"):
        yield 0, length, "v" if op == "pad" else "r", "~"
        return
    transform = USE.fullmatch(op)
    words = patterns[transform[2] if transform else op]
    if transform and transform[1] == "rev":
        words = list(reversed(words))
    pos = -(nominal - length) if bar["number"] == 1 else 0
    for pitch, duration, flag in words:
        a, b = max(0, pos), min(length, pos + duration)
        if a < b:
            yield a, b, pitch, flag
        pos += duration


def lay_phrase(e, cells, intents, row, section, themes):
    patterns = library(themes + row["motifs"])
    first, last = section["bars"]
    motif = notated_motif(e, first)

    # A continuous reference note keeps its identity even across a barline.
    quoted = {}
    base_vel = DYNAMICS[row["dynamic"]]
    for ordinal, bar in enumerate(e["bars"][first - 1 : last]):
        base = bar["start_tick"] // GRID
        end = base + bar["duration_ticks"] // GRID
        scale = key_scale(e, bar["number"])
        for part, seq in row["tracks"].items():
            op = seq[ordinal % len(seq)]
            if op == "quote":
                lo, hi = singing_range(part)
                shift = 12 * contour_octave([m["pitch"] for m in motif["material"]], part)
                for j, m in enumerate(motif["material"]):
                    a, z = max(base, m["start_tick"] // GRID), min(end, m["end_tick"] // GRID)
                    if a >= z:
                        continue
                    pitch = min(
                        (p for p in range(lo, hi + 1) if (p - m["pitch"]) % 12 == 0),
                        key=lambda p: abs(p - m["pitch"] - shift),
                    )
                    role = {"piano": "piano", "guitar": "piano", "vocalise": "vocal_backing"}.get(
                        motif["source"], "instrumental_line"
                    )
                    token = quoted.setdefault(
                        (part, j),
                        dict(
                            symbol="quote",
                            pitch=pitch,
                            velocity=base_vel + 7,
                            flag="",
                            motif="quote",
                            role=role,
                            ids=m["source_ids"],
                            scale=scale,
                        ),
                    )
                    intents[part][a:z] = [token] * (z - a)
                continue
            for ia, iz, sym, flag in laid_out(bar, op, patterns):
                a, z = base + ia, base + iz
                if sym == "r" or (part != "VP" and z - a < 2):
                    continue
                if op.startswith("echo(") and any(
                    cells[p][i] for p in ("Lead", "Whistle") for i in range(a, z)
                ):
                    continue
                vel = min(110, base_vel + (6 if part == "Bass" else 0) + (9 if flag == "!" else 0))
                if part == "VP":
                    vel = min(110, vel + (10 if sym in ("K", "pf") else -2))
                    ev = dict(event(DRUMS[sym], "vp_editorial", vel, sym), motif=op)
                    # The written duration of a drum is its mouth articulation; its sample has its own release.
                    cells[part][a:z] = [ev] * (z - a)
                else:
                    token = dict(
                        symbol="b" if op == "pad" and part == "Bass" else sym,
                        velocity=vel,
                        flag=flag,
                        motif=op,
                        role="harmonic_support" if sym in ("b", "v") else "editorial",
                        ids=[],
                        scale=scale,
                    )
                    pitch = literal_pitch(sym)
                    if pitch is not None:
                        token["pitch"] = pitch
                    intents[part][a:z] = [token] * (z - a)


def resolve(toks, previous, continuing, chord, solo, anchored, backing):
    active = [j for j, t in enumerate(toks) if t]
    if not active:
        return {}
    required = defining_pcs(chord)
    preferences = {}
    for j in active:
        t = toks[j]
        sym = t["symbol"]
        fixed = t.get("pitch", continuing.get(j))
        if fixed is not None:
            preferences[j] = ([fixed], None)
            continue
        pc = (
            chord["bass_pc"]
            if sym == "b"
            else t["scale"][int(sym[1]) - 1]
            if sym.startswith("s")
            else None
            if sym == "v"
            else chord_degree(chord, sym)
        )
        lo, hi = singing_range(CHOIR[j])
        preferences[j] = (
            [p for p in range(lo, hi + 1) if p % 12 in (chord["pcs"] if pc is None else [pc])],
            pc,
        )

    def search(flexible):
        options = []
        for j in active:
            preferred, pc = preferences[j]
            expansion = flexible and "pitch" not in toks[j] and j not in continuing
            pitches = set(preferred)
            if expansion:
                lo, hi = singing_range(CHOIR[j])
                pitches.update(p for p in range(lo, hi + 1) if p % 12 in chord["pcs"])
            ranked = []
            for p in pitches:
                leap = abs(p - previous[j])
                cost = (
                    0.78 * leap
                    + 1.15 * max(0, leap - 5)
                    + 0.64 * abs(p - HOME[j])
                    + 72 * (p not in preferred)
                )
                if j < 3:
                    for q, w in solo.items():
                        gap = abs(p - q)
                        cost += w * (23 if gap == 0 else 14 if gap in (1, 13) else 5 if gap == 11 else 0)
                    if toks[j]["symbol"] == "v" and p in backing:
                        cost -= 10 * backing[p]["confidence"]
                ranked.append((p, cost))
            options.append(sorted(ranked))
        best, bestcost = None, float("inf")
        for row in product(*options):
            pitches = [p for p, c in row]
            if any(a <= b for a, b in zip(pitches, pitches[1:])):
                continue
            pcs = {p % 12 for p in pitches}
            cost = sum(c for p, c in row) + (15 if anchored else 2) * len(required - pcs)
            cost += 3 * len(set(chord["pcs"]) - pcs)
            for i, (hi, lo) in enumerate(zip(pitches, pitches[1:])):
                cost += 2 if hi - lo == 12 else 7 if hi - lo in (1, 11, 13) else 0
                if active[i + 1] == active[i] + 1 and active[i + 1] < 3:
                    cost += 0.8 * max(0, hi - lo - 11)
            if cost < bestcost:
                bestcost, best = cost, pitches
        return dict(zip(active, best)) if best is not None else None

    chosen = search(False)
    if chosen is None:
        chosen = search(True)
    if chosen is None:
        # Release a formerly fixed editorial octave as a last resort; the quoted line stays immutable.
        if continuing:
            return resolve(toks, previous, {}, chord, solo, anchored, backing)
        raise ValueError("No ordered choir register for the written line and its neighbours")
    return chosen


def write_harmony(cells, intents, e, free_mask):
    chord_ends = [h["end_tick"] // GRID for h in e["harmonies"]]
    spans = [
        (a // GRID, b // GRID, n)
        for a, b, n in source_spans(e)
        if n["role"] in ("backing", "backing_candidate")
        and not n.get("phrase_feature")
        and n["confidence"] >= 0.60
        and b - a >= TPQ
    ]
    n = len(free_mask)
    edges = {0, n, *chord_ends}
    for part in CHOIR:
        row = intents[part]
        edges.update(i for i in range(1, n) if row[i] is not row[i - 1])
    edges.update(i for i in range(1, n) if free_mask[i] != free_mask[i - 1])
    cuts = sorted(edges)
    previous = list(HOME)
    before = [None] * 4
    prior_chord = None
    for a, z in zip(cuts, cuts[1:]):
        chord = e["harmonies"][bisect_right(chord_ends, a)]["candidates"][0]
        toks = [intents[p][a] for p in CHOIR]
        continuing = {
            j: previous[j]
            for j, t in enumerate(toks)
            if t and t is before[j] and (chord is prior_chord or t["symbol"] not in ("v", "b"))
        }
        foreground = Counter(x["pitch"] for p in ("Lead", "Whistle") for x in cells[p][a:z] if x)
        solo = {p: c / (z - a) for p, c in foreground.items()}
        heard = {note["pitch"]: note for lo, hi, note in spans if lo <= a and z <= hi}
        try:
            pitches = resolve(toks, previous, continuing, chord, solo, not free_mask[a], heard)
        except ValueError as exc:
            bar = bisect_right([b["start_tick"] for b in e["bars"]], a * GRID)
            raise ValueError(
                f"Bar {bar} has crossing or incompatible literal pitches. Change a register or a rest."
            ) from exc
        for j, pitch in pitches.items():
            part, t = CHOIR[j], toks[j]
            prior = cells[part][a - 1] if a else None
            same = prior and prior["pitch"] == pitch
            if same and (
                t is before[j]
                or (
                    t["flag"] == "~"
                    and t["symbol"] != "quote"
                    and prior["role"] not in ("piano", "instrumental_line", "vocal_backing")
                )
            ):
                ev = prior
            else:
                role, ids = t["role"], t["ids"]
                if t["symbol"] == "v" and pitch in heard and not free_mask[a]:
                    role, ids = "vocal_backing", [heard[pitch]["id"]]
                ev = dict(
                    event(
                        pitch,
                        role,
                        t["velocity"],
                        "dm" if part == "Bass" else "",
                        ids,
                        0.72 if ids else 0.5,
                    ),
                    motif=t["motif"],
                )
            cells[part][a:z] = [ev] * (z - a)
            previous[j] = pitch
        before, prior_chord = toks, chord


def check_window(e, scenes, phrases, themes, motifs):
    length = e["bars"][-1]["start_tick"] + e["bars"][-1]["duration_ticks"]
    cells = {p: [None] * (length // GRID) for p in PARTS}
    intents = {p: [None] * (length // GRID) for p in CHOIR}
    free = [False] * (length // GRID)
    source_lines(e, cells)
    for scene, row in zip(scenes, phrases, strict=True):
        section = e["performance_sections"][scene["section"] - 1]
        lo, hi = section["bars"]
        a = e["bars"][lo - 1]["start_tick"] // GRID
        final = e["bars"][hi - 1]
        z = (final["start_tick"] + final["duration_ticks"]) // GRID
        free[a:z] = [scene["mode"] == "free"] * (z - a)
        lay_phrase(e, cells, intents, dict(**row, motifs=motifs), section, themes)
    write_harmony(cells, intents, e, free)


def reinforce(cells, e, free_mask):
    """Cover an omitted defining tone or inversion once per source harmony in supported passages."""
    changes = []
    for h in e["harmonies"]:
        lo, hi = h["start_tick"] // GRID, h["end_tick"] // GRID
        source = [i for i in range(lo, hi) if not free_mask[i]]
        if not source:
            continue
        c = h["candidates"][0]

        def represented(parts):
            return {cells[p][i]["pitch"] % 12 for p in parts for i in source if cells[p][i]}

        def supply(pc, parts):
            candidates = []
            for part in parts:
                j = CHOIR.index(part)
                low, high = singing_range(part)
                for pitch in range(low, high + 1):
                    if pitch % 12 != pc:
                        continue
                    start = None
                    for i in range(lo, hi + 1):
                        ev = cells[part][i] if i < hi else None
                        available = (
                            i < hi
                            and not free_mask[i]
                            and (
                                not ev
                                or (
                                    not ev["source_ids"]
                                    and ev["role"] == "harmonic_support"
                                    and (
                                        ev["pitch"] % 12 not in defining_pcs(c)
                                        or any(
                                            cells[p][i] and cells[p][i]["pitch"] % 12 == ev["pitch"] % 12
                                            for p in CHOIR
                                            if p != part
                                        )
                                    )
                                )
                            )
                        )
                        if available:
                            available = all(
                                not cells[p][i]
                                or (
                                    (j < k and pitch > cells[p][i]["pitch"])
                                    or (j > k and pitch < cells[p][i]["pitch"])
                                )
                                for k, p in enumerate(CHOIR)
                                if k != j
                            )
                        if available and start is None:
                            start = i
                        if not available and start is not None:
                            span = i - start
                            if span >= min(2, hi - lo):
                                a = min(range(start, i), key=lambda t: (t % 4 != lo % 4, t))
                                if i - a < min(2, hi - lo):
                                    a = start
                                candidates.append(
                                    (-(min(i - a, 8)), abs(pitch - HOME[j]), a, j, pitch, i)
                                )
                            start = None
            if candidates:
                _, _, a, j, pitch, z = min(candidates)
                # A support singer can sustain through the available span; no subdivided filler.
                part = CHOIR[j]
                ev = dict(event(pitch, "harmonic_support", 56, ""), motif="harmonic support")
                z = min(z, a + max(4, min(16, hi - lo)))
                cells[part][a:z] = [ev] * (z - a)
                changes.append(
                    dict(harmony=h["id"], part=part, pitch=pitch, start=a * GRID, end=z * GRID)
                )

        if c["bass_pc"] not in represented(("Bass",)):
            supply(c["bass_pc"], ("Bass",))
        for pc in sorted(defining_pcs(c) - represented(CHOIR)):
            supply(pc, CHOIR[:3])
    return changes


def realize_composition(e, plan, title, max_seconds=10):
    if plan.get("format") != FORMAT:
        raise ValueError("Unknown composition language")
    score = empty_score(e, title)
    sections = e["performance_sections"]
    scenes = plan["form"]["scenes"]
    rows = plan["phrases"]
    allowed = freedom(e)
    n = e["timing"]["anchors"][-1]["tick"] // GRID
    cells = {p: [None] * n for p in PARTS}
    intents = {p: [None] * n for p in CHOIR}
    source_lines(e, cells)
    free_mask = [False] * n
    directions = {}
    boundaries = {}
    for i, (row, scene, section) in enumerate(zip(rows, scenes, sections, strict=True)):
        if (
            row["section"] != i + 1
            or scene["section"] != i + 1
            or (scene["mode"] == "free" and not allowed[i])
        ):
            raise ValueError("Composition does not match source phrase permissions")
        first, last = section["bars"]
        lo = e["bars"][first - 1]["start_tick"] // GRID
        b = e["bars"][last - 1]
        hi = (b["start_tick"] + b["duration_ticks"]) // GRID
        if scene["mode"] == "free":
            free_mask[lo:hi] = [True] * (hi - lo)
        directions[str(first)] = dict(
            bars=[first, last], mode=scene["mode"], pace=scene["pace"], development=scene["character"]
        )
        boundaries[hi] = i
        lay_phrase(e, cells, intents, row, section, plan["form"]["themes"])
    write_harmony(cells, intents, e, free_mask)
    score["playback_timing"], score["printed_tempo_marks"] = make_clock(e, scenes)
    breaths({"timing": score["playback_timing"]}, cells, boundaries, max_seconds)
    score["harmonic_support_added"] = reinforce(cells, e, free_mask)
    write_staves(score, cells)
    score["composition_format"] = FORMAT
    score["section_directions"] = directions
    score["revision"] = 1
    score["arranged_bars"] = [b["number"] for b in e["bars"]]
    return score
