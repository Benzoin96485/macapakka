"""Realize the phrase plans from the original observations on a separate rehearsal clock."""

from bisect import bisect_right
from collections import Counter
from functools import lru_cache
from itertools import pairwise, product

from .ensemble_score import CHOIR, HOME, event, source_lines, write_staves
from .harmonic_reading import FORMAT, chart, written_key_marks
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


@lru_cache(maxsize=256)
def chord_positions(pcs, bass, required):
    """A small set of complete SATB voicings for planning across phrase seams."""
    from .reduction import positions

    options = [positions(p, (bass,) if p == "Bass" else pcs) for p in CHOIR]
    ranked = []
    for row in product(*options):
        if row[3] < 41 or any(b > a for a, b in pairwise(row)):
            continue
        present = {p % 12 for p in row}
        loss = 12 * len(set(required) - present) + 2 * len(set(pcs) - present)
        loss += sum(.28 * abs(p - home) for p, home in zip(row, HOME))
        loss += sum(2 * max(0, a - b - 12) + 1.8 * (a == b) for a, b in pairwise(row[:3]))
        ranked.append((row, loss))
    return sorted(ranked, key=lambda pair: pair[1])[:16]


def voice_chord(c, parts, previous, fixed, solo, moving_part=None, targets=None, common_voice=None, balance=False):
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
        if balance:
            for (i, high), (j, low) in pairwise(combined):
                if j < 3:
                    loss += max(0, 3 - (high-low)) * 3.5
            for i,p in available:
                if i < 3:
                    loss += sum(v*(13 if p==q else 12 if abs(p-q) in (1,11,13) else 0) for q,v in solo.items())
        for i, p in available:
            d = abs(p - previous[i])
            loss += 0.65 * d + 0.9 * max(0, d - 4) + 0.28 * abs(p - HOME[i])
            if targets:
                loss += 1.25 * abs(p - targets[i])
            if i == common_voice and p != previous[i]:
                loss += 11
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
    held = {t for b in score["bars"] if str(b["number"]) in score.get("choral_blocks", {})
            for t in range(b["start_tick"]//GRID+1, (b["start_tick"]+b["duration_ticks"])//GRID)}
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
                if end in held:
                    continue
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
    from .rehearsal_clock import rubato_sections

    playback, printed = recording_clock(e)
    rubato = rubato_sections(e) if e["score_material"].get("version", 1) >= 5 else set()
    e = notation_view(e)
    from .vocal_gestures import join_unaccented, section_keyboard
    from .phrase_texture import answer_part, cadence_singer, choral_entries, ensemble_attacks, recorded_answers, rhythmic_parts
    from .reduction import voice_path

    gestures = e["score_material"].get("version", 1) >= 4
    measured_bass = e["score_material"].get("version", 1) >= 2
    metrical = e["score_material"].get("version", 1) >= 5
    choral = e["score_material"].get("version", 1) >= 6
    rows = plan["bars"]
    stable = e["score_material"].get("version", 1) >= 7
    blocks = {}
    if stable:
        from .choral_reduction import score_reading
        rows, blocks = score_reading(e, rows, plan["scenes"], plan.get("pedal_lines", ()), plan.get("roll_references"))
    harmonies = chart(e, rows)
    harmonic_targets = []
    if metrical:
        chords = [h["candidates"][0] for h in harmonies]
        harmonic_targets = voice_path([
            chord_positions(tuple(c["pcs"]), c["bass_pc"], tuple(sorted(defining_pcs(c)))) for c in chords
        ])
    answers = recorded_answers(e) if metrical else {}
    common_attacks = ensemble_attacks(e) if choral else {}
    marks = written_key_marks(e, rows)
    key_edges = {e["bars"][m["bar"]-1]["start_tick"] // GRID for m in marks
                 if choral and "fifths" in m and m["bar"] > 1}
    score = empty_score(dict(e, harmonies=harmonies), title)
    if choral:
        score["rehearsal_marks"] = marks
    score.update(
        composition_format=FORMAT,
        revision=1,
        harmonic_reading=rows,
        arranged_bars=[b["number"] for b in e["bars"]],
        section_directions={},
    )
    score["playback_timing"], score["printed_tempo_marks"] = playback, printed
    if stable:
        score["choral_blocks"] = {str(k):v for k,v in blocks.items()}
    if metrical:
        score["metrical_notation"] = 1
        score["instrumental_replies"] = []
        score["cadence_entries"] = []
    length = e["timing"]["anchors"][-1]["tick"] // GRID
    cells = {part: [None] * length for part in PARTS}
    source_lines(e, cells, plan["whistle_min_confidence"])
    options = vocal_options(e, plan["whistle_min_confidence"])
    score["source_roles"] = apply_vocal_reading(e, cells, options, plan["vocal_edits"])
    score["vocal_edits"] = plan["vocal_edits"]
    pedals = [line for line in plan.get("pedal_lines",[]) if not any(i in blocks for i in range(line["first"],line["last"]+1))]
    if pedals:
        score["pedal_lines"] = pedals
        sections = e["performance_sections"]
        for line in pedals:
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
            scene, bars=[first, last], mode="rubato" if first in rubato else "anchored", pace="measured"
        )
        keyboard = section_keyboard(e, first, scene, rows)
        if e["score_material"].get("balance") and keyboard and not any(keyboard.values()):
            keyboard = None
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
            blocked = num in blocks
            pitched_roll = (
                blocks.get(num) == "rolled harmony"
                and e["score_material"]["version"] >= 10
            )
            solo_pickup = False
            melodic_parts = set()
            if pitched_roll:
                from .rolled_harmony import exposed_pickup

                solo_pickup = exposed_pickup(
                    bar, e["score_material"]["keyboard"][str(first)]
                )
                # These singers own their attacks and their rests. Filling a gap in
                # their line can both hide a real pickup and add a stray final note.
                melodic_parts = {
                    p
                    for p in (scene["top"], scene["inner"])
                    if any(
                        v and v["role"] == "instrumental_line"
                        for v in cells[p][base:stop]
                    )
                }
            if blocked:
                for p in CHOIR:
                    if blocks[num] == "rolled harmony" and (p == scene["top"] or (
                            e["score_material"]["version"] >= 10 and p == scene["inner"])):
                        cells[p][base:stop] = [v if v and v["role"] == "instrumental_line" else None
                                               for v in cells[p][base:stop]]
                    else:
                        cells[p][base:stop] = [None]*(stop-base)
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
            accents = {}
            if metrical and not keyboard and not blocked:
                for notes in answers.get(num, []):
                    singer = answer_part(notes, cells, scene)
                    if singer:
                        place_line(cells[singer], notes, singer, "instrumental_line")
                        pulses[singer].update(n["start_tick"] // GRID for n in notes)
                        score["instrumental_replies"].append(dict(bar=num, part=singer,
                              sources=[n["source_ids"] for n in notes]))
                        break
                local = rhythmic_parts(bar, e.get("groove_bars", {}).get(str(num), {}), scene)
                accents = {p: {base + at for at in times} for p, times in local.items()}
                articulations = {t for times in accents.values() for t in times}
            elif scene["texture"] != "held" and not keyboard and not blocked:
                beat = round(4 * TPQ / bar["denominator"] / GRID)
                slot = beat if scene["texture"] == "pulse" else max(1, beat // 2)
                articulations.add(base + slot)
            cadence = None
            entries = {}
            if choral and not keyboard and not blocked:
                registers = e["score_material"].get("registers", [])
                local_groove = e.get("groove_bars", {}).get(str(num), {})
                if registers:
                    entries = choral_entries(bar, section, scene, registers[num-1], local_groove)
                common = common_attacks.get(num)
                if entries and common is not None and base + common not in key_edges:
                    # One collective consonant for a measured chord; moving lines retain their own entries.
                    for part in (*entries, "Bass"):
                        if part == "Bass" or entries[part] <= common:
                            accents.setdefault(part, set()).add(base + common)
                    articulations.add(base + common)
            if metrical and not blocked and last == num and section["role"] in ("voice", "layered voices", "flute"):
                registers = e["score_material"].get("registers", [])
                if registers:
                    cadence = cadence_singer(cells, scene, bars, harmonic_targets[bisect_right(ends, stop - 1)],
                                             registers[num - 1])
            entrance = max(base, stop - 2 * max(2, round(16 / bar["denominator"])))
            if cadence:
                score["cadence_entries"].append(dict(bar=num, part=cadence, offset=(entrance-base)*GRID))
            cuts = {
                base,
                stop,
                *(t for t in ends if base < t < stop),
                *(t for t in articulations if t < stop),
            }
            for p in CHOIR:
                cuts.update(t for t in range(base + 1, stop) if cells[p][t] is not cells[p][t - 1])
            if cadence:
                cuts.add(entrance)
            cuts.update(base + offset for offset in entries.values())
            for a, b in pairwise(sorted(cuts)):
                hi = bisect_right(ends, a)
                c = harmonies[hi]["candidates"][0]
                fixed = {i: cells[p][a]["pitch"] for i, p in enumerate(CHOIR) if cells[p][a]}
                if (
                    pitched_roll
                    and a > base
                    and a not in ends
                ):
                    # One sung contour can move over three held vowels. Only revoice
                    # on a harmonic change or when keeping a note would cross the tune.
                    for i, part in enumerate(CHOIR):
                        prior = cells[part][a - 1]
                        if (
                            i in fixed
                            or not prior
                            or prior["role"] != "harmonic_support"
                        ):
                            continue
                        pitch = prior["pitch"]
                        if pitch % 12 in c["pcs"] and all(
                            (j - i) * (pitch - q) >= 0 for j, q in fixed.items()
                        ):
                            cells[part][a:b] = [prior] * (b - a)
                            fixed[i] = pitch
                active = set(scene["support"]) | {"Bass"}
                active.update(p for p, offset in entries.items() if a >= base + offset)
                if cadence and a >= entrance:
                    active.add(cadence)
                if blocked:
                    active = ({scene["top"]} if solo_pickup else set(CHOIR)) - melodic_parts
                elif keyboard:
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
                common_voice = None
                if a in key_edges and a:
                    shared = set(previous_chord["pcs"]).intersection(c["pcs"])
                    common_voice = next((i for i in (1, 2, 0) if CHOIR[i] in active
                                         and cells[CHOIR[i]][a-1] and previous[i] % 12 in shared), None)
                pitches = voice_chord(c, active, previous, fixed, solo, mover,
                                      harmonic_targets[hi] if metrical else None, common_voice,
                                      bool(e["score_material"].get("balance")))
                for i, part in enumerate(CHOIR):
                    p = pitches[i]
                    if i in fixed:
                        previous[i] = fixed[i]
                    if p is None:
                        continue
                    prior = cells[part][a - 1] if a else None
                    join = prior and prior["role"] == "harmonic_support" and prior["pitch"] == p
                    if i != common_voice and (a in accents.get(part, ()) if metrical else a in articulations and part == (
                        "Bass" if scene["texture"] == "pulse" else scene["inner"]
                    )):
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
    for rest in plan.get("conducted_rests", []):
        bar = e["bars"][rest["bar"]-1]
        a = bar["start_tick"] // GRID + rest["at"]
        row = cells[rest["part"]]
        for i in range(a, a + rest["length"]):
            if row[i] and row[i]["role"] in ("editorial", "harmonic_support", "vp_editorial"):
                row[i] = None
    if stable:
        from .choral_reduction import protect_register
        protect_register(cells, harmonies, include_bass=e["score_material"]["version"] >= 10)
    if gestures:
        edges = {bar["start_tick"] // GRID for bar in e["bars"]}
        for part in CHOIR:
            join_unaccented(cells[part], edges, pulses[part])
    breaths(cells, score, max_seconds, preserve_sources=gestures)
    write_staves(score, cells)
    if metrical:
        from .metrical_reading import notate_foreground
        notate_foreground(score, e)
    if plan.get("expression"):
        score["expression"] = plan["expression"]
    if e["score_material"].get("version", 1) >= 10:
        score["pitched_rolls"] = True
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
    expected_score = None
    if e["score_material"].get("version", 1) >= 5:
        from .metrical_reading import notate_foreground
        expected_score = {"bars": e["bars"], "score": {p: [[] for _ in e["bars"]] for p in PARTS}}
        write_staves(expected_score, {p: cells[p] if p in cells else [None] * length for p in PARTS})
        notate_foreground(expected_score, e)
    differences = {}
    for part, row in cells.items():
        expected = {
            (a * GRID, b * GRID, n["pitch"], tuple(n["source_ids"]))
            for a, b, n in runs(row)
            if lo <= a * GRID < hi
        } if expected_score is None else {
            (n["start"], n["end"], n["pitch"], tuple(n["source_ids"]))
            for n in sound_events(expected_score, part) if lo <= n["start"] < hi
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
        assigned = section_keyboard(e, key, scene, score.get("harmonic_reading"))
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
