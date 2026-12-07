"""Audition a single backing voice against the fixed ensemble, retaining the parent take."""

import re
from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy

from .figures import exposed_figures
from .music import (
    EXPOSED_INTERVALS,
    GRID,
    RANGES,
    TPQ,
    active_notes,
    effective_evidence,
    seconds_to_tick,
    singing_range,
    sound_events,
    playback_seconds,
)
from .phrasing import CHOIR, PITCHED, UPPER
from .sonority import inspect_sonority, sonority_summary
from .storage import digest
from .validate import validate

STYLES = ("register", "pulse")


def musical_identity(score):
    # A reviewer may add a prose note between audition and selection. Any change to the
    # performance, harmony, provenance or the singer's intended role requires a fresh take.
    return digest(
        {
            k: score.get(k)
            for k in (
                "source_sha256",
                "bars",
                "timing",
                "harmonies",
                "score",
                "phrase_plans",
                "source_roles",
                "rehearsal_marks",
                "section_directions",
                "arranged_bars",
            )
        }
    )


def backing_context(score, part, lo, hi):
    cells = [{} for _ in range(lo, hi, GRID)]
    for p in PITCHED:
        if p == part:
            continue
        for a, b, n in active_notes(score, p):
            for t in range(max(lo, a), min(hi, b), GRID):
                cells[(t - lo) // GRID][p] = n["pitch"]
    return cells


def collisions(part, pitch, others):
    position = CHOIR.index(part)
    result = set()
    for p, q in others.items():
        if q == pitch:
            result.add((p, "unison"))
        elif p in CHOIR and (
            (CHOIR.index(p) < position and q < pitch) or (CHOIR.index(p) > position and q > pitch)
        ):
            result.add((p, "crossing"))
        kind = EXPOSED_INTERVALS.get(abs(pitch - q))
        if kind:
            result.add((p, kind))
    return result


def eligible(event, protected):
    if event["role"] in ("harmonic_support", "editorial"):
        return not event["source_ids"] and event.get("syllable", "") in ("", "oo", "ah", "ooh", "mm")
    return (
        event["role"] == "piano"
        and not event.get("syllable")
        and not protected.intersection(event["source_ids"])
    )


def fit_register(score, part, start, end, lo, hi, cells, protected):
    groups = []
    for bar, events in zip(score["bars"], score["score"][part]):
        for ev in events:
            if ev["pitch"] is None:
                continue
            a = bar["start_tick"] + ev["offset"]
            b = a + ev["duration"]
            if (
                ev.get("tie_stop")
                and groups
                and groups[-1][1] == a
                and groups[-1][2][-1][1].get("tie_start")
                and groups[-1][2][-1][1]["pitch"] == ev["pitch"]
            ):
                groups[-1][1] = b
                groups[-1][2].append((bar["number"], ev))
            else:
                groups.append([a, b, [(bar["number"], ev)]])
    # Include immediate neighbours as fixed entrance and exit pitches.
    inside = [i for i, (a, b, _) in enumerate(groups) if a < hi and lo < b]
    if not inside:
        return []
    groups = groups[max(0, inside[0] - 1) : inside[-1] + 2]
    history = []
    last_cost = {}
    last_end = None
    last_start = None
    last_original = None
    for a, b, segments in groups:
        old = segments[0][1]["pitch"]
        pitches = [old]
        grid = cells[(max(a, lo) - lo) // GRID : (min(b, hi) - lo) // GRID] if a < hi and lo < b else []
        if a >= lo and b <= hi and all(start <= i <= end and eligible(ev, protected) for i, ev in segments):
            low, high = RANGES[part]
            for q in range(low + (old - low) % 12, high + 1, 12):
                if q != old and all(collisions(part, q, g) <= collisions(part, old, g) for g in grid):
                    pitches.append(q)
        highlighted = all(
            score.get("phrase_plans", {}).get(str(i), {}).get("soprano_highlight") for i, _ in segments
        )
        low, high = singing_range(part, highlighted)
        cost = {}
        parents = {}
        continuous = (
            last_end is not None and playback_seconds(score, a) - playback_seconds(score, last_end) < 1.5
        )
        for q in pitches:
            overflow = len(grid) * max(0, q - high, low - q)
            clash = sum(len(collisions(part, q, g)) for g in grid)
            deviation = abs(q - old) * 0.8
            if last_cost:
                original_leap = abs(old - last_original)
                fast = playback_seconds(score, a) - playback_seconds(score, last_start) <= 0.30
                close = playback_seconds(score, a) - playback_seconds(score, last_end) < 0.5
                feasible = [
                    v
                    for v in last_cost
                    if not (continuous and abs(q - v) > max(12, original_leap))
                    and not (fast and abs(q - v) > max(6, original_leap))
                    and not (close and original_leap and q == v)
                ]
                if not feasible:
                    continue

                def path(old_q):
                    leap = abs(q - old_q) if continuous else 0
                    h, c, travel = last_cost[old_q]
                    return (
                        h + overflow,
                        c + clash,
                        travel + deviation + leap + 0.9 * max(0, leap - 7) ** 2,
                    )

                parent = min(feasible, key=path)
                cost[q] = path(parent)
                parents[q] = parent
            else:
                cost[q] = (overflow, clash, deviation)
        history.append(parents)
        last_cost = cost
        last_end = b
        last_start = a
        last_original = old
    q = min(last_cost, key=last_cost.get)
    edits = []
    for (a, _, segments), parents in zip(reversed(groups), reversed(history)):
        original = segments[0][1]["pitch"]
        if q != original:
            edits.append(dict(kind="octave", bar=segments[0][0], tick=a, from_pitch=original, to_pitch=q))
            for _, ev in segments:
                ev["pitch"] = q
        if parents:
            q = parents[q]
    return edits[::-1]


def shape_pulse(score, evidence, part, start, end, lo, hi, cells, protected):
    onsets = defaultdict(list)
    sources = {n["id"]: n["source"] for n in evidence["notes"]}
    for n in evidence["notes"]:
        if (
            n["source"] in ("piano", "guitar")
            and n["id"] not in protected
            and n["confidence"] >= 0.45
            and not n.get("syllable")
        ):
            t = round(seconds_to_tick(evidence, n["start"]) / GRID) * GRID
            if lo <= t < hi:
                onsets[t, n["pitch"] % 12].append(n)
    # Check the exact cells whose singer/pitch changes, including unique chord colours.
    harmonies = []
    for h in score["harmonies"]:
        if h["end_tick"] > lo and h["start_tick"] < hi:
            harmonies.append(h)

    def fits(a, b, old, new):
        for t in range(a, b, GRID):
            others = cells[(t - lo) // GRID]
            if not collisions(part, new, others) <= collisions(part, old, others):
                return False
            h = next(h for h in harmonies if h["start_tick"] <= t < h["end_tick"])
            c = h["candidates"][h["selected"]]
            if new % 12 not in c["pcs"]:
                return False
            if (
                old % 12 != new % 12
                and old % 12 in c.get("required_pcs", [])
                and not any(p in CHOIR and q % 12 == old % 12 for p, q in others.items())
            ):
                return False
        return True

    edits = []
    for number in range(start, end + 1):
        plan = score.get("phrase_plans", {}).get(str(number), {})
        if plan.get("articulation") == "rhythmic":
            continue
        bar = score["bars"][number - 1]
        base = bar["start_tick"]
        row = score["score"][part][number - 1]
        i = 1
        while i < len(row):
            left, ev = row[i - 1 : i + 1]
            if (
                ev["pitch"] is None
                or left["pitch"] is None
                or left["role"] != ev["role"]
                or ev["role"] != "piano"
                or not eligible(left, protected)
                or not eligible(ev, protected)
                or any(v.get(k) for v in (left, ev) for k in ("tie_start", "tie_stop"))
            ):
                i += 1
                continue
            a = base + ev["offset"]
            b = a + ev["duration"]
            if ev["offset"] % (TPQ // 2) == 0:
                i += 1
                continue
            chord = next(h for h in harmonies if h["start_tick"] <= a < h["end_tick"])
            if a == chord["start_tick"]:
                i += 1
                continue
            # Prefer an actual articulation of the same pitch class on the eighth grid.
            options = []
            for shift in (-GRID, GRID):
                target = a + shift
                if (
                    left["duration"] + shift < 2 * GRID
                    or ev["duration"] - shift < 2 * GRID
                    or not chord["start_tick"] <= target < chord["end_tick"]
                ):
                    continue
                old, new = (left["pitch"], ev["pitch"]) if shift < 0 else (ev["pitch"], left["pitch"])
                if not fits(min(a, target), max(a, target), old, new):
                    continue
                if (plan.get("lead_relation") == "underlay" and "Lead" not in cells[(a-lo)//GRID]
                        and "Lead" in cells[(target-lo)//GRID]):
                    continue
                following = next((v for v in row[i + 1 :] if v["pitch"] is not None), None)
                prev_start = base + left["offset"]

                def rapid(u, v):
                    return playback_seconds(score, v) - playback_seconds(score, u) <= 0.30

                if (
                    abs(left["pitch"] - ev["pitch"]) >= 7
                    and rapid(prev_start, target)
                    and not rapid(prev_start, a)
                ):
                    continue
                if following and abs(following["pitch"] - ev["pitch"]) >= 7:
                    next_start = base + following["offset"]
                    if rapid(target, next_start) and not rapid(a, next_start):
                        continue
                for n in onsets[target, ev["pitch"] % 12]:
                    if n["source"] not in {sources.get(i) for i in ev["source_ids"]}:
                        continue
                    if plan.get("line_source") and n["source"] != plan["line_source"]:
                        continue
                    options.append((abs(n["pitch"] - ev["pitch"]), -n["confidence"], n["id"], shift, n))
            if options:
                _, _, _, shift, n = min(options, key=lambda o: o[:4])
                edits.append(
                    dict(
                        kind="source_onset",
                        bar=number,
                        tick=a,
                        to_tick=a + shift,
                        previous_ids=ev["source_ids"],
                        selected_id=n["id"],
                    )
                )
                left["duration"] += shift
                ev.update(
                    offset=ev["offset"] + shift,
                    duration=ev["duration"] - shift,
                    source_ids=[n["id"]],
                    confidence=n["confidence"],
                )
            elif (
                ev["duration"] <= 2 * GRID
                and i + 1 < len(row)
                and row[i + 1]["pitch"] is not None
                and row[i + 1]["pitch"] != left["pitch"]
                and abs(row[i + 1]["pitch"] - left["pitch"]) <= 7
                and b <= chord["end_tick"]
                and fits(a, b, ev["pitch"], left["pitch"])
            ):
                # The singer sustains the preceding vowel. Do not attach the omitted
                # note's source IDs to a different pitch, or fill any preceding rest.
                edits.append(
                    dict(
                        kind="sustain_instead_of_attack",
                        bar=number,
                        tick=a,
                        pitch=ev["pitch"],
                        omitted_ids=ev["source_ids"],
                        sustained_pitch=left["pitch"],
                    )
                )
                left["duration"] += ev["duration"]
                row.pop(i)
                continue
            i += 1
    return edits


def take_metrics(score, part, start, end):
    bars = score["bars"]
    starts = [b["start_tick"] for b in bars]
    lo, hi = starts[start - 1], starts[end - 1] + bars[end - 1]["duration_ticks"]
    others = backing_context(score, part, lo, hi)
    events = sound_events(score, part)
    attacks = short = off = repeat = 0
    high = unison = voiced = 0.0
    previous = None
    for ev in events:
        a, b, p = ev["start"], ev["end"], ev["pitch"]
        if a >= hi:
            break
        if b > lo:
            if a >= lo:
                bar = bisect_right(starts, a)
                attacks += 1
                off += (a - starts[bar - 1]) % (TPQ // 2) != 0
                short += b - a <= GRID
                repeat += bool(
                    previous
                    and previous["pitch"] == p
                    and playback_seconds(score, a) - playback_seconds(score, previous["end"]) < 0.5
                )
            for t in range(max(a, lo), min(b, hi), GRID):
                elapsed = playback_seconds(score, t + GRID) - playback_seconds(score, t)
                voiced += elapsed
                number = bisect_right(starts, t)
                highlight = score.get("phrase_plans", {}).get(str(number), {}).get("soprano_highlight")
                high += elapsed * (p > singing_range(part, highlight)[1])
                unison += elapsed * (p in others[(t - lo) // GRID].values())
        previous = ev
    return dict(
        attacks=attacks,
        off_eighth_attacks=off,
        sixteenth_attacks=short,
        repeated_pitch_attacks=repeat,
        above_preferred_seconds=round(high, 3),
        unison_seconds=round(unison, 3),
        voiced_seconds=round(voiced, 3),
    )


def preview_take(store, score, evidence, part, start, end, style, settings):
    if part not in UPPER or style not in STYLES or not 1 <= start <= end <= len(score["bars"]):
        raise ValueError("Choose a soprano, alto or tenor phrase and a supported variation")
    if not set(range(start, end + 1)) <= set(score["arranged_bars"]):
        raise ValueError("There must be an existing arrangement to audition")
    if (
        score["source_sha256"] != evidence["audio_sha256"]
        or score["bars"] != evidence["bars"]
        or score["timing"] != evidence["timing"]
    ):
        raise ValueError("Score and evidence belong to different recording timelines")
    source = effective_evidence(score, evidence)
    protected = {
        n["id"]
        for n in source["notes"]
        if n.get("phrase_feature") or n.get("attribution") or n["role"] in ("lead", "backing", "flute")
    }
    protected.update(n["id"] for figure in exposed_figures(source).values() for n in figure)
    parent = musical_identity(score)
    out = deepcopy(score)
    lo = score["bars"][start - 1]["start_tick"]
    last = score["bars"][end - 1]
    hi = last["start_tick"] + last["duration_ticks"]
    context = backing_context(score, part, lo, hi)
    edits = fit_register(out, part, start, end, lo, hi, context, protected)
    if style == "pulse":
        edits += shape_pulse(out, source, part, start, end, lo, hi, context, protected)
    patch = dict(
        parent=parent,
        evidence_digest=digest(evidence),
        part=part,
        bars=[start, end],
        style=style,
        rows=out["score"][part][start - 1 : end],
        edits=edits,
    )
    identifier = digest(patch)
    report = validate(
        out, evidence, start, end, settings["max_phrase_seconds"], settings["whistle_min_confidence"]
    )
    result = dict(
        id=identifier,
        style=style,
        part=part,
        bars=[start, end],
        changed=bool(edits),
        edit_count=len(edits),
        before=take_metrics(score, part, start, end),
        after=take_metrics(out, part, start, end),
        sonority_before=sonority_summary(inspect_sonority(score, evidence, start, end, limit=1)),
        sonority_after=report["sonority"],
        errors=report["errors"],
        warnings=report["warnings"],
        human_listening_review=False,
    )
    store.write("takes/" + identifier + ".json", dict(patch=patch, review=result))
    return result, out


def apply_take(store, score, evidence, identifier, start, end, reason, settings):
    if not re.fullmatch(r"[a-f0-9]{64}", identifier) or not reason.strip():
        raise ValueError("Provide the previewed take ID and a musical reason")
    if not store.path("takes/" + identifier + ".json").is_file():
        raise ValueError("Unknown take ID. Preview a phrase in this run first")
    data = store.read("takes/" + identifier + ".json")
    patch = data["patch"]
    if digest(patch) != identifier or patch["evidence_digest"] != digest(evidence):
        raise ValueError("Candidate content or source evidence has changed")
    a, b = patch["bars"]
    if not start <= a <= b <= end:
        raise ValueError("The candidate lies outside the editable window")
    if any(
        d.get("take_id") == identifier and d.get("tool") == "select_phrase_take" for d in score["decisions"]
    ):
        return None
    if musical_identity(score) != patch["parent"]:
        raise ValueError("The parent score or musical direction changed; audition the new context")
    out = deepcopy(score)
    part = patch["part"]
    if out["score"][part][a - 1 : b] == patch["rows"]:
        return None
    out["score"][part][a - 1 : b] = deepcopy(patch["rows"])
    report = validate(
        out, evidence, a, b, settings["max_phrase_seconds"], settings["whistle_min_confidence"]
    )
    if report["errors"]:
        raise ValueError("The candidate has unresolved structural errors")
    out["decisions"].append(
        dict(
            tool="select_phrase_take",
            take_id=identifier,
            bars=[a, b],
            part=part,
            style=patch["style"],
            reason=reason,
            parent=patch["parent"],
        )
    )
    return out
