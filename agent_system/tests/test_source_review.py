import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from vibacappella.arrange import arrange_bars, events_from_cells, join_barline
from vibacappella.demo import fixture
from vibacappella.fidelity import carry_common_tone, inspect_fidelity, transition_at
from vibacappella.music import (
    GRID,
    TPQ,
    contour_octave,
    empty_score,
    fill_rests,
    note,
    singing_range,
    sound_events,
)
from vibacappella.phrasing import BarVoices, motion_line, phrase_plan
from vibacappella.reviewed_sources import reviewed_evidence
from vibacappella.source_review import match_note, notation_comparison
from vibacappella.storage import digest


class SourceReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.original = fixture(Path(tmp) / "audio.wav")

    def setUp(self):
        self.e = copy.deepcopy(self.original)
        self.s = empty_score(self.e, "source review")

    def set_bar(self, part, bar, events):
        self.s["score"][part][bar - 1] = fill_rests(events, self.s["bars"][bar - 1]["duration_ticks"])

    def test_exposed_arpeggio_keeps_the_low_attack_and_relative_octaves(self):
        self.e["notes"] = []
        # The exposed figure occurs in the second measure of a different piece and key.
        for i, p in enumerate((77, 81, 84)):
            self.e["notes"].append(
                {
                    "id": f"k{i}",
                    "source": "piano",
                    "role": "candidate",
                    "instrument": "piano",
                    "pitch": p,
                    "start": 2 + i * 0.5,
                    "end": 2 + (i + 1) * 0.5,
                    "confidence": 0.88,
                }
            )
        self.e["notes"].append(
            {
                "id": "sustain",
                "source": "piano",
                "role": "candidate",
                "instrument": "piano",
                "pitch": 65,
                "start": 0,
                "end": 2,
                "confidence": 0.92,
            }
        )
        arrange_bars(self.s, self.e, 1, 2)
        attacks = [n for n in sound_events(self.s, "Soprano") if n["start"] >= 1920]
        self.assertEqual([(n["start"], n["pitch"]) for n in attacks], [(1920, 65), (2400, 69), (2880, 72)])
        figures = inspect_fidelity(self.s, self.e, 2, 2)["figures"]
        self.assertTrue(figures[0]["all_attacks"] and figures[0]["contour_preserved"])
        # Simulate a score that retains the IDs and pitch classes but ties away the new attack.
        left, right = self.s["score"]["Soprano"][:2]
        left[-1]["tie_start"] = right[0]["tie_stop"] = True
        right[0]["pitch"] = left[-1]["pitch"]
        self.assertFalse(inspect_fidelity(self.s, self.e, 2, 2)["figures"][0]["all_attacks"])

    def test_two_identical_structural_attacks_survive_cell_and_bar_merging(self):
        a = note(64, 0, GRID, "piano", ["a"])
        b = note(64, 0, GRID, "piano", ["b"])
        self.assertEqual(len(events_from_cells([a, a, b, b], True, {"a", "b"})), 2)
        for bar, ev in enumerate((a, b), 1):
            self.set_bar("Soprano", bar, [dict(ev, duration=1920)])
        plans = {str(i): phrase_plan(None) for i in (1, 2)}
        join_barline(self.s, 1, plans, {"a": 0, "b": 1920}, {"a", "b"})
        self.assertFalse(self.s["score"]["Soprano"][0][-1].get("tie_start"))

    def test_readability_counts_tied_glyphs_and_real_attacks_separately(self):
        self.set_bar(
            "Tenor",
            1,
            [note(61, 3 * GRID, 7 * GRID, "harmonic_support"), note(62, 15 * GRID, GRID, "editorial")],
        )
        self.set_bar("Tenor", 2, [dict(note(62, 0, GRID, "editorial"), tie_stop=True)])
        self.s["score"]["Tenor"][0][-1]["tie_start"] = True
        self.set_bar("Alto", 2, [note(65, GRID, GRID, "editorial")])
        rev = inspect_fidelity(self.s, self.e, 1, 2)
        self.assertEqual(
            [(r["part"], r["pitch"]) for r in rev["rhythm"] if "short_attack" in r["issues"]], [("Alto", 65)]
        )
        self.assertTrue(
            any(r["part"] == "Tenor" and r["pitch"] == 61 for r in rev["printed_tied_sixteenths"])
        )

    def test_comfort_register_and_explicit_timbral_exception(self):
        self.assertEqual(singing_range("Soprano")[1], 76)
        self.assertEqual(singing_range("Soprano", "bright foreground vowel")[1], 81)
        self.assertEqual(contour_octave([77, 79, 81], "Soprano"), -1)
        self.assertEqual(contour_octave([77, 79, 81], "Soprano", "bright foreground vowel"), 0)
        self.set_bar("Soprano", 1, [note(80, 0, TPQ, "harmonic_support")])
        self.s["phrase_plans"] = {"1": phrase_plan({"soprano_highlight": "foreground at the peak"})}
        row = inspect_fidelity(self.s, self.e, 1, 1)["soprano_above_E5"][0]
        self.assertEqual(row["highlight"], "foreground at the peak")

    def test_source_pulse_and_deliberate_sixteenths(self):
        def generated(articulation):
            v = BarVoices(1920, {"Soprano": 68}, [i * 0.1 for i in range(17)])
            rows = [
                (
                    3,
                    4,
                    {"source": "guitar", "id": "a", "pitch": 68, "confidence": 0.7, "start": 0.3, "end": 0.4},
                ),
                (
                    4,
                    8,
                    {"source": "guitar", "id": "b", "pitch": 74, "confidence": 0.9, "start": 0.4, "end": 0.8},
                ),
                (
                    8,
                    11,
                    {"source": "piano", "id": "c", "pitch": 72, "confidence": 0.9, "start": 0.8, "end": 1.1},
                ),
            ]
            motion_line(
                v,
                rows,
                "Soprano",
                16,
                phrase_plan({"articulation": articulation, "line_source": "guitar"}),
                "flow",
                1,
            )
            return {s for cell in v.cells["Soprano"] if cell for s in cell["source_ids"]}

        self.assertEqual(generated("connected"), {"b"})
        self.assertIn("a", generated("rhythmic"))

    def test_shared_tone_crosses_boundary_without_changing_source_or_harmony(self):
        self.s["rehearsal_marks"] = [
            {"bar": 1, "fifths": 0, "mode": "major"},
            {"bar": 2, "fifths": 1, "mode": "major"},
        ]
        shared = 67
        self.set_bar("Alto", 1, [note(shared, 960, 720, "harmonic_support")])
        self.set_bar("Alto", 2, [])
        self.set_bar("Lead", 2, [note(71, 0, 480, "lead", ["lead"])])
        chords = copy.deepcopy(self.s["harmonies"])
        lead = copy.deepcopy(self.s["score"]["Lead"])
        self.assertEqual(inspect_fidelity(self.s, self.e, 1, 1)["key_changes"][0]["bar"], 2)
        carry_common_tone(self.s, 2, "Alto", TPQ, "Let the fifth become the new root")
        self.assertEqual(transition_at(self.s, 2)["tied_common_tones"], ["Alto"])
        self.assertEqual(self.s["harmonies"], chords)
        self.assertEqual(self.s["score"]["Lead"], lead)

    def test_transition_rejects_collisions_without_mutating_score(self):
        self.set_bar("Alto", 1, [note(67, 960, 720, "harmonic_support")])
        self.set_bar("Alto", 2, [])
        self.set_bar("Lead", 2, [note(67, 0, TPQ, "lead", ["source"])])
        old = copy.deepcopy(self.s)
        with self.assertRaises(ValueError):
            carry_common_tone(self.s, 2, "Alto", TPQ, "Audition a held common tone")
        self.assertEqual(self.s, old)

    def test_audio_comparison_checks_absolute_pitch_and_onset_separately(self):
        def candidate(pitch, start):
            return {"id": "det", "start": start, "end": 1.5, "pitch": pitch, "confidence": 0.8}

        n = {"start": 0.75, "end": 1.25, "pitch": 60, "source_pitch": 72}
        for p, t, status in [(72, 0.8, "attack"), (72, 0.2, "sustain_only"), (60, 0.75, "octave_candidate")]:
            self.assertEqual(match_note(n, [candidate(p, t)], [t])["status"], status)
        checks = notation_comparison(self.s, self.e, {"bs/vocals": [candidate(88, 0.75)]})
        self.assertTrue(all(n["view_attacks"] < 2 for n in checks["notes"]))
        self.assertEqual(checks["additional_candidates"]["bs/vocals"][0]["id"], "det")

    def test_reviewed_layer_and_original_observations_remain_traceable(self):
        n = {"id": "det", "pitch": 81, "start": 0.5, "end": 0.9, "confidence": 0.67, "bar": 1}
        r = {
            "source_sha256": self.e["audio_sha256"],
            "evidence_digest": digest(self.e),
            "transcriptions": {"bs/accompaniment": {}},
            "notes": [],
            "additional_candidates": {"bs/accompaniment": [n]},
        }
        phrase = {
            "bars": [1, 1],
            "layer": "flute",
            "view": "bs/accompaniment",
            "candidate_ids": ["det"],
            "listening_basis": "Identified flute articulation in the recording and residual",
            "instrument_confidence": 0.9,
        }
        selected = {"evidence_digest": digest(self.e), "phrases": [phrase]}
        revised = reviewed_evidence(self.e, r, selected)
        self.assertEqual(len(revised["notes"]), len(self.e["notes"]) + 1)
        accepted = revised["notes"][-1]
        self.assertEqual(
            (accepted["confidence"], accepted["instrument_confidence"], accepted["source_pitch"]),
            (0.67, 0.9, 81),
        )
        self.assertEqual(revised["provenance"]["source_reviews"][0]["parent_evidence_digest"], digest(self.e))
        other = copy.deepcopy(selected)
        other["phrases"][0]["bars"] = [2, 2]
        with self.assertRaises(ValueError):
            reviewed_evidence(self.e, r, other)

    def test_one_detected_attack_cannot_verify_two_written_articulations(self):
        self.e["notes"] = [
            {
                "id": f"p{i}",
                "source": "piano",
                "instrument": "piano",
                "role": "candidate",
                "start": t,
                "end": t + 0.25,
                "pitch": 68,
                "confidence": 0.8,
            }
            for i, t in enumerate((0.5, 0.57))
        ]
        detected = {"id": "one", "pitch": 68, "start": 0.51, "end": 0.85, "confidence": 0.85}
        r = notation_comparison(self.s, self.e, {"demucs/piano": [detected], "bs/accompaniment": [detected]})
        self.assertEqual([n["view_attacks"] for n in r["notes"]], [2, 0])
        self.assertEqual(r["notes"][1]["checks"]["bs/accompaniment"]["status"], "shared_detection")

    def test_an_unfit_feature_cannot_silently_fold_an_individual_note(self):
        self.e["notes"] = [
            {
                "id": f"p{i}",
                "source": "piano",
                "instrument": "piano",
                "role": "candidate",
                "phrase_feature": "piano_theme",
                "start": i * 0.5,
                "end": (i + 1) * 0.5,
                "pitch": p,
                "confidence": 0.9,
            }
            for i, p in enumerate((60, 72, 84))
        ]
        result = arrange_bars(self.s, self.e, 1, 1)
        self.assertTrue(result["unvoiced_figure_notes"])
        notes = sound_events(self.s, "Soprano")
        self.assertTrue(all(e["pitch"] <= 76 for e in notes))
        by_id = {n["id"]: n["pitch"] for n in self.e["notes"]}
        self.assertEqual(len({n["pitch"] - by_id[n["source_ids"][0]] for n in notes if n["source_ids"]}), 1)

    def test_native_tools_read_registered_source_views_and_reject_stale_evidence(self):
        from vibacappella.agent import MusicTools
        from vibacappella.storage import Store

        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.write("score.json", self.s)
            store.write(
                "work/source-review.json",
                {
                    "source_sha256": self.e["audio_sha256"],
                    "evidence_digest": digest(self.e),
                    "notes": [{"bar": 2, "id": "probe"}],
                    "additional_candidates": {"bs/vocals": [{"id": "line", "bar": 2}]},
                },
            )
            tools = MusicTools(store, {}, self.e, 1, 4, "reviewer")
            self.assertEqual(
                tools.dispatch("inspect_fidelity", {"start": 2, "end": 2})["audio_checks"][0]["id"], "probe"
            )
            self.assertEqual(
                tools.dispatch("inspect_audio_candidates", {"start": 2, "end": 2, "view": "bs/vocals"})[
                    "candidates"
                ][0]["id"],
                "line",
            )
            self.e["notes"][0]["confidence"] = 0.1
            with self.assertRaises(ValueError):
                tools.inspect_audio_candidates(2, 2, "bs/vocals")

    def test_alignment_rejects_a_time_shift_even_when_stem_duration_matches(self):
        try:
            from importlib.util import find_spec

            import numpy as np
            import soundfile as sf
        except ImportError:
            self.skipTest("Waveform alignment runs in the audio environment")
        if find_spec("scipy") is None:
            self.skipTest("SciPy supplies the waveform alignment check")
        from vibacappella.source_review import check_alignment

        sr = 11025
        signal = np.random.default_rng(111).normal(0, 0.1, sr * 5).astype("float32")
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            sf.write(p / "a.wav", signal, sr, subtype="FLOAT")
            sf.write(p / "aligned.wav", signal, sr, subtype="FLOAT")
            self.assertTrue(
                all(
                    x["lag_ms"] == 0 for x in check_alignment(p / "a.wav", {"mix": p / "aligned.wav"}, "test")
                )
            )
            shifted = np.roll(signal, sr // 10)
            sf.write(p / "late.wav", shifted, sr, subtype="FLOAT")
            with self.assertRaises(ValueError):
                check_alignment(p / "a.wav", {"mix": p / "late.wav"}, "test")
