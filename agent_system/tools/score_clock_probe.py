"""Write one original two-bar quartet at two tempi and verify both MuseScore performances."""

import argparse
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
import subprocess
from xml.etree import ElementTree

import mido
from music21 import clef, converter, instrument, key, meter, note, stream, tempo, tie


# Quarter-note units in D major. The alto prepares D over G, holds into A,
# and resolves to C-sharp on beat two. A held bass and fast soprano overlap.
FIGURES = {
    "Soprano": [
        [("D5", "1/4"), ("E5", "1/4"), ("F#5", "1/4"), ("A5", "1/4"),
         ("F#5", "1/3"), ("E5", "1/3"), ("D5", "1/3"), ("B4", 1), ("D5", 1)],
        [("E5", 2), ("D5", 2)],
    ],
    "Alto": [[("F#4", 2), ("D4", 2)], [("D4", 1), ("C#4", 1), ("F#4", 2)]],
    "Tenor": [[("A3", 2), ("B3", 2)], [("A3", 4)]],
    "Bass": [[("D3", 2), ("G2", 2)], [("A2", 2), ("D3", 2)]],
}

MARKS = {
    "steady": [[(0, 96)], []],
    "rubato": [[(0, 96), (2, 72), (3, 52)], [(0, 76), (2, 96)]],
}


def write_score(folder, performance):
    score = stream.Score()
    expected = Counter()
    for name, bars in FIGURES.items():
        part = stream.Part(id=name)
        piano = instrument.Piano()
        piano.partName = name
        part.insert(0, piano)
        for index, pitches in enumerate(bars):
            measure = stream.Measure(number=index + 1)
            if index == 0:
                measure.insert(0, meter.TimeSignature("4/4"))
                measure.insert(0, key.KeySignature(2))
                measure.insert(0, clef.BassClef() if name in ("Tenor", "Bass") else clef.TrebleClef())
            at = Fraction(0)
            for pitch, length in pitches:
                n = note.Note(pitch, quarterLength=Fraction(length))
                if name == "Alto" and pitch == "D4":
                    n.tie = tie.Tie("start" if index == 0 else "stop")
                if not n.tie or n.tie.type != "stop":
                    expected[name, 4 * index + at, n.pitch.midi] += 1
                measure.insert(at, n)
                at += Fraction(length)
            assert at == 4
            if name == "Soprano":
                for offset, bpm in MARKS[performance][index]:
                    measure.insert(offset, tempo.MetronomeMark(number=bpm))
            part.append(measure)
        score.insert(0, part)
    score.write("musicxml", fp=folder / f"{performance}.musicxml")
    return expected


def inspect_midi(path):
    midi = mido.MidiFile(path)
    attacks = Counter()
    for track in midi.tracks:
        ticks = 0
        for message in track:
            ticks += message.time
            if message.type == "note_on" and message.velocity:
                attacks[track.name, Fraction(ticks, midi.ticks_per_beat), message.note] += 1
    # Locate bar two from the renderer's MIDI tempo map, independently of pitch.
    elapsed = 0.0
    ticks = 0
    us_per_quarter = 500000
    bar_two = 4 * midi.ticks_per_beat
    for message in mido.merge_tracks(midi.tracks):
        end = ticks + message.time
        elapsed += mido.tick2second(min(end, bar_two) - ticks, midi.ticks_per_beat, us_per_quarter)
        if end >= bar_two:
            return attacks, elapsed
        if message.type == "set_tempo":
            us_per_quarter = message.tempo
        ticks = end
    raise ValueError("Missing bar-two entrance")


def written_notes(path):
    score = converter.parse(str(path), format="musicxml", forceSource=True)
    return Counter(
        (part.partName, n.pitch.midi, n.offset, n.quarterLength)
        for part in score.parts
        for n in part.stripTies().flatten().notes
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the exercise and both performances")
    parser.add_argument("--musescore", default="mscore", help="MuseScore 4 executable")
    args = parser.parse_args()
    folder = args.output.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    expected = {name: write_score(folder, name) for name in MARKS}
    if expected["steady"] != expected["rubato"]:
        raise ValueError("The two readings must have identical written attacks")
    for name in MARKS:
        native = folder / f"{name}.mscz"
        jobs = [(folder / f"{name}.musicxml", native)]
        jobs.extend((native, folder / f"{name}.{ext}") for ext in ("mid", "roundtrip.musicxml", "mp3"))
        for src, dest in jobs:
            result = subprocess.run([args.musescore, "-t", "--sound-profile", "MuseScore Basic",
                                     "-o", str(dest), str(src)], capture_output=True, timeout=90)
            if result.returncode or not dest.is_file():
                raise RuntimeError(f"MuseScore could not export {dest.name}: {result.stderr[-800:]}")
    result = {}
    for name in MARKS:
        attacks, entrance = inspect_midi(folder / f"{name}.mid")
        if attacks != expected[name]:
            raise ValueError(f"{name} MIDI differs from its written attacks: "
                             f"extra {attacks - expected[name]}, missing {expected[name] - attacks}")
        roundtrip = folder / f"{name}.roundtrip.musicxml"
        if written_notes(roundtrip) != written_notes(folder / f"{name}.musicxml"):
            raise ValueError(f"Written pitches, entries or sustained lengths changed for {name}")
        root = ElementTree.parse(roundtrip)
        ratio = [(x.findtext("actual-notes"), x.findtext("normal-notes")) for x in root.iter("time-modification")]
        if ratio != [("3", "2")] * 3:
            raise ValueError(f"Written triplet changed on reimport for {name}")
        result[name] = dict(attacks=attacks.total(), entrance_seconds=round(entrance, 6),
                            triplet_notes=len(ratio), mp3_bytes=(folder / f"{name}.mp3").stat().st_size)
    if result["rubato"]["entrance_seconds"] <= result["steady"]["entrance_seconds"]:
        raise ValueError("Tempo changes did not delay the second downbeat")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
