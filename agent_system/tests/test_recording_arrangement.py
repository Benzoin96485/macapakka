import tempfile
import unittest
from itertools import pairwise
from pathlib import Path

try:
    import numpy as np
    import soundfile as sf
except ImportError:
    np = None


@unittest.skipUnless(np is not None, "audio extras")
class RecordingArrangementTests(unittest.TestCase):
    def test_instrumental_pickup_can_start_under_a_held_syllable(self):
        from vibacappella.demo import fixture
        from vibacappella.music import sound_events
        from vibacappella.recording_arranger import realize
        from vibacappella.recording_sections import keyboard_pickup

        for root in (56, 62):
            with self.subTest(root=root), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "accompaniment.wav"
                evidence = fixture(Path(folder) / "clock.wav")
                sr = 22050
                samples = np.zeros(sr * 8)
                piano = []
                for i, step in enumerate((0, 2, 7, 5)):
                    onset, pitch = 1 + 0.5 * i, root + step
                    t = np.arange(int(0.4 * sr)) / sr
                    f = 440 * 2 ** ((pitch - 69) / 12)
                    tone = np.sin(2 * np.pi * f * t) * np.minimum(1, t / 0.006) * np.exp(-6 * t)
                    start = round(onset * sr)
                    samples[start : start + len(t)] += 0.5 * tone
                    piano.append(dict(id=f"keys:{i}", start=onset, pitch=pitch))
                sf.write(path, samples, sr)
                held = dict(
                    id="held",
                    start=0.125,
                    end=1.9,
                    pitch=70,
                    instrument="vocals",
                    source="vocals",
                    role="lead",
                    confidence=0.97,
                )
                pickup = keyboard_pickup(evidence, path, 1, [held], piano)
                self.assertEqual([n["piano_observation"] for n in pickup], ["keys:0", "keys:1", "keys:2"])
                self.assertFalse(keyboard_pickup(evidence, path, 1, [held], []))
                across_a_rest = keyboard_pickup(evidence, path, 1, [held], [piano[0], piano[1], piano[3]])
                self.assertEqual([n["piano_observation"] for n in across_a_rest], ["keys:0", "keys:1"])
                self.assertFalse(
                    keyboard_pickup(evidence, path, 1, [dict(start=t) for t in (0, 0.5, 1)], piano)
                )

                evidence["notes"] = [n for n in evidence["notes"] if n["source"] == "bass"] + [held, *pickup]
                evidence["performance_sections"] = [
                    dict(bars=[1, 1], role="voice", drums=False),
                    dict(bars=[2, 4], role="instrumental", drums=False),
                ]
                plan = [
                    dict(
                        section=i,
                        singer="Tenor",
                        accompaniment=style,
                        bass="hold",
                        percussion="rest",
                        development="Carry the entering phrase across the held vowel.",
                    )
                    for i, style in enumerate(("answers", "sustain"), 1)
                ]
                score = realize(evidence, plan, "Control")
                references = {k for n in sound_events(score, "Tenor") for k in n["source_ids"]}
                self.assertTrue({n["id"] for n in pickup}.issubset(references))
                self.assertEqual(len(sound_events(score, "Lead")), 1)

    def test_upper_register_third_and_suspension_in_an_independent_instrumental_mix(
        self,
    ):
        from vibacappella.music import TPQ
        from vibacappella.recording_harmony import chord_chart

        sr = 22050
        t = np.arange(2 * sr) / sr
        envelope = np.minimum(1, t / 0.02) * np.minimum(1, (2 - t) / 0.08)

        def tone(pitch):
            return envelope * np.sin(2 * np.pi * (440 * 2 ** ((pitch - 69) / 12)) * t)

        for root, interval, quality in ((42, 3, "m"), (43, 2, "sus2")):
            with self.subTest(root=root), tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                low = 0.16 * tone(root) + 0.10 * tone(root + 7)
                instruments = low + 0.40 * tone(root + 48 + interval)
                backing = base / "accompaniment.wav"
                partial = base / "keys.wav"
                mix = base / "song.wav"
                sf.write(partial, low, sr)
                sf.write(backing, instruments, sr)
                sf.write(mix, instruments + 0.22 * tone(root + 16), sr)
                e = dict(
                    timing=dict(anchors=[dict(tick=0, seconds=0), dict(tick=4 * TPQ, seconds=2)]),
                    bars=[dict(start_tick=0, duration_ticks=4 * TPQ)],
                    notes=[dict(start=0, end=2, role="lead")],
                )
                chart = chord_chart(e, {"piano": partial, "accompaniment": backing}, mix)
                self.assertEqual(
                    [(h["candidates"][0]["root"], h["candidates"][0]["quality"]) for h in chart],
                    [(root % 12, quality)],
                )

    def test_export_rejects_a_direct_edit_even_after_structural_validation(self):
        from vibacappella.agent import MusicTools
        from vibacappella.export import export_bundle
        from vibacappella.storage import Store, digest

        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            evidence = {"performance_sections": [{"bars": [1, 1]}]}
            score = {"bars": [{"number": 1}], "score": {"Bass": [[{"pitch": 48}]]}}
            with self.assertRaisesRegex(ValueError, "shared generator"):
                MusicTools(store, {}, evidence, 1, 1, "reviewer").save(score)
            self.assertFalse(store.path("score.json").exists())
            store.write("evidence.json", evidence)
            store.write(
                "generation.json",
                {"score_digest": digest(score), "evidence_digest": digest(evidence)},
            )
            score["score"]["Bass"][0][0]["pitch"] = 50
            store.write("score.json", score)
            store.write(
                "validation.json",
                {"passed": True, "scope": [1, 1], "score_digest": digest(score)},
            )
            with self.assertRaisesRegex(ValueError, "diverged from the recording generator"):
                export_bundle(store, {})

    def test_wide_motif_hands_off_a_line_without_changing_its_intervals(self):
        from vibacappella.music import singing_range
        from vibacappella.recording_arranger import assign_wide_motif

        pitches = [51, 55, 58, 63, 67, 71, 74]
        notes = [dict(pitch=p, start=i * 0.47, end=(i + 1) * 0.47) for i, p in enumerate(pitches)]
        assign_wide_motif(notes, "Tenor")
        shifts = set()
        singers = []
        for n in notes:
            voice = n["motif_singer"]
            p = n["motif_written_pitch"]
            lo, hi = singing_range(voice)
            self.assertTrue(lo <= p <= hi)
            shifts.add(p - n["pitch"])
            singers.append(voice)
        self.assertEqual(shifts, {0})
        self.assertEqual(sum(a != b for a, b in pairwise(singers)), 1)

    def test_seven_staff_realization_replays_from_only_observations_and_cast(self):
        from vibacappella.demo import fixture
        from vibacappella.music import PARTS
        from vibacappella.recording_arranger import realize
        from vibacappella.storage import digest
        from vibacappella.validate import validate

        with tempfile.TemporaryDirectory() as folder:
            evidence = fixture(Path(folder) / "control.wav")
        evidence["performance_sections"] = [dict(bars=[1, 4], role="voice", drums=True)]
        plan = [
            dict(
                section=1,
                singer="Tenor",
                accompaniment="sustain",
                bass="hold",
                percussion="pulse",
                development="A quiet, connected supporting phrase.",
            )
        ]
        original = digest(evidence)
        first = realize(evidence, plan, "Control")
        self.assertEqual(set(first["score"]), set(PARTS))
        self.assertTrue(validate(first, evidence)["passed"])
        first["score"]["Alto"][0].clear()
        second = realize(evidence, plan, "Control")
        self.assertTrue(second["score"]["Alto"][0])
        self.assertEqual(digest(second), digest(realize(evidence, plan, "Control")))
        self.assertEqual(original, digest(evidence))
        # A release also replays the source if an outside editor has refreshed the saved digests.
        from vibacappella.export import export_bundle
        from vibacappella.storage import Store

        note = next(n for bar in second["score"]["Alto"] for n in bar if n["pitch"] is not None)
        note["velocity"] -= 1
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            store.write("evidence.json", evidence)
            store.write("score.json", second)
            store.write(
                "generation.json",
                dict(
                    score_digest=digest(second),
                    evidence_digest=original,
                    section_plan=plan,
                ),
            )
            store.write(
                "validation.json",
                dict(passed=True, scope=[1, 4], score_digest=digest(second)),
            )
            with self.assertRaisesRegex(ValueError, "could not be reproduced"):
                export_bundle(
                    store,
                    {"arrangement": {"title": "Control", "max_phrase_seconds": 10}},
                )

    def test_inferred_pickup_and_variable_tempo_in_two_meters(self):
        from vibacappella.music import check_timing
        from vibacappella.performance_clock import metrical_clock

        for count, period in ((3, 0.46), (4, 0.64)):
            first = 1.0
            beats = [first]
            for length in [period] * count + [period * 1.28] * count + [period * 0.91] * count:
                beats.append(beats[-1] + length)
            pickup = first - period / 2
            attacks = np.array([pickup, *beats])
            t, b = metrical_clock(
                beats,
                beats[::count],
                attacks,
                np.ones(len(attacks)),
                pickup,
                beats[-1] + 1,
                "auto",
            )
            check_timing(t, b, beats[-1] + 1)
            self.assertEqual((b[0]["duration_ticks"], b[0]["numerator"]), (240, count))
            self.assertEqual(t["anchors"][1]["seconds"], first)
            self.assertAlmostEqual(t["anchors"][1 + count * 2]["seconds"], beats[count * 2])

    def test_two_unseen_instrumental_recordings_preserve_arpeggio_and_roll(self):
        from vibacappella.music import TPQ
        from vibacappella.recording_sections import exposed_keyboard

        sr = 22050
        for key, period in ((57, 0.52), (64, 0.68)):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                # Three distinctly spaced notes, followed by a spread chord and a descending answer.
                onsets = [
                    0.4,
                    0.4 + period,
                    0.4 + 2 * period,
                    0.4 + 3 * period - 0.15,
                    0.4 + 3 * period - 0.08,
                    0.4 + 3 * period,
                    0.4 + 4 * period,
                ]
                actual = [key, key + 3, key + 7, key - 2, key + 2, key + 5, key + 3]
                end = 0.4 + 6 * period
                y = np.zeros(round((end + 0.2) * sr))
                for origin, pitch in zip(onsets, actual):
                    t = np.arange(round(0.4 * sr)) / sr
                    f = 440 * 2 ** ((pitch - 69) / 12)
                    tone = (
                        (np.sin(2 * np.pi * f * t) + 0.27 * np.sin(4 * np.pi * f * t))
                        * np.minimum(1, t / 0.008)
                        * np.exp(-8 * t)
                    )
                    i = round(origin * sr)
                    y[i : i + len(tone)] += 0.26 * tone
                path = Path(tmp) / "unseen.wav"
                sf.write(path, y, sr)
                e = dict(
                    timing=dict(anchors=[dict(tick=i * TPQ, seconds=0.4 + i * period) for i in range(7)]),
                    bars=[
                        dict(
                            start_tick=i * 3 * TPQ,
                            duration_ticks=3 * TPQ,
                            numerator=3,
                            denominator=4,
                        )
                        for i in range(2)
                    ],
                )
                rows = exposed_keyboard(e, path, [(0.4, end)])
                self.assertEqual(
                    [n["pitch"] for n in rows],
                    [key, key + 3, key + 7, key + 5, key + 3],
                )

    def test_drum_pattern_recurrence_and_quiet_bars_in_four_four(self):
        from vibacappella.music import TPQ
        from vibacappella.recording_sections import drum_patterns

        bars = [dict(start_tick=i * 4 * TPQ, duration_ticks=4 * TPQ) for i in range(8)]
        drums = [
            dict(time=i * 2 + offset, kind=k, strength=0.9)
            for i in range(1, 7)
            for offset, k in ((0.0, "K"), (1.5, "pf"))
        ]
        drums.append(dict(time=5.25, kind="t", strength=1.0))
        e = dict(
            bars=bars,
            drums=drums,
            timing=dict(anchors=[dict(tick=0, seconds=0), dict(tick=32 * TPQ, seconds=16)]),
        )
        grooves = drum_patterns(e, np.array([0, 1, 1, 1, 1, 1, 1, 0]), np.ones(8))
        self.assertEqual(grooves["1"]["hits"], [])
        self.assertEqual(grooves["8"]["hits"], [])
        self.assertEqual(
            [(d["offset"], d["kind"]) for d in grooves["4"]["hits"]],
            [(0, "K"), (3 * TPQ, "pf")],
        )

    def test_wordless_cast_requires_other_recognized_singing(self):
        from vibacappella.recording_sections import vocalise_mask

        spans = [(2 * i, 2 * i + 2) for i in range(16)]
        self.assertFalse(any(vocalise_mask(spans, np.ones(16), np.zeros(16), [])))
        words = [
            dict(start=i, end=i + 0.50, vowel=False) for i in [0, 1, 2, 3, 4, 5, 6, 7, 25, 26, 27, 28, 29, 30]
        ]
        words.append(dict(start=14, end=17, vowel=True))
        result = vocalise_mask(spans, np.ones(16), np.zeros(16), words)
        self.assertTrue(all(result[5:11]))
        self.assertFalse(any(result[:4]))
        self.assertFalse(any(result[13:]))
