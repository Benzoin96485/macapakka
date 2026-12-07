"""Realize the measured melody, shared groove and the Prime section directions as one score."""

from bisect import bisect_right
from collections import Counter
from itertools import combinations, product
import numpy as np

from features import PARENT, WORK, RUN, RECORDING
from timing import clock, seconds, PICKUP, BODY, GRID, TPQ
from form_and_groove import sections, groove_evidence, apply_grooves
from prime_edit import direction
from vibacappella.music import (
    PARTS,
    singing_range,
    contour_octave,
    fill_rests,
    note,
    empty_score,
    check_evidence,
)
from vibacappella.arrange import whistle_register, measured_groove
from vibacappella.storage import Store, read_json, write_json, digest, sha256
from vibacappella.validate import validate

UPPER = ("Soprano", "Alto", "Tenor")
CENTER = {"Soprano": 69, "Alto": 62, "Tenor": 55, "Bass": 43}


def source_parts(e, form, directions):
    timeline = {p: [] for p in PARTS}
    base = [v["start_tick"] for v in e["bars"]]

    def section(n):
        return e["bars"][bisect_right(base, n["notation_tick"]) - 1]["section"]

    def add(p, n, role, pitch, vel, syllable=""):
        timeline[p].append(
            (
                n["notation_tick"],
                n["notation_end"],
                note(
                    int(pitch),
                    0,
                    n["notation_end"] - n["notation_tick"],
                    role,
                    [n["id"]],
                    vel,
                    syllable,
                    n["confidence"],
                ),
            )
        )

    regs = whistle_register(e["notes"])
    for n in e["notes"]:
        if n["id"] in regs:
            add("Whistle", n, "flute", regs[n["id"]], 81)
        if n["role"] == "lead":
            add("Lead", n, "lead", n["pitch"], 79)
    for name, part_kind in [
        ("Opening", "piano"),
        ("Piano pickup", "piano"),
        ("Piano coda", "piano"),
        ("Instrumental transition", "piano"),
        ("Vocalise", "vocal_backing"),
        ("Layered vocalise", "vocal_backing"),
    ]:
        material = [
            n
            for n in e["notes"]
            if n.get("phrase_feature") in ("piano_theme", "vocalise") and section(n) == name
        ]
        if not material:
            continue
        requested = directions[name]["foreground"]
        if requested not in UPPER:
            requested = "Alto" if part_kind == "piano" else "Soprano"
        pitches = [n["pitch"] for n in material]

        def fit(part):
            shift = 12 * contour_octave(pitches, part)
            lo, hi = singing_range(part)
            over = sum(max(0, lo - (v + shift), v + shift - hi) for v in pitches)
            return over, part != requested, abs(shift), abs(np.median(pitches) + shift - CENTER[part])

        part = min(UPPER, key=fit)
        shift = 12 * contour_octave(pitches, part)
        for n in material:
            # Split an exceptional wide vocalise at a breath into a neighbouring singer's range when needed.
            p = n["pitch"] + shift
            voice = part
            if not singing_range(part)[0] <= p <= singing_range(part)[1]:
                voice = min(
                    UPPER,
                    key=lambda v: (not singing_range(v)[0] <= p <= singing_range(v)[1], abs(p - CENTER[v])),
                )
                if not singing_range(voice)[0] <= p <= singing_range(voice)[1]:
                    raise ValueError((name, p, part))
            add(
                voice,
                n,
                part_kind,
                p,
                75 if part_kind == "piano" else 73,
                "ah" if part_kind == "vocal_backing" else "",
            )
    return timeline


def instrument_masks(timeline, h):
    a, b = h["start_tick"], h["end_tick"]
    parts = ("Lead", *UPPER, "Whistle")
    result = {}
    for p in parts:
        result[p] = [(max(x, a), min(y, b), n["pitch"]) for x, y, n in timeline[p] if x < b and a < y]
    return result


