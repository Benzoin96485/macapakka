"""Realize the phrase plans from the original observations on a separate rehearsal clock."""

from bisect import bisect_right
from collections import Counter
from itertools import pairwise, product

from .ensemble_score import CHOIR, HOME, event, source_lines, write_staves
from .harmonic_reading import FORMAT, chart
from .music import (
    DRUMS,
    GRID,
    PARTS,
    TPQ,
    defining_pcs,
    empty_score,
    playback_seconds,
    singing_range,
    sound_events,
)
from .reduction import runs
from .rehearsal_clock import notation_view, recording_clock
from .storage import digest
from .vocal_reading import apply_vocal_reading, vocal_options

UPPER = CHOIR[:3]


def place_line(row, notes, part, role, low_bass=False):
    """Choose a singable octave path for a whole line, favouring its measured intervals."""
    if not notes:
        return
    bottom, top = singing_range(part)
    if part == "Bass" and not low_bass:
        bottom = max(41, bottom)
    center = HOME[CHOIR.index(part)]
    parents, previous = [], {}
    last_raw = None
    for n in notes:
        raw = n["pitch"]
        options = [p for p in range(bottom, top + 1) if (p - raw) % 12 == 0]
        costs, links = {}, {}
        for p in options:
            local = 0.19 * abs(p - center) + 0.085 * abs(p - raw)
            if previous:
                step = raw - last_raw
                value, before = min(
                    (
                        v
                        + 0.56 * abs(p - q)
                        + 0.95 * max(0, abs(p - q) - 5)
                        + 0.46 * min(18, abs((p - q) - step)),
                        q,
                    )
                    for q, v in previous.items()
                )
                local += value
                links[p] = before
            costs[p] = local
        parents.append(links)
        previous, last_raw = costs, raw
    last = min(previous, key=previous.get)
    pitches = [last]
    for links in reversed(parents[1:]):
        last = links[last]
        pitches.append(last)
    for n, pitch in zip(notes, reversed(pitches), strict=True):
        a, b = n["start_tick"] // GRID, n["end_tick"] // GRID
        ev = event(
            pitch,
            role,
            78 if role != "vocal_backing" else 70,
            "lu" if role != "vocal_backing" else "oo",
            n["source_ids"],
            min(0.95, n.get("strength", 0.72)),
        )
        row[a:b] = [ev] * (b - a)


def voice_chord(c, parts, previous, fixed, solo, moving_part=None):
    """Choose actual pitches jointly, including the moving note of a suspension and a comfortable root."""
    choices = []
    for part in CHOIR:
        if part not in parts:
            choices.append([None])
            continue
        lo, hi = singing_range(part)
        if part == "Bass":
            lo = max(lo, 41)
        pcs = (c["bass_pc"],) if part == "Bass" else c["pcs"]
        choices.append([p for p in range(lo, hi + 1) if p % 12 in pcs])
    required = defining_pcs(c)

    def cost(row):
        available = [(i, p) for i, p in enumerate(row) if p is not None]
        combined = sorted(available + list(fixed.items()))
        crossing = sum(max(0, low - high + 1) for (_, high), (_, low) in pairwise(combined))
        pcs = {p % 12 for _, p in combined}
        loss = 55 * crossing + 21 * len(required - pcs) + 1.4 * len(set(c["pcs"]) - pcs)
        for i, p in available:
            d = abs(p - previous[i])
            loss += 0.65 * d + 0.9 * max(0, d - 4) + 0.28 * abs(p - HOME[i])
            if i < 3:
                loss += sum(
                    amount * (14 if p == q else 7 if abs(p - q) in (1, 13) else 0)
                    for q, amount in solo.items()
                )
        if moving_part is not None and row[moving_part] is not None and row[moving_part] % 12 not in required:
            loss += 12
        return loss

    return min(product(*choices), key=cost)


