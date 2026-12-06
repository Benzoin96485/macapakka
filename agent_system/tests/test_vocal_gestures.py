from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace

from vibacappella.ensemble_score import event
from vibacappella.gesture_review import verify_review
from vibacappella.music import GRID, TPQ, check_timing
from vibacappella.source_pulse import reconcile_downbeats
from vibacappella.storage import Store, digest, sha256
from vibacappella.vocal_gestures import join_unaccented, keyboard_reading, singable_readings


class GestureTests(unittest.TestCase):
    def test_sixteenth_symbols_count_a_tied_tail_and_a_rest_without_rearticulating(self):
        from vibacappella.export import sixteenth_symbols
        from vibacappella.music import note

        events = [
            note(65, 0, 5 * GRID, "harmonic_support"),
            note(None, 5 * GRID, GRID, "rest"),
            note(67, 6 * GRID, GRID, "editorial"),
            {**note(69, 7 * GRID, GRID, "harmonic_support"), "tie_start": True},
        ]
        self.assertEqual(sixteenth_symbols(events), {"note": 1, "tied": 2, "rest": 1})

    def test_rolls_and_separately_articulated_arpeggios_after_transposition(self):
        for transpose, meter in ((0, 3), (4, 4)):
            bar = dict(start_tick=0, duration_ticks=meter * TPQ, numerator=meter, denominator=4)

            def tone(start, end, pitch):
                return dict(
                    start_tick=start * GRID,
                    end_tick=end * GRID,
                    pitch=pitch + transpose,
                    source_ids=[f"p-{start}-{pitch}"],
                    strength=0.8,
                )

            layers = dict(
                top=[tone(1, 2, 67), tone(2, 4, 72), tone(4, 6, 69), tone(6, 8, 71)],
                inner=[tone(1, 4, 64)],
                foot=[tone(0, 4, 48)],
            )
            raw = deepcopy(layers)
            chosen = keyboard_reading(layers, [bar], "block")
            self.assertEqual([n["start_tick"] for n in chosen["top"]], [0, 4 * GRID, 6 * GRID])
            self.assertEqual([n["pitch"] for n in chosen["top"]], [p + transpose for p in (72, 69, 71)])
            for lane in chosen.values():
                self.assertEqual(lane[0]["start_tick"], 0)
                self.assertGreaterEqual(lane[0]["end_tick"], 2 * GRID)
            self.assertEqual(chosen["top"][0]["source_ids"], ["p-2-72"])
            self.assertEqual(layers, raw)
            fast = dict(top=[tone(i, i + 1, 67 + i) for i in range(4)], inner=[], foot=[])
            keep = keyboard_reading(fast, [bar], "articulated")
            self.assertEqual([n["start_tick"] for n in keep["top"]], [i * GRID for i in range(4)])

    def test_real_pulses_and_distinct_syllables_survive_common_tone_join(self):
        old = event(65, "harmonic_support", 60)
        new = event(65, "instrumental_line", 70, sources=["keyboard"])
        pulse = event(65, "harmonic_support", 66)
        vowel = event(65, "vocal_backing", 69, sources=["voice"])
        row = [old, new, pulse, pulse, vowel, vowel]
        join_unaccented(row, {0}, {2})
        self.assertIs(row[0], row[1])
        self.assertIsNot(row[1], row[2])
        self.assertIsNot(row[3], row[4])
        self.assertEqual(row[0]["source_ids"], ["keyboard"])

    def test_drum_pulse_confirms_overcount_but_keeps_a_genuine_acceleration(self):
        for meter, pulse in ((3, 0.44), (4, 0.61)):
            factor = 2 / 3
            beats = [pulse] * 3 + [pulse * factor] * 3 + [pulse] * 3
            edges = [0.2]
            for period in beats:
                edges.append(edges[-1] + period * meter)
            bars = [
                dict(
                    number=i + 1,
                    start_tick=i * meter * TPQ,
                    duration_ticks=meter * TPQ,
                    numerator=meter,
                    denominator=4,
                )
                for i in range(len(beats))
            ]
            timing = dict(anchors=[dict(tick=i * meter * TPQ, seconds=s) for i, s in enumerate(edges)])
            for true_speedup in (True, False):
                per = pulse * factor if true_speedup else pulse
                count = (3 if true_speedup else 2) * meter
                hits = [dict(time=edges[3] + j * per + 0.008, kind="K", strength=0.95) for j in range(count)]
                clock, new, decisions = reconcile_downbeats(timing, bars, hits)
                self.assertEqual(len(new), len(bars) - (not true_speedup))
                self.assertEqual(len(decisions), int(not true_speedup))
                self.assertEqual(timing["anchors"][-1]["seconds"], clock["anchors"][-1]["seconds"])
                check_timing(clock, new, edges[-1])

    def test_concurrent_wind_keeps_the_sung_phrase_and_clean_solo_edges(self):
        try:
            from vibacappella.instrument_tags import concurrent_flute_regions
        except ImportError:
            self.skipTest("requires the audio worker environment")
        frames = [(t, 0.90 if 3 <= t <= 9 or 18 <= t <= 24 else 0.05) for t in range(0, 31, 3)]
        sung = [dict(start=0, end=1.2), dict(start=11.5, end=28.0)]
        regions = concurrent_flute_regions(frames, sung, 30)
        self.assertEqual(regions, [(1.2, 11.5, 0.90), (15.0, 27.0, 0.90)])
        self.assertEqual(sung[1], dict(start=11.5, end=28.0))

    def test_compound_meter_keeps_the_three_eighths_of_a_dotted_beat(self):
        bar = dict(start_tick=0, duration_ticks=3 * TPQ, numerator=6, denominator=8)
        top = [
            dict(
                start_tick=i * 2 * GRID,
                end_tick=(i + 1) * 2 * GRID,
                pitch=70 + i,
                source_ids=[str(i)],
                strength=0.8,
            )
            for i in range(3)
        ]
        layers = {"top": top, "inner": [], "foot": []}
        result = keyboard_reading(layers, [bar], "articulated")
        self.assertEqual([n["start_tick"] for n in result["top"]], [0, 2 * GRID, 4 * GRID])

    def test_weak_chromatic_third_needs_two_registers_and_a_pedal_line_keeps_its_reading(self):
        from vibacappella.music import NAMES

        for root, meter in ((2, 3), (5, 4)):
            for independent, protected in ((False, False), (True, False), (True, True)):
                size = meter * 4
                bar = dict(number=1, numerator=meter, denominator=4)
                low = [0] * 12
                low[root] = 400
                levels = [0.09] * 46
                levels[60 + root + 3 - 41] = 4.7
                frames = [list(levels) for _ in range(meter + 1)]
                registers = {"guitar": frames}
                if independent:
                    registers["accompaniment"] = [f.copy() for f in frames]
                e = dict(
                    bars=[bar],
                    notes=[],
                    score_material=dict(frames=[[[low] * 4 for _ in range(size)]], registers=[registers]),
                )
                row = dict(bar=1, chords=[dict(at=0, symbol=NAMES[root])], figures=[])
                plan = dict(bars=[row], pedal_lines=[{"first": 1, "last": 1}] if protected else [])
                singable_readings(SimpleNamespace(e=e, instrument={1: []}), plan)
                self.assertEqual(
                    row["chords"][0]["symbol"], NAMES[root] + ("m" if independent and not protected else "")
                )

    def test_pcm_check_accepts_bit_depth_rounding_and_rejects_an_altered_note(self):
        try:
            import numpy as np
            import soundfile as sf
        except ImportError:
            self.skipTest("requires the audio worker environment")
        from vibacappella.render import compare_review_audio

        with TemporaryDirectory() as d:
            a = Path(d) / "reviewed.wav"
            b = Path(d) / "released.wav"
            signal = 0.37 * np.sin(np.arange(16000) * 0.17)
            sf.write(a, signal, 16000, subtype="PCM_16")
            sf.write(b, signal, 16000, subtype="PCM_24")
            self.assertEqual(compare_review_audio(a, b)["frames"], len(signal))
            signal[255:320] = 0
            sf.write(b, signal, 16000, subtype="PCM_24")
            with self.assertRaisesRegex(ValueError, "differs"):
                compare_review_audio(a, b)

    def test_verification_rejects_a_changed_actual_mix_or_printed_score(self):
        with TemporaryDirectory() as d:
            store = Store(Path(d))
            score = {"fixture": 1}
            folder = "work/phrase-review/"
            store.write(folder + "score.json", score)
            wav = store.path(folder + "audio/Full_Mix.wav")
            wav.parent.mkdir(parents=True)
            wav.write_bytes(b"first take")
            measured = dict(score=digest(score), rehearsal_mix=sha256(wav))
            store.write(folder + "measured.json", measured)
            take = dict(
                folder="phrase-review", score=digest(score), mix=sha256(wav), measurements=digest(measured)
            )
            report = dict(final_score=digest(score), takes={"final": take})
            store.write("agent/phrase-score/gesture-review.json", report)
            readback = dict(gesture_review=digest(report))
            self.assertEqual(verify_review(store, score, readback), report)
            with self.assertRaises(ValueError):
                verify_review(store, {"fixture": 2}, readback)
            wav.write_bytes(b"another take")
            with self.assertRaisesRegex(ValueError, "audio"):
                verify_review(store, score, readback)
