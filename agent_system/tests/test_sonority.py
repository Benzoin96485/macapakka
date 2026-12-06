import unittest

from vibacappella.music import GRID, PARTS, fill_rests, note
from vibacappella.sonority import inspect_sonority


class SonorityReview(unittest.TestCase):
    def setUp(self):
        self.score = {
            "bars": [{"number": 1, "start_tick": 0, "duration_ticks": 1920}],
            "timing": {"anchors": [{"tick": 0, "seconds": 0}, {"tick": 1920, "seconds": 2}]},
            "score": {p: [fill_rests([], 1920)] for p in PARTS},
            "harmonies": [],
        }
        self.evidence = {"notes": []}

    def harmony(self, start, end, symbol, pcs, bass):
        self.score["harmonies"].append(
            {
                "start_tick": start,
                "end_tick": end,
                "selected": 0,
                "candidates": [{"symbol": symbol, "pcs": pcs, "bass_pc": bass}],
            }
        )

    def place(self, part, *events):
        self.score["score"][part][0] = fill_rests(events, 1920)

    def report(self, **kwargs):
        return inspect_sonority(self.score, self.evidence, 1, 1, **kwargs)

    def test_held_pitch_is_reclassified_at_slash_and_overlapping_seconds_count_once(self):
        self.harmony(0, 960, "F", [5, 9, 0], 5)
        self.harmony(960, 1920, "F/E", [5, 9, 0], 4)
        self.place("Soprano", note(65, 0, 1920, "harmonic_support"))
        self.place("Bass", note(52, 480, 1440, "harmonic_support"))
        self.place("Alto", note(64, 960, 960, "harmonic_support"))
        report = self.report()
        self.assertEqual(report["close_interval_seconds"], 1.5)
        notes = [
            (e["part"], e["tick"], e["end_tick"], e["kind"]) for e in report["observations"] if "part" in e
        ]
        self.assertCountEqual(
            notes,
            [
                ("Bass", 480, 960, "accompaniment_nonchord"),
                ("Bass", 960, 1920, "written_slash_bass"),
                ("Alto", 960, 1920, "accompaniment_nonchord"),
            ],
        )
        self.assertEqual(report["counts"]["minor_second"], 1)
        self.assertEqual(report["counts"]["minor_ninth"], 2)
        page = self.report(limit=2)
        self.assertEqual(
            page["observations"] + self.report(offset=page["next_offset"])["observations"],
            report["observations"],
        )
        self.assertEqual(report["attacks"]["Bass"], 1)

    def test_melodic_passing_neighbour_and_intentional_seventh(self):
        self.harmony(0, 1920, "Eb", [3, 7, 10], 3)
        self.place(
            "Lead",
            *[note(p, i * 240, 240, "lead") for i, p in enumerate([67, 65, 63, 65, 63])],
            note(73, 1440, 480, "lead"),
        )
        self.assertEqual(self.report()["counts"], {"passing": 1, "neighbour": 1, "melody_colour": 1})

    def test_compound_semitone_needs_a_beat_and_can_be_explained_by_the_harmony(self):
        self.evidence["score_material"] = {"version": 4}
        for transposition in (0, 3):
            with self.subTest(transposition=transposition):
                self.score["harmonies"].clear()
                root = 7 + transposition
                chord = [v % 12 for v in (root, root + 4, root + 7)]
                self.harmony(0, 960, "triad", chord, root)
                self.harmony(960, 1920, "major seventh", chord + [(root - 1) % 12], root)
                self.place("Bass", note(42 + transposition, 0, 1920, "harmonic_support"))
                self.place("Lead", note(67 + transposition, 240, 1680, "lead"))
                self.place("Whistle", note(79 + transposition, 0, 240, "woodwind"))
                flags = self.report()["arrangement_conflicts"]
                self.assertEqual(
                    [(r["parts"], r["tick"], r["end_tick"]) for r in flags], [(["Bass", "Lead"], 240, 960)]
                )
                self.score["harmonies"][0]["candidates"][0]["bass_pc"] = (root - 1) % 12
                self.assertEqual(self.report()["arrangement_conflicts"], [])

    def test_chromatic_figure_needs_two_views_in_its_own_register_and_beat(self):
        from vibacappella.registered_lines import FIRST_PITCH, LAST_PITCH

        band = [0.0] * (LAST_PITCH - FIRST_PITCH + 1)
        for pitch in (61, 68):
            with self.subTest(pitch=pitch):
                self.score["harmonies"].clear()
                self.harmony(0, 1920, "triad", [(pitch + d) % 12 for d in (-1, 3, 6)], (pitch - 1) % 12)
                self.place("Alto", note(pitch, 480, 480, "editorial"))

                def readings():
                    return [band.copy() for _ in range(5)]

                views = {s: readings() for s in ("piano", "guitar")}
                self.evidence["score_material"] = {"version": 4, "registers": [views]}
                views["piano"][2][pitch - 1 - FIRST_PITCH] = 1.0
                views["guitar"][1][pitch - 1 - FIRST_PITCH] = 2.0
                views["guitar"][2][pitch + 11 - FIRST_PITCH] = 1.5
                self.assertEqual(self.report()["arrangement_conflicts"], [])
                views["guitar"][2][pitch - 1 - FIRST_PITCH] = 1.5
                flags = self.report()["arrangement_conflicts"]
                self.assertEqual(
                    [(r["part"], r["pitch"], r["measured_neighbour"]) for r in flags],
                    [("Alto", pitch, pitch - 1)],
                )
                self.assertEqual(set(flags[0]["register_levels"]), set(views))
                self.place("Alto", note(pitch, 480, 480, "instrumental_line"))
                self.assertEqual(self.report()["arrangement_conflicts"], [])

    def test_raw_fills_are_separate_from_replies_motifs_and_declared_counterlines(self):
        self.harmony(0, 1920, "C", [0, 4, 7], 0)
        self.place("Lead", note(72, 0, 6 * GRID, "lead"))
        events = []
        for i, (p, t) in enumerate(zip([64, 67, 64, 67, 64, 67], [0, 2, 4, 8, 10, 12])):
            key = str(i)
            self.evidence["notes"].append({"id": key, "source": "guitar"})
            events.append(note(p, t * GRID, 2 * GRID, "piano", [key]))
        self.place("Soprano", *events)
        item = next(e for e in self.report()["observations"] if e["kind"] == "busy_under_lead")
        self.assertEqual((item["attacks"], item["turns"], item["pitches"]), (3, 1, [64, 67, 64]))
        self.evidence["notes"][1]["phrase_feature"] = "piano_theme"
        self.assertNotIn("busy_under_lead", self.report()["counts"])
        self.evidence["notes"][1].pop("phrase_feature")
        self.score["phrase_plans"] = {"1": {"roles": {"Soprano": "line"}, "lead_relation": "counterline"}}
        self.assertNotIn("busy_under_lead", self.report()["counts"])
        self.score["phrase_plans"]["1"] = {"articulation": "rhythmic"}
        self.assertNotIn("busy_under_lead", self.report()["counts"])
