from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_composition import fixture
from test_recording_tools import Provider, call
from vibacappella.config import load_config
from vibacappella.lead_review import (
    REPORT,
    audit_lead,
    detector_consensus,
    make_cases,
    scored_lead,
    written_lead,
)
from vibacappella.lead_review_evaluation import review_accuracy
from vibacappella.lead_review_report import (
    comparison_clock,
    frozen_review,
    note_name_checks,
    review_saved_run,
)
from vibacappella.llm import OutputTruncated
from vibacappella.music import GRID, empty_score, note, tick_to_seconds
from vibacappella.storage import Store, digest, read_json

AUDIO = all(find_spec(n) for n in ("numpy", "scipy", "soundfile", "librosa"))


class ReviewProtocol(unittest.TestCase):
    def test_model_note_names_are_checked_against_midi_in_both_orders_and_allow_enharmonics(self):
        self.assertEqual(note_name_checks("G#4(68)，68（A♭4），C4（MIDI 60）"), [])
        self.assertEqual(note_name_checks("应改为C#5(69)。"), ["MIDI 69 的音名为 A4，模型理由中写作 C#5。"])
        self.assertEqual(note_name_checks("71（C5）"), ["MIDI 71 的音名为 B4，模型理由中写作 C5。"])

    def test_listening_uses_rendered_file_zero_and_both_sets_of_tempo_changes(self):
        e, _ = fixture()
        score = empty_score(e, "Historical clock")
        last = e["timing"]["anchors"][-1]
        score["playback_timing"] = {
            "anchors": [
                dict(tick=0, seconds=7),
                dict(tick=GRID, seconds=7.2),
                dict(tick=last["tick"], seconds=17),
            ]
        }
        anchors = comparison_clock(e, score)
        self.assertEqual(anchors[0], [0.4, 0])
        self.assertEqual(anchors[1], [round(tick_to_seconds(e, GRID), 6), 0.2])
        self.assertEqual(anchors[-1], [round(last["seconds"], 6), 10])
        self.assertEqual(len(anchors), len(e["timing"]["anchors"]) + 1)

    def test_before_accepting_a_verdict_every_case_has_a_successful_measurement_and_resumes(self):
        e, _ = fixture()
        notes = written_lead(e)
        row = dict(
            finding="stable_offset",
            semitones_from_reference=-2,
            usable_frames=14,
            level_db=-6,
            independent_entry=None,
            sustained_across_attack=False,
            nearest_pitched_transient=None,
        )
        scan = {
            "vocals": dict(
                duration=e["duration_seconds"], usable_seconds=1, notes=[row for _ in notes], segments=[]
            )
        }

        def model(i, available, messages):
            ids = [r["id"] for r in json.loads(messages[1]["content"])["brief"]["cases"]]
            response = {
                "findings": [dict(id=x, verdict="likely_error", reason="声学音高较低。") for x in ids]
            }
            if i == 1 or i == 3:
                return [call(i, "reviewlead", response)]
            return [call(i, "inspect_lead_cases", {})]

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            cfg = load_config()
            client = Provider(model)
            with patch("vibacappella.lead_review.scan_recording", return_value=({"vocals": "a"}, scan)):
                before = digest(e)
                report = audit_lead(store, store, cfg, e, client)
                self.assertEqual(digest(e), before)
                self.assertEqual(report["stages"][0]["probe_calls"], 1)
                self.assertEqual(report["findings"][0]["kind"], "pitch")
                self.assertEqual(report["coverage"]["llm_cases"], 1)
                self.assertIn("Read every case", str(client.calls[1][1][-1]))
                other = Provider(model)
                self.assertEqual(audit_lead(store, store, cfg, e, other), report)
                self.assertEqual(other.calls, [])

    def test_truncated_batch_splits_without_losing_or_reviewing_a_case_twice(self):
        e, _ = fixture()
        stored = written_lead(e)[0]
        cases = [
            dict(id=f"L{i:03}", kind="spot_check", time=stored["start"] + i, bar=1) for i in range(1, 4)
        ]

        def model(i, available, messages):
            batch = json.loads(messages[1]["content"])["brief"]["cases"]
            if len(batch) > 1:
                raise OutputTruncated("test length")
            if messages[-1]["role"] != "tool":
                return [call(i, "inspect_lead_cases", {})]
            return [
                call(
                    i,
                    "reviewlead",
                    {"findings": [dict(id=batch[0]["id"], verdict="uncertain", reason="证据不足。")]},
                )
            ]

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            with (
                patch(
                    "vibacappella.lead_review.scan_recording",
                    return_value=({"vocals": "a"}, {"vocals": {}}),
                ),
                patch("vibacappella.lead_review.make_cases", return_value=(cases, {})),
            ):
                result = audit_lead(store, store, load_config(), e, Provider(model))
                self.assertEqual([r["id"] for r in result["findings"]], [c["id"] for c in cases])
                self.assertEqual(len(result["stages"]), 3)
                cached = Provider(model)
                self.assertEqual(audit_lead(store, store, load_config(), e, cached), result)
                self.assertFalse(cached.calls)

    def test_unavailable_does_not_claim_a_review_or_consume_provider_calls(self):
        e, _ = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            client = Provider(lambda *args: self.fail("No live source"), max_probes_per_stage=0)
            result = audit_lead(store, store, load_config(), e, client)
            self.assertEqual(result["status"], "unavailable")
            self.assertTrue(result["limitation"])
            self.assertEqual(result["stages"], [])

    def test_distinct_initial_detectors_cannot_reuse_events_or_count_one_output_twice(self):
        def note(identity, source, onset, pitch):
            return dict(
                id=identity,
                source=source,
                role="candidate",
                confidence=0.8,
                start=onset,
                end=onset + 0.22,
                pitch=pitch,
                detector_attribution={"role": "lead"},
            )

        a = note("game:1", "lead", 1.02, 62)
        b = note("vocals:1", "vocals", 1.03, 62)
        e = {"notes": [a, b, note("game:2", "lead", 1.05, 62)]}
        self.assertEqual([p["ids"] for p in detector_consensus(e)], [["game:1", "vocals:1"]])
        self.assertEqual(detector_consensus({"notes": [b, dict(b, id="another")]}), [])
        # Derived foreground/backing events retain the vocal stem as their source.
        # They can already incorporate GAME, so cannot confirm an independent detector.
        decoded = dict(b, id="melody:lead:42", estimator="recording_melody", role="backing")
        self.assertEqual(detector_consensus({"notes": [a, decoded, dict(a, source="vocals")]}), [])

    def test_mismatched_frozen_finding_cannot_be_exported(self):
        e, _ = fixture()
        score = empty_score(e, "draft")
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            review = dict(
                audio_sha256=e["audio_sha256"], evidence_digest=digest(e), written_digest=digest([])
            )
            store.write(REPORT, review)
            generation = dict(lead_review_digest=digest(review))
            self.assertEqual(frozen_review(store, generation, e, score), review)
            store.write(REPORT, dict(review, written_digest="old"))
            with self.assertRaisesRegex(ValueError, "must agree"):
                frozen_review(store, generation, e, score)

    def test_legacy_reviews_follow_the_actual_frozen_staff_and_preserve_previous_editions(self):
        e, _ = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            s = Store(tmp)
            s.write("evidence.json", e)
            s.write("config.json", load_config())
            s.write(
                "state.json",
                dict(input="original.wav", input_sha256=e["audio_sha256"], evidence_hash=digest(e)),
            )
            pages = []
            for pitch in (60, 62):
                score = empty_score(e, "Archived edition")
                score["score"]["Lead"][0].append(note(pitch, 0, GRID, "lead"))
                fingerprint = digest(score)
                s.write("score.json", score)
                s.write(
                    "generation.json",
                    dict(
                        audio_sha256=e["audio_sha256"], evidence_digest=digest(e), score_digest=fingerprint
                    ),
                )
                s.write(
                    "validation.json",
                    dict(passed=True, scope=[1, len(score["bars"])], score_digest=fingerprint),
                )
                with patch(
                    "vibacappella.llm.Client", return_value=Provider(lambda *a: self.fail("No audio"))
                ):
                    page = review_saved_run(s)
                pages.append(page)
                report = read_json(page.with_name("lead-review.json"))
                self.assertEqual(report["written_digest"], digest(scored_lead(score)))
                self.assertNotEqual(report["written_digest"], digest(written_lead(e)))
                self.assertEqual(digest(s.read("score.json")), fingerprint)
            self.assertNotEqual(pages[0], pages[1])
            self.assertTrue(all(p.is_file() for p in pages))

    @unittest.skipUnless(AUDIO, "requires audio environment")
    def test_detection_metrics_require_correct_error_type_and_unique_reference(self):
        e, _ = fixture()
        # Empty staff leaves one genuine missing note in the held-out window.
        score = empty_score(e, "example")
        ref = dict(notes=[dict(time=1.0, pitch=60)], windows=[dict(start=0.5, end=2.0, split="held_out")])
        case = dict(
            kind="missing", written_id=None, verdict="likely_error", time=0.99, candidate_pitch=60, id="L1"
        )
        report = dict(
            findings=[case, dict(case, id="L2", time=1.02), dict(case, id="L3", time=1.01, kind="onset")]
        )
        results = review_accuracy(score, report, ref)["results"]["held_out"]["likely_error"]
        self.assertEqual(
            (results["reference_errors"], results["flagged"], results["matched"], results["false_alarms"]),
            (1, 3, 1, 2),
        )