def voice_chord(chord, voices, fixed, previous, count, part_order, voiced_pcs):
    required = set(chord["required_pcs"]) - voiced_pcs
    base = set(chord["pcs"])
    options = {}
    for v in voices:
        lo, hi = singing_range(v)
        options[v] = [p for p in range(lo, hi + 1) if p % 12 in base]

    def cost(v, p):
        time = sum(y - x for values in fixed.values() for x, y, q in values) or 1
        clash = 0
        for part, line in fixed.items():
            for x, y, q in line:
                step = abs(p - q)
                weight = 1.5 if part in ("Lead", "Whistle") else 1
                penalty = {0: 9, 1: 11, 11: 4.5, 13: 9}.get(step, 0.0)
                if part in UPPER and (
                    (UPPER.index(part) < UPPER.index(v) and q < p)
                    or (UPPER.index(part) > UPPER.index(v) and q > p)
                ):
                    penalty += 19
                if part == "Bass" and q >= p:
                    penalty += 20
                clash += weight * penalty * (y - x) / time
        return (
            clash
            + 0.125 * abs(p - CENTER[v])
            + 0.25 * abs(p - previous.get(v, CENTER[v]))
            + 0.48 * max(0, abs(p - previous.get(v, CENTER[v])) - 5)
        )

    costs = {v: {p: cost(v, p) for p in options[v]} for v in voices}
    count = min(len(voices), max(count, len(required)))
    best = None
    for n in range(count, len(voices) + 1):
        for mask in combinations(voices, n):
            for ps in product(*(options[v] for v in mask)):
                covered = {p % 12 for p in ps}
                if not required <= covered or any(x <= y for x, y in zip(ps, ps[1:])):
                    continue
                value = sum(costs[v][p] + 0.34 * part_order.index(v) for v, p in zip(mask, ps))
                value += sum(
                    (3 - abs(x - y)) * 1.9 if abs(x - y) < 3 else 0.12 * max(0, abs(x - y) - 10)
                    for x, y in zip(ps, ps[1:])
                )
                value += 1.7 * (len(ps) - len(covered)) + 0.9 * len(base - voiced_pcs - covered)
                if best is None or value < best[0]:
                    best = (value, dict(zip(mask, ps)))
        if best is not None:
            return best[1]
    raise ValueError(f"No available voicing for {chord['symbol']}, required {required} in {voices}")


def join_or_add(events, a, b, p, role, velocity, syllable, join):
    if b <= a:
        return
    if (
        join
        and events
        and events[-1][1] == a
        and events[-1][2]["pitch"] == p
        and events[-1][2]["role"] == role
        and not events[-1][2]["source_ids"]
    ):
        x, _, old = events[-1]
        events[-1] = (x, b, dict(old, duration=b - x))
    else:
        events.append((a, b, note(p, 0, b - a, role, velocity=velocity, syllable=syllable)))


