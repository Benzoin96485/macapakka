"""Source-conditioned orchestration tools; the LLM chooses phrase roles and edits events."""
from copy import deepcopy
from itertools import groupby

from .music import (PARTS, RANGES, GRID, TPQ, DRUMS, note, seconds_to_tick, tick_to_seconds,
                    fill_rests, effective_evidence, contour_octave, singing_range)
from .figures import exposed_figures
from .phrasing import (UPPER, BarVoices, phrase_plan, motion_line, bass_span,
                      backing_voices, harmonic_support)


def source_spans(evidence):
    spans = []
    for n in evidence["notes"]:
        start = max(0, round(seconds_to_tick(evidence, n["start"]) / GRID) * GRID)
        end = round(seconds_to_tick(evidence, n["end"]) / GRID) * GRID
        spans.append((start, max(start + GRID, end), n))
    return spans


def whistle_register(notes, minimum_confidence=.8):
    """Choose a common octave across a flute phrase, including notes in adjacent bars."""
    flute = sorted((n for n in notes if n["instrument"] == "flute" and
                   n.get("instrument_confidence", 0) >= minimum_confidence), key=lambda n: n["start"])
    phrases = []
    for n in flute:
        if not phrases or n["start"] - phrases[-1][-1]["end"] > 2:
            phrases.append([])
        phrases[-1].append(n)
    pitches = {}
    lo, hi = RANGES["Whistle"]
    for phrase in phrases:
        anchored = any(n.get("register_basis") == "source duration" for n in phrase)
        if anchored or any(n.get("onset_basis") in {"paired wind ridge", "flute-specific separation"} for n in phrase):
            # A single out-of-range grace should not fold the surrounding contour.
            previous, parents = {}, []
            last_raw = None
            for n in phrase:
                raw = n["pitch"]
                choices = [p for p in range(lo,hi+1) if (p-raw)%12==0]
                costs, links = {}, {}
                for p in choices:
                    duration = n["end"] - n["start"]
                    weight = min(4., max(.35, duration/.25)) if anchored else .20
                    value = weight * abs(p-raw)
                    if previous:
                        def fee(q):
                            return previous[q] + .35*abs(p-q) + .85*min(17,abs(p-q-(raw-last_raw)))
                        q=min(previous,key=fee)
                        value+=fee(q)
                        links[p]=q
                    costs[p]=value
                parents.append(links)
                previous,last_raw=costs,raw
            p=min(previous,key=previous.get)
            for i in reversed(range(len(phrase))):
                pitches[phrase[i]["id"]]=p
                if i:
                    p=parents[i][p]
            continue
        shift = 12 * contour_octave([n["pitch"] for n in phrase], "Whistle")
        for n in phrase:
            p = n["pitch"] + shift
            while p > hi:
                p -= 12
            while p < lo:
                p += 12
            pitches[n["id"]] = p
    return pitches


def measured_groove(bar, groove, style):
    """Realize a recurring measured pattern. Articulations belong to one VP performer."""
    if style == "silent":
        return []
    hits = groove.get("hits", [])
    events = []
    for hit in hits:
        if style == "sparse" and hit.get("ornament"):
            continue
        length = hit.get("duration", GRID)
        offset = hit["offset"]
        if (type(offset) is not int or type(length) is not int or min(offset, length) < 0 or
                not length or offset % GRID or length % GRID or offset + length > bar["duration_ticks"]):
            raise ValueError("VP groove falls outside the bar or notation grid")
        syllable = hit["kind"]
        events.append(note(DRUMS[syllable], offset, length, "vp_editorial",
                           velocity=hit["velocity"], syllable=syllable))
    # This also detects two requested articulations at the same time.
    return [ev for ev in fill_rests(events, bar["duration_ticks"]) if ev["pitch"] is not None]


