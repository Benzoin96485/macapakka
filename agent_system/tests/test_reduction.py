import json
import unittest
from copy import deepcopy
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from test_composition import fixture

from vibacappella.conductor import plan_reduction, sequence
from vibacappella.ensemble_score import source_lines
from vibacappella.music import GRID, PARTS, sound_events, tick_to_seconds
from vibacappella.recording_arranger import realize
from vibacappella.reduction import (
    TAKES,
    Reduction,
    audit_foreground,
    fingerprint,
    recorded_lines,
    runs,
)
from vibacappella.storage import Store, digest
from vibacappella.validate import validate


class Director:
    cfg = {}
    model = "test/rehearsal"

    def __init__(self):
        self.calls = 0

    def complete(self, messages, schemas):
        self.calls += 1
        batch = json.loads(messages[1]["content"])["phrases"]
        answer = {
            "directions": [
                dict(section=r["section"], order=list(r["options"]), reason="Leave the solo exposed.")
                for r in batch
            ]
        }
        return dict(
            role="assistant",
            tool_calls=[
                dict(
                    id="rank",
                    function=dict(name=schemas[-1]["function"]["name"], arguments=json.dumps(answer)),
                )
            ],
        )


def recorded_theme(e):
    first = e["bars"][0]
    material = []
    for i, pitch in enumerate((67, 67, 69)):
        a, b = i * 2 * GRID, (i + 1) * 2 * GRID
        n = dict(
            id=f"key-{i}",
            role="candidate",
            source="piano",
            instrument="piano",
            pitch=pitch,
            start=tick_to_seconds(e, a),
            end=tick_to_seconds(e, b),
            confidence=0.92,
        )
        e["notes"].append(n)
        material.append(dict(start_tick=a, end_tick=b, pitch=pitch, source_ids=[n["id"]]))
    e["ensemble_phrasing"]["motifs"][str(first["number"])] = dict(source="piano", material=material)


