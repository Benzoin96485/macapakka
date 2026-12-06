import importlib.util
from pathlib import Path
import tempfile
import unittest

from vibacappella.music import GRID, check_evidence, empty_score, sound_events
from vibacappella.arrange import arrange_bars

AUDIO = all(importlib.util.find_spec(n) for n in ("numpy", "scipy", "soundfile", "librosa"))


@unittest.skipUnless(AUDIO, "requires the audio worker environment")
class ForegroundTests(unittest.TestCase):
    def recording(self, root, transpose, pulse, cells, flute, pickup=0, divided=False):
        import numpy as np
        import soundfile as sf
        from vibacappella.melody_features import RATE

        bar_size = 16
        lengths = ([pickup] if pickup else []) + [bar_size] * 2
        count = sum(lengths)
        clock = [0.24]
        for i in range(count):
            clock.append(clock[-1] + pulse / 4 * (1.18 if i >= pickup + bar_size else 1.0))
        timing = {"anchors": [dict(tick=i * GRID, seconds=t) for i, t in enumerate(clock)]}
        bars, start = [], 0
        for length in lengths:
            bars.append(
                dict(
                    number=len(bars) + 1,
                    start_tick=start * GRID,
                    duration_ticks=length * GRID,
                    numerator=4,
                    denominator=4,
                    section="example",
                )
            )
            start += length
        length = round((clock[-1] + 0.1) * RATE)
        src = np.zeros(length, dtype="float32")
        notes, truth = [], []
        for i, (cell, duration, pv) in enumerate(cells):
            pitch = pv + transpose
            a, b = clock[cell], clock[cell + duration]
            t = np.arange(round(a * RATE), round(b * RATE)) / RATE - a
            # Pitched vibrato and an occasional scoop have their own frequencies inside a held note.
            cents = 0.24 * np.sin(2 * np.pi * 5.3 * t)
            if not flute and i == 1:
                cents -= 1.6 * np.exp(-t / 0.035)
            freq = 440 * 2 ** ((pitch + cents - 69) / 12)
            angle = 2 * np.pi * np.cumsum(freq) / RATE
            env = np.minimum(1.0, np.maximum(0.0, t) / 0.014) * np.clip((b - a - t - 0.012) / 0.021, 0, 1)
            src[round(a * RATE) : round(b * RATE)] = 0.22 * env * (np.sin(angle) + 0.32 * np.sin(2 * angle))
            if not flute:
                notes.append(
                    dict(
                        id=f"detected:{i}",
                        source="lead",
                        role="lead",
                        instrument="vocals",
                        start=a + 0.009,
                        end=b - 0.018,
                        pitch=pitch + (12 if i == 1 else 0),
                        confidence=0.65,
                    )
                )
            truth.append((cell * GRID, duration * GRID, pitch))
        mix = root / "mix.wav"
        other = {}
        if divided:
            split = len(src) // 2
            # A continuing solo moves between two stems. A simultaneously sounding low tone and
            # its overtone are present across the handoff.
            t = np.arange(length) / RATE
            backing = 0.074 * np.sin(2 * np.pi * 185 * t) + 0.057 * np.sin(2 * np.pi * 370 * t)
            for name, lane in [
                ("other", np.r_[src[:split], np.zeros(length - split)]),
                ("guitar", np.r_[np.zeros(split), src[split:]]),
            ]:
                other[name] = root / (name + ".wav")
                sf.write(other[name], lane + 0.35 * backing, RATE)
            sf.write(mix, src + backing, RATE)
        else:
            sf.write(mix, src, RATE)
            other["flute" if flute else "lead"] = mix
        h = dict(
            id="chord",
            start_tick=0,
            end_tick=count * GRID,
            locked=False,
            candidates=[dict(symbol="C", pcs=[0, 4, 7], required_pcs=[], bass_pc=0)],
        )
        return (
            dict(
                schema_version=1,
                audio_sha256="test",
                duration_seconds=length / RATE,
                timing=timing,
                bars=bars,
                notes=notes,
                drums=[],
                harmonies=[h],
            ),
            other,
            mix,
            truth,
        )

    def check_line(self, setup, role, frames=None):
        from vibacappella.foreground import transcribe_foreground

        e, paths, mix, truth = setup
        actual = transcribe_foreground(e, paths, mix, {}, frames)
        check_evidence(e)
        rows = [n for n in actual if n["role"] == role]
        self.assertEqual([(n["notation_tick"], n["pitch"]) for n in rows], [(a, p) for a, _, p in truth])
        self.assertTrue(all("onset_basis" in n for n in rows))
        self.assertEqual(transcribe_foreground(e, paths, mix, {}, frames), actual)
        check_evidence(e)
        score = empty_score(e, "Fixture")
        arrange_bars(score, e, 1, len(e["bars"]))
        written = sound_events(score, "Whistle" if role == "flute" else "Lead")
        self.assertEqual([n["start"] for n in written], [a for a, _, _ in truth])
        self.assertEqual([(n["pitch"] - p) % 12 for n, (_, _, p) in zip(written, truth)], [0] * len(truth))
        self.assertTrue(all(n["end"] - n["start"] == d for n, (_, d, _) in zip(written, truth)))

    def test_two_solo_recordings_at_different_tempos_keys_and_pickups(self):
        phrases = [
            [(2, 2, 72), (4, 1, 74), (5, 3, 77), (8, 4, 75), (14, 2, 75), (16, 8, 79)],
            [(1, 1, 76), (2, 3, 72), (7, 1, 75), (8, 6, 78), (16, 4, 73), (20, 2, 77)],
        ]
        for melody, key, tempo, pickup in zip(phrases, (3, -2), (0.60, 0.41), (0, 3)):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as d:
                self.check_line(self.recording(Path(d), key, tempo, melody, True, pickup), "flute")

    def test_vocal_scoop_octave_candidate_chromatic_note_and_repeated_syllable(self):
        with tempfile.TemporaryDirectory() as d:
            cells = [(2, 2, 64), (4, 4, 67), (8, 2, 67), (10, 2, 66), (16, 4, 69)]
            self.check_line(self.recording(Path(d), -2, 0.48, cells, False), "lead")

    def test_split_stems_need_identity_and_follow_a_single_line(self):
        from vibacappella.foreground import transcribe_foreground

        with tempfile.TemporaryDirectory() as d:
            cells = [(2, 2, 77), (4, 4, 80), (9, 2, 82), (16, 4, 81), (21, 3, 77), (26, 2, 79)]
            setup = self.recording(Path(d), 2, 0.55, cells, True, divided=True)
            e, paths, mix, _ = setup
            self.assertEqual(transcribe_foreground(e, paths, mix, {}), [])
            dur = e["duration_seconds"]
            self.check_line(setup, "flute", [(t, 0.91) for t in (dur * 0.2, dur * 0.5, dur * 0.8)])

    def test_empty_stems_and_an_instrument_tag_overlapping_a_sung_phrase(self):
        from vibacappella.foreground import transcribe_foreground
        from vibacappella.instrument_tags import exposed_flute_regions

        with tempfile.TemporaryDirectory() as d:
            e, paths, mix, _ = self.recording(Path(d), 0, 0.50, [], True)
            self.assertEqual(transcribe_foreground(e, paths, mix, {}), [])
        self.assertEqual(exposed_flute_regions([(2, 0.99), (4, 0.98)], [dict(start=0.1, end=5.9)], 6.0), [])

    def test_separately_audible_voice_and_wind_are_both_written_in_a_duet(self):
        import numpy as np
        import soundfile as sf
        from vibacappella.foreground import transcribe_foreground
        for shift, pulse in ((1, 0.46), (-2, 0.66)):
            with self.subTest(key=shift), tempfile.TemporaryDirectory() as d:
                base = Path(d)
                sung, wind = base/"sung", base/"wind"
                sung.mkdir()
                wind.mkdir()
                notes = [(0,8,62), (8,12,65), (20,11,62)]
                tune = [(1,5,77), (6,8,80), (16,8,76), (24,7,79)]
                e, paths, voice, _ = self.recording(sung, shift, pulse, notes, False)
                _, _, flute, _ = self.recording(wind, shift, pulse, tune, True)
                a, sr = sf.read(voice)
                b, _ = sf.read(flute)
                mix = base/"duet.wav"
                sf.write(mix, np.clip(a+b,-1,1), sr)
                paths["other"] = flute
                dur = e["duration_seconds"]
                transcribe_foreground(e,paths,mix,{},[(dur*f,0.94) for f in (0.2,0.5,0.8)])
                score=empty_score(e,"Duet")
                arrange_bars(score,e,1,len(e["bars"]))
                lead=sound_events(score,"Lead")
                whistled=sound_events(score,"Whistle")
                self.assertTrue(any(n["pitch"]%12 == (62+shift)%12 for n in lead))
                self.assertTrue(any(n["pitch"]%12 == (80+shift)%12 for n in whistled))
                self.assertTrue(any(l["start"]<w["end"] and l["end"]>w["start"] and
                                    l["pitch"]%12 != w["pitch"]%12 for l in lead for w in whistled))

    def test_evaluation_reports_extras_misses_and_early_attacks_at_a_split(self):
        from vibacappella.melody_evaluation import compare_melodies, score_part
        from vibacappella.music import note

        score = {
            "bars": [{"start_tick": 0}],
            "timing": {"anchors": [{"tick": 0, "seconds": 0.0}, {"tick": 480, "seconds": 1.0}]},
            "score": {
                "Lead": [
                    [
                        note(60, 0, 120, "lead"),
                        note(65, 480, 120, "lead"),
                        note(67, 720, 120, "lead"),
                        note(67, 840, 120, "lead"),
                    ]
                ]
            },
        }
        reference = {
            "notes": [{"time": 0.01, "pitch": 60}, {"time": 1.03, "pitch": 70}, {"time": 1.51, "pitch": 67}],
            "windows": [{"start": 0.0, "end": 1.02, "split": "a"}, {"start": 1.02, "end": 2.0, "split": "b"}],
        }
        out = score_part(score, "Lead", reference, 0.095)
        self.assertEqual(out["a"]["played"], 1)
        self.assertEqual(out["b"]["matched_onset"], 2)
        self.assertEqual(out["b"]["matched_pitch_and_onset"], 1)
        self.assertEqual(
            (out["b"]["missed"], out["b"]["extra"], out["b"]["pitch_errors_four_semitones_or_more"]), (1, 2, 1)
        )
        score["source_sha256"] = "same recording"
        ref = dict(audio_sha256="same recording", parts={"Lead": reference}, selection_split="b")
        accurate = dict(
            score,
            score={
                "Lead": [[note(60, 0, 120, "lead"), note(70, 480, 120, "lead"), note(67, 720, 120, "lead")]]
            },
        )
        self.assertEqual(
            compare_melodies(score, accurate, ref)["part_selection"]["Lead"]["source"], "candidate"
        )
        self.assertEqual(compare_melodies(accurate, score, ref)["part_selection"]["Lead"]["source"], "previous")