def events_from_cells(cells, connected=False, attack_ids=()):
    events, last = [], None
    for index, cell in enumerate(cells):
        same_gesture = cell is last
        if connected and cell and last and cell["role"] == last["role"] == "piano":
            new_motif_attack = any(s in attack_ids and s not in last["source_ids"] for s in cell["source_ids"])
            same_gesture |= (cell["pitch"] == last["pitch"] and not new_motif_attack and
                             not cell["syllable"] and not last["syllable"])
        if cell and last and cell["role"] == last["role"] == "harmonic_support":
            same_gesture |= cell["pitch"] == last["pitch"] and cell["syllable"] == last["syllable"]
        if events and same_gesture:
            ev = events[-1]
            ev["duration"] += GRID
            if cell and cell is not last:
                ev["source_ids"] = list(dict.fromkeys(ev["source_ids"] + cell["source_ids"]))
                ev["confidence"] = max(ev["confidence"], cell["confidence"])
        else:
            ev = dict(cell) if cell else note(None, 0, GRID, "rest")
            events.append(dict(ev, offset=index * GRID, duration=GRID))
        last = cell
    return events


def join_barline(score, right, plans, source_onsets, attack_ids=()):
    """Reconcile both halves of ties when either side of an existing draft is regenerated."""
    if not 1 <= right < len(score["bars"]):
        return
    same_section = score["bars"][right-1].get("section") == score["bars"][right].get("section")
    left_plan, right_plan = plans.get(str(right)), plans.get(str(right + 1))
    for part in PARTS:
        left, after = score["score"][part][right-1:right+1]
        if not left or not after:
            continue
        old_start = left[-1].pop("tie_start", False)
        old_stop = after[0].pop("tie_stop", False)
        a, b = left[-1], after[0]
        if a["pitch"] is None or a["pitch"] != b["pitch"] or part == "VP":
            continue
        shared_source = bool(set(a["source_ids"]).intersection(b["source_ids"]))
        downbeat = score["bars"][right]["start_tick"]
        if any(s in attack_ids and source_onsets.get(s)==downbeat and s not in a["source_ids"] for s in b["source_ids"]):
            continue
        new_attack = any(source_onsets.get(s) == downbeat for s in b["source_ids"] if s not in a["source_ids"])
        if new_attack:
            shared_source = False
        holding = False
        if same_section and left_plan and right_plan:
            if part == "Bass":
                holding = left_plan["bass"] == right_plan["bass"] == "anchor"
            elif part in UPPER:
                holding = (left_plan["roles"][part] == right_plan["roles"][part] == "support"
                           and a["role"] == b["role"] == "harmonic_support")
                if a["role"] == b["role"] == "piano" and not a["syllable"] and not b["syllable"]:
                    holding = (left_plan["articulation"] == right_plan["articulation"] == "connected"
                               and left_plan["roles"][part] == right_plan["roles"][part]
                               and left_plan.get("reason") == right_plan.get("reason"))
        if (not same_section and left_plan and right_plan and part in UPPER
                and left_plan.get("lead_relation") == right_plan.get("lead_relation") == "underlay"
                and a["role"] == b["role"] == "harmonic_support" and not new_attack):
            pcs = [set(h["candidates"][h["selected"]]["pcs"]) for h in score["harmonies"]
                   if h["start_tick"] <= downbeat <= h["end_tick"]]
            holding = bool(pcs) and all(a["pitch"] % 12 in chord for chord in pcs)
        if shared_source or holding or (old_start and old_stop):
            a["tie_start"] = b["tie_stop"] = True


def sparse_accents(hits, bar, density):
    """Keep source drum attacks on a few distinct pulses, leaving the remaining beats open."""
    unit = TPQ * 4 // bar["denominator"] // GRID
    if bar["denominator"] == 8 and bar["numerator"] > 3 and bar["numerator"] % 3 == 0:
        unit *= 3
    length = bar["duration_ticks"] // GRID
    pulses = (length + unit - 1) // unit
    winners = {}
    for i, (priority, drum) in hits.items():
        if length > 4 and i == length - 1:
            continue  # The breath reserved at the end cannot carry an accent.
        beat, offset = divmod(i, unit)
        rank = (priority + .4 * (1 - offset / unit), -offset)
        if beat not in winners or rank > winners[beat][0]:
            winners[beat] = (rank, i, drum)
    ordered = sorted(winners.items(), key=lambda pair: (pair[0] == 0, pair[1][0]), reverse=True)
    limit = max(1, round(pulses * density))
    return {i: (rank[0], d) for _, (rank, i, d) in ordered[:limit]}