def breaths(cells, score, max_seconds, preserve_sources=False):
    """Place a collective phrase release or stagger a held voice before a beat, preserving the next onset."""
    length = len(cells["Bass"])
    times = [playback_seconds(score, t * GRID) for t in range(length + 1)]
    edges = {b["start_tick"] // GRID for b in score["bars"]}
    used = Counter()
    for part in CHOIR:
        row = cells[part]
        start = None
        gap_start = 0
        for i, n in enumerate(row):
            if n is None:
                if i == 0 or row[i - 1] is not None:
                    gap_start = i
                if times[i + 1] - times[gap_start] >= 0.15:
                    start = None
                continue
            if start is None:
                start = i
            if times[i + 1] - times[start] <= max_seconds:
                continue
            viable = []
            for end in range(max(start + 3, i - 18), i + 1):
                if not (end in edges or end % 2 == 0 and row[end] is not row[end - 1]):
                    continue
                a = end - 2
                if (
                    row[a] is None
                    or (preserve_sources and row[a].get("source_ids"))
                    or row[a] is not row[end - 1]
                    or row[a]["role"] not in ("harmonic_support", "editorial")
                ):
                    continue
                if row[a - 1] is not row[a] or times[end] - times[a] < 0.15:
                    continue
                viable.append((2.5 * (end in edges) - 2 * used[end] - 0.1 * (i - end), a, end))
            if viable:
                _, a, end = max(viable)
                row[a:end] = [None] * (end - a)
                used[end] += 1
                start = end


def confirm_scene(scene, bars):
    if scene["top"] not in UPPER or scene["inner"] not in UPPER or scene["top"] == scene["inner"]:
        raise ValueError("Assign different upper singers to the top and inner lines")
    if len(set(scene["support"])) != len(scene["support"]) or set(scene["support"]) - set(UPPER):
        raise ValueError("Choose distinct SAT accompaniment singers")
    if scene["texture"] not in ("held", "pulse", "lift"):
        raise ValueError("Unknown accompaniment articulation")
    pattern = scene["vp"]
    if any(
        h["kind"] not in DRUMS
        or not 0 <= h["at"] < max(b["numerator"] * 4 * TPQ // b["denominator"] // GRID for b in bars)
        for h in pattern
    ):
        raise ValueError("Put percussion strokes within one full bar")
    if any(b["at"] - a["at"] < 2 for a, b in pairwise(pattern)):
        raise ValueError("Use ordered, singable VP strokes spaced by at least an eighth")
    if not scene["reason"].strip():
        raise ValueError("Give a musical reason for the line assignments")


def realize_score(e, plan, title, max_seconds):
    if plan["evidence_digest"] != digest(e) or plan["format"] != FORMAT:
        raise ValueError("The phrase score belongs to different recording evidence")
    playback, printed = recording_clock(e)
    e = notation_view(e)
    from .vocal_gestures import join_unaccented, section_keyboard

    gestures = e["score_material"].get("version", 1) >= 4
    measured_bass = e["score_material"].get("version", 1) >= 2
    rows = plan["bars"]
    harmonies = chart(e, rows)
    score = empty_score(dict(e, harmonies=harmonies), title)
    score.update(
        composition_format=FORMAT,
        revision=1,
        harmonic_reading=rows,
        arranged_bars=[b["number"] for b in e["bars"]],
        section_directions={},
    )
    score["playback_timing"], score["printed_tempo_marks"] = playback, printed
    length = e["timing"]["anchors"][-1]["tick"] // GRID
    cells = {part: [None] * length for part in PARTS}
    source_lines(e, cells, plan["whistle_min_confidence"])
    options = vocal_options(e, plan["whistle_min_confidence"])
    score["source_roles"] = apply_vocal_reading(e, cells, options, plan["vocal_edits"])
    score["vocal_edits"] = plan["vocal_edits"]
    if plan.get("pedal_lines"):
        score["pedal_lines"] = plan["pedal_lines"]
        sections = e["performance_sections"]
        for line in plan["pedal_lines"]:
            first, last = line["first"], line["last"]
            route = next(j for j, sect in enumerate(sections) if sect["bars"][0] <= first <= sect["bars"][1])
            if any(
                sect["role"] == "instrumental" and sect["bars"][0] <= last and sect["bars"][1] >= first
                for sect in sections
            ):
                continue
            singer = plan["scenes"][route]["inner"]
            tones = []
            for b, pitch in zip(e["bars"][first - 1 : last], line["notes"], strict=True):
                stop = b["start_tick"] + b["duration_ticks"]
                if tones and tones[-1]["pitch"] == pitch:
                    tones[-1]["end_tick"] = stop
                else:
                    tones.append(
                        dict(
                            start_tick=b["start_tick"],
                            end_tick=stop,
                            pitch=pitch,
                            source_ids=[],
                        )
                    )
            place_line(cells[singer], tones, singer, "harmonic_support")
    ends = [h["end_tick"] // GRID for h in harmonies]
    previous = list(HOME)
    lookup = {n["id"]: n for n in e["notes"]}
    picked = set()
    pulses = {p: set() for p in CHOIR}
    for section, scene in zip(e["performance_sections"], plan["scenes"], strict=True):
        first, last = section["bars"]
        if scene["first"] != first:
            raise ValueError("Phrase decisions must follow the recording")
        bars = e["bars"][first - 1 : last]
        confirm_scene(scene, bars)
        score["section_directions"][str(first)] = dict(
            scene, bars=[first, last], mode="anchored", pace="measured"
        )
        keyboard = section_keyboard(e, first, scene)
        if gestures and not keyboard:
            underlay = []
            for k in plan["vocal_edits"]:
                op = options[k]
                if (
                    op["kind"] != "underlay"
                    or op["original"] not in score["source_roles"]
                    or not first <= op["bar"] <= last
                ):
                    continue
                if op["end"] - op["start"] >= 2:
                    underlay.append(
                        dict(
                            start_tick=op["start"] * GRID,
                            end_tick=op["end"] * GRID,
                            pitch=op["pitch"],
                            source_ids=[op["original"]],
                        )
                    )
            singer = scene["inner"]
            available = [
                n for n in underlay if not any(cells[singer][n["start_tick"] // GRID : n["end_tick"] // GRID])
            ]
            place_line(
                cells[singer],
                sorted(available, key=lambda n: n["start_tick"]),
                singer,
                "vocal_backing",
            )
        acoustic_span = set()
        outlined_bass = False
        if keyboard and measured_bass:
            start_points = sorted(
                (n["start_tick"] // GRID, n["end_tick"] // GRID) for lane in keyboard.values() for n in lane
            )
            end = None
            for a, b in start_points:
                if end is not None and 0 < a - end <= TPQ // GRID:
                    acoustic_span.update(range(end, a))
                acoustic_span.update(range(a, b))
                end = max(b, end or b)
            foot_bars = {
                b["number"]
                for b in bars
                for n in keyboard["foot"]
                if b["start_tick"] <= n["start_tick"] < b["start_tick"] + b["duration_ticks"]
            }
            outlined_bass = len(foot_bars) * 2 >= len(bars)
        if keyboard:
            for lane, part in (
                ("top", scene["top"]),
                ("inner", scene["inner"]),
                ("foot", "Bass"),
            ):
                # Source identity follows the actual contributing observations.
                events = keyboard[lane]
                place_line(
                    cells[part],
                    events,
                    part,
                    "instrumental_line",
                    scene.get("low_bass", False),
                )
        elif section["role"] == "vocalise":
            motif = e["ensemble_phrasing"]["motifs"].get(str(first), {})
            if motif.get("material"):
                role = "vocal_backing" if motif["source"] == "vocalise" else "instrumental_line"
                place_line(cells[scene["top"]], motif["material"], scene["top"], role)
        for bar in bars:
            base = bar["start_tick"] // GRID
            stop = base + bar["duration_ticks"] // GRID
            num = bar["number"]
            phrases = rows[num - 1].get("figures", [])
            for figure in phrases:
                part = figure["part"]
                for n in figure["notes"]:
                    x = base + n["at"]
                    y = x + n["length"]
                    p = n["pitch"]
                    if (
                        part not in UPPER
                        or not base <= x < y <= stop
                        or not singing_range(part)[0] <= p <= singing_range(part)[1]
                    ):
                        raise ValueError("Authored vocal figure outside its voice or bar")
                    if any(cells[part][x:y]):
                        continue
                    ev = event(p, "editorial", 62, "du")
                    cells[part][x:y] = [ev] * (y - x)
            articulations = set()
            if scene["texture"] != "held" and not keyboard:
                beat = round(4 * TPQ / bar["denominator"] / GRID)
                slot = beat if scene["texture"] == "pulse" else max(1, beat // 2)
                articulations.add(base + slot)
            cuts = {
                base,
                stop,
                *(t for t in ends if base < t < stop),
                *(t for t in articulations if t < stop),
            }
            for p in CHOIR:
                cuts.update(t for t in range(base + 1, stop) if cells[p][t] is not cells[p][t - 1])
            for a, b in pairwise(sorted(cuts)):
                c = harmonies[bisect_right(ends, a)]["candidates"][0]
                fixed = {i: cells[p][a]["pitch"] for i, p in enumerate(CHOIR) if cells[p][a]}
                active = set(scene["support"]) | {"Bass"}
                if keyboard:
                    # Preserve the silence between distinct keyboard attacks in each assigned line.
                    active -= {scene["top"], scene["inner"]}
                    if (outlined_bass if measured_bass else keyboard["foot"]) and not any(cells["Bass"][a:b]):
                        active.discard("Bass")
                    if not fixed and (not measured_bass or a not in acoustic_span):
                        active.clear()
                active -= {CHOIR[i] for i in fixed}
                solo = Counter(v["pitch"] for p in ("Lead", "Whistle") for v in cells[p][a:b] if v)
                solo = {p: amount / (b - a) for p, amount in solo.items()}
                changed = a > 0 and a in ends[:-1]
                previous_chord = harmonies[bisect_right(ends, a - 1)]["candidates"][0] if changed else c
                mover = None
                if c["quality"].startswith("sus") or (
                    changed
                    and previous_chord["root"] == c["root"]
                    and previous_chord["quality"].startswith("sus")
                ):
                    before = defining_pcs(previous_chord)
                    mover = next(
                        (i for i, p in enumerate(UPPER) if p in active and previous[i] % 12 in before),
                        None,
                    )
                pitches = voice_chord(c, active, previous, fixed, solo, mover)
                for i, part in enumerate(CHOIR):
                    p = pitches[i]
                    if i in fixed:
                        previous[i] = fixed[i]
                    if p is None:
                        continue
                    prior = cells[part][a - 1] if a else None
                    join = prior and prior["role"] == "harmonic_support" and prior["pitch"] == p
                    if a in articulations and part == (
                        "Bass" if scene["texture"] == "pulse" else scene["inner"]
                    ):
                        join = False
                        pulses[part].add(a)
                    ev = (
                        prior
                        if join
                        else event(
                            p,
                            "harmonic_support",
                            62 if part == "Bass" else 57,
                            "dm" if part == "Bass" else "oo",
                        )
                    )
                    cells[part][a:b] = [ev] * (b - a)
                    previous[i] = p
            grooves = e.get("groove_bars", {})
            drum_bar = grooves.get(str(num), {}).get("audible")
            if measured_bass and grooves:
                pickup = grooves.get(str(num - 1), {}).get("audible") and grooves.get(str(num + 1), {}).get(
                    "audible"
                )
                use_vp = drum_bar or (section.get("drums") and pickup)
            else:
                use_vp = section.get("drums") or drum_bar
            if use_vp:
                for h in scene["vp"]:
                    pos = base + h["at"]
                    if pos < stop:
                        cells["VP"][pos] = event(
                            DRUMS[h["kind"]],
                            "vp_editorial",
                            65 if h["kind"] == "K" else 56,
                            h["kind"],
                        )
        if keyboard:
            picked.update(
                k for values in keyboard.values() for n in values for k in n["source_ids"] if k in lookup
            )
    if gestures:
        edges = {bar["start_tick"] // GRID for bar in e["bars"]}
        for part in CHOIR:
            join_unaccented(cells[part], edges, pulses[part])
    breaths(cells, score, max_seconds, preserve_sources=gestures)
    write_staves(score, cells)
    score["keyboard_sources"] = sorted(picked)
    return score


def audit_reading(score, e, first, last, whistle_confidence):
    e = notation_view(e)
    length = e["timing"]["anchors"][-1]["tick"] // GRID
    lo = e["bars"][first - 1]["start_tick"]
    bar = e["bars"][last - 1]
    hi = bar["start_tick"] + bar["duration_ticks"]
    cells = {p: [None] * length for p in ("Lead", "Whistle")}
    source_lines(e, cells, whistle_confidence)
    apply_vocal_reading(e, cells, vocal_options(e, whistle_confidence), score["vocal_edits"])
    differences = {}
    for part, row in cells.items():
        expected = {
            (a * GRID, b * GRID, n["pitch"], tuple(n["source_ids"]))
            for a, b, n in runs(row)
            if lo <= a * GRID < hi
        }
        actual = {
            (n["start"], n["end"], n["pitch"], tuple(n["source_ids"]))
            for n in sound_events(score, part)
            if lo <= n["start"] < hi
        }
        differences[part] = len(expected ^ actual)
    onset = {p: {n["start"]: n for n in sound_events(score, p)} for p in CHOIR}
    layers = {k: dict(expected=0, sounding=0) for k in ("top", "inner", "foot")}
    from .vocal_gestures import section_keyboard

    gestures = e["score_material"].get("version", 1) >= 4
    for key in e["score_material"]["keyboard"]:
        scene = score["section_directions"][key]
        assigned = section_keyboard(e, key, scene)
        for lane, part in (
            ("top", scene["top"]),
            ("inner", scene["inner"]),
            ("foot", "Bass"),
        ):
            for n in assigned[lane]:
                t = n["start_tick"]
                if lo <= t < hi:
                    layers[lane]["expected"] += 1
                    got = onset[part].get(t)
                    if gestures and got is None:
                        got = next(
                            (v for v in onset[part].values() if v["start"] <= t < v["end"]),
                            None,
                        )
                    if (
                        got
                        and (not gestures or got["end"] >= n["end_tick"])
                        and got["pitch"] % 12 == n["pitch"] % 12
                        and set(got["source_ids"]) & set(n["source_ids"])
                    ):
                        layers[lane]["sounding"] += 1
    return dict(voice_mismatches=differences, keyboard=layers)
