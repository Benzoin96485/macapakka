"""Choose conducting gestures for a choir and audit their sounding boundaries."""

from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise
from statistics import median

from .harmonic_reading import INTERVALS, chord_name, parse
from .music import GRID, TPQ, singing_range, sound_events

CHOIR = ("Soprano", "Alto", "Tenor", "Bass")


def block_passages(e):
    """Mark rolled accompanimental bookends, wind handovers and instrumental approaches to a key."""
    result = {}
    sections = e["performance_sections"]
    keyboard = e["score_material"]["keyboard"]
    balance = e["score_material"].get("balance")
    sounding = [s for s in sections if s["role"] != "instrumental"]
    if not sounding:
        first_voice, last_voice = 0, len(e["bars"])
    else:
        first_voice, last_voice = sounding[0]["bars"][0], sounding[-1]["bars"][1]
    keys = {
        m["bar"] for m in e.get("rehearsal_marks", []) if "fifths" in m and m["bar"] > 1
    }
    for j, s in enumerate(sections):
        a, z = s["bars"]
        lanes = keyboard.get(str(a), {})
        chordal = bool(lanes.get("inner") or lanes.get("foot")) and bool(
            lanes.get("top")
        )
        if balance:
            identity = balance["instrumental"].get(str(a), {}).get("reading")
            if identity == "rolled harmony":
                result.update((i, "rolled harmony") for i in range(a, z + 1))
            if z == len(e["bars"]) and identity:
                if e["score_material"].get("version", 1) >= 10:
                    from .rolled_harmony import fading_release

                    if fading_release(e, e["bars"][-1], lanes):
                        result[z] = "final chord"
                elif identity == "rolled harmony":
                    result[z] = "final chord"
            continue
        if chordal and not s.get("drums"):
            if j and s["role"] == "instrumental" and sections[j - 1]["role"] == "flute":
                result[a] = "instrumental arrival"
            if z < first_voice or a > last_voice:
                purpose = "opening harmony" if z < first_voice else "closing harmony"
                result.update((i, purpose) for i in range(a, z + 1))
            for i in range(a, z + 1):
                if i + 1 in keys:
                    result.setdefault(i, "approach to a new key")
            if z == len(e["bars"]):
                result[z] = "final chord"
        if (
            s["role"] not in ("voice", "layered voices", "vocalise")
            or not j
            or sections[j - 1]["role"] not in ("flute", "instrumental")
        ):
            continue
        k = j + 1
        while k < len(sections) and sections[k]["role"] in (
            "voice",
            "layered voices",
            "vocalise",
        ):
            z = sections[k]["bars"][1]
            k += 1
        if z - a > 1 or k >= len(sections):
            continue
        lexical = e.get("provenance", {}).get("word_activity", {}).get("intervals", [])
        if lexical:
            from .music import tick_to_seconds

            lo = tick_to_seconds(e, e["bars"][a - 1]["start_tick"])
            hi = tick_to_seconds(e, e["bars"][z]["start_tick"])
            if any(
                not w.get("vowel") and w["start"] < hi and w["end"] > lo
                for w in lexical
            ):
                continue
        if {sections[j - 1]["role"], sections[k]["role"]} == {"flute", "instrumental"}:
            result.update((i, "foreground handover") for i in range(a, z + 1))
            if sections[k]["role"] == "instrumental":
                result.setdefault(z + 1, "instrumental arrival")
    return result


def held_symbol(chords, frames, final=False):
    """Take the sustained harmony. A low transient alone cannot license a new inversion."""
    spans = list(
        zip(chords, [h["at"] for h in chords[1:]] + [len(frames)], strict=True)
    )

    def support(item):
        h, end = item
        root, _, bass = parse(h["symbol"])
        low = median(0.55 * f[0][root] + 0.45 * f[3][bass] for f in frames)
        return (end - h["at"]) / len(frames) + low / 180

    h, _ = max(spans, key=support)
    root, quality, bass = parse(h["symbol"])
    if bass != root and sum(
        f[0][bass] > f[0][root] and f[3][bass] > f[3][root] for f in frames
    ) < 0.65 * len(frames):
        bass = root
    if final:
        # A moving second or fourth in a keyboard decay is not a new choir cadence.
        minor, major = (
            sum(f[1][(root + i) % 12] + f[2][(root + i) % 12] for f in frames)
            for i in (3, 4)
        )
        quality = "m" if minor > major else ""
        bass = root
    return chord_name(root, quality, bass)