def arrange_bars(score, evidence, start, end, texture="flow", backing=True,
                 vp_style="source", density=0.65, whistle_min_confidence=.8, phrase=None):
    if not 1 <= start <= end <= len(score["bars"]):
        raise ValueError("Invalid bar range")
    if texture not in ("flow", "sustain", "sparse") or vp_style not in ("source", "sparse", "drive", "fill", "silent"):
        raise ValueError("Unknown texture or VP style")
    if not 0.1 <= density <= 1:
        raise ValueError("density must be 0.1..1")
    explicit = phrase_plan(phrase) if phrase is not None else None
    if explicit:
        entry, release = explicit["entry_ticks"], explicit["release_ticks"]
        if (entry >= score["bars"][start-1]["duration_ticks"] or release >= score["bars"][end-1]["duration_ticks"]
                or (start == end and entry + release >= score["bars"][start-1]["duration_ticks"])):
            raise ValueError("Phrase entry and release must leave room to sing")
    evidence = effective_evidence(score, evidence)
    spans = source_spans(evidence)
    whistle_pitches = whistle_register(evidence["notes"], whistle_min_confidence)
    figures = exposed_figures(evidence)
    omitted_feature_notes = []
    structural_ids = {n["id"] for seq in figures.values() for n in seq}
    structural_ids.update(n["id"] for n in evidence["notes"] if n.get("phrase_feature"))
    # Choose a single provisional keyboard/guitar source for a connected phrase. Multiple
    # detections on one pulse contribute once, so bleed cannot win by duplicating onsets.
    strengths = {p:{} for p in ("piano","guitar")}
    lo = score["bars"][start-1]["start_tick"]
    hi = score["bars"][end-1]["start_tick"] + score["bars"][end-1]["duration_ticks"]
    for a,b,n in spans:
        if lo<=a<hi and n["source"] in strengths:
            pulse = a//(TPQ//2)
            bucket = strengths[n["source"]]
            bucket[pulse] = max(bucket.get(pulse,0),n["confidence"]*min(1,(b-a)/(TPQ//2)))
    line_source = max(strengths,key=lambda p:sum(strengths[p].values())*(1.12 if p=="piano" else 1))
    previous = {p: sum(RANGES[p]) // 2 for p in RANGES}
    for part in previous:
        # Re-enter near a comfortable register after a full bar off. An old low
        # note from the preceding phrase can otherwise force an octave jump.
        first = max(0, start-2) if part in UPPER else 0
        for bar_events in reversed(score["score"][part][first:start-1]):
            last = next((e for e in reversed(bar_events) if e["pitch"] is not None), None)
            if last:
                previous[part] = last["pitch"]
                break

    plans = score.setdefault("phrase_plans", {})
    for bi in range(start-1, end):
        bar = score["bars"][bi]
        base, dur = bar["start_tick"], bar["duration_ticks"]
        if explicit:
            plan = dict(explicit, entry_ticks=explicit["entry_ticks"] if bi+1 == start else 0,
                        release_ticks=explicit["release_ticks"] if bi+1 == end else 0)
        elif str(bi+1) in plans:
            plan = plans[str(bi+1)]
        elif bi and str(bi) in plans and bar.get("section") == score["bars"][bi-1].get("section"):
            plan = dict(plans[str(bi)], entry_ticks=0, release_ticks=0)
        else:
            plan = phrase_plan(None)
        if plan["articulation"]=="connected" and not plan.get("line_source") and all(strengths.values()):
            plan = dict(plan, line_source=line_source)
        plans[str(bi+1)] = plan
        cell_times = [tick_to_seconds(score, base + t) for t in range(0, dur+GRID, GRID)]
        voices = BarVoices(dur, previous, cell_times, plan.get("soprano_highlight",""))
        cells = voices.cells
        entry = plan.get("entry_ticks", 0) // GRID
        stop = (dur - plan["release_ticks"]) // GRID
        local = [(max(0, a-base)//GRID, min(dur, b-base)//GRID, n)
                 for a, b, n in spans if a < base+dur and b > base]
        local.sort(key=lambda row: (row[0], -row[2]["confidence"]))
        for a, b, n in local:
            if n["role"] == "lead":
                voices.transcription("Lead", a, b, n, "lead")
            elif n["instrument"] == "flute" and n.get("instrument_confidence", 0) >= whistle_min_confidence:
                voices.transcription("Whistle", a, b, dict(n, pitch=whistle_pitches[n["id"]]), "flute")

        chords = []
        for h in score["harmonies"]:
            a = max(0, h["start_tick"] - base) // GRID
            b = min(stop, (h["end_tick"] - base) // GRID)
            if a < b:
                chord = h["candidates"][h["selected"]]
                chords.append((a, b, chord))
        if (bi == 0 and dur < TPQ and evidence.get("performance_sections")
            and score["harmonies"][0]["end_tick"] > dur
            and not any(n["source"]=="bass" and n["confidence"]>=.6 for _,_,n in local)):
            chords = []
        if plan["bass"] == "anchor":
            for _, group in groupby(chords, key=lambda item: item[2]["bass_pc"]):
                spans_with_same_bass = list(group)
                a, _, chord = spans_with_same_bass[0]
                bass_span(voices, local, a, spans_with_same_bass[-1][1], chord, "anchor", density)
        else:
            groove = evidence.get("groove_bars", {}).get(str(bi+1))
            pulses = {h["offset"]//GRID for h in groove["hits"]} if groove is not None else None
            for a, b, chord in chords:
                bass_span(voices, local, a, b, chord, "source", density, pulses)
        supporting = [p for p in UPPER if plan["roles"][p] == "support"]
        upper_chords = [(max(entry, a), b, chord) for a, b, chord in chords if b > entry]
        owner = next((p for p in UPPER if plan["roles"][p] in ("line", "answer")), None)
        featured = [(a, b, n) for a, b, n in local if n.get("phrase_feature") in ("piano_theme", "vocalise")]
        pickup_singer = next((n["motif_singer"] for _, _, n in featured if n.get("pickup_into") and n.get("motif_singer")), None)
        figure = figures.get(bi+1,[]) if owner and plan["roles"][owner]=="line" else []
        if figure and not featured:
            by_id = {n["id"]:(a,b,n) for a,b,n in local}
            shift = contour_octave([e["pitch"] for e in figure],owner,voices.highlight)
            for e in figure:
                a,b,n = by_id[e["id"]]
                featured.append((a,b,dict(n,phrase_feature="piano_theme",phrase_octaves={owner:shift})))
        owner = owner or pickup_singer
        if owner and featured:
            low, high = singing_range(owner, voices.highlight)
            assigned = {n.get("phrase_octaves", {}).get(owner) for _, _, n in featured}
            shift = next(iter(assigned)) if len(assigned) == 1 else None
            if shift is None or any(not low <= n["pitch"] + 12 * shift <= high for _, _, n in featured):
                shift = contour_octave([n["pitch"] for _, _, n in featured], owner, voices.highlight)
            for i, (a, b, n) in enumerate(featured):
                a, b = max(entry, a), min(stop, b)
                if i+1<len(featured):
                    b = min(b,featured[i+1][0])
                if plan["roles"][owner] == "answer" and not n.get("pickup_into"):
                    b = next((i for i in range(a, b) if cells["Lead"][i]), b)
                if b <= a:
                    continue
                role = "vocal_backing" if n["phrase_feature"] == "vocalise" else "piano"
                performer = n.get("motif_singer", owner)
                if performer not in UPPER:
                    raise ValueError("An exposed sung motif needs an upper-voice assignment")
                low,high = singing_range(performer,voices.highlight)
                pitch = n.get("motif_written_pitch", n["pitch"] + shift * 12)
                if pitch % 12 != n["pitch"] % 12:
                    raise ValueError("A phrase handoff must preserve the source pitch class")
                if not low <= pitch <= high:
                    omitted_feature_notes.append(dict(bar=bi+1,part=performer,source_id=n["id"],
                                                      proposed_pitch=pitch,range=[low,high]))
                    continue
                voices.place(performer, a, b, pitch, role, [n], n.get("syllable", ""), velocity=74)
        if backing:
            owners = {source: (p, ev["pitch"]) for p in UPPER if bi
                      for ev in score["score"][p][bi-1][-1:] if ev["role"] == "vocal_backing"
                      for source in ev["source_ids"]}
            candidates = [row for row in local if not row[2].get("phrase_feature")] if owner and featured else local
            backing_voices(voices, candidates, supporting, entry, stop, upper_chords, owners,
                           plan["articulation"] == "connected")
        if owner and not featured:
            motion_line(voices, local, owner, stop, plan, texture, density)
        underlay = plan.get("lead_relation") == "underlay" and plan["articulation"] == "connected"
        for a, b, chord in upper_chords:
            held = supporting
            if (owner and not featured and underlay and plan["roles"][owner] == "line"
                    and any(cells["Lead"][a:b]) and not any(cells[owner][a:b])):
                held = [p for p in UPPER if p == owner or p in supporting]
            harmonic_support(voices, held, a, b, chord, texture, underlay=underlay)

        # Single performer VP: one articulation per cell, source-led density and fills.
        groove = evidence.get("groove_bars", {}).get(str(bi + 1))
        if groove is not None:
            for ev in measured_groove(bar, groove, vp_style):
                i = ev["offset"] // GRID
                cells["VP"][i:i+ev["duration"]//GRID] = [ev] * (ev["duration"]//GRID)
        elif vp_style != "silent":
            hits = {}
            for d in evidence.get("drums", []):
                tick = round(seconds_to_tick(evidence, d["time"])/GRID)*GRID-base
                if 0 <= tick < dur and d["strength"] >= 1-density:
                    if vp_style == "sparse" and d["kind"] not in ("K", "pf"):
                        continue
                    index = tick//GRID
                    priority = d["strength"] + (.2 if d["kind"] != "t" else 0)
                    if vp_style == "sparse":
                        preferred = "K" if index == 0 else "pf"
                        priority += .12 if d["kind"] == preferred else 0
                    if index not in hits or priority > hits[index][0]:
                        hits[index] = (priority, d)
            if vp_style == "sparse":
                hits = sparse_accents(hits, bar, density)
            for i, (_, d) in hits.items():
                cells["VP"][i] = note(DRUMS[d["kind"]], 0, GRID, "vp_source", [d["id"]],
                                      int(55+35*d["strength"]), d["kind"])
            if hits and vp_style in ("drive", "fill"):
                for i in range(2, len(cells["VP"])-1, 2):
                    if cells["VP"][i] is None:
                        cells["VP"][i] = note(42, 0, GRID, "vp_editorial", velocity=48, syllable="t")
                if vp_style == "fill" and bi == end-1 and len(cells["VP"]) >= 4:
                    for i, syllable in zip(range(len(cells["VP"])-4, len(cells["VP"])-1), ("dm", "ka", "pf")):
                        cells["VP"][i] = note(DRUMS[syllable], 0, GRID, "vp_editorial", velocity=70, syllable=syllable)
            # An audible release / inhalation before the next bar.
            if len(cells["VP"]) > 4:
                cells["VP"][-1] = None

        for p in PARTS:
            connected = p in UPPER and plan["articulation"] == "connected"
            score["score"][p][bi] = events_from_cells(cells[p], connected, structural_ids)
            if p in previous:
                last = next((v for v in reversed(cells[p]) if v), None)
                if last:
                    previous[p] = last["pitch"]
                elif p in UPPER:
                    previous[p] = sum(RANGES[p]) // 2
        if bi+1 not in score["arranged_bars"]:
            score["arranged_bars"].append(bi+1)
    source_onsets = {n["id"]: a for a, _, n in spans}
    for right in range(start-1, end+1):
        join_barline(score, right, plans, source_onsets, structural_ids)
    decision = dict(tool="arrange_bars", start=start, end=end, texture=texture,
                    backing=backing, vp_style=vp_style, density=density)
    if explicit:
        decision["phrase"] = explicit
    if omitted_feature_notes:
        decision["unvoiced_figure_notes"] = omitted_feature_notes
    score["decisions"].append(decision)
    return {"arranged": list(range(start, end+1)), "phrase_plans": {k: plans[k] for k in map(str, range(start, end+1))},
            "unvoiced_figure_notes": omitted_feature_notes}


def replace_events(score, part, bar, events, reason):
    if part not in PARTS or not 1 <= bar <= len(score["bars"]):
        raise ValueError("Invalid part or bar")
    if not reason.strip():
        raise ValueError("Every edit needs a musical reason")
    allowed = {"pitch", "offset", "duration", "role", "source_ids", "confidence", "velocity", "syllable", "tie_start", "tie_stop"}
    for ev in events:
        if set(ev)-allowed:
            raise ValueError("Unknown event fields")
        for k in ("offset", "duration"):
            if type(ev.get(k)) is not int or ev[k] % GRID or ev[k] < (GRID if k == "duration" else 0):
                raise ValueError("Times must be integer multiples of 120 ticks; duration must be positive")
        if ev.get("pitch") is not None and (type(ev["pitch"]) is not int or not 0 <= ev["pitch"] <= 127):
            raise ValueError("Invalid MIDI pitch")
        if not isinstance(ev.get("source_ids", []), list):
            raise ValueError("source_ids must be a list")
        ev.setdefault("velocity", 64)
        ev.setdefault("syllable", "")
        ev.setdefault("source_ids", [])
        ev.setdefault("confidence", .5)
        ev.setdefault("role", "editorial")
    score["score"][part][bar-1] = fill_rests(deepcopy(events), score["bars"][bar-1]["duration_ticks"])
    score["decisions"].append(dict(tool="replace_events", part=part, bar=bar, reason=reason))
    return {"part": part, "bar": bar, "events": len(events)}


def lengthen_breath_releases(score, minimum_seconds=.12):
    """Enlarge intended short bar-end breaths without deleting a source onset.

    At 126 BPM a sixteenth is 0.119 s, below the phrase validator's threshold.
    Only shorten an untied preceding note that retains at least one grid cell.
    """
    changes = []
    for part in ("Soprano", "Alto", "Tenor", "Bass"):
        for bar, events in zip(score["bars"], score["score"][part]):
            if len(events) < 2:
                continue
            prev, rest = events[-2:]
            if rest["pitch"] is not None or prev["pitch"] is None or prev.get("tie_start"):
                continue
            end = bar["start_tick"] + bar["duration_ticks"]
            release = tick_to_seconds(score, end) - tick_to_seconds(score, end-rest["duration"])
            if release >= minimum_seconds:
                continue
            old = rest["duration"]
            while release < minimum_seconds and prev["duration"] >= 2*GRID:
                prev["duration"] -= GRID
                rest["offset"] -= GRID
                rest["duration"] += GRID
                release = tick_to_seconds(score, end) - tick_to_seconds(score, end-rest["duration"])
            if rest["duration"] != old:
                changes.append(dict(part=part, bar=bar["number"], old_ticks=old,
                                    new_ticks=rest["duration"], seconds=round(release, 4)))
    if changes:
        score["decisions"].append(dict(tool="lengthen_breath_releases", changes=changes,
                                      reason="Make existing breath releases meet the phrase threshold; retain every onset."))
    return changes
