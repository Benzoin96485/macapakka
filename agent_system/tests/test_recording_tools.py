"""Optional measurements, deterministic source clocks and real tool-result dialogue."""

from copy import deepcopy
from importlib.util import find_spec
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave
from array import array

from vibacappella.composition import compose_plan
from vibacappella.config import load_config
from vibacappella.phrase_score import realize_composition
from vibacappella.probe_worker import measure_note
from vibacappella.recording_arranger import run_recording_arranger
from vibacappella.recording_tools import RecordingTools
from vibacappella.storage import Store, digest, sha256
from vibacappella.tool_dialogue import request
from test_composition import fixture

try:
    import numpy as np
except ImportError:
    np = None

WAVEFORM_DEPS = np is not None and all(
    find_spec(name) is not None for name in ("librosa", "soundfile", "scipy")
)


def call(number, name, args):
    return {
        "id": f"c{number}_{name}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


class Provider:
    model = "test/composer"

    def __init__(self, reply, **limits):
        self.reply = reply
        self.cfg = {"max_turns_per_window": 9, "max_probes_per_stage": 5, **limits}
        self.calls = []

    def complete(self, messages, schemas):
        self.calls.append(([s["function"]["name"] for s in schemas], deepcopy(messages)))
        result = self.reply(len(self.calls), self.calls[-1][0], messages)
        return {"role": "assistant", "content": None, "tool_calls": result}


class OptionalRecordingTools(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.s = Store(Path(temp.name) / "recording")
        self.o = Store(Path(temp.name) / "consultation")
        self.cfg = load_config()
        self.cfg["analysis"].update(python=sys.executable, separation="none", probe_demucs_model="")
        self.e, self.plan = fixture()
        self.tools = RecordingTools(self.s, self.o, self.cfg, self.e)

    def ask(self, provider, tools=None):
        return request(
            provider,
            self.o,
            "answer",
            "Answer the musical question",
            {"question": "scope"},
            {"text": {"type": "string"}},
            lambda ans: None,
            tools or self.tools,
        )

    def test_model_can_skip_and_unavailable_takes_are_not_advertised(self):
        prev = digest(self.e)
        p = Provider(lambda i, names, msg: [call(i, "answer", {"text": "Done"})])
        self.ask(p)
        self.assertNotIn("inspect_score", p.calls[0][0])
        self.assertNotIn("check_note_pitch", p.calls[0][0])
        self.assertNotIn("transcribe_passage", p.calls[0][0])
        self.assertIn("inspect_recording", p.calls[0][0])
        self.assertEqual(self.o.read("agent/composition/answer.json")["probe_calls"], 0)
        self.assertEqual(digest(self.e), prev)
        p2 = Provider(lambda *args: self.fail("the cached answer unnecessarily called the provider"))
        self.assertEqual(self.ask(p2), {"text": "Done"})
        disabled = Provider(
            lambda i, names, msg: [call(i, "answer", {"text": "Done"})], max_probes_per_stage=0
        )
        self.ask(disabled)
        self.assertEqual(disabled.calls[0][0], ["answer"])

    def test_multiple_reads_mixed_with_submit_then_resume_without_repeating_them(self):
        args = {"start_bar": 1, "end_bar": 1, "layer": "harmony"}

        def reply(i, names, msg):
            if i == 1:
                return [call(i, "inspect_recording", args), call(i, "answer", {"text": "premature"})]
            raise TimeoutError("temporary provider failure")

        with self.assertRaises(TimeoutError):
            self.ask(Provider(reply))

        def resume(i, names, msg):
            results = [m for m in msg if m["role"] == "tool"]
            self.assertEqual([r["tool_call_id"] for r in results], ["c1_inspect_recording", "c1_answer"])
            self.assertIn("candidates", results[0]["content"])
            self.assertIn("Read the tool results", results[1]["content"])
            return [call(i + 1, "answer", {"text": "read the measured harmony"})]

        self.assertEqual(self.ask(Provider(resume))["text"], "read the measured harmony")
        receipt = self.o.read("agent/composition/answer.json")
        self.assertEqual([t["tool"] for t in receipt["observations"]], ["inspect_recording"])
        self.assertEqual(receipt["probe_calls"], 1)

    def test_invalid_requests_return_a_result_and_exhausted_budget_still_allows_submit(self):
        def reply(i, names, msg):
            if i == 1:
                return [call(i, "inspect_recording", {"start_bar": 0, "end_bar": 2, "layer": "lead"})]
            self.assertEqual(names, ["answer"])
            self.assertTrue(
                any(
                    "consecutive existing bars" in m.get("content", "")
                    for m in msg
                    if m["role"] == "tool"
                )
            )
            return [call(i, "answer", {"text": "no valid measurement"})]

        self.ask(Provider(reply, max_probes_per_stage=1))
        self.assertEqual(self.o.read("agent/composition/answer.json")["observations"], [])

    def test_optional_tools_in_the_normal_composer_cover_each_stage_and_each_take(self):
        e, base = self.e, self.plan
        e.update(composition_format="phrase-score/1", provenance={"stems": {}})
        self.cfg["arrangement"].update(title="Fixture", max_phrase_seconds=10)
        before = digest(e)
        base["phrases"][-1]["tracks"]["Alto"] = ["call"]
        written = 0

        def reply(i, available, msg):
            nonlocal written
            end = available[-1]
            observation = any(m["role"] == "tool" for m in msg)
            if not observation:
                if end == "select":
                    self.assertIn("inspect_score", available)
                    choices = [
                        dict(start_bar=1, end_bar=1, focus="notes", part="Alto", take=k)
                        for k in ("draft", "alternative")
                    ]
                    return [call(i + j, "inspect_score", args) for j, args in enumerate(choices)]
                if end == "develop":
                    return [
                        call(
                            i,
                            "inspect_score",
                            dict(start_bar=1, end_bar=1, focus="texture", take="draft"),
                        )
                    ]
                self.assertNotIn("inspect_score", available)
                return [call(i, "inspect_recording", dict(start_bar=1, end_bar=1, layer="lead"))]
            if end == "direct":
                return [call(i, end, base["form"])]
            if end == "compose":
                rows = base["phrases"][written : written + 2]
                written += len(rows)
                return [
                    call(
                        i,
                        end,
                        {
                            "motifs": [],
                            "phrases": [{k: v for k, v in r.items() if k != "motifs"} for r in rows],
                        },
                    )
                ]
            if end == "develop":
                return [
                    call(
                        i,
                        end,
                        {
                            "alternatives": [
                                {
                                    "section": 1,
                                    "reason": "change the order of the opening notes",
                                    "motifs": [],
                                    "lines": [{"part": "Alto", "sequence": ["rev(call)"]}],
                                }
                            ]
                        },
                    )
                ]
            if end == "select":
                readings = [json.loads(m["content"]) for m in msg if m["role"] == "tool"]
                self.assertNotEqual(readings[0]["rows"][0]["pitch"], readings[1]["rows"][0]["pitch"])
                return [
                    call(
                        i,
                        end,
                        {
                            "decisions": [
                                {
                                    "section": 1,
                                    "take": "alternative",
                                    "reason": "The falling contour leaves room.",
                                }
                            ]
                        },
                    )
                ]
            self.fail(end)

        p = Provider(reply)
        result = compose_plan(p, self.o, e, "Fixture", 10, self.cfg)
        self.assertEqual(result["phrases"][0]["tracks"]["Alto"], ["rev(call)"])
        self.assertEqual(digest(e), before)
        for stage in ("direct", "compose-001", "compose-003", "develop", "select"):
            record = self.o.read(f"agent/composition/{stage}.json")
            self.assertGreaterEqual(record["probe_calls"], 1)
            self.assertEqual(
                self.o.read("agent/composition/takes.json")["recording_tool_calls"][stage],
                record["probe_calls"],
            )
        p2 = Provider(lambda *args: self.fail("new call while replaying decisions"))
        run_recording_arranger(p2, self.o, self.cfg, e)
        generation = self.o.read("generation.json")
        self.assertEqual(result, generation["section_plan"])
        self.assertEqual(generation["recording_tool_calls"]["select"], 2)
        self.assertEqual(generation["score_digest"], digest(self.o.read("score.json")))

    @unittest.skipIf(np is None, "audio test dependencies")
    def test_frames_distinguish_stable_offset_glide_and_silence(self):
        t = np.arange(0, 1, 0.02)
        n = {"start": 0, "end": 1, "pitch": 62}
        for offset in (-1, 0, 1):
            r = measure_note(t, np.full(len(t), 62 + offset), np.ones(len(t), bool), n)
            self.assertEqual((r["finding"], r["semitones_from_reference"]), ("stable_offset", offset))
        slide = measure_note(t, 60 + 2 * t, np.ones(len(t), bool), n)
        self.assertEqual(slide["finding"], "moving_or_mixed_pitch")
        self.assertEqual(
            measure_note(t, 62 + 0 * t, np.zeros(len(t), bool), n)["finding"], "insufficient_voicing"
        )

    @unittest.skipUnless(WAVEFORM_DEPS, "audio test dependencies")
    def test_real_worker_uses_source_seconds_across_meters_and_caches_pitch_hypotheses(self):
        for meter, period, tonic in [(3, 0.44, 2), (4, 0.63, 0)]:
            e, plan = fixture(meter, period, tonic)
            p = self.s.path(f"fixture-{meter}.wav")
            sr = 22050
            n = e["notes"][0]
            desired = n["pitch"] + 1
            a, b = n["start"], n["end"]
            raw = array(
                "h",
                (
                    round(15000 * math.sin(2 * math.pi * 440 * 2 ** ((desired - 69) / 12) * i / sr))
                    if a <= i / sr < b
                    else 0
                    for i in range(round(e["duration_seconds"] * sr))
                ),
            )
            with wave.open(str(p), "wb") as file:
                file.setparams((1, 2, sr, 0, "NONE", "not compressed"))
                file.writeframes(raw.tobytes())
            e["audio_sha256"] = sha256(p)
            self.s.write("state.json", {"input": p.name, "input_sha256": e["audio_sha256"]})
            tools = RecordingTools(self.s, self.o, self.cfg, e)
            score = realize_composition(e, plan, "rubato control")
            tools.set_scores(draft=score)
            events = tools.dispatch(
                "inspect_score", dict(start_bar=2, end_bar=2, take="draft", focus="notes", part="Lead")
            )
            self.assertNotAlmostEqual(
                events["rows"][0]["recording_seconds"], events["rows"][0]["rehearsal_seconds"], places=2
            )
            kwargs = {"note_ids": ["voice"], "views": ["mix"]}
            value = tools.dispatch("check_note_pitch", kwargs)
            finding = value["notes"][0]["views"]["mix"]
            self.assertEqual(finding["finding"], "stable_offset")
            self.assertAlmostEqual(finding["median_cents"], 100, delta=18)
            self.assertEqual(value["notes"][0]["recording_seconds"], [round(a, 4), round(b, 4)])
            alt = tools.dispatch("check_note_pitch", {**kwargs, "reference_midi": desired})
            self.assertTrue(alt["measurements"]["mix"]["cached"])
            self.assertEqual(
                value["measurements"]["mix"]["measurement"], alt["measurements"]["mix"]["measurement"]
            )
            self.assertAlmostEqual(alt["notes"][0]["views"]["mix"]["median_cents"], 0, delta=18)
            # A missed note can be probed directly, independent of any saved note ID.
            interval = dict(recording_seconds=[a + 0.01, b], views=["mix"], reference_midi=desired)
            unnamed = tools.dispatch("check_note_pitch", interval)
            self.assertIsNone(unnamed["notes"][0]["source_midi"])
            self.assertAlmostEqual(unnamed["notes"][0]["views"]["mix"]["median_cents"], 0, delta=18)
            alt_interval = tools.dispatch("check_note_pitch", {**interval, "reference_midi": desired + 1})
            self.assertTrue(alt_interval["measurements"]["mix"]["cached"])
            self.assertAlmostEqual(
                alt_interval["notes"][0]["views"]["mix"]["median_cents"], -100, delta=18
            )
            only_mix = tools.dispatch("check_note_pitch", {"note_ids": ["voice"]})
            self.assertEqual(list(only_mix["measurements"]), ["mix"])
            with self.assertRaisesRegex(ValueError, "either"):
                tools.dispatch("check_note_pitch", {**interval, "note_ids": ["voice"]})
            with self.assertRaisesRegex(ValueError, "Unknown note"):
                tools.dispatch(
                    "check_note_pitch", {"note_ids": ["some-other-recording"], "views": ["mix"]}
                )
            with self.assertRaises(ValueError):
                tools.dispatch(
                    "transcribe_passage",
                    dict(start_bar=1, end_bar=2, method="attacks", view="../unknown"),
                )
            with p.open("ab") as f:
                f.write(b"changed")
            with self.assertRaisesRegex(ValueError, "changed since analysis"):
                tools.dispatch("check_note_pitch", kwargs)

    def test_missing_alternate_view_and_identical_views(self):
        self.tools.views = ["vocals", "vocals_alt"]
        self.tools.expected.update(vocals="same-bytes", vocals_alt="same-bytes")
        result = {
            "notes": [
                {
                    "finding": "stable_offset",
                    "semitones_from_reference": 0,
                    "median_cents": 0,
                    "thirds_cents": [0, 0, 0],
                    "p10_p90_cents": [0, 0],
                }
            ]
        }
        with patch.object(self.tools, "acoustic", return_value=(result, "key", False)):
            row = self.tools.check_note_pitch(["voice"], self.tools.views)["notes"][0]
            self.assertEqual(row["agreement"], "same_audio_in_two_views")
        with patch.object(
            self.tools, "acoustic", side_effect=[(result, "key", False), ValueError("unavailable")]
        ):
            report = self.tools.check_note_pitch(["voice"], self.tools.views)
            self.assertEqual(report["notes"][0]["agreement"], "single_view_support")
            self.assertIn("error", report["measurements"]["vocals_alt"])


if __name__ == "__main__":
    unittest.main()
