"""Recording-aligned melodic sources for the full EYKM phrase arrangement."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import numpy as np

from vibacappella.music import GRID, TPQ, check_evidence, seconds_to_tick, tick_to_seconds
from vibacappella.storage import sha256

NATURAL = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
SOLO_SECTIONS = ((10, 43), (60, 97), (130, 137), (146, 185))

# The solo staff omits underlay in these verses. Align the local project's words
# to its attacks, counting a melisma as part of the previous syllable.
WORDS = {
    14: "Ga- ther- ing the", 15: "ro- ses we", 16: "sang for the _", 17: "hope Your ve- ry",
    18: "voice is in my", 19: "heart- beat", 20: "sweet- er than my", 21: "dream",
    22: "We were there _ in", 23: "ev- er- last- ing", 24: "_ bloom",
    146: "Eve- ry time you", 147: "kissed me my", 148: "heart was in such", 149: "pain",
    150: "Ga- ther- ing the", 151: "ro- ses we", 152: "sang of the _", 153: "grief Your ve- ry",
    154: "voice is in my", 155: "heart- beat", 156: "sweet- er than des-", 157: "pair",
    158: "We were there _ in", 159: "ev- er- last- ing", 160: "_ bloom",
    162: "Un- der- neath the", 163: "stars", 164: "sha- ded by the", 165: "flow- ers",
    166: "Kiss me in the", 167: "sum- mer day", 168: "gloom my _ _", 169: "love",
    170: "You are all my", 171: "plea- sure my", 172: "hope and my _", 173: "song",
    174: "I will _ be", 175: "here dream- ing", 176: "in the _", 177: "past",
    178: "Un- til you", 179: "come", 180: "Un- til we", 181: "close our _", 182: "eyes",
}


def pitches_from_score(path, evidence):
    document = ET.parse(path)
    staff_id = next(p.get("id") for p in document.findall("./part-list/score-part")
                    if "独唱" in p.findtext("part-name", ""))
    staff = document.find(f"./part[@id='{staff_id}']")
    out, tied, divisions, interrupted = [], None, 0, []
    for m in staff.findall("measure"):
        number = int(m.get("number"))
        bar = number - 1
        divisions = int(m.findtext("attributes/divisions", divisions))
        if not any(a <= bar <= b for a, b in SOLO_SECTIONS):
            continue
        start = evidence["bars"][bar-1]["start_tick"]
        end = start + evidence["bars"][bar-1]["duration_ticks"]
        pos, attacks = start, []
        for i, n in enumerate(m.findall("note")):
            dur, remainder = divmod(int(n.findtext("duration"))*TPQ, divisions)
            if remainder or dur % GRID or n.find("chord") is not None:
                raise ValueError(f"Expected a grid-aligned monophonic solo at human bar {number}")
            a, pos = pos, pos + dur
            if n.find("rest") is not None:
                if tied:
                    raise ValueError(f"Rest interrupts a tie at human bar {number}")
                continue
            q = n.find("pitch")
            pitch = (int(q.findtext("octave"))+1)*12 + NATURAL[q.findtext("step")] + int(q.findtext("alter", "0"))
            kinds = {t.get("type") for t in n.findall("tie")}
            text = n.findtext("lyric/text", "")
            if text and n.findtext("lyric/syllabic") in ("begin", "middle"):
                text += "-"
            continuation = "stop" in kinds and tied and tied["pitch"] == pitch and tied["stop"] == a and not text
            if continuation:
                event = tied
                event["stop"] = pos
            else:
                if tied or "stop" in kinds:
                    # Reference m.83 ties D across an intervening E-flat ornament.
                    # Both sides of the ornament need a sounding attack.
                    interrupted.append(dict(measure=number, note=i, tick=a, pitch=pitch))
                event = dict(id=f"solo-ref:{number}:{i}", tick=a, stop=pos, pitch=pitch, bar=bar,
                             source="lead", role="lead", instrument="lead", syllable=text,
                             confidence=.85, attribution="aligned_user_solo_staff")
                attacks.append(event)
                out.append(event)
            tied = event if "start" in kinds else None
        if pos != end:
            raise ValueError(f"Different meter in solo measure {number}")
        if bar in WORDS:
            syllables = WORDS[bar].split()
            if len(syllables) != len(attacks) or any(n["syllable"] for n in attacks):
                raise ValueError(f"Check the solo underlay at arrangement bar {bar}")
            for note, word in zip(attacks, syllables):
                note["syllable"] = "" if word == "_" else word
                note["underlay"] = "local_lyric_alignment"
    return out, staff_id, interrupted


def recording_releases(notes, evidence, f0_path):
    with np.load(f0_path) as f:
        times, energy = (f[k].ravel() for k in ("t", "rms"))
    def at(tick):
        return tick_to_seconds(evidence, tick)
    def level(a, b):
        i, j = np.searchsorted(times, [at(a), at(b)])
        return float(np.quantile(energy[i:j], .75)) if j > i else 0.
    edits = []
    for n in notes:
        a, end, bar = n["tick"], n["stop"], n["bar"]
        changed = end
        if bar == 40 and n["syllable"].lower() == "dawn":
            # The recording carries F4 across the next two printed rests.
            changed = evidence["bars"][42]["start_tick"] + TPQ
        elif bar == 91 and n["syllable"].lower() == "woe":
            changed = evidence["bars"][90]["start_tick"] + 2*TPQ
        elif not 89 <= bar <= 96 and end-a >= 3*TPQ//2:
            threshold = max(.012, min(.032, .15*level(a, min(a+TPQ, end))))
            while changed-2*GRID >= a and level(changed-GRID, changed) < threshold:
                changed -= GRID
            if end-changed < 2*GRID:
                changed = end
        if changed != end:
            n["stop"] = changed
            edits.append(dict(id=n["id"], bar=bar, reference_end=end, singing_end=changed))
    return edits


def transcribed_contour(path, evidence, spans, source, role, octave, featured):
    """Read the original melody transcription. Its 12 units per measure are sixteenths."""
    out, tied = [], None
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, content = line.split(":", 1)
        bar = int(key)-3
        if not any(a <= bar <= b for a, b in spans):
            continue
        start = evidence["bars"][bar-1]["start_tick"]
        pos = start
        for i, tok in enumerate(content.split()):
            pattern, value = tok.split(":")
            dur = int(value.rstrip("~")) * GRID
            a, pos = pos, pos+dur
            if pattern == "r":
                if tied:
                    raise ValueError(f"Rest in a tied source in {path.name} bar {bar}")
                continue
            step, alter, register = re.fullmatch(r"([A-G])([b#]*)(-?\d+)", pattern).groups()
            raw = (int(register)+1)*12 + NATURAL[step] + alter.count("#")-alter.count("b")
            if tied:
                if tied["source_pitch"] != raw or tied["stop"] != a:
                    raise ValueError(f"Broken transcribed tie at {path.name} bar {bar}")
                event = tied
                event["stop"] = pos
            else:
                event = dict(id=f"{source}-ref:{bar}:{i}", tick=a, stop=pos, bar=bar, pitch=raw+12*octave,
                             source_pitch=raw, source=source, role=role, instrument=source,
                             syllable="", confidence=.85, attribution="recording_contour_transcription")
                if featured:
                    event["phrase_feature"] = featured
                if source == "flute":
                    event["instrument_confidence"] = .8
                out.append(event)
            tied = event if value.endswith("~") else None
        if pos != start + evidence["bars"][bar-1]["duration_ticks"]:
            raise ValueError(f"Incomplete transcribed measure in {path.name} bar {bar}")
    return out


def prepare(root, original, f0_path):
    human = root / "EYKM_human.musicxml"
    transcriptions = root / "work/v3/reference"
    solo, staff, interrupted = pitches_from_score(human, original)
    releases = recording_releases(solo, original, f0_path)
    theme = transcribed_contour(transcriptions/"whistle.txt", original, ((1, 8), (192, 198)),
                                "piano", "candidate", -1, "piano_theme")
    flute = transcribed_contour(transcriptions/"whistle.txt", original, ((44, 59),),
                                "flute", "flute", -1, None)
    vocalise = transcribed_contour(transcriptions/"lead.txt", original, ((98, 129),),
                                   "vocals", "backing", 0, "vocalise")
    observed = []
    for n in original["notes"]:
        if n["role"] in ("lead", "flute"):
            continue
        if n["role"] == "backing_candidate":
            bar = int(seconds_to_tick(original, (n["start"]+n["end"])/2)//(3*TPQ))+1
            if not (10 <= bar <= 43 or 60 <= bar <= 137 or 146 <= bar <= 185):
                continue
        observed.append(n)
    for n in [*solo, *theme, *flute, *vocalise]:
        observed.append(dict(n, start=tick_to_seconds(original, n["tick"]), end=tick_to_seconds(original, n["stop"])))
    audit = dict(reference=human.name, reference_sha256=sha256(human), solo_staff=staff,
                 human_measure_offset=1, human_solo_ranges=SOLO_SECTIONS, underlay_bars=sorted(WORDS),
                 source_tables={p.name:sha256(p) for p in (transcriptions/"whistle.txt",transcriptions/"lead.txt")},
                 vocal_f0_cache_sha256=sha256(f0_path), source_releases=releases, interrupted_reference_ties=interrupted,
                 piano_theme_ranges=[[1,8],[192,198]], flute_range=[44,59], ensemble_vocalise=[98,129])
    e = dict(original, notes=observed, provenance=dict(original["provenance"], full_phrase_reference=audit),
             alerts=["Solo melody is aligned to the user's solo staff and the recorded vocal stem. Underlay in the untexted verses is editorial.",
                     "The wordless ensemble line and exposed piano/flute themes use the project's recording transcriptions.",
                     "Harmony and tempo follow the existing recording analysis. Background detections remain provisional."])
    return check_evidence(e), audit
