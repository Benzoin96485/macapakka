"""Deterministic MusicXML/MIDI from the same canonical score, plus export audits."""
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET

from .music import PARTS, DRUMS, TPQ, GRID, sound_events
from .storage import command, sha256, worker_env, write_json, digest

TYPES = {1920: ("whole", 0), 1440: ("half", 1), 960: ("half", 0),
         720: ("quarter", 1), 480: ("quarter", 0), 360: ("eighth", 1),
         240: ("eighth", 0), 120: ("16th", 0)}
SPELLINGS = (("C", 0), ("D", -1), ("D", 0), ("E", -1), ("E", 0), ("F", 0),
             ("G", -1), ("G", 0), ("A", -1), ("A", 0), ("B", -1), ("B", 0))
NATURAL_PCS = dict(C=0,D=2,E=4,F=5,G=7,A=9,B=11)


def written_pitch(midi_pitch, fifths, chord, mode=None):
    pc = midi_pitch % 12
    step, alter = SPELLINGS[pc]
    if fifths is not None:
        root = re.match(r"^([A-G])([#b]?)", chord["symbol"]) if chord else None
        desired = None
        if root and pc in chord["pcs"]:
            letter, sign = root.groups()
            distance = (pc-NATURAL_PCS[letter]-sign.count("#")+sign.count("b"))%12
            degree = {0:0, 2:1, 3:2, 4:2, 5:3, 6:4, 7:4, 8:4 if "aug" in chord["symbol"] else 5,
                      9:5, 10:6, 11:6}.get(distance)
            if degree is not None:
                desired = "CDEFGAB"[("CDEFGAB".index(letter)+degree)%7]
        signature = ("FCGDAEB" if fifths>0 else "BEADGCF")[:abs(fifths)]
        if desired is None and mode == "minor" and pc == (8+7*fifths)%12:
            # The sharpened seventh of G minor is F-sharp, including over a D suspension.
            tonic_letter = (5+4*fifths)%7
            desired = "CDEFGAB"[(tonic_letter-1)%7]
        choices = [(s,n) for s,nat in NATURAL_PCS.items() for n in (-1,0,1) if (nat+n)%12 == pc]
        def rank(value):
            s,n = value
            key_alter = (1 if fifths>0 else -1) if s in signature else 0
            return (desired is not None and s != desired, abs(n-key_alter), abs(n), n>0 if fifths<=0 else n<0)
        step,alter = min(choices,key=rank)
    return step, alter, (midi_pitch-NATURAL_PCS[step]-alter)//12-1


def fragments(ev):
    """Split durations into notatable beat-aware pieces; ties preserve sounding notes."""
    pos, left = ev["offset"], ev["duration"]
    if ev.get("triplet"):
        return [(pos, left)]
    out = []
    while left:
        boundary = TPQ-pos % TPQ
        maximum = left if pos % TPQ == 0 else min(left, boundary)
        d = max(k for k in TYPES if k <= maximum)
        out.append((pos, d))
        pos += d
        left -= d
    return out


def sixteenth_symbols(events):
    """Count what a singer sees, including rests and the short ends of tied longer notes."""
    from collections import Counter

    counts = Counter()
    for ev in events:
        pieces = fragments(ev)
        if ev["pitch"] is None:
            kind = "rest"
        elif len(pieces) > 1 or ev.get("tie_start") or ev.get("tie_stop"):
            kind = "tied"
        else:
            kind = "note"
        counts[kind] += sum(duration == GRID for _, duration in pieces)
    return +counts


def elem(parent, tag, text=None, **attrs):
    e = ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})
    if text is not None:
        e.text = str(text)
    return e


def tempo_events(score):
    from .music import playback_timing
    anchors = playback_timing(score)["anchors"]
    return [(a["tick"], max(1, min(0xffffff, round((b["seconds"]-a["seconds"])*1e6*TPQ/(b["tick"]-a["tick"])))))
            for a, b in zip(anchors, anchors[1:])]


def rehearsal_cues(score):
    cues = list(score.get("performance_directions", []))
    if not score.get("composition_format"):
        return cues
    labels = {"gather":"Poco accel.", "arch":"Poco mosso, poi rit.", "linger":"Poco rit.", "steady":"A tempo"}
    last_free = False
    last_rubato = False
    for first, scene in sorted(score["section_directions"].items(),key=lambda pair:int(pair[0])):
        free = scene["mode"] == "free"
        rubato = scene["mode"] == "rubato"
        if rubato != last_rubato or free or last_free:
            text = ("Rubato · seguire il gesto" if rubato else "A tempo") if rubato != last_rubato else labels.get(scene["pace"], "A tempo")
            cues.append({"tick":score["bars"][int(first)-1]["start_tick"], "text":text})
        last_free = free
        last_rubato = rubato
    return cues