def supported_harmonic_rhythm(e, bar, chords, before=None, after=None):
    """Keep a real anticipation across the barline; absorb an isolated, unsupported chord blip."""
    from .rolled_harmony import pulse

    if len(chords) < 2:
        return chords
    i = bar["number"] - 1
    material = e["score_material"]
    beat = pulse(bar) // GRID
    end = bar["duration_ticks"] // GRID
    balance, frames = material["balance"]["bars"][i], material["frames"][i]

    def matches(a, b):
        return a is not None and b is not None and parse(a) == parse(b)

    accepted = []
    for j, event in enumerate(chords):
        at, symbol = event["at"], event["symbol"]
        following = chords[j + 1] if j + 1 < len(chords) else None
        stop = following["at"] if following else end
        root, quality, bass = parse(symbol)
        keep = stop - at >= beat or matches(
            symbol, after if following is None else following["symbol"]
        )
        keep |= matches(symbol, accepted[-1]["symbol"] if accepted else before)
        if not keep:
            ix = bisect_right(balance["at"], at) - 1
            guides = list(balance["chord_readers"][ix].values())
            support = sum(parse(g)[:2] == (root, quality) for g in guides)
            low = frames[at:stop]
            db = balance["dbfs"]
            clear_bass = "bass" in db and db["bass"][ix] >= db["accompaniment"][ix] - 16
            fundamental = (
                clear_bass
                and sum(
                    f[3][bass] > 0
                    and f[3][bass] >= 0.85 * max(f[3])
                    and f[0][bass] >= 0.65 * max(f[0])
                    for f in low
                )
                > len(low) * 0.6
            )
            keep = support >= 2 or (support and fundamental)
        if not keep:
            symbol = (
                accepted[-1]["symbol"]
                if accepted
                else before
                if before
                and following
                and following["at"] < beat
                and matches(before, following["symbol"])
                else following["symbol"]
                if following
                else symbol
            )
        if not accepted or not matches(accepted[-1]["symbol"], symbol):
            accepted.append(dict(at=at, symbol=symbol))
    return accepted


