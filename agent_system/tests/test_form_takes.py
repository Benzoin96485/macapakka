import unittest
import xml.etree.ElementTree as ET
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from vibacappella.agent import MusicTools, run_agents
from vibacappella.audition import score_excerpt, write_excerpt
from vibacappella.config import load_config
from vibacappella.demo import ScriptedClient, fixture
from vibacappella.export import audit_notation
from vibacappella.form import build_form, context_for, form_for_run, phrase_ranges
from vibacappella.music import PARTS, empty_score, fill_rests, note
from vibacappella.storage import Store, digest
from vibacappella.takes import apply_take, collisions, preview_take


class FormAndTakes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.reference = fixture(Path(tmp) / "fixture.wav")

    def setUp(self):
        self.e = deepcopy(self.reference)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)
        self.cfg = load_config()
        self.settings = self.cfg["arrangement"]
        self.settings["window_bars"] = 2

    def simple_score(self):
        for h in self.e["harmonies"]:
            h["candidates"][0]["required_pcs"] = []
        score = empty_score(self.e, "Fixture")
        score["arranged_bars"] = [1, 2, 3, 4]
        for p in PARTS:
            score["score"][p] = [fill_rests([], b["duration_ticks"]) for b in score["bars"]]
        for i, h in enumerate(self.e["harmonies"]):
            bass = 36 + h["candidates"][0]["bass_pc"]
            score["score"]["Bass"][i] = [note(bass, 0, 1920, "harmonic_support")]
        return score

    def preview(self, score, a=1, b=1, style="register"):
        return preview_take(self.store, score, self.e, "Soprano", a, b, style, self.settings)

    def test_schedule_covers_sections_and_avoids_a_sustained_line(self):
        self.e["bars"][0]["section"] = "pickup"
        form = build_form(self.e, 2)
        spans = [p["bars"] for p in form["phrases"]]
        self.assertEqual([i for a, b in spans for i in range(a, b + 1)], [1, 2, 3, 4])
        self.assertEqual(spans[0], [1, 1])
        self.assertTrue(all(b - a < 2 for a, b in spans))
        boundaries = {i: ([], 0) for i in range(1, 5)}
        boundaries[3] = (["continuing"], 0)
        self.assertNotIn(3, [a for a, b in phrase_ranges(1, 4, 3, boundaries)])

    def test_unknown_silence_and_carry_are_different_observations(self):
        self.e["phrase_silences"] = [
            dict(bars=[1, 1], layer="flute", source_kind="aligned_reference", basis="rest on flute staff")
        ]
        a, b = build_form(self.e, 1)["phrases"][:2]
        self.assertEqual(
            (a["layers"]["flute"]["state"], b["layers"]["flute"]["state"]),
            ("documented_silence", "unknown"),
        )
        flute = next(n for n in self.e["notes"] if n["role"] == "flute")
        flute.update(start=1.75, end=2.375)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            build_form(self.e, 1)
        self.e.pop("phrase_silences")
        self.assertIn(flute["id"], build_form(self.e, 1)["phrases"][1]["carry_in"])

    def test_predeclared_question_detects_missing_layer_and_rejects_stale_view(self):
        target = dict(bars=[1, 1], layer="flute", reason="Is the flute carrying the phrase?")
        form = build_form(self.e, 4, review_targets=[target])
        item = form["review_queue"][0]
        self.assertEqual(
            (item["bars"], item["expected_attacks"], item["check"]), ([1, 1], 0, "find_source")
        )
        self.assertFalse(any(r["questions"] for r in context_for(form, 2, 4)["review_queue"]))
        with self.assertRaisesRegex(ValueError, "another evidence"):
            build_form(self.e, 4, {"source_sha256": self.e["audio_sha256"], "evidence_digest": "elsewhere"})
        self.store.write(
            "work/review-targets.json",
            dict(source_sha256=self.e["audio_sha256"], evidence_digest="older", targets=[target]),
        )
        with self.assertRaisesRegex(ValueError, "another recording"):
            form_for_run(self.store, self.e, 4)

    def test_transposed_return_uses_intervals_and_onset_times(self):
        for b in self.e["bars"][2:]:
            b["section"] = "return"
        ref = next(n for n in self.e["notes"] if n["role"] == "lead")
        self.e["notes"] = [
            dict(ref, id=f"v{j}-{i}", start=t + i * 0.25, end=t + i * 0.25 + 0.25, pitch=p + shift)
            for j, (t, shift) in enumerate([(0, 0), (4, 2)])
            for i, p in enumerate([60, 62, 65, 64, 67, 64])
        ]
        recall = build_form(self.e, 1)["sections"][1]["melodic_recall"]
        self.assertEqual((recall["transpose_semitones"], recall["attacks"]), (2, 6))
        for n in self.e["notes"][6:]:
            n["pitch"] = 66
        self.assertIsNone(build_form(self.e, 1)["sections"][1]["melodic_recall"])

    def test_section_direction_drives_notes_and_local_override(self):
        self.store.write("score.json", empty_score(self.e, "Direction"))
        engine = MusicTools(self.store, self.cfg, self.e, 1, 4, "arranger")
        roles = dict(Soprano="support", Alto="support", Tenor="answer")
        cast = dict(roles=roles, entry_ticks=240, release_ticks=240)
        engine.dispatch(
            "set_section_direction",
            dict(
                bar=1,
                foreground="Lead",
                cast=cast,
                texture="sustain",
                vp_style="silent",
                density=0.4,
                development="Hold the lower harmony under the returning line.",
            ),
        )
        engine.dispatch("arrange_bars", dict(start=1, end=2))
        result = engine.dispatch("arrange_bars", dict(start=3, end=4, vp_style="drive"))
        score = self.store.read("score.json")
        self.assertEqual(result["phrase_plans"]["3"]["roles"], roles)
        self.assertEqual(
            [score["phrase_plans"][str(i)]["entry_ticks"] for i in range(1, 5)], [240, 0, 0, 0]
        )
        self.assertEqual(
            [score["phrase_plans"][str(i)]["release_ticks"] for i in range(1, 5)], [0, 0, 0, 240]
        )
        self.assertFalse(any(n["pitch"] is not None for row in score["score"]["VP"][:2] for n in row))
        self.assertTrue(any(n["pitch"] is not None for row in score["score"]["VP"][2:] for n in row))
        self.assertEqual(engine.inspect_form(3, 3)["directions"]["1"]["foreground"], "Lead")

    def test_explicit_question_reopens_only_affected_review(self):
        run_agents(ScriptedClient(), self.store, self.cfg, self.e)
        previous = self.store.read("score.json")["review_notes"]
        self.store.write(
            "work/review-targets.json",
            dict(
                source_sha256=self.e["audio_sha256"],
                evidence_digest=digest(self.e),
                targets=[dict(bars=[1, 1], layer="flute", reason="Listen at the entrance")],
            ),
        )
        run_agents(ScriptedClient(), self.store, self.cfg, self.e)
        current = self.store.read("score.json")["review_notes"]
        self.assertEqual(current[:-1], previous)
        self.assertEqual((current[-1]["role"], current[-1]["bars"]), ("reviewer", [1, 2]))

        class NoCalls:
            def complete(self, *args):
                raise AssertionError("finished question repeated")

        run_agents(NoCalls(), self.store, self.cfg, self.e)

    def test_whistle_foreground_needs_flute_identity_in_that_section(self):
        self.e["bars"][0]["section"] = "intro"
        self.store.write("score.json", empty_score(self.e, "Flute"))
        tool = MusicTools(self.store, self.cfg, self.e, 1, 4, "arranger")
        direction = dict(
            foreground="Whistle",
            cast={"roles": {"Soprano": "support", "Alto": "support", "Tenor": "support"}},
            texture="sustain",
            vp_style="silent",
            density=0.4,
            development="Leave space for the flute return.",
        )
        with self.assertRaisesRegex(ValueError, "attributed flute"):
            tool.set_section_direction(bar=1, **direction)
        self.assertEqual(tool.set_section_direction(bar=3, **direction)["foreground"], "Whistle")
        for n in self.e["notes"]:
            if n["instrument"] == "flute":
                n["instrument_confidence"] = 0.3
        with self.assertRaisesRegex(ValueError, "attributed flute"):
            tool.set_section_direction(bar=3, **direction)

    def test_legacy_resume_preserves_existing_window_partition(self):
        self.e["bars"][0]["section"] = "pickup"
        self.store.write(
            "agent/arranger-0001-0002.json",
            dict(
                finished=False,
                turns=0,
                messages=[
                    {"role": "system", "content": "fixture"},
                    {"role": "user", "content": '{"role":"arranger","bars":[1,2]}'},
                ],
            ),
        )
        run_agents(ScriptedClient(), self.store, self.cfg, self.e)
        schedule = self.store.read("agent/schedule.json")
        self.assertEqual(
            (schedule["method"], schedule["windows"]), ("legacy_checkpoints", [[1, 2], [3, 4]])
        )

    def test_one_voice_variation_preserves_other_singers_and_parent(self):
        self.e["notes"] = [n for n in self.e["notes"] if n["role"] != "lead"]
        score = self.simple_score()
        score["score"]["Soprano"][0] = fill_rests([note(79, 240, 960, "harmonic_support")], 1920)
        baseline = deepcopy(score)
        result, out = self.preview(score)
        self.assertEqual(result["errors"], [])
        self.assertEqual((result["before"]["attacks"], result["after"]["attacks"]), (1, 1))
        self.assertGreater(
            result["before"]["above_preferred_seconds"], result["after"]["above_preferred_seconds"]
        )
        self.assertEqual(score, baseline)
        self.assertEqual(out["score"]["Soprano"][1:], score["score"]["Soprano"][1:])
        self.assertTrue(all(out["score"][p] == score["score"][p] for p in PARTS if p != "Soprano"))
        self.assertEqual(self.preview(score)[0]["id"], result["id"])
        self.store.write("score.json", score)
        tool = MusicTools(self.store, self.cfg, self.e, 1, 4, "reviewer")
        self.assertTrue(tool.select_phrase_take(result["id"], "Lower the long vowel")["changed"])
        self.assertFalse(tool.select_phrase_take(result["id"], "Retry")["changed"])
        self.assertEqual(self.store.read("revisions/score-00000.json"), self.store.redact(baseline))

    def test_stale_context_unknown_and_out_of_scope_take_are_rejected(self):
        score = self.simple_score()
        score["score"]["Soprano"][0] = [note(79, 0, 1920, "harmonic_support")]
        result, _ = self.preview(score)
        identifier = result["id"]

        def apply(i, a, b):
            return apply_take(self.store, score, self.e, i, a, b, "reason", self.settings)

        with self.assertRaisesRegex(ValueError, "Unknown take"):
            apply("0" * 64, 1, 4)
        with self.assertRaisesRegex(ValueError, "outside"):
            apply(identifier, 2, 4)
        score["section_directions"] = {"1": {"foreground": "Soprano"}}
        with self.assertRaisesRegex(ValueError, "parent"):
            apply(identifier, 1, 4)
        self.e["notes"][0]["confidence"] = 0.61
        with self.assertRaisesRegex(ValueError, "evidence"):
            apply(identifier, 1, 4)

    def test_cross_boundary_tie_text_and_worsened_unison_are_protected(self):
        score = self.simple_score()
        score["score"]["Soprano"][:2] = [
            [dict(note(79, 0, 1920, "harmonic_support"), tie_start=True)],
            [dict(note(79, 0, 1920, "harmonic_support"), tie_stop=True)],
        ]
        result, _ = self.preview(score, 2, 2)
        self.assertFalse(result["changed"])
        score["score"]["Lead"][0] = [note(67, 0, 1920, "harmonic_support")]
        result, _ = self.preview(score, 1, 2)
        self.assertFalse(result["changed"])
        score["score"]["Soprano"][2] = [note(79, 0, 1920, "editorial", syllable="stay")]
        self.assertFalse(self.preview(score, 3, 3)[0]["changed"])

    def test_pulse_uses_observed_attack_on_original_instrument(self):
        score = self.simple_score()
        ref = next(n for n in self.e["notes"] if n["source"] == "piano")
        self.e["notes"] = [n for n in self.e["notes"] if n["source"] != "piano"]
        notes = [
            dict(ref, id=k, start=t, end=t + 0.25, pitch=p, source=s)
            for k, t, p, s in [
                ("l", 0, 72, "piano"),
                ("off", 0.375, 76, "piano"),
                ("grid", 0.5, 76, "piano"),
                ("wrong", 0.25, 76, "guitar"),
            ]
        ]
        self.e["notes"].extend(notes)
        score["score"]["Soprano"][0] = fill_rests(
            [note(72, 0, 360, "piano", ["l"]), note(76, 360, 600, "piano", ["off"])], 1920
        )
        result, out = self.preview(score, style="pulse")
        edits = self.store.read("takes/" + result["id"] + ".json")["patch"]["edits"]
        self.assertEqual([e["selected_id"] for e in edits if e["kind"] == "source_onset"], ["grid"])
        self.assertEqual(out["score"]["Soprano"][0][1]["offset"], 480)
        self.e["notes"][-2]["attribution"] = "aligned_reference"
        self.assertFalse(self.preview(score, style="pulse")[0]["changed"])
        self.e["notes"][-2].pop("attribution")
        score["phrase_plans"] = {"1": {"articulation": "rhythmic"}}
        self.assertFalse(self.preview(score, style="pulse")[0]["changed"])
        score["phrase_plans"].clear()
        # Delaying E5 would hold C5 against B3 for the intervening sixteenth.
        self.e["notes"] = [n for n in self.e["notes"] if n["role"] != "lead"]
        score["score"]["Tenor"][0] = fill_rests([note(59, 360, 120, "harmonic_support")], 1920)
        review, out = self.preview(score, style="pulse")
        self.assertEqual(out["score"]["Soprano"][0][1]["offset"], 360)
        self.assertEqual(review["errors"], [])
        self.assertEqual(review["sonority_after"], review["sonority_before"])

    def test_octave_change_cannot_introduce_a_repeat_or_exchange_a_crossing_for_unison(self):
        score = self.simple_score()
        score["score"]["Soprano"][0] = fill_rests(
            [note(67, 0, 480, "editorial", syllable="stay"), note(79, 480, 480, "harmonic_support")], 1920
        )
        self.assertFalse(self.preview(score)[0]["changed"])
        self.assertFalse(collisions("Tenor", 65, {"Alto": 65}) <= collisions("Tenor", 77, {"Alto": 65}))

    def test_excerpt_keeps_active_key_printed_bars_tempo_and_edges(self):
        score = self.simple_score()
        score["rehearsal_marks"] = [
            dict(bar=1, fifths=-3, mode="minor"),
            dict(bar=3, text="return", fifths=1, mode="major"),
        ]
        for i in range(4):
            score["score"]["Soprano"][i] = [
                dict(note(67, 0, 1920, "harmonic_support"), tie_start=i < 3, tie_stop=i > 0)
            ]
        score["timing"]["anchors"][9]["seconds"] += 0.125
        clip = score_excerpt(score, 2, 3)
        self.assertFalse(clip["score"]["Soprano"][0][0].get("tie_stop"))
        self.assertFalse(clip["score"]["Soprano"][-1][-1].get("tie_start"))
        inv = write_excerpt(self.store.root, "excerpt", score, 2, 3)
        root = ET.parse(self.store.path("excerpt.musicxml"))
        self.assertEqual(
            [m.get("number") for m in root.findall("./part")[0].findall("measure")], ["2", "3"]
        )
        self.assertEqual([m.text for m in root.findall("./part")[0].findall(".//key/fifths")], ["-3", "1"])
        self.assertEqual(inv["tracks"][5]["program_changes"], [(0, 9, 0)])
        self.assertEqual(
            errors := audit_notation(
                clip, self.store.path("excerpt.musicxml"), self.store.path("excerpt.mid")
            ),
            [],
            errors,
        )

    def test_wrong_midi_timbre_with_correct_notes_is_detected(self):
        score = self.simple_score()
        write_excerpt(self.store.root, "mix", score, 1, 4)
        path = self.store.path("mix.mid")
        raw = path.read_bytes()
        flute = bytes([0xC6, 73])
        self.assertIn(flute, raw)
        path.write_bytes(raw.replace(flute, bytes([0xC6, 0]), 1))
        errors = audit_notation(score, self.store.path("mix.musicxml"), path)
        self.assertEqual(errors, ["MIDI rehearsal instrument or channel differs: Whistle"])

    def test_mixture_audio_finds_new_pitches_in_antiphase_stereo(self):
        from importlib.util import find_spec

        from vibacappella.acoustic_attacks import RATE, probe

        try:
            import numpy as np
        except ImportError:
            self.skipTest("Audio dependencies unavailable")
        if find_spec("scipy") is None:
            self.skipTest("Audio dependencies unavailable")
        samples = np.zeros(RATE * 2)
        onsets = ((0.3, 67), (0.7, 72), (1.1, 69))
        for at, p in onsets:
            i = np.arange(round(0.24 * RATE))
            tone = (
                0.35
                * np.sin(2 * np.pi * i / RATE * 440 * 2 ** ((p - 69) / 12))
                * np.minimum(1, np.minimum(i, len(i) - i) / 90)
            )
            start = round(at * RATE)
            samples[start : start + len(tone)] = tone
        observations = probe(np.stack([samples, -samples], axis=1), RATE)
        pitched = [n for n in observations if n["candidates"]]
        self.assertEqual([n["candidates"][0]["pitch"] for n in pitched], [67, 72, 69])
        self.assertTrue(all(abs(n["seconds"] - at) < 0.035 for n, (at, _) in zip(pitched, onsets)))
        self.assertEqual(probe(samples * 0, RATE), [])

    def test_native_mixture_candidates_have_no_singer_attribution_and_reject_stale_audio(self):
        from vibacappella.acoustic_attacks import VERSION, bar_context

        self.assertEqual(bar_context([0, 2, 4], 1.998), dict(bar=1, adjacent_bar=2))
        self.assertEqual(bar_context([0, 2, 4], 2.2), dict(bar=2, adjacent_bar=None))

        item = dict(bar=1, seconds=0.3, candidates=[{"pitch": 67, "relative_energy": 1}])
        review = dict(
            version=VERSION,
            source_sha256=self.e["audio_sha256"],
            evidence_digest=digest(self.e),
            method="fixture",
            observations=[item] * 27,
        )
        self.store.write("work/mixture-attacks.json", review)
        tool = MusicTools(self.store, self.cfg, self.e, 1, 2, "reviewer")
        first = tool.dispatch("inspect_audio_candidates", dict(start=1, end=1, view="mix/attacks"))
        self.assertEqual(
            (len(first["candidates"]), first["next_offset"], first["instrument_attribution"]),
            (24, 24, None),
        )
        self.assertEqual(tool.inspect_audio_candidates(2, 2, "mix/attacks")["total"], 0)
        review["source_sha256"] = "stale"
        self.store.write("work/mixture-attacks.json", review)
        with self.assertRaisesRegex(ValueError, "another recording"):
            tool.inspect_audio_candidates(1, 1, "mix/attacks")