def give_breaths(timeline, e):
    """Stagger releases near barlines, protecting note attacks and the selected harmony."""
    timing = e["timing"]
    harm = e["harmonies"]
    cuts = []
    starts = [b["start_tick"] for b in e["bars"]]
    for voice in (*UPPER, "Bass", "Whistle"):
        line = sorted(timeline[voice], key=lambda r: r[0])
        shift = {"Alto": 0.45, "Bass": 0.70, "Tenor": 0.20}.get(voice, 0.0)
        for _ in range(len(line)):
            if not line:
                break
            chain = 0
            changed = False
            for j, (a, b, n) in enumerate(line):
                if j and seconds(timing, a) - seconds(timing, line[j - 1][1]) >= 0.15:
                    chain = j
                t0 = float(seconds(timing, line[chain][0]))
                if seconds(timing, b) - t0 < 9.6:
                    continue
                options = []
                for k in range(chain, j + 1):
                    u, v, ev = line[k]
                    if ev["role"] == "piano":
                        continue
                    anchors = [v] + [st for st in starts if u + 2 * GRID < st < v - 2 * GRID]
                    for end in anchors:
                        when = float(seconds(timing, end))
                        length = 2 * GRID
                        if when - t0 < 4.8 or when - t0 > 9.35 or end - u < length + GRID:
                            continue
                        relevant = [h for h in harm if h["start_tick"] < end and end - length < h["end_tick"]]
                        if any(
                            max(u, h["start_tick"]) >= end - length and min(v, h["end_tick"]) <= end
                            for h in relevant
                        ):
                            continue
                        cost = (
                            abs(when - t0 - (7.5 + shift))
                            + 0.6 * (end != v)
                            + 0.22 * ((end - PICKUP) % (3 * TPQ) != 0)
                        )
                        options.append((cost, k, end))
                if not options:
                    continue
                _, k, end = min(options)
                u, v, ev = line[k]
                line[k : k + 1] = [(u, end - 2 * GRID, dict(ev, duration=end - 2 * GRID - u))] + (
                    [(end, v, dict(ev, duration=v - end))] if v > end else []
                )
                cuts.append(dict(part=voice, release_tick=end - 2 * GRID, reentry_tick=end))
                changed = True
                break
            if not changed:
                break
        timeline[voice] = line
    return cuts


