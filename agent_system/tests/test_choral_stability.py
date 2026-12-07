import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from vibacappella.choral_reduction import (
    CHOIR,
    block_passages,
    held_entry_conflicts,
    listening_risks,
    protect_register,
    score_reading,
    trace_bar,
)
from vibacappella.ensemble_score import event
from vibacappella.music import GRID, TPQ
from vibacappella.wind_contour import corroborates_wind, paired_wind, separated_wind


class ChoralStabilityTests(unittest.TestCase):
    def test_sustained_source_against_inferred_bass_survives_the_barline_trace(self):
        bar = dict(start_tick=0, duration_ticks=3 * TPQ, numerator=3, denominator=4)
        for shift, key in ((0, "C"), (2, "D")):
            lines = {part: [[]] for part in (*CHOIR, "Whistle", "Lead")}
            score = dict(
                bars=[bar],
                score=lines,
                harmonic_reading=[dict(chords=[dict(at=0, symbol=key)])],
            )
            bass = dict(
                pitch=48 + shift,
                offset=0,
                duration=3 * TPQ,
                role="harmonic_support",
                source_ids=[],
            )
            upper = dict(
                pitch=73 + shift,
                offset=0,
                duration=2 * TPQ,
                role="flute",
                source_ids=["wind"],
                tie_stop=True,
            )
            lines["Bass"][0].append(bass)
            lines["Whistle"][0].append(upper)
            evidence = dict(notes=[dict(id="wind", start=0.1, pitch=upper["pitch"])])
            trace = trace_bar(evidence, score, 1)
            self.assertNotIn("Whistle", trace["parts"])
            self.assertEqual(
                trace["ties_from_previous"]["Whistle"][0]["sources"][0]["id"], "wind"
            )
            (issue,) = trace["entry_conflicts"]
            self.assertEqual((issue["part"], issue["overlap_quarters"]), ("Whistle", 2))
            self.assertIn(issue, listening_risks(score))
            upper["duration"] = GRID
            self.assertEqual(held_entry_conflicts(score, 1), [])
            upper["duration"], upper["pitch"] = 2 * TPQ, 71 + shift
            score["harmonic_reading"][0]["chords"][0]["symbol"] = key + "maj7"
            self.assertEqual(held_entry_conflicts(score, 1), [])
            upper["pitch"], bass["source_ids"] = 73 + shift, ["observed-bass"]
            self.assertEqual(held_entry_conflicts(score, 1), [])

    def test_repeated_run_and_unaccompanied_melody_keep_their_subdivision(self):
        from vibacappella.vocal_gestures import reduce_isolated_flourishes

        bars = [
            dict(start_tick=i * TPQ, duration_ticks=TPQ, denominator=4, numerator=1)
            for i in range(3)
        ]

        def part(lines):
            return [
                dict(
                    start_tick=i * TPQ + j * GRID,
                    end_tick=i * TPQ + (j + 1) * GRID,
                    pitch=p,
                    source_ids=[f"p{p}"],
                )
                for i, line in enumerate(lines)
                for j, p in enumerate(line)
            ]

        same = [[60, 64, 67], [65, 69, 72], [67, 68, 70]]
        layers = dict(top=part(same), inner=part([[48], [53], [55]]), foot=[])
        reduce_isolated_flourishes(layers, bars)
        self.assertEqual(
            [n["pitch"] for n in layers["top"]], [60, 64, 67, 65, 69, 72, 67]
        )
        self.assertEqual(layers["top"][-1]["end_tick"], 3 * TPQ)
        delayed = part(same)
        delayed[5]["end_tick"] = 2 * TPQ + GRID
        for note in delayed[6:]:
            note["start_tick"] += GRID
            note["end_tick"] += GRID
        layered = dict(top=delayed, inner=part([[48], [53], [55]]), foot=[])
        reduce_isolated_flourishes(layered, bars)
        self.assertEqual(layered["top"][-2]["end_tick"], layered["top"][-1]["start_tick"])
        self.assertEqual(delayed[5]["end_tick"], 2 * TPQ + GRID)
        solo = dict(top=part(same), inner=[], foot=[])
        reduce_isolated_flourishes(solo, bars)
        self.assertEqual(len(solo["top"]), 9)

    def test_shared_chord_at_both_bookends_and_modulation_without_erasing_a_solo(self):
        for root, symbol in ((0, "C"), (2, "D")):
            bars = [
                dict(
                    number=i + 1,
                    start_tick=i * 3 * TPQ,
                    duration_ticks=3 * TPQ,
                    numerator=3,
                    denominator=4,
                )
                for i in range(8)
            ]
            sections = [
                dict(bars=[a, z], role=role)
                for a, z, role in (
                    (1, 2, "instrumental"),
                    (3, 3, "flute"),
                    (4, 4, "voice"),
                    (5, 6, "instrumental"),
                    (7, 7, "voice"),
                    (8, 8, "instrumental"),
                )
            ]
            frame = [[20] * 12 for _ in range(4)]
            for b in frame:
                b[root] = 190
                b[(root + 4) % 12] = 130
            lanes = {"top": [1, 2, 3], "inner": [1], "foot": []}
            e = dict(
                bars=bars,
                performance_sections=sections,
                rehearsal_marks=[dict(bar=7, fifths=3)],
                score_material=dict(
                    keyboard={str(i): lanes for i in (1, 5, 8)},
                    frames=[[frame] * 12 for _ in bars],
                ),
            )
            rows = [
                dict(
                    bar=i + 1,
                    chords=[
                        dict(at=0, symbol=symbol),
                        dict(at=1, symbol=symbol + "sus4"),
                        dict(at=3, symbol=symbol + "sus2"),
                    ],
                    figures=[{"part": "Tenor"}],
                )
                for i in range(8)
            ]
            written, blocks = score_reading(
                e, rows, [{"keyboard": "outline"} for _ in sections]
            )
            self.assertEqual(set(blocks), {1, 2, 4, 5, 6, 8})
            self.assertEqual(written[-1]["chords"], [dict(at=0, symbol=symbol)])
            self.assertEqual(written[0]["figures"], [])
            self.assertTrue(written[2]["figures"])
            e["score_material"]["keyboard"]["1"] = {
                "top": [1, 2, 3],
                "inner": [],
                "foot": [],
            }
            self.assertNotIn(1, block_passages(e))

    def test_neighbour_aware_register_preserves_a_measured_line(self):
        for shift in (0, -2):
            e1 = event(76 + shift, "harmonic_support", 60)
            e2 = event(66 + shift, "editorial", 60)
            e3 = event(65 + shift, "instrumental_line", 70, sources=["piano-attack"])
            cells = {p: [None] * 12 for p in ("Soprano", "Alto", "Tenor", "Bass")}
            cells["Soprano"] = [e1] * 4 + [e2] * 4 + [e3] * 4
            harmony = [
                dict(
                    end_tick=12 * GRID,
                    candidates=[
                        dict(pcs=[(2 + shift) % 12, (6 + shift) % 12, (9 + shift) % 12])
                    ],
                )
            ]
            protect_register(cells, harmony)
            result = [cells["Soprano"][i]["pitch"] for i in (0, 4, 8)]
            self.assertLessEqual(max(abs(b - a) for a, b in zip(result, result[1:])), 7)
            self.assertEqual(result[2] % 12, (65 + shift) % 12)
            self.assertEqual(cells["Soprano"][8]["source_ids"], ["piano-attack"])

    def test_paired_separator_recovers_concurrent_wind_independent_of_meter_and_key(
        self,
    ):
        rate = 16000
        for beat, shift in ((0.46, 0), (0.62, 3)):
            duration = beat * 6
            time = np.arange(round(rate * duration)) / rate
            voice = 0.24 * np.sin(2 * np.pi * 220 * time)
            piano = 0.22 * np.sin(2 * np.pi * 330 * time) * np.exp(-5 * (time % beat))
            flute = np.zeros_like(time)
            pattern = [0, 3, 5, 2, 0]
            notes = [
                (beat * (0.40 + j * 2 / 3), 71 + shift + v)
                for j, v in enumerate(pattern)
            ]
            for start, pitch in notes:
                phase = time - start
                env = np.clip(phase / 0.018, 0, 1) * np.clip(
                    (beat * 0.62 - phase) / 0.025, 0, 1
                )
                flute += (
                    0.20
                    * env
                    * np.sin(2 * np.pi * (440 * 2 ** ((pitch - 69) / 12)) * phase)
                )
            with tempfile.TemporaryDirectory() as tmp:
                paths = {}
                for name, signal in (
                    ("mix", voice + piano + flute),
                    ("flute_estimate", flute),
                    ("vocals", voice),
                    ("vocals_alt", voice + flute),
                    ("accompaniment", piano + flute),
                ):
                    path = Path(tmp) / (name + ".wav")
                    sf.write(path, signal, rate)
                    paths[name] = path
                bars = [
                    dict(
                        number=i + 1,
                        start_tick=i * 3 * TPQ,
                        duration_ticks=3 * TPQ,
                        numerator=3,
                        denominator=4,
                    )
                    for i in range(2)
                ]
                timing = dict(
                    anchors=[
                        dict(tick=0, seconds=0),
                        dict(tick=6 * TPQ, seconds=duration),
                    ]
                )
                result, _ = paired_wind(paths, (0, duration, 0.91), timing, bars)
                self.assertEqual([n["pitch"] for n in result], [p for _, p in notes])
                for row, (start, _) in zip(result, notes, strict=True):
                    self.assertAlmostEqual(row["start"], start, delta=0.045)
                isolated, _ = separated_wind(
                    paths["mix"],
                    paths["flute_estimate"],
                    (0, duration, 0.91),
                    timing,
                    bars,
                )
                self.assertEqual([n["pitch"] for n in isolated], [p for _, p in notes])
                self.assertTrue(
                    all(
                        n["acoustic_views"] == ["flute_estimate", "mix"]
                        for n in isolated
                    )
                )
                from vibacappella.foreground import flute_phrase_reading

                span = (0, duration, 0.91)
                labels = dict(paths, other=paths["flute_estimate"])
                covered = [dict(start=0.0, end=duration, pitch=57)]
                for singers, method in (
                    ([], "corroborated exposed instrumental line"),
                    (covered, "metrically phrased flute-specific separation"),
                ):
                    selected, reading = flute_phrase_reading(
                        paths["mix"], labels, span, [span], timing, bars, [], singers
                    )
                    self.assertEqual(reading["method"], method)
                    self.assertEqual(
                        [n["pitch"] for n in selected], [p for _, p in notes]
                    )
                    self.assertEqual(len(reading["frame_candidates"]), len(notes))
                silent = Path(tmp) / "silent.wav"
                sf.write(silent, np.zeros_like(time), rate)
                self.assertFalse(
                    separated_wind(
                        paths["mix"], silent, (0, duration, 0.91), timing, bars
                    )[0]
                )
                paths["vocals_alt"] = paths["vocals"]
                self.assertIsNone(paired_wind(paths, (0, duration, 0.91), timing, bars))

    def test_cross_separator_cannot_replace_a_held_flute_with_unrelated_fast_attacks(
        self,
    ):
        melody = [
            dict(start=i, end=i + 1, pitch=p) for i, p in enumerate((79, 76, 77, 81))
        ]
        false = [
            dict(start=i / 3, end=(i + 1) / 3, pitch=65 + i % 3) for i in range(12)
        ]
        self.assertFalse(corroborates_wind(melody, false))
        self.assertTrue(
            corroborates_wind(melody, [dict(n, pitch=n["pitch"] + 12) for n in melody])
        )

    def test_a_high_turn_cannot_displace_a_singable_sustained_whistle_phrase(self):
        from vibacappella.arrange import whistle_register
        from vibacappella.wind_contour import compare_sources

        for shift in (0, -2):
            notes = []
            time = 0.0
            for i, (pitch, length) in enumerate(
                ((82, 1.5), (84, 1.0), (81, 1.0), (91, 0.11), (88, 0.12))
            ):
                notes.append(
                    dict(
                        id=str(i),
                        instrument="flute",
                        instrument_confidence=0.95,
                        start=time,
                        end=time + length,
                        pitch=pitch + shift,
                        register_basis="source duration",
                    )
                )
                time += length
            reg = whistle_register(notes)
            self.assertEqual(
                [reg[str(i)] for i in range(3)], [82 + shift, 84 + shift, 81 + shift]
            )
            self.assertTrue(all(65 <= pitch <= 86 for pitch in reg.values()))
            self.assertEqual(
                compare_sources(notes, notes, [], (0, time, 1.0))["pitch_agreement"],
                1.0,
            )
            self.assertEqual(
                compare_sources(notes, notes, notes, (0, time, 1.0))["vocal_occupancy"],
                1.0,
            )