class RecordingReductionTests(unittest.TestCase):
    def test_frozen_report_counts_candidates_merged_before_the_score_audit(self):
        from vibacappella.assessment import describe
        from vibacappella.music import empty_score

        evidence, _ = fixture()
        recorded_theme(evidence)
        score = empty_score(evidence, "Study")
        generation = dict(score_digest=digest(score), evidence_digest=digest(evidence), model="test")
        audit = dict(warnings=[], phrase_reading={"keyboard": {"top": {"expected": 1, "sounding": 1}}})
        with TemporaryDirectory() as folder:
            store = Store(folder)
            store.write("config.json", {"analysis": {}})
            self.assertNotIn("keyboard_events_by_stage", describe((store, score, evidence, generation, audit)))
            material = evidence["ensemble_phrasing"]["motifs"]["1"]["material"]
            evidence["score_material"] = {"keyboard": {"1": {"top": material}}}
            generation["evidence_digest"] = digest(evidence)
            report = describe((store, score, evidence, generation, audit))
        self.assertEqual(report["scored_theme_attacks"], 1)
        self.assertEqual(report["keyboard_events_by_stage"]["top"],
                         {"before_reduction": 3, "selected": 1, "covered_in_score": 1})

    def test_auditions_cover_whole_song_replay_and_preserve_repeated_theme_attacks(self):
        e, _ = fixture()
        recorded_theme(e)
        for h in e["harmonies"]:
            h.update(locked=False, confidence="provisional")
        original = digest(e)
        with TemporaryDirectory() as temp:
            store, client = Store(temp), Director()
            plan = plan_reduction(client, store, e, 10)
            self.assertEqual(len(plan["phrases"]), 3)
            self.assertGreater(client.calls, 0)
            cached = Director()
            self.assertEqual(plan_reduction(cached, store, e, 10), plan)
            self.assertEqual(cached.calls, 0)
            score = realize(e, plan, "A", 10)
            self.assertEqual(realize(e, plan, "Unrelated title", 10)["score"], score["score"])
            self.assertEqual(original, digest(e))
            self.assertEqual(audit_foreground(score, e)["theme_attacks_kept"], 3)
            self.assertTrue(validate(score, e)["passed"])
            bad = deepcopy(plan)
            bad["phrases"][0]["performance_digest"] = "stale"
            with self.assertRaisesRegex(ValueError, "differs from its auditioned"):
                realize(e, bad, "A")
            row = next(p for p in PARTS if any(n["role"] == "piano" for n in sound_events(score, p)))
            next(n for n in score["score"][row][0] if n["role"] == "piano")["pitch"] = None
            self.assertIn("missing_recording_theme", [x["code"] for x in validate(score, e)["errors"]])

    def test_no_fictitious_parts_or_model_vote_over_identical_silence(self):
        e, _ = fixture()
        e["notes"] = []
        for h in e["harmonies"]:
            h.update(locked=False, confidence="provisional")
        with TemporaryDirectory() as temp:
            director = Director()
            plan = plan_reduction(director, Store(temp), e, 10)
            score = realize(e, plan, "Quiet")
            self.assertTrue(all(not sound_events(score, p) for p in PARTS))
            self.assertEqual(director.calls, 0)
            self.assertTrue(validate(score, e)["passed"])
            e["harmonies"][0]["locked"] = True
            self.assertIn("missing_harmonic_colour", [x["code"] for x in validate(score, e)["errors"]])

    def test_actual_drum_attacks_and_solo_gaps_drive_the_answer(self):
        e, _ = fixture()
        for h in e["harmonies"]:
            h.update(locked=False, confidence="provisional")
        bar = e["bars"][1]
        e["notes"].append(
            dict(
                e["notes"][0],
                id="second",
                pitch=67,
                start=tick_to_seconds(e, bar["start_tick"] + 8 * GRID),
                end=tick_to_seconds(e, bar["start_tick"] + 10 * GRID),
            )
        )
        e["drums"] = [dict(id="hit", kind="K", strength=0.9, time=tick_to_seconds(e, bar["start_tick"]))]
        e["groove_bars"] = {
            "2": dict(audible=True, hits=[dict(kind="K", offset=0), dict(kind="pf", offset=4 * GRID)])
        }
        reduction = Reduction(e, 10)
        variants = {t: reduction.candidate(1, t) for t in TAKES}
        self.assertEqual(len({fingerprint(v) for v in variants.values()}), 3)
        played = list(runs(variants["answer"]["VP"]))
        self.assertEqual([(a, n["source_ids"]) for a, _, n in played], [(0, ["hit"])])
        answers = [(a, b) for a, b, n in runs(variants["answer"]["Soprano"]) if n["role"] == "editorial"]
        self.assertTrue(answers)
        self.assertTrue(all(not any(variants["answer"]["Lead"][a:b]) for a, b in answers))

    def test_corroborated_attack_on_other_tempos_keys_and_rhythms(self):
        for meter, period, tonic, attack in ((3, 0.44, 2, 3), (4, 0.57, 0, 5)):
            with self.subTest(meter=meter, tonic=tonic):
                e, _ = fixture(meter, period, tonic)

                def secs(t):
                    return tick_to_seconds(e, t * GRID)

                start = meter * 4 + attack
                left = dict(
                    e["notes"][0], id="left", pitch=60 + tonic, start=secs(start - 3), end=secs(start)
                )
                target = dict(
                    e["notes"][0],
                    id="target",
                    start=secs(start),
                    end=secs(start + 4),
                    observed_start=secs(start + 1) - 0.006,
                    onset_basis="detector and envelope",
                )
                e["notes"] = [left, target]
                times = [secs(i) for i in range(e["timing"]["anchors"][-1]["tick"] // GRID + 1)]
                old = {p: [None] * (len(times) - 1) for p in ("Lead", "Whistle")}
                source_lines(e, old)
                marked, questions = recorded_lines(e, times)
                self.assertEqual(marked, old)
                new, moves = recorded_lines(e, times, move_attacks=True)
                self.assertEqual(moves, questions)
                self.assertEqual(list(runs(old["Lead"]))[-1][0], start)
                self.assertEqual(
                    [(a, b) for a, b, _ in runs(new["Lead"])],
                    [(start - 3, start + 1), (start + 1, start + 4)],
                )
                self.assertEqual(moves[0]["source_id"], "target")
                target["onset_basis"] = "detector"
                self.assertEqual(recorded_lines(e, times)[1], [])

    def test_review_keeps_identical_audio_with_different_source_credits_comparable(self):
        from vibacappella.conductor import measure
        from vibacappella.ensemble_score import event

        cells = {p: [None, None] for p in PARTS}
        cells["Bass"] = [event(48, "harmonic_support", 60), None]
        other = deepcopy(cells)
        other["Bass"][0].update(role="bass", source_ids=["measured"])
        a, b = [measure(row, [0, 0.12, 0.25]) for row in (cells, other)]
        self.assertEqual(a["sounding_digest"], b["sounding_digest"])
        self.assertNotEqual(a["performance_digest"], b["performance_digest"])

    def test_artist_comparison_preserves_reattacks_and_sounding_transposition(self):
        from vibacappella.assessment import in_order_agreement, solo_attacks

        part = ElementTree.fromstring("""<part><measure><attributes><transpose><chromatic>-2</chromatic></transpose></attributes>
          <note><pitch><step>D</step><octave>4</octave></pitch><tie type="start"/></note></measure>
          <measure><note><pitch><step>D</step><octave>4</octave></pitch><tie type="stop"/></note>
          <note><pitch><step>D</step><octave>4</octave></pitch></note>
          <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch></note></measure></part>""")
        ref = solo_attacks(part)
        self.assertEqual(ref, [60, 60, 64])
        matches = in_order_agreement(ref, [60, 64, 62])
        self.assertEqual(
            (matches["matched_in_order"], matches["reference_only"], matches["score_only"]), (2, 1, 1)
        )

    def test_global_choice_can_avoid_a_large_leap_at_a_join(self):
        def take(pitch):
            return dict(
                seconds=2,
                solo_unison_s=0,
                solo_close_s=0,
                parts={
                    p: dict(first=[pitch, 0], last=[pitch, 0]) for p in ("Soprano", "Alto", "Tenor", "Bass")
                },
            )

        rows = [{"takes": {"outline": take(60)}}, {"takes": {"answer": take(77), "chorale": take(62)}}]
        self.assertEqual(
            sequence(rows, [{"order": ["outline"]}, {"order": ["answer", "chorale"]}]),
            ["outline", "chorale"],
        )
