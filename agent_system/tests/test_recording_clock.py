import copy
from pathlib import Path
import tempfile
import unittest

from vibacappella.arrange import arrange_bars, measured_groove, whistle_register
from vibacappella.audio_worker import read_recording_timing
from vibacappella.demo import fixture
from vibacappella.music import empty_score, seconds_to_tick, tick_to_seconds
from vibacappella.storage import write_json


class RecordingClockTests(unittest.TestCase):
    def test_local_beat_changes_and_pickup_survive_import(self):
        timing = {
            "anchors": [
                {"tick": 0, "seconds": 0.2},
                {"tick": 240, "seconds": 0.5},
                {"tick": 720, "seconds": 1.1},
                {"tick": 1680, "seconds": 3.2},
            ]
        }
        bars = [
            dict(number=1, start_tick=0, duration_ticks=240, numerator=3, denominator=4),
            dict(number=2, start_tick=240, duration_ticks=1440, numerator=3, denominator=4),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clock.json"
            write_json(path, dict(audio_sha256="recording", timing=timing, bars=bars))
            actual, measures = read_recording_timing(path, "recording", 5.0)
            self.assertEqual(measures, bars)
            self.assertAlmostEqual(tick_to_seconds({"timing": actual}, 1200), 2.15)
            self.assertAlmostEqual(seconds_to_tick({"timing": actual}, 1.1), 720.0)
            with self.assertRaisesRegex(ValueError, "different recording"):
                read_recording_timing(path, "different", 5.0)
            with self.assertRaisesRegex(ValueError, "beyond source"):
                read_recording_timing(path, "recording", 2.0)

    def test_whistle_phrase_above_range_moves_together(self):
        phrase = [
            dict(
                id=str(i),
                instrument="flute",
                instrument_confidence=0.9,
                pitch=p,
                start=i * 0.5,
                end=(i + 1) * 0.5,
            )
            for i, p in enumerate([82, 84, 89, 87])
        ]
        later = dict(phrase[0], id="later", start=12.0, end=13.0)
        self.assertEqual(list(whistle_register(phrase + [later]).values()), [70, 72, 77, 75, 82])

    def test_rearranging_one_measure_keeps_the_accent_and_its_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = fixture(Path(tmp) / "song.wav")
        # The same explicit two-pulse pattern is retained when the arranger requests a fill.
        pattern = {
            "hits": [
                dict(offset=0, kind="K", velocity=77),
                dict(offset=720, kind="pf", velocity=68),
                dict(offset=1200, kind="t", velocity=48, ornament=True),
            ]
        }
        e["groove_bars"] = {"1": pattern, "2": {"hits": []}}
        s = empty_score(e, "Rhythm")
        arrange_bars(s, e, 1, 2, vp_style="fill")
        self.assertEqual(
            [(n["offset"], n["syllable"]) for n in s["score"]["VP"][0] if n["pitch"] is not None],
            [(0, "K"), (720, "pf"), (1200, "t")],
        )
        self.assertFalse(any(n["pitch"] is not None for n in s["score"]["VP"][1]))
        self.assertEqual(len(measured_groove(e["bars"][0], pattern, "sparse")), 2)
        collision = copy.deepcopy(pattern)
        collision["hits"].append(dict(offset=0, kind="t", velocity=60))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            measured_groove(e["bars"][0], collision, "source")