def musicxml(score, path, selected=PARTS):
    root = ET.Element("score-partwise", version="4.0")
    elem(elem(root, "work"), "work-title", score["title"])
    identification = elem(root, "identification")
    elem(identification, "creator", "Vibacappella agent · rehearsal draft", type="arranger")
    elem(elem(identification, "encoding"), "software", "vibacappella-agent 0.1")
    if score.get("expression") and len(selected) >= 6:
        # Leave space for lyrics and wedges across two choir systems on a printed page.
        scaling = elem(elem(root, "defaults"), "scaling")
        elem(scaling, "millimeters", 6.35)
        elem(scaling, "tenths", 40)
    part_list = elem(root, "part-list")
    for p in selected:
        pid = "P"+str(PARTS.index(p)+1)
        sp = elem(part_list, "score-part", id=pid)
        elem(sp, "part-name", p)
        elem(sp, "part-abbreviation", p[:2]+".")
        channel, program = playback_assignment(p)
        presets = sorted(set(DRUMS.values())) if p == "VP" else [None]
        for drum in presets:
            iid = pid+"I"+str(drum or 1)
            si = elem(sp, "score-instrument", id=iid)
            elem(si, "instrument-name", "Vocal percussion" if drum else "Flute" if p == "Whistle" else "Grand Piano")
            if p not in ("VP", "Whistle"):
                elem(si, "instrument-sound", "keyboard.piano.grand")
            mi = elem(sp, "midi-instrument", id=iid)
            elem(mi, "midi-channel", channel + 1)
            elem(mi, "midi-program", program + 1)
            if drum:
                elem(mi, "midi-unpitched", drum+1)
    marks = {m["bar"]:m for m in score.get("rehearsal_marks",[])}
    tempos = tempo_events(score)
    from .ensemble_expression import directions, print_measure
    cues = rehearsal_cues(score)
    tempo_labels = {m["tick"]: m["bpm"] for m in score.get("printed_tempo_marks", [])}
    for part in selected:
        pid = "P"+str(PARTS.index(part)+1)
        part_node = elem(root, "part", id=pid)
        fifths = mode = meter = last_written = None
        expression = directions(score.get("expression", {}).get(part, []))
        harmony_index = 0
        for bi, bar in enumerate(score["bars"]):
            measure = elem(part_node, "measure", number=bar.get("display_number", bi+1),
                           implicit="yes" if bar["duration_ticks"] != bar["numerator"]*TPQ*4/bar["denominator"] else "no")
            mark = marks.get(bi+1)
            key_change = mark and "fifths" in mark and (mark["fifths"],mark.get("mode","major")) != (fifths,mode)
            time = bar["numerator"],bar["denominator"]
            if bi == 0 or key_change or time != meter:
                attrs = elem(measure, "attributes")
                if bi == 0:
                    elem(attrs, "divisions", TPQ)
                if key_change:
                    fifths,mode = mark["fifths"],mark.get("mode","major")
                    if part != "VP":
                        key = elem(attrs,"key")
                        elem(key,"fifths",fifths)
                        elem(key,"mode",mode)
                if time != meter:
                    tm = elem(attrs, "time")
                    elem(tm, "beats", bar["numerator"])
                    elem(tm, "beat-type", bar["denominator"])
                    meter = time
            if bi == 0:
                clef = elem(attrs, "clef")
                elem(clef, "sign", "percussion" if part == "VP" else "F" if part == "Bass" else "G")
                if part != "VP":
                    elem(clef, "line", 4 if part == "Bass" else 2)
                if part == "Tenor":
                    elem(clef, "clef-octave-change", -1)
            base, end = bar["start_tick"], bar["start_tick"]+bar["duration_ticks"]
            if mark and part == selected[0] and (mark.get("letter") or mark.get("text")):
                d = elem(measure,"direction",placement="above")
                if mark.get("letter"):
                    elem(elem(d,"direction-type"),"rehearsal",mark["letter"])
                if mark.get("text"):
                    elem(elem(d,"direction-type"),"words",mark["text"],font_weight="bold")
            if not expression and mark and mark.get("dynamic") and any(n["pitch"] is not None for n in score["score"][part][bi]):
                dynamics = elem(elem(elem(measure,"direction",placement="below"),"direction-type"),"dynamics")
                elem(dynamics,mark["dynamic"])
            if part == selected[0]:
                for cue in cues:
                    if base <= cue["tick"] < end:
                        d = elem(measure, "direction", placement="above")
                        elem(elem(d, "direction-type"), "words", cue["text"], font_style="italic")
                        if cue["tick"] != base:
                            elem(d, "offset", cue["tick"] - base)
                tempo_cursor = 0
                for tick, us in tempos:
                    if base <= tick < end:
                        if score.get("metrical_notation") and tick - base > tempo_cursor:
                            # MuseScore reads the playback tempo from the score cursor.
                            # An offset on a direction alone can discard interior tempo changes.
                            elem(elem(measure, "forward"), "duration", tick-base-tempo_cursor)
                            tempo_cursor = tick-base
                        d = elem(measure, "direction", placement="above")
                        if "printed_tempo_marks" in score:
                            label = tempo_labels.get(tick)
                        else:
                            show = tick == base and (not marks or bi == 0 or mark or bi+1 in score.get("printed_tempos",[]))
                            label = round(60e6/us, 2) if show else None
                        if label is not None:
                            m = elem(elem(d, "direction-type"), "metronome")
                            elem(m, "beat-unit", "quarter")
                            elem(m, "per-minute", label)
                        else:
                            elem(elem(d, "direction-type"), "words", "", print_object="no")
                        if not score.get("metrical_notation"):
                            elem(d, "offset", tick-base, sound="yes")
                        elem(d, "sound", tempo=60e6/us)
                if tempo_cursor:
                    elem(elem(measure, "backup"), "duration", tempo_cursor)
                for h in score["harmonies"]:
                    if base <= h["start_tick"] < end:
                        d = elem(measure, "direction", placement="above")
                        elem(elem(d, "direction-type"), "words", h["candidates"][h["selected"]]["symbol"], font_weight="bold")
                        elem(d, "offset", h["start_tick"]-base)
            if expression:
                print_measure(elem, measure, expression, base, end, bi == len(score["bars"]) - 1)
            for ev in score["score"][part][bi]:
                frags = fragments(ev)
                while (harmony_index+1 < len(score["harmonies"]) and
                       score["harmonies"][harmony_index]["end_tick"] <= base+ev["offset"]):
                    harmony_index += 1
                if ev["pitch"] is not None and part != "VP" and not (ev.get("tie_stop") and last_written):
                    h = score["harmonies"][harmony_index] if score["harmonies"] else None
                    chord = h["candidates"][h["selected"]] if h else None
                    if chord and ev["pitch"]%12 not in chord["pcs"] and harmony_index+1 < len(score["harmonies"]):
                        following = score["harmonies"][harmony_index+1]
                        if following["start_tick"] < base+ev["offset"]+ev["duration"]:
                            chord = following["candidates"][following["selected"]]
                    last_written = written_pitch(ev["pitch"], fifths, chord, mode)
                for fi, (pos, duration) in enumerate(frags):
                    n = elem(measure, "note")
                    p = ev["pitch"]
                    if p is None:
                        elem(n, "rest")
                    elif part == "VP":
                        unpitched = elem(n, "unpitched")
                        elem(unpitched, "display-step", "C")
                        elem(unpitched, "display-octave", 5)
                    else:
                        pitch = elem(n, "pitch")
                        step, alter, octave = last_written
                        elem(pitch, "step", step)
                        if alter:
                            elem(pitch, "alter", alter)
                        elem(pitch, "octave", octave)
                    elem(n, "duration", duration)
                    stop = p is not None and (ev.get("tie_stop") or fi > 0)
                    start = p is not None and (ev.get("tie_start") or fi < len(frags)-1)
                    for is_tie, t in ((stop, "stop"), (start, "start")):
                        if is_tie:
                            elem(n, "tie", type=t)
                    if p is not None and part == "VP":
                        elem(n, "instrument", id=pid+"I"+str(p))
                    ty, dots = TYPES[duration * 3 // 2 if ev.get("triplet") else duration]
                    elem(n, "type", ty)
                    if dots:
                        elem(n, "dot")
                    if ev.get("triplet"):
                        ratio = elem(n, "time-modification")
                        elem(ratio, "actual-notes", 3)
                        elem(ratio, "normal-notes", 2)
                    if p is not None and part == "VP":
                        elem(n, "notehead", "x")
                    if stop or start or ev.get("triplet") in (1, 3):
                        notation = elem(n, "notations")
                        for is_tie, t in ((stop, "stop"), (start, "start")):
                            if is_tie:
                                elem(notation, "tied", type=t)
                        if ev.get("triplet") in (1, 3):
                            elem(notation, "tuplet", type="start" if ev["triplet"] == 1 else "stop")
                    if p is not None and ev.get("syllable") and fi == 0 and not ev.get("tie_stop"):
                        elem(elem(n, "lyric"), "text", ev["syllable"])
            if bi == len(score["bars"])-1:
                elem(elem(measure, "barline", location="right"), "bar-style", "light-heavy")
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def vlq(n):
    if n < 0:
        raise ValueError("Negative MIDI delta")
    out = [n & 127]
    while n := n >> 7:
        out.insert(0, (n & 127)|128)
    return bytes(out)


def midi(score, path, selected=PARTS):
    end_tick = score["bars"][-1]["start_tick"]+score["bars"][-1]["duration_ticks"]
    events = [(tick, 0, b"\xff\x51\x03"+us.to_bytes(3, "big")) for tick, us in tempo_events(score)]
    for b in score["bars"]:
        denom = b["denominator"].bit_length()-1
        events.append((b["start_tick"], 1, bytes([255, 88, 4, b["numerator"], denom, 24, 8])))
    tracks = [events]
    for p in selected:
        channel, program = playback_assignment(p)
        data = [(0, -2, b"\xff\x03"+vlq(len(p))+p.encode()),
                (0, -1, bytes([0xc0|channel, program]))]
        from .ensemble_expression import control_points
        for tick, value in control_points(score.get("expression", {}).get(p, [])):
            data.append((tick, 1, bytes([0xb0 | channel, 11, value])))
        for ev in sound_events(score, p):
            data += [(ev["start"], 2, bytes([0x90|channel, ev["pitch"], ev["velocity"]])),
                     (ev["end"], 0, bytes([0x80|channel, ev["pitch"], 0]))]
        tracks.append(data)
    raw = b"MThd"+struct.pack(">IHHH", 6, 1, len(tracks), TPQ)
    for track in tracks:
        data, prev = b"", 0
        for tick, _, event in sorted(track, key=lambda x: x[:2]):
            data += vlq(tick-prev)+event
            prev = tick
        data += vlq(end_tick-prev)+b"\xff\x2f\x00"
        raw += b"MTrk"+struct.pack(">I", len(data))+data
    Path(path).write_bytes(raw)


def playback_assignment(part):
    return (9 if part == "VP" else PARTS.index(part), 73 if part == "Whistle" else 0)


def read_midi(path):
    raw = Path(path).read_bytes()
    if raw[:4] != b"MThd":
        raise ValueError("Not MIDI")
    pos, tracks, tempos = 14, [], []
    def variable(data, i):
        value = 0
        while True:
            b = data[i]; i += 1; value = (value << 7)+(b & 127)
            if not b & 128:
                return value, i
    while pos < len(raw):
        length = int.from_bytes(raw[pos+4:pos+8], "big")
        data = raw[pos+8:pos+8+length]; pos += length+8
        i, tick, running, notes, active = 0, 0, None, [], {}
        programs, channels, name = [], set(), None
        while i < len(data):
            delta, i = variable(data, i); tick += delta
            status = data[i]
            if status & 128:
                i += 1; running = status
            else:
                status = running
            if status == 255:
                kind = data[i]; i += 1
                size, i = variable(data, i)
                content = data[i:i+size]; i += size
                if kind == 81:
                    tempos.append((tick, int.from_bytes(content, "big")))
                elif kind == 3:
                    name = content.decode("utf-8", errors="replace")
                continue
            size = 1 if status & 240 in (192, 208) else 2
            values = data[i:i+size]; i += size
            if status & 240 == 144 and values[1]:
                active[(status & 15, values[0])] = tick
                channels.add(status & 15)
            elif status & 240 == 192:
                programs.append((tick,status & 15,values[0]))
            elif status & 240 == 128 or (status & 240 == 144 and values[1] == 0):
                key = (status & 15, values[0])
                notes.append((active.pop(key), tick, key[1]))
        if active:
            raise ValueError("Hanging MIDI note")
        tracks.append({"notes": sorted(notes), "end_tick": tick, "name":name,
                       "program_changes":programs, "note_channels":sorted(channels)})
    return tracks, tempos


def playback_inventory(path):
    tracks,_=read_midi(path)
    return {"midi_sha256":sha256(path),"channel_numbering":"0-15","program_numbering":"0-127",
            "tracks":[{k:t[k] for k in ("name","program_changes","note_channels")} for t in tracks[1:]]}


def audit_notation(score, xml_path, midi_path, selected=PARTS):
    root = ET.parse(xml_path).getroot()
    errors = []
    definitions = {item.get("id"): item for item in root.findall("part-list/score-part")}
    for p, node in zip(selected, root.findall("part")):
        if p not in ("VP", "Whistle"):
            instrument = definitions.get(node.get("id"))
            if (instrument is None or instrument.findtext("midi-instrument/midi-program") != "1"
                    or instrument.findtext("score-instrument/instrument-name") != "Grand Piano"
                    or instrument.findtext("score-instrument/instrument-sound") not in (None, "keyboard.piano.grand")):
                errors.append(f"MusicXML vocal rehearsal instrument differs: {p}")
        attacks, open_tie = [], False
        measures = node.findall("measure")
        if len(measures) != len(score["bars"]):
            errors.append(f"MusicXML measure count differs: {p}")
        for bi, (bar, measure) in enumerate(zip(score["bars"], measures)):
            actual = []
            tick = bar["start_tick"]
            expected_groups = [(e["offset"], e["duration"], e["triplet"]) for e in score["score"][p][bi] if "triplet" in e]
            written_groups = []
            for n in measure.findall("note"):
                if n.find("rest") is not None:
                    pitch = None
                elif n.find("unpitched") is not None:
                    pitch = int(n.find("instrument").get("id").split("I")[-1])
                else:
                    q = n.find("pitch")
                    pitch = (int(q.findtext("octave"))+1)*12+{"C":0,"D":2,"E":4,"F":5,"G":7,"A":9,"B":11}[q.findtext("step")]+int(q.findtext("alter", "0"))
                duration = int(n.findtext("duration"))
                if n.find("time-modification") is not None:
                    mark = n.find("notations/tuplet")
                    position = 2 if mark is None else {"start": 1, "stop": 3}.get(mark.get("type"), 0)
                    if (n.findtext("time-modification/actual-notes") != "3" or n.findtext("time-modification/normal-notes") != "2"
                            or n.findtext("type") != TYPES.get(duration * 3 // 2, (None,))[0]):
                        errors.append(f"MusicXML tuplet ratio differs: {p} bar {bi+1}")
                    written_groups.append((tick - bar["start_tick"], duration, position))
                ties = {t.get("type") for t in n.findall("tie")}
                drawn = {t.get("type") for t in n.findall("./notations/tied")}
                stop = "stop" in ties
                continues = stop and bool(attacks) and attacks[-1][1:] == (tick, pitch)
                if ties != drawn or open_tie != stop or (stop and not continues) or (ties and pitch is None):
                    errors.append(f"MusicXML ties differ: {p} at tick {tick}")
                if pitch is not None:
                    if continues:
                        attacks[-1] = (attacks[-1][0], tick + duration, pitch)
                    else:
                        attacks.append((tick, tick + duration, pitch))
                open_tie = "start" in ties
                actual += [pitch]*(duration//GRID)
                tick += duration
            expected = [ev["pitch"] for ev in score["score"][p][bi] for _ in range(ev["duration"]//GRID)]
            if written_groups != expected_groups:
                errors.append(f"MusicXML tuplet brackets differ: {p} bar {bi+1}")
            if actual != expected:
                errors.append(f"MusicXML differs: {p} bar {bi+1}")
        expected_attacks = [(ev["start"], ev["end"], ev["pitch"]) for ev in sound_events(score, p)]
        if open_tie or attacks != expected_attacks:
            errors.append(f"MusicXML sounding attacks differ: {p}")
    tracks, tempos = read_midi(midi_path)
    if tempos != tempo_events(score):
        errors.append("MIDI tempo map differs")
    for p, track in zip(selected, tracks[1:]):
        channel,program = playback_assignment(p)
        if (track["name"]!=p or track["program_changes"]!=[(0,channel,program)] or
                any(c!=channel for c in track["note_channels"])):
            errors.append(f"MIDI rehearsal instrument or channel differs: {p}")
        expected = sorted((e["start"], e["end"], e["pitch"]) for e in sound_events(score, p))
        if expected != track["notes"]:
            errors.append(f"MIDI differs: {p}")
    if len(root.findall("part")) != len(selected) or len(tracks) != len(selected)+1:
        errors.append("Exported part count differs")
    return errors


def export_bundle(store, cfg):
    score = store.read("score.json")
    report = store.read("validation.json")
    if not report["passed"]:
        raise ValueError("Cannot export a score with validation errors")
    if report.get("score_digest") != digest(score) or report.get("scope") != [1, len(score["bars"])]:
        raise ValueError("Validation is stale or covers only part of the score; validate this exact score before exporting")
    generation = None
    lead_review = None
    evidence = store.read("evidence.json")
    if evidence.get("performance_sections"):
        generation = store.read("generation.json") if store.path("generation.json").is_file() else {}
        if generation.get("score_digest") != digest(score) or generation.get("evidence_digest") != digest(evidence):
            raise ValueError("This score has diverged from the recording generator. Regenerate from the recording before exporting.")
        from .recording_arranger import realize
        arrangement = cfg["arrangement"]
        replay = realize(evidence, generation["section_plan"], arrangement["title"], arrangement["max_phrase_seconds"])
        if score.get("listening_mix") == "sustained_voices" and "ensemble_phrasing" in evidence:
            # Match the original receipt, including its obsolete playback-only metadata.
            replay["listening_mix"] = score["listening_mix"]
        if digest(replay) != generation["score_digest"]:
            raise ValueError("The saved score could not be reproduced from its recording and section plan. Regenerate before exporting.")
        if "lead_review_digest" in generation:
            from .lead_review_report import frozen_review
            lead_review = frozen_review(store, generation, evidence, score)
        store.log("recording_replay", passed=True, score_digest=generation["score_digest"])
    name = f"exports/revision-{score['revision']:05d}"
    base_name, attempt = name, 1
    while store.path(name).exists():
        attempt += 1
        name = f"{base_name}-render-{attempt:03d}"
    root = store.path(name)
    root.mkdir(parents=True, exist_ok=True)
    for folder in ("scores", "midi", "audio", "logs"):
        (root/folder).mkdir(exist_ok=True)
    write_json(root/"score.json", score)
    if generation:
        write_json(root/"generation.json", generation)
        if "phrase_review_digest" in generation:
            review = store.read("agent/phrase-score/readback.json")
            if digest(review) != generation["phrase_review_digest"]:
                raise ValueError("The phrase readback differs from the frozen arrangement")
            if "harmony_review" in review:
                harmony_review = store.read("agent/phrase-score/harmony-review.json")
                if digest(harmony_review) != review["harmony_review"]:
                    raise ValueError("The pre-voicing harmonic review differs from the frozen arrangement")
                write_json(root/"harmony-review.json", harmony_review)
            if "gesture_review" in review:
                from .gesture_review import verify_review
                gestures = verify_review(store, score, review)
                write_json(root/"gesture-review.json", gestures)
                if gestures["verification"].get("passage_writing"):
                    write_json(root/"passage-writing.json", store.read("agent/phrase-score/passage-writing.json"))
            write_json(root/"phrase-readback.json", review)
            write_json(root/"arrangement-spec.json", generation["section_plan"])
        if "auditions_digest" in generation:
            auditions = store.read("agent/reduction/auditions.json")
            if digest(auditions) != generation["auditions_digest"]:
                raise ValueError("The saved auditions differ from the performances used in selection")
            write_json(root/"phrase-auditions.json", auditions)
            write_json(root/"arrangement-spec.json", generation["section_plan"])
    errors = []
    for label, parts in [("Full_Score", PARTS)]+[(p, [p]) for p in PARTS]:
        xp, mp = root/"scores"/(label+".musicxml"), root/"midi"/(label+".mid")
        musicxml(score, xp, parts)
        midi(score, mp, parts)
        errors += audit_notation(score, xp, mp, parts)
    if errors:
        raise RuntimeError("Export round-trip failed: "+"; ".join(errors))
    write_json(root/"playback.json",playback_inventory(root/"midi/Full_Score.mid"))
    store.log("notation_audit", passed=True, files=16)
    command([cfg["render"]["python"], "-m", "vibacappella.render", str(store.root), name],
            store.path("logs/render.log"), cfg["render"]["timeout_seconds"], worker_env(), [cfg["llm"]["api_key_env"]])
    from .report import create_report
    create_report(store, root, lead_review=lead_review)
    files = {str(p.relative_to(root)): sha256(p) for p in sorted(root.rglob("*")) if p.is_file() and p.name != "manifest.json"}
    write_json(root/"manifest.json", {"files": files, "score_revision": score["revision"],
               "input_sha256": score["source_sha256"], "status": "exported_draft_needs_review"})
    return name
