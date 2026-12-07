"""Export an editable score and an audition played from that file by MuseScore."""

from bisect import bisect_right
from collections import Counter
from fractions import Fraction

from .export import read_midi
from .music import PARTS, TPQ, playback_seconds, sound_events
from .storage import command, write_json


def check_performance(score, path):
    tracks, tempo_changes = read_midi(path)
    with open(path, "rb") as midi_file:
        timing = int.from_bytes(midi_file.read(14)[12:14], "big")
    if not 0 < timing < 0x8000:
        raise ValueError("MuseScore did not return a metrical MIDI clock")
    attacks = Counter()
    programs = {}
    tempi = {0: 500000}
    for tick, value in tempo_changes:
        tempi[Fraction(tick, timing)] = value
    for track in tracks:
        name = track["name"]
        for start, _, pitch in track["notes"]:
            attacks[name, Fraction(start, timing), pitch] += 1
        for channel in track["note_channels"]:
            selected = {program for _, ch, program in track["program_changes"] if ch == channel} or {0}
            programs.setdefault(name, set()).update({"drums"} if channel == 9 else selected)
    expected = Counter((part, Fraction(n["start"], TPQ), n["pitch"])
                       for part in PARTS for n in sound_events(score, part))
    if attacks != expected:
        raise ValueError(f"MuseScore MIDI differs from the score: {sum((expected-attacks).values())} missing, "
                         f"{sum((attacks-expected).values())} extra")
    for part, values in programs.items():
        if values != ({"drums"} if part == "VP" else {73} if part == "Whistle" else {0}):
            raise ValueError(f"MuseScore changed the playback instrument of {part}: {values}")
    beats = sorted(tempi)
    times = [0.]
    for left, right in zip(beats, beats[1:]):
        times.append(times[-1] + float(right - left) * tempi[left] / 1e6)
    def seconds(t):
        beat = Fraction(t, TPQ)
        i = bisect_right(beats, beat)-1
        return times[i] + float(beat-beats[i]) * tempi[beats[i]] / 1e6
    end = score["bars"][-1]["start_tick"] + score["bars"][-1]["duration_ticks"]
    positions = sorted({a["tick"] for a in score["playback_timing"]["anchors"]} |
                       {b["start_tick"] for b in score["bars"]} | {end})
    delta = max(abs(seconds(t) - (playback_seconds(score, t)-playback_seconds(score, 0))) for t in positions)
    if delta > .05:
        raise ValueError(f"MuseScore's conducting beat differs by {delta:.3f} seconds")
    return dict(attacks_per_staff={p: sum(n for (name, _, _), n in attacks.items() if name == p) for p in PARTS},
                verified_attacks=sum(attacks.values()), max_tempo_map_difference_seconds=round(delta, 5),
                native_duration_seconds=round(seconds(end), 4), native_programs={k: list(v) for k,v in programs.items()})


def check_hairpins(score, native):
    from xml.etree import ElementTree
    from zipfile import ZipFile
    from .ensemble_expression import directions

    with ZipFile(native) as archive:
        member = next(n for n in archive.namelist() if n.endswith(".mscx"))
        staffs = ElementTree.fromstring(archive.read(member)).findall("./Score/Staff")
    result = {}
    for part, arcs in score["expression"].items():
        expected = Counter(d["begin"] for _, d in directions(arcs) if "begin" in d)
        staff = staffs[PARTS.index(part)]
        kinds = {"0":"crescendo", "1":"diminuendo"}
        items = staff.findall(".//Spanner[@type='HairPin']/HairPin")
        printed = Counter(kinds.get(h.findtext("subtype"), h.findtext("subtype")) for h in items)
        if expected != printed:
            raise ValueError(f"The printed {part} hairpins differ from the rehearsal")
        result[part] = dict(printed)
    return result


def render_native(score, root, rc):
    xml = root / "scores/Full_Score.musicxml"
    native = xml.with_suffix(".mscz")
    performance = root / "midi/MuseScore.mid"
    mix = root / "audio/MuseScore.mp3"
    for src, dest in ((xml, native), (native, performance), (native, mix)):
        if dest == mix and not rc["mp3"]:
            continue
        command([rc["musescore"], "-t", "--sound-profile", "MuseScore Basic", "-o", dest, src],
                root / "logs" / ("native-" + dest.suffix[1:] + ".log"), rc["timeout_seconds"])
        if not dest.is_file() or dest.stat().st_size < 100:
            raise RuntimeError(f"MuseScore failed to produce {dest.name}")
    report = check_performance(score, performance)
    if score.get("expression"):
        report["written_hairpins"] = check_hairpins(score, native)
    write_json(root / "native-performance.json", report)
    return report