def score_reading(e, rows, scenes, recorded_pedals=(), roll_references=None):
    purposes = block_passages(e)
    balance = e["score_material"].get("balance")
    pedal_bars = {i for line in recorded_pedals for i in range(line["first"],line["last"]+1)}
    for section, scene in zip(e["performance_sections"], scenes, strict=True):
        a, z = section["bars"]
        if (
            not balance and scene.get("keyboard") == "block"
            and str(a) in e["score_material"]["keyboard"]
        ):
            for i in range(a, z + 1):
                purposes.setdefault(i, "rolled chord")
    output = []
    for bar, row, frames in zip(
        e["bars"], rows, e["score_material"]["frames"], strict=True
    ):
        num = bar["number"]
        if balance and num not in pedal_bars:
            from .ensemble_balance import structural_chords, supported_figures

            chords = structural_chords(e, num, row["chords"])
            if e["score_material"].get("version", 1) >= 10:
                chords = supported_harmonic_rhythm(
                    e,
                    bar,
                    chords,
                    output[-1]["chords"][-1]["symbol"] if output else None,
                    rows[num]["chords"][0]["symbol"] if num < len(rows) else None,
                )
            row = dict(row, chords=chords)
            row["figures"] = supported_figures(e, num, row)
        if (
            purposes.get(num) == "rolled harmony"
            and e["score_material"]["version"] >= 10
        ):
            from .rolled_harmony import corroborated_roll, roll_chart

            chords = roll_chart(e, bar, row["chords"])
            if roll_references:
                chords = corroborated_roll(e, bar, chords, roll_references.get(str(num)))
            output.append(dict(row, chords=chords, figures=[]))
            continue
        if num in purposes:
            symbol = held_symbol(row["chords"], frames, purposes[num] == "final chord")
            if (
                e["score_material"].get("version", 1) >= 10
                and purposes[num] == "final chord"
            ):
                from .ensemble_balance import agreed_triad

                votes = balance["bars"][num - 1]
                agreed = [agreed_triad(votes, t, frames) for t in votes["at"]]
                for interpretation in reversed(agreed):
                    if interpretation and agreed.count(interpretation) * 2 > len(
                        agreed
                    ):
                        root, quality = interpretation
                        symbol = chord_name(root, quality, root)
                        break
            output.append(dict(row, chords=[dict(at=0, symbol=symbol)], figures=[]))
            continue
        beat = max(1, 4 * TPQ // bar["denominator"] // GRID)
        if bar["denominator"] == 8 and bar["numerator"] % 3 == 0:
            beat *= 3
        chords = row["chords"]
        # Several colours above the same pedal in one beat describe one moving voice.
        held = []
        for i, h in enumerate(chords):
            until = chords[i + 1]["at"] if i + 1 < len(chords) else len(frames)
            if (
                held
                and until - h["at"] < beat
                and parse(held[-1]["symbol"])[2] == parse(h["symbol"])[2]
            ):
                continue
            if held and held[-1]["symbol"] == h["symbol"]:
                continue
            held.append(h)
        output.append(dict(row, chords=held))
    return output, purposes


def protect_register(cells, harmonies, *, include_bass=False):
    """Fit the entire written part, including the join between arranged figures and fixed source lines."""
    from .reduction import runs

    ends = [h["end_tick"] // GRID for h in harmonies]
    for i, part in enumerate(CHOIR if include_bass else CHOIR[:3]):
        lo, hi = singing_range(part)
        notes = list(runs(cells[part]))
        if not notes:
            continue
        links, previous, last_end = [], {}, None
        for a, b, n in notes:
            original = n["pitch"]
            pcs = {original % 12}
            chord = harmonies[min(bisect_right(ends, a), len(ends) - 1)]["candidates"][
                0
            ]
            if n["role"] == "editorial" and not n["source_ids"]:
                pcs.update(chord["pcs"])
            # E2 and neighbouring notes can connect an inferred bass by step.
            # Leave a traced instrumental bass in its measured singing octave.
            if part == "Bass":
                choices = (
                    [original]
                    if n["source_ids"]
                    else [
                        p
                        for p in range(min(40, original), max(54, original) + 1)
                        if p % 12 in pcs
                    ]
                )
            else:
                choices = [p for p in range(lo, hi + 1) if p % 12 in pcs]
            neighbours = [
                (j, cells[other][a:b]) for j, other in enumerate(CHOIR) if j != i
            ]
            costs, parents = {}, {}
            for p in choices:
                crossing = sum(
                    sum(1 for v in values if v and (v["pitch"] - p) * (j - i) > 0)
                    / len(values)
                    for j, values in neighbours
                )
                local = (
                    0.24 * abs(p - original)
                    + 2.8 * (p % 12 != original % 12)
                    + 8 * crossing
                )
                if previous:

                    def transition(q):
                        step = abs(q - p)
                        return previous[q] + (0.15 * step + 8 * max(0, step - 7)) * (
                            1 if a - last_end <= 2 else 0.09
                        )

                    q = min(previous, key=transition)
                    parents[p] = q
                    local += transition(q)
                costs[p] = local
            links.append(parents)
            previous, last_end = costs, b
        pitch = min(previous, key=previous.get)
        for j in range(len(notes) - 1, -1, -1):
            a, b, n = notes[j]
            if pitch != n["pitch"]:
                cells[part][a:b] = [dict(n, pitch=pitch)] * (b - a)
            if j:
                pitch = links[j][pitch]


def wind_evidence(e, first, last):
    from .music import tick_to_seconds

    bars = e["bars"]
    a = tick_to_seconds(e, bars[first - 1]["start_tick"])
    end = bars[last - 1]
    z = tick_to_seconds(e, end["start_tick"] + end["duration_ticks"])
    return [
        dict(
            id=n["id"],
            seconds=round(n["start"], 3),
            end_seconds=round(n["end"], 3),
            basis=n.get("onset_basis", "unresolved"),
            pitch=n["pitch"],
            alternative=n.get("alternative_pitch"),
            margin=n.get("pitch_margin"),
            views=n.get("acoustic_views", ["instrumental residual"]),
            risks=n.get("uncertainties", []),
        )
        for n in e["notes"]
        if n["role"] == "flute" and a <= n["start"] < z
    ]


def held_entry_conflicts(score, num):
    """Find a source-backed carryover that clashes with an inferred bass for a conducting beat."""
    reading = score.get("harmonic_reading")
    if not reading:
        return []
    chords = reading[num - 1]["chords"]
    staves = score["score"]
    bass_line = staves["Bass"][num - 1]
    if not chords or not bass_line:
        return []
    bass = bass_line[0]
    if (
        bass["pitch"] is None
        or bass["offset"]
        or bass["role"] != "harmonic_support"
        or bass["source_ids"]
    ):
        return []
    bar = score["bars"][num - 1]
    beat = 4 * TPQ // bar["denominator"]
    if bar["denominator"] == 8 and bar["numerator"] % 3 == 0:
        beat *= 3
    harmony_end = chords[1]["at"] * GRID if len(chords) > 1 else bar["duration_ticks"]
    symbol = chords[0]["symbol"]
    root, quality, _ = parse(symbol)
    issues = []
    for part in (*CHOIR[:3], "Whistle", "Lead"):
        staff = staves.get(part)
        if not staff or not staff[num - 1]:
            continue
        upper = staff[num - 1][0]
        if upper["offset"] or not upper.get("tie_stop") or not upper["source_ids"]:
            continue
        pitch = upper["pitch"]
        overlap = min(upper["duration"], bass["duration"], harmony_end)
        if (
            overlap >= beat
            and (pitch - root) % 12 not in INTERVALS[quality]
            and (pitch - bass["pitch"]) % 12 in (1, 11)
        ):
            issues.append(
                dict(
                    bar=num,
                    part=part,
                    code="held note against inferred bass",
                    chord=symbol,
                    notes=[bass["pitch"], pitch],
                    overlap_quarters=overlap / TPQ,
                    source_ids=upper["source_ids"],
                )
            )
    return issues


def listening_risks(score):
    """Check every sounding part, including the preceding entrance and the two following bars."""
    starts = [b["start_tick"] for b in score["bars"]]
    issues = []
    block = {int(k): v for k, v in score.get("choral_blocks", {}).items()}
    for part in CHOIR:
        by_bar = defaultdict(list)
        notes = sound_events(score, part)
        for n in notes:
            num = bisect_right(starts, n["start"])
            by_bar[num].append(n)
        for a, b in pairwise(notes):
            gap = b["start"] - a["end"]
            if gap <= 2 * GRID and abs(b["pitch"] - a["pitch"]) > 7:
                issues.append(
                    dict(
                        bar=bisect_right(starts, b["start"]),
                        part=part,
                        code="unprepared leap",
                        notes=[a["pitch"], b["pitch"]],
                    )
                )
        for num, events in by_bar.items():
            structural_attacks = (
                {
                    starts[num - 1] + v["at"] * GRID
                    for v in score["harmonic_reading"][num - 1]["chords"]
                }
                if score.get("pitched_rolls")
                else set()
            )
            if num in block and any(
                n["start"] > starts[num - 1]
                and n["start"] not in structural_attacks
                and not (
                    score["choral_blocks"].get(str(num)) == "rolled harmony"
                    and n["role"] == "instrumental_line"
                    and n["source_ids"]
                )
                for n in events
            ):
                issues.append(
                    dict(bar=num, part=part, code="extra attack in block chord")
                )
            elif any(
                c["start"] - a["start"] <= 2 * GRID
                for a, b, c in zip(events, events[1:], events[2:])
            ):
                issues.append(
                    dict(bar=num, part=part, code="rapid consecutive attacks")
                )
    for num in range(1, len(starts) + 1):
        issues.extend(held_entry_conflicts(score, num))
    return issues


def trace_bar(e, score, num):
    sources = {n["id"]: n for n in e["notes"]}
    parts, held = {}, {}
    for part in (*CHOIR, "Whistle", "Lead"):
        for n in score["score"][part][num - 1]:
            if n["pitch"] is None:
                continue
            rows = held if n.get("tie_stop") else parts
            rows.setdefault(part, []).append(
                dict(
                    at=n["offset"] / TPQ,
                    duration_quarters=n["duration"] / TPQ,
                    pitch=n["pitch"],
                    role=n["role"],
                    sources=[
                        dict(
                            id=k,
                            seconds=round(sources[k]["start"], 3),
                            midi=sources[k]["pitch"],
                        )
                        for k in n["source_ids"]
                        if k in sources
                    ][:3],
                )
            )
    return dict(
        bar=num,
        parts=parts,
        ties_from_previous=held,
        entry_conflicts=held_entry_conflicts(score, num),
        harmony=score["harmonic_reading"][num - 1]["chords"],
        reduction=score.get("choral_blocks", {}).get(str(num)),
    )