def realize(e, form, directions):
    s = empty_score(e, "Everytime You Kissed Me — Rubato Revision")
    tl = source_parts(e, form, directions)
    orig = {p: sorted(tl[p]) for p in PARTS}
    pads = {p: [] for p in (*UPPER, "Bass")}
    prev = {}
    first = {r["name"]: r["first"] for r in form}
    bars = s["bars"]
    starts = [b["start_tick"] for b in bars]
    s["phrase_plans"] = {}
    s["section_directions"] = {}
    s["printed_tempo_marks"] = [dict(tick=PICKUP, bpm=104), dict(tick=BODY, bpm=126)]
    s["performance_directions"] = [
        dict(tick=0, text="Rubato"),
        dict(tick=PICKUP + 18 * TPQ, text="poco rit."),
        dict(tick=PICKUP + 21 * TPQ, text="Hold, then breathe"),
        dict(tick=BODY, text="A tempo"),
        dict(tick=BODY + 552 * TPQ, text="rit."),
        dict(tick=BODY + 555 * TPQ, text="Let ring"),
    ]
    for sec in form:
        s["section_directions"][str(sec["first"])] = dict(
            bars=[sec["first"], sec["last"]], **directions[sec["name"]]
        )
    for h in s["harmonies"]:
        a, b = h["start_tick"], h["end_tick"]
        bar = bars[bisect_right(starts, a) - 1]
        name = bar["section"]
        plan = directions[name]
        idx = bar["number"] - first[name]
        c = h["candidates"][0]
        fixed = instrument_masks(orig, h)
        basspc = c["bass_pc"]
        bass_candidates = [i for i in range(36, 56) if i % 12 == basspc]
        bass = min(
            bass_candidates,
            key=lambda p: (
                0.26 * abs(p - 43)
                + 0.24 * abs(p - prev.get("Bass", 43))
                + 0.22 * max(0, abs(p - prev.get("Bass", 43)) - 6)
            ),
        )
        start = max(PICKUP, a) if name == "Opening" else a
        groove = e["groove_bars"][str(bar["number"])]["hits"]
        active = bool(groove)
        cadence = (idx + 1) % 4 == 0
        full_bar = a == bar["start_tick"] and b - a >= 3 * TPQ
        if name == "Opening":
            bass_end = b - (TPQ if b != BODY else TPQ)
            hold = False
        elif name == "Piano coda" and a >= BODY + 540 * TPQ and a < BODY + 549 * TPQ:
            # Let the recorded piano resonance and intervening silence carry the fermata.
            bass_end = min(b, a + 3 * TPQ)
            hold = True
        else:
            gap = 0
            if full_bar and active and plan["bass"] in ("pulse", "lift"):
                gap = TPQ // 2 if cadence else 0
            if cadence and full_bar and plan["bass"] == "legato":
                gap = TPQ // 2
            bass_end = b - gap
            hold = not active or plan["bass"] == "legato"
        # In the silent interior of the coda the preceding harmony rings; never reattack its decay.
        join_or_add(pads["Bass"], start, bass_end, bass, "harmonic_support", 65, "dm", hold and idx % 4 != 0)
        prev["Bass"] = bass
        fixed["Bass"] = [(start, bass_end, bass)]
        covered = {q % 12 for p in UPPER for _, _, q in fixed[p]}
        if fixed["Bass"]:
            covered.add(bass % 12)
        avail = [p for p in UPPER if not fixed[p]]
        # An exposed piano theme occupies its own staff throughout the phrase, never an attack-by-attack handoff.
        count = plan["upper_voices"] - sum(bool(fixed[p]) for p in UPPER)
        if name in ("Opening", "Piano pickup", "Piano coda", "Instrumental transition"):
            count = 0 if covered else 1
        if name == "Flute interlude":
            count = min(count, 2)
        ranking = (
            ("Alto", "Tenor", "Soprano")
            if name in ("First verse", "Returning verse", "Flute interlude", "Second verse")
            else ("Tenor", "Alto", "Soprano")
        )
        if name in ("Full refrain", "Final refrain", "Layered vocalise"):
            ranking = ("Soprano", "Tenor", "Alto")
        assigned = voice_chord(c, avail, fixed, prev, max(0, count), ranking, covered)
        for p, pitch in assigned.items():
            gap = 0
            if full_bar and cadence and b - a > TPQ:
                gap = TPQ // 2
            if name == "Opening" and b == BODY:
                gap = TPQ
            if plan["articulation"] == "release" and idx % 2 == 1 and full_bar:
                gap = max(gap, TPQ // 2)
            if a == BODY + 540 * TPQ:
                gap = max(gap, b - a - 3 * TPQ)
            join_or_add(
                pads[p],
                start,
                b - gap,
                pitch,
                "harmonic_support",
                51 if name in ("Opening", "Flute interlude") else 54,
                "oo",
                plan["articulation"] != "pulse" or idx % 2 != 0,
            )
            prev[p] = pitch
        for p in UPPER:
            if fixed[p]:
                prev[p] = fixed[p][-1][2]
        s["phrase_plans"][str(bar["number"])] = dict(
            roles={p: "line" if fixed[p] else "support" if p in assigned else "rest" for p in UPPER},
            bass="anchor",
            articulation="connected",
            lead_relation="underlay",
            reason=plan["comment"],
        )
    for p in pads:
        tl[p].extend(pads[p])
    write_json(WORK / "breath-releases.json", give_breaths(tl, e))
    for b in bars:
        groove = e["groove_bars"][str(b["number"])]
        for n in measured_groove(b, groove, "source"):
            a = b["start_tick"] + n["offset"]
            tl["VP"].append((a, a + n["duration"], n))
    for p in PARTS:
        intervals = sorted(tl[p], key=lambda event: event[0])
        for bar in bars:
            lo = bar["start_tick"]
            hi = lo + bar["duration_ticks"]
            row = []
            for a, b, n in intervals:
                if a >= hi:
                    break
                if b <= lo:
                    continue
                x, y = max(a, lo), min(b, hi)
                entry = dict(n, offset=x - lo, duration=y - x)
                if a < lo:
                    entry["tie_stop"] = True
                if b > hi:
                    entry["tie_start"] = True
                if (
                    p in UPPER
                    and n["role"] == "piano"
                    and (a == PICKUP + 21 * TPQ or a == BODY + 555 * TPQ)
                    and y == b
                ):
                    entry["fermata"] = True
                row.append(entry)
            s["score"][p][bar["number"] - 1] = fill_rests(row, bar["duration_ticks"])
    s["arranged_bars"] = [bar["number"] for bar in bars]
    s["revision"] = 1
    s["decisions"] = [
        dict(tool="rescore_sections", model="Prime z-ai/glm-5.4", **v) for v in directions.values()
    ]
    return s


def build():
    ti, bars = clock()
    form = sections(bars, ti)
    directions = direction()
    readings = read_json(WORK / "foreground.json")
    e0 = read_json(PARENT / "work/automatic-evidence.json")
    notes = []
    for n in readings["lead"]:
        section = bars[bisect_right([v["start_tick"] for v in bars], n["notation_tick"]) - 1]["section"]
        if section in ("Vocalise", "Layered vocalise"):
            n = dict(n, role="backing", source="vocals", phrase_feature="vocalise")
        notes.append(n)
    notes.extend(readings["flute"])
    notes.extend(readings["keyboard"])
    groove, measurements = groove_evidence(bars, ti, form)
    harmonies = read_json(WORK / "harmonies.json")
    # The isolated piano is silent between its held chord and the next entrance.
    # Extend that same heard harmony across the decay instead of labelling separation residue.
    quiet_from, quiet_to = BODY + 540 * TPQ, BODY + 549 * TPQ
    hand = next(h for h in harmonies if h["start_tick"] == quiet_from)
    hand["end_tick"] = quiet_to
    harmonies = [h for h in harmonies if not quiet_from < h["start_tick"] < quiet_to]
    marks = []
    for sec in form:
        mark = dict(bar=sec["first"], text=sec["name"])
        # Choose the signature from measured roots/thirds for the start of each contrasting tonal region.
        if sec["name"] == "Opening":
            mark.update(fifths=-3, mode="minor")
        if sec["name"] == "Flute interlude":
            mark.update(fifths=-4, mode="minor")
        if sec["name"] == "Full refrain":
            mark.update(fifths=-1, mode="minor")
        if sec["name"] == "Returning verse":
            mark.update(fifths=4, mode="minor")
        if sec["name"] == "Final refrain":
            mark.update(fifths=-6, mode="minor")
        marks.append(mark)
    e = dict(
        schema_version=1,
        audio_sha256=e0["audio_sha256"],
        duration_seconds=e0["duration_seconds"],
        timing=ti,
        bars=bars,
        notes=notes,
        drums=[],
        groove_bars=groove,
        harmonies=harmonies,
        rehearsal_marks=marks,
        alerts=["Recording-derived transcription, pending player listening review."],
        provenance=dict(
            recording_hash=sha256(RECORDING),
            form="Recording-aligned gestures",
            melody=readings["lead_audit"],
            whistle=readings["flute_audit"],
            groove_basis="Four-band local drum transients grouped across measures",
            parent_arrangement="eykm-prime-glm54-from-audio-01",
            human_score_input=False,
        ),
    )
    from vibacappella.audio_worker import read_recording_timing

    mappath = RUN / "work/recording-tempo.json"
    write_json(mappath, dict(audio_sha256=e["audio_sha256"], timing=ti, bars=bars))
    e["timing"], e["bars"] = read_recording_timing(mappath, e["audio_sha256"], e["duration_seconds"])
    apply_grooves(e, form, directions)
    check_evidence(e)
    s = realize(e, form, directions)
    store = Store(RUN)
    store.write("evidence.json", e)
    store.write("score.json", s)
    store.write("form.json", form)
    store.write("work/groove-measurements.json", measurements)
    v = validate(s, e)
    store.write("validation.json", v)
    print(
        "score",
        len(bars),
        dict(Counter(x["code"] for x in v["errors"])),
        dict(Counter(x["code"] for x in v["warnings"])),
        flush=True,
    )
    if v["errors"]:
        for r in v["errors"][:12]:
            print(r)
        raise ValueError("Structural validation errors")
    store.write(
        "frozen.json",
        dict(
            score_digest=digest(s),
            evidence_digest=digest(e),
            parent_score="eykm-prime-glm54-from-audio-01",
            human_score_used_to_write=False,
        ),
    )
    return e, s


if __name__ == "__main__":
    build()
