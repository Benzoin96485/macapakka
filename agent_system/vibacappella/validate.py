"""Independent invariants. Musical evidence confidence is never a proof of fidelity."""
from bisect import bisect_right

from .music import PARTS, RANGES, DRUMS, GRID, active_notes, tick_to_seconds, seconds_to_tick, sound_events, effective_evidence, defining_pcs
from .storage import digest
from .fidelity import inspect_fidelity, summary
from .sonority import inspect_sonority, sonority_summary
from .workload import BREATH_SECONDS, ensemble_texture, vocal_workload


def tied_source_onsets(score):
    """Carry a recording credit across a continuous tie for as long as the same source is cited."""
    onsets = {}
    for part in PARTS:
        next_tick, previous_pitch, origins = None, None, {}
        for start, end, note in active_notes(score, part):
            sources = note.get("source_ids", [])
            if note.get("tie_stop") and start == next_tick and note["pitch"] == previous_pitch:
                origins = {source: origins.get(source, start) for source in sources}
                onsets[part, start] = origins
            else:
                origins = dict.fromkeys(sources, start)
            next_tick = end if note.get("tie_start") else None
            previous_pitch = note["pitch"]
    return onsets


def validate(score, evidence, start=1, end=None, max_phrase_seconds=10, whistle_min_confidence=.8):
    end = end or len(score["bars"])
    raw = evidence
    alternate_attacks = {}
    gesture_licenses = {}
    tied_onsets = tied_source_onsets(score)
    instrumental_bass_ids = set()
    if score.get("composition_format") == "recording-score/2":
        from .rehearsal_clock import notation_view
        from .vocal_reading import onset_measurements
        from statistics import median
        evidence = notation_view(evidence)
        instrumental_bass_ids = {source for lanes in evidence["score_material"]["keyboard"].values()
                                 for event in lanes["foot"] for source in event["source_ids"]}
        if evidence["score_material"].get("version", 1) >= 4:
            from .vocal_gestures import licensed_keyboard
            gesture_licenses = licensed_keyboard(evidence, score)
        accepted = set(score["vocal_edits"])
        for case in evidence["score_material"]["voice"]["proposals"]:
            t = case.get("written_tick")
            if case["kind"] == "onset" and t is not None and f"move-{t // GRID}" in accepted:
                measured = onset_measurements(case)
                if measured:
                    alternate_attacks[case["written_id"]] = seconds_to_tick(evidence, median(measured))
        if evidence["score_material"].get("version", 1) >= 6:
            from .vocal_reading import vocal_options
            for key, option in vocal_options(evidence, whistle_min_confidence).items():
                times = option.get("waveform_attacks", {})
                if key in accepted and option["kind"] == "move" and len(times) >= 2:
                    alternate_attacks[option["original"]] = seconds_to_tick(evidence, median(times.values()))
    evidence = effective_evidence(score, evidence)
    errors, warnings = [], []
    ids = {n["id"]: n for n in evidence["notes"]}
    drums = {d["id"]: d for d in evidence.get("drums", [])}
    def issue(dest, code, **kw):
        dest.append(dict(code=code, **kw))
    free_spans = []
    reduction = score.get("composition_format") == "recording-reduction/1"
    reading = score.get("composition_format") == "recording-score/2"
    rehearsal = {"timing": score.get("playback_timing", evidence["timing"])}
    if "composition_format" in score:
        from .composition import FORMAT, freedom
        from .music import check_timing
        if score["composition_format"] not in (FORMAT, "recording-reduction/1", "recording-score/2") or score["timing"] != evidence["timing"]:
            issue(errors, "composition_source_clock_changed")
        try:
            clock = score["playback_timing"]
            check_timing(clock,score["bars"],clock["anchors"][-1]["seconds"])
        except (KeyError, IndexError, ValueError, TypeError):
            issue(errors, "invalid_playback_clock")
            rehearsal = {"timing": evidence["timing"]}
        freedoms = [False] * len(evidence["performance_sections"]) if reduction or reading else freedom(evidence)
        from .rehearsal_clock import rubato_sections
        metrical = reading and raw["score_material"].get("version", 1) >= 5
        rubato = rubato_sections(raw) if metrical else set()
        for section, allowed in zip(evidence["performance_sections"], freedoms):
            first,last = section["bars"]
            direction = score["section_directions"].get(str(first),{})
            if (direction.get("bars") != [first,last] or direction.get("mode") not in ("free","anchored","rubato")
                    or (direction.get("mode") == "rubato") != (first in rubato)):
                issue(errors,"invalid_freedom_scope",bar=first)
            elif direction["mode"]=="free":
                if not allowed:
                    issue(errors,"protected_foreground_in_free_section",bar=first)
                else:
                    bar=score["bars"][last-1]
                    a=score["bars"][first-1]["start_tick"]
                    b=bar["start_tick"]+bar["duration_ticks"]
                    if free_spans and a==free_spans[-1][1]:
                        free_spans[-1]=(free_spans[-1][0],b)
                    else:
                        free_spans.append((a,b))
    if reading:
        from .harmonic_reading import chart
        evidence = dict(evidence, harmonies=chart(raw, score["harmonic_reading"]))
        if [h["id"] for h in score["harmonies"]] != [h["id"] for h in evidence["harmonies"]]:
            issue(errors, "harmony_reading_coverage_changed")
    references = {h["id"]: h for h in evidence["harmonies"]}
    for h in score["harmonies"]:
        ref = references.get(h["id"])
        if ref is None or h["candidates"] != ref["candidates"] or h["start_tick"] != ref["start_tick"] or h["end_tick"] != ref["end_tick"]:
            issue(errors, "harmony_evidence_changed", harmony=h["id"])
        elif ref.get("locked") and h["selected"] != 0:
            issue(errors, "locked_harmony_changed", harmony=h["id"])
    for bi in range(start-1, end):
        bar = score["bars"][bi]
        if bi+1 not in score["arranged_bars"]:
            issue(errors, "unarranged_bar", bar=bi+1)
            continue
        for part in PARTS:
            cursor = 0
            from .metrical_reading import valid_members
            events = score["score"][part][bi]
            triplets = valid_members(events) if reading and raw["score_material"].get("version", 1) >= 5 and part in ("Lead", "Whistle") else set()
            for ei, ev in enumerate(events):
                off_grid = ev["duration"] % GRID or ev["offset"] % GRID or "triplet" in ev
                if ev["offset"] != cursor or ev["duration"] <= 0 or off_grid and ei not in triplets:
                    issue(errors, "bar_grid_or_overlap", part=part, bar=bi+1)
                cursor = ev["offset"]+ev["duration"]
                p = ev["pitch"]
                if p is None:
                    continue
                if type(p) is not int or not 0 <= p <= 127:
                    issue(errors, "invalid_pitch", part=part, bar=bi+1)
                    continue
                if part in RANGES and not RANGES[part][0] <= p <= RANGES[part][1]:
                    issue(errors, "range", part=part, bar=bi+1, pitch=p)
                if not isinstance(ev.get("velocity"), int) or not 1 <= ev["velocity"] <= 127:
                    issue(errors, "velocity", part=part, bar=bi+1)
                sources = ev.get("source_ids", [])
                if any(s not in ids and s not in drums for s in sources):
                    issue(errors, "unknown_source", part=part, bar=bi+1)
                ns = [ids[s] for s in sources if s in ids]
                if part == "Whistle" and not any(n["instrument"] == "flute" and n.get("instrument_confidence", 0) >= whistle_min_confidence and n["pitch"] % 12 == p % 12 for n in ns):
                    issue(errors, "whistle_without_flute", bar=bi+1)
                if part == "Lead" and not any(n["role"] == "lead" and n["pitch"] % 12 == p % 12 for n in ns):
                    issue(errors, "lead_without_evidence", bar=bi+1)
                if ns and not any(n["pitch"] % 12 == p % 12 for n in ns):
                    issue(errors, "source_pitch_changed", part=part, bar=bi+1)
                if ev.get("role") not in ("lead", "piano", "instrumental_line", "flute", "bass", "vocal_backing", "harmonic_support", "editorial", "vp_source", "vp_editorial"):
                    issue(errors, "unknown_musical_role", part=part, bar=bi+1)
                if part == "Whistle" and ev.get("role") != "flute":
                    issue(errors, "whistle_role", bar=bi+1)
                if part == "Lead" and ev.get("role") != "lead":
                    issue(errors, "lead_role", bar=bi+1)
                if ev.get("role") in ("lead", "piano", "instrumental_line", "flute", "bass", "vocal_backing"):
                    matching = [n for n in ns if n["pitch"] % 12 == p % 12]
                    if not matching:
                        issue(errors, "source_pitch_changed", part=part, bar=bi+1)
                    a = bar["start_tick"]+ev["offset"]
                    if matching:
                        origins = tied_onsets.get((part, a), {})
                        positions = [(n, t) for n in matching for t in {a, origins.get(n["id"], a)}]
                        within_source = any(seconds_to_tick(evidence, n["start"])-GRID <= t <=
                                            seconds_to_tick(evidence, n["end"])+GRID for n, t in positions)
                        measured_attack = any(abs(alternate_attacks[n["id"]] - t) <= GRID / 2
                                              for n, t in positions if n["id"] in alternate_attacks)
                        licensed = any(lo <= t < hi and pc == p % 12 for n, t in positions
                                       if (span := gesture_licenses.get((part, n["id"])))
                                       for lo, hi, pc in [span])
                        if not (within_source or measured_attack or licensed):
                            issue(errors, "source_time_mismatch", part=part, bar=bi+1)
                    valid_role = {"lead": lambda n: n["role"] == "lead",
                                  "piano": lambda n: n["source"] in ("piano", "guitar") or
                                                     (n["source"] == "accompaniment" and n.get("estimator") == "mixture_transients"),
                                  "instrumental_line": lambda n: n["source"] in ("other", "piano", "guitar", "accompaniment", "mix") or
                                      (part == "Bass" and n["source"] == "bass" and n["id"] in instrumental_bass_ids),
                                  "flute": lambda n: n["instrument"] == "flute",
                                  "bass": lambda n: n["source"] == "bass",
                                  "vocal_backing": lambda n: n["role"] in ("backing", "backing_candidate")}[ev["role"]]
                    if not any(valid_role(n) for n in ns):
                        issue(errors, "source_role_mismatch", part=part, bar=bi+1)
                if part == "VP" and p not in DRUMS.values():
                    issue(errors, "unsupported_vp_sound", bar=bi+1)
                if part == "VP" and ev.get("role") == "vp_source":
                    a = bar["start_tick"]+ev["offset"]
                    if not any(s in drums and DRUMS[drums[s]["kind"]] == p and abs(seconds_to_tick(evidence, drums[s]["time"])-a) <= GRID for s in sources):
                        issue(errors, "vp_source_mismatch", bar=bi+1)
            if cursor != bar["duration_ticks"]:
                issue(errors, "bar_duration", part=part, bar=bi+1, actual=cursor)
        for tick in range(0, bar["duration_ticks"], GRID):
            pitches = []
            for part in ("Soprano", "Alto", "Tenor", "Bass"):
                for ev in score["score"][part][bi]:
                    if ev["offset"] <= tick < ev["offset"]+ev["duration"] and ev["pitch"] is not None:
                        pitches.append((part, ev["pitch"]))
                        break
            if any(a[1] < b[1] for a, b in zip(pitches, pitches[1:])):
                issue(warnings, "voice_crossing", bar=bi+1, tick=tick)
                break
    lo, hi = score["bars"][start-1]["start_tick"], score["bars"][end-1]["start_tick"]+score["bars"][end-1]["duration_ticks"]
    sounding_parts = {p: sound_events(score, p) for p in PARTS}
    bar_starts = [b["start_tick"] for b in score["bars"]]
    window_start, window_end = tick_to_seconds(rehearsal, lo), tick_to_seconds(rehearsal, hi)
    for h in score["harmonies"]:
        if h["end_tick"] <= lo or h["start_tick"] >= hi:
            continue
        c = h["candidates"][h["selected"]]
        sounding, bass = set(), set()
        harmony_parts = ("Lead", "Whistle", "Soprano", "Alto", "Tenor", "Bass") if reduction or reading else ("Soprano", "Alto", "Tenor", "Bass")
        for part in harmony_parts:
            for ev in sounding_parts[part]:
                if ev["start"] < h["end_tick"] and ev["end"] > h["start_tick"]:
                    sounding.add(ev["pitch"] % 12)
                    if part == "Bass":
                        bass.add(ev["pitch"] % 12)
        if any(a <= h["start_tick"] and h["end_tick"] <= b for a,b in free_spans):
            continue
        missing = defining_pcs(c)-sounding
        reference = references.get(h["id"], {})
        provisional = (reduction or reading) and not reference.get("locked") and reference.get("confidence") in ("low", "provisional")
        if missing:
            issue(warnings if provisional else errors, "missing_harmonic_colour", harmony=h["id"], symbol=c["symbol"], pitch_classes=sorted(missing))
        if c["bass_pc"] not in bass:
            issue(warnings if provisional else errors, "missing_slash_bass", harmony=h["id"], pitch_class=c["bass_pc"])
        if h.get("confidence") in ("low", "provisional"):
            issue(warnings, "unverified_harmony", harmony=h["id"], symbol=c["symbol"])
    for part in PARTS:
        all_events = [(b["start_tick"]+e["offset"], e) for b, evs in zip(score["bars"], score["score"][part]) for e in evs]
        for i, (tick, ev) in enumerate(all_events):
            if not lo <= tick < hi:
                continue
            if ev.get("tie_stop"):
                prev = all_events[i-1] if i else None
                if not prev or not prev[1].get("tie_start") or prev[1]["pitch"] != ev["pitch"] or prev[0]+prev[1]["duration"] != tick:
                    issue(errors, "broken_tie_stop", part=part, tick=tick)
            if ev.get("tie_start"):
                nxt = all_events[i+1] if i+1 < len(all_events) else None
                if not nxt or not nxt[1].get("tie_stop") or nxt[1]["pitch"] != ev["pitch"] or tick+ev["duration"] != nxt[0]:
                    issue(errors, "broken_tie_start", part=part, tick=tick)
        phrase_start, last_end, warned = None, None, False
        previous_event = None
        for ev in sounding_parts[part]:
            if ev["start"] >= hi:
                break
            a, b = tick_to_seconds(rehearsal, ev["start"]), tick_to_seconds(rehearsal, ev["end"])
            if last_end is None or a-last_end >= BREATH_SECONDS - 1e-9:
                phrase_start, warned = a, False
            limit = max(window_start, phrase_start + max_phrase_seconds)
            if not warned and min(b, window_end) > limit + 1e-9:
                tick = seconds_to_tick(rehearsal, max(a, limit))
                issue(warnings, "long_phrase", part=part, bar=bisect_right(bar_starts, tick),
                      seconds=round(min(b, window_end)-phrase_start, 2))
                warned = True
            if part != "VP" and previous_event and a-previous_event["end_seconds"] < 2 and lo <= ev["start"] < hi:
                if abs(ev["pitch"]-previous_event["pitch"]) > 12:
                    issue(warnings, "large_melodic_leap", part=part, tick=ev["start"], semitones=ev["pitch"]-previous_event["pitch"])
            previous_event = dict(ev, end_seconds=b)
            last_end = b
    # Guard against a silent lead / piano / backing / VP being called a finished arrangement.
    for role, parts, predicate in (
        ("lead", ["Lead"], lambda n: n["role"] == "lead"),
        ("piano", ["Soprano", "Alto", "Tenor"], lambda n: n["source"] == "piano"),
        ("vocal_backing", ["Soprano", "Alto", "Tenor"], lambda n: n["role"] in ("backing", "backing_candidate"))):
        src = [n for n in evidence["notes"] if predicate(n) and lo <= seconds_to_tick(evidence, n["start"]) < hi]
        represented = {s for p in parts for bar in score["score"][p][start-1:end]
                       for ev in bar if ev.get("role") == role for s in ev["source_ids"]}
        if src and not represented:
            issue(errors if role == "lead" else warnings, "missing_source_layer", role=role)
        if role == "lead" and src:
            lost = [n["id"] for n in src if n["id"] not in represented]
            if lost:
                issue(warnings, "lead_candidates_not_used", source_ids=lost[:40], count=len(lost))
    relevant_drums = [d for d in evidence.get("drums", []) if lo <= seconds_to_tick(evidence, d["time"]) < hi]
    if relevant_drums and not any(lo <= ev["start"] < hi for ev in sounding_parts["VP"]):
        issue(warnings, "vp_absent_despite_source_drums")
    workload, workload_warnings = vocal_workload(score, sounding_parts, start, end)
    warnings.extend(workload_warnings)
    texture, texture_warnings = ensemble_texture(score, sounding_parts, start, end)
    warnings.extend(texture_warnings)
    reduction_audit = {}
    if reading:
        from .vocal_score import audit_reading
        try:
            audit = audit_reading(score, raw, start, end, whistle_min_confidence)
        except ValueError as error:
            issue(errors, "invalid_vocal_reading", detail=str(error))
        else:
            reduction_audit["phrase_reading"] = audit
            if score.get("pedal_lines"):
                from .registered_lines import audit_lines
                register_audit = audit_lines(score, evidence, start, end)
                audit["confirmed_register_bars"] = register_audit["confirmed_bars"]
                errors.extend(register_audit["errors"])
            for part, difference in audit["voice_mismatches"].items():
                if difference:
                    issue(errors,"accepted_vocal_reading_changed",part=part,count=difference)
            for layer, counts in audit["keyboard"].items():
                if counts["expected"] != counts["sounding"]:
                    issue(errors,"missing_keyboard_layer",layer=layer,**counts)
    if reduction:
        from .reduction import audit_foreground
        fidelity = audit_foreground(score, evidence, start, end, whistle_min_confidence)
        for part, row in fidelity["protected"].items():
            if row["missing"] or row["extra"]:
                issue(errors, "changed_recording_line", part=part, **row)
        if fidelity["theme_attacks"] != fidelity["theme_attacks_kept"]:
            issue(errors, "missing_recording_theme", expected=fidelity["theme_attacks"], kept=fidelity["theme_attacks_kept"])
        if any(n["role"] != "vp_source" for n in sounding_parts["VP"] if lo <= n["start"] < hi):
            issue(errors, "percussion_without_recorded_attack")
        reduction_audit["recording_reduction"] = fidelity
    review = summary(inspect_fidelity(score, evidence, start, end)) if not errors else None
    if review and review["uncertain_melody_attacks"]:
        issue(warnings, "uncertain_melody_attacks", count=review["uncertain_melody_attacks"],
              detail="inspect_fidelity lists source times, competing pitches and ambiguous attacks")
    harmonic_review=inspect_sonority(score,evidence,start,end,limit=1,sounding=sounding_parts) if not errors else None
    return {"passed": not errors, "errors": errors, "warnings": warnings, "musical_review": review,
            "workload": workload, "texture": texture, "human_listening_review": False,
            "sonority":sonority_summary(harmonic_review) if harmonic_review else None,
            "scope": [start, end], "score_digest": digest(score), **reduction_audit}