@unittest.skipUnless(AUDIO, "requires audio environment")
class IndependentRecordingTests(unittest.TestCase):
    def test_audio_exposes_added_missing_wrong_and_displaced_attacks_in_two_keys_and_tempos(self):
        import numpy as np
        import soundfile as sf
        from vibacappella.lead_audio import measurements

        with tempfile.TemporaryDirectory() as tmp:
            for meter, pulse, transpose, early in [(4, 0.58, 0, 1), (3, 0.48, 5, 1)]:
                with self.subTest(meter=meter, transpose=transpose):
                    e, _ = fixture(meter, pulse, transpose)

                    def at(cell):
                        return tick_to_seconds(e, cell * GRID)

                    true = [(2, 5, 60), (7 + transpose % 2, 10, 64), (13, 16, 67), (21, 24, 65)]
                    sr = 22050
                    audio = np.zeros(round((e["duration_seconds"] + 0.01) * sr))
                    for a, b, p in true:
                        x, y = round(at(a) * sr), round(at(b) * sr)
                        t = np.arange(y - x) / sr
                        phase = 2 * np.pi * (440 * 2 ** ((p + transpose - 69) / 12)) * t
                        env = np.minimum(1.0, t / 0.017) * np.minimum(1.0, (len(t) / sr - t) / 0.025)
                        audio[x:y] = 0.4 * env * (np.sin(phase) + 0.3 * np.sin(2 * phase))
                    path = Path(tmp) / f"{meter}.wav"
                    sf.write(path, audio, sr)
                    scored = [(2, 5, 62), (13 - early, 16, 67), (21, 24, 65), (27, 29, 62)]
                    notes = [
                        dict(id=str(i), tick=a * GRID, start=at(a), end=at(b), pitch=p + transpose)
                        for i, (a, b, p) in enumerate(scored)
                    ]
                    scan = measurements(path, notes)
                    cases, _ = make_cases(dict(e, notes=[]), notes, {"vocals": scan})
                    identified = {(c["kind"], c["written_id"]) for c in cases}
                    self.assertTrue(
                        {("pitch", "0"), ("onset", "1"), ("extra", "3")} <= identified, identified
                    )
                    self.assertTrue(
                        any(
                            c["kind"] == "missing"
                            and c["candidate_pitch"] == 64 + transpose
                            and abs(c["time"] - at(true[1][0])) < 0.09
                            for c in cases
                        ),
                        cases,
                    )
                    self.assertFalse(
                        any(c["written_id"] == "2" and c["kind"] != "spot_check" for c in cases)
                    )
