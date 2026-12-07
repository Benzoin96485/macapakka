import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET

from vibacappella.agent import MusicTools
from vibacappella.arrange import arrange_bars, replace_events, sparse_accents
from vibacappella.config import load_config
from vibacappella.demo import fixture
from vibacappella.export import audit_notation, midi, musicxml
from vibacappella.music import GRID, PARTS, empty_score, fill_rests, note, sound_events
from vibacappella.phrasing import BarVoices, motion_line, phrase_plan
from vibacappella.storage import Store
from vibacappella.validate import validate
from vibacappella.workload import ensemble_texture


class PhraseArranging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.original = fixture(Path(tmp) / "fixture.wav")

    def setUp(self):
        self.e = copy.deepcopy(self.original)
        self.score = empty_score(self.e, "Phrasing")
        self.roles = {"Soprano": "line", "Alto": "support", "Tenor": "support"}

    def add_line(self, rows):
        self.e["notes"] = [n for n in self.e["notes"] if n["source"] != "piano"]
        for i, (start, end, pitch) in enumerate(rows):
            self.e["notes"].append(dict(id=f"keys:{i}", start=start, end=end, pitch=pitch,
                                        source="piano", role="candidate", instrument="piano", confidence=.8))

    def render_line(self, **kwargs):
        arrange_bars(self.score, self.e, 1, 1, phrase=dict(roles=self.roles, **kwargs))
        return [ev for ev in sound_events(self.score, "Soprano") if ev["role"] == "piano"]

    def test_long_source_and_repeated_detections_become_one_traced_hold(self):
        self.add_line([(0, 1.25, 72), (1.25, 1.875, 72)])
        events = self.render_line()
        self.assertEqual([(e["start"], e["end"], e["source_ids"]) for e in events],
                         [(0, 1800, ["keys:0", "keys:1"])])

    def test_connected_attacks_do_not_erase_rests_rhythmic_attacks_or_lyrics(self):
        self.add_line([(0, .125, 72), (.125, .25, 72), (.625, .75, 72)])
        events = self.render_line(articulation="rhythmic")
        self.assertEqual([e["start"] for e in events], [0, 120, 600])
        events = self.render_line(articulation="connected")
        self.assertEqual([(e["start"], e["end"]) for e in events], [(0, 240), (600, 720)])
        syllables = ("stay", "here")
        for i, n in enumerate(n for n in self.e["notes"] if n["role"] == "lead"):
            n.update(pitch=67, syllable=syllables[i % 2])
        self.render_line()
        self.assertEqual([e["syllable"] for e in sound_events(self.score, "Lead")], list(syllables) * 2)

    def test_density_selects_instrumental_onsets_and_keeps_them_in_one_voice(self):
        self.add_line([(i/8, (i+1)/8, 67+i%5) for i in range(16)])
        def attacks(density):
            arrange_bars(self.score, self.e, 1, 1, density=density)
            for part in ("Alto", "Tenor"):
                self.assertNotIn("piano", [ev["role"] for ev in sound_events(self.score, part)])
            return len(sound_events(self.score, "Soprano"))
        self.assertGreater(attacks(1), attacks(.1))

    def test_plan_inherits_across_calls_and_release_applies_only_at_phrase_end(self):
        self.roles.update(Soprano="rest", Tenor="line")
        self.e["bars"][3]["section"] = self.score["bars"][3]["section"] = "New section"
        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.write("score.json", self.score)
            first = MusicTools(store, load_config(), self.e, 1, 2, "arranger")
            first.dispatch("arrange_bars", dict(start=1, end=2, phrase=dict(
                roles=self.roles, bass="anchor", entry_ticks=240, release_ticks=480)))
            second = MusicTools(store, load_config(), self.e, 3, 4, "arranger")
            second.dispatch("arrange_bars", dict(start=3, end=4))
            self.score = store.read("score.json")
            view = second.inspect_bars(3, 4)
            self.assertEqual(view["phrase_plans"]["2"]["release_ticks"], 480)
        for p in ("Alto", "Tenor", "Bass"):
            ev = self.score["score"][p][1][-1]
            self.assertIsNone(ev["pitch"])
            self.assertGreaterEqual(ev["duration"], 480)
        self.assertEqual(self.score["phrase_plans"]["3"], dict(roles=self.roles, articulation="connected",
                                                                bass="anchor", entry_ticks=0, release_ticks=0))
        for p in ("Alto", "Tenor"):
            self.assertIsNone(self.score["score"][p][0][0]["pitch"])
            self.assertGreaterEqual(self.score["score"][p][0][0]["duration"], 240)
        self.assertIsNotNone(self.score["score"]["Bass"][0][0]["pitch"])
        self.assertEqual(self.score["phrase_plans"]["2"]["entry_ticks"], 0)
        self.assertEqual(self.score["phrase_plans"]["4"]["roles"]["Soprano"], "line")
        self.assertEqual([ev["pitch"] for bar in self.score["score"]["Soprano"][:3] for ev in bar],
                         [None, None, None])

    def test_answer_uses_lead_gaps_and_support_does_not_fill_its_rests(self):
        self.add_line([(i/8, (i+1)/8, 72) for i in range(16)])
        self.roles["Soprano"] = "answer"
        line = self.render_line(articulation="rhythmic")
        self.assertEqual([ev["start"] for ev in line], [360, 840, 1320, 1800])
        self.assertEqual([ev["role"] for ev in self.score["score"]["Soprano"][0]
                          if ev["pitch"] is not None], ["piano"] * 4)

    def test_underlay_reserves_raw_motion_for_audible_gaps_but_keeps_a_feature(self):
        lead = next(n for n in self.e["notes"] if n["role"] == "lead")
        self.e["notes"] = [n for n in self.e["notes"] if n["role"] not in ("lead", "backing")]
        self.e["notes"].append(dict(lead, start=0, end=1, pitch=60))
        self.add_line([(0, .25, 67), (.5, .75, 69), (1, 1.5, 67), (1.75, 1.875, 72)])
        answer = self.render_line(lead_relation="underlay")
        self.assertEqual([ev["start"] for ev in answer], [960])
        counterline = self.render_line(lead_relation="counterline")
        self.assertTrue(any(ev["start"] < 960 for ev in counterline))
        next(n for n in self.e["notes"] if n["id"] == "keys:0")["phrase_feature"] = "piano_theme"
        featured = self.render_line(lead_relation="underlay")
        self.assertIn("keys:0", [n for ev in featured for n in ev["source_ids"]])

    def test_true_hold_crosses_window_and_rerender_clears_stale_tie(self):
        self.add_line([(0, 3.5, 72)])
        arrange_bars(self.score, self.e, 1, 1)
        arrange_bars(self.score, self.e, 2, 2)
        self.assertEqual([(e["start"], e["end"]) for e in sound_events(self.score, "Soprano")], [(0, 3360)])
        with TemporaryDirectory() as tmp:
            xml, mid = Path(tmp)/"phrase.musicxml", Path(tmp)/"phrase.mid"
            musicxml(self.score, xml, ["Soprano"])
            midi(self.score, mid, ["Soprano"])
            self.assertEqual(audit_notation(self.score, xml, mid, ["Soprano"]), [])
            # Every pitch and duration still matches, but singers now see a new attack.
            document = ET.parse(xml)
            for parent in document.iter():
                for child in list(parent):
                    if child.tag in ("tie", "tied"):
                        parent.remove(child)
            document.write(xml)
            self.assertIn("MusicXML sounding attacks differ: Soprano",
                          audit_notation(self.score, xml, mid, ["Soprano"]))
        self.roles["Soprano"] = "rest"
        arrange_bars(self.score, self.e, 2, 2, phrase=dict(roles=self.roles))
        self.assertFalse(self.score["score"]["Soprano"][0][-1].get("tie_start"))
        self.assertEqual([e["end"] for e in sound_events(self.score, "Soprano")], [1920])

    def test_overlapping_detection_does_not_tie_a_rhythmic_downbeat(self):
        self.add_line([(1.5, 2.25, 72), (2, 2.5, 72)])
        for number in (1, 2):
            arrange_bars(self.score, self.e, number, number,
                         phrase=dict(roles=self.roles, articulation="rhythmic"))
        self.assertEqual([(ev["start"], ev["end"]) for ev in sound_events(self.score, "Soprano")],
                         [(1440, 1920), (1920, 2400)])

    def test_connected_line_and_source_bass_survive_editorial_boundaries(self):
        self.add_line([(1.5, 2, 72), (2, 2.5, 72)])
        split = copy.deepcopy(self.e["harmonies"][0])
        self.e["harmonies"][0]["end_tick"] = split["start_tick"] = 960
        split["id"] = "half-bar"
        self.e["harmonies"].insert(1, split)
        self.score = empty_score(self.e, "Half-bar harmony")
        for number in (1, 2):
            arrange_bars(self.score, self.e, number, number)
        line = sound_events(self.score, "Soprano")
        self.assertEqual([(e["start"], e["end"], e["source_ids"]) for e in line],
                         [(1440, 2400, ["keys:0", "keys:1"])])
        self.assertEqual(len([e for e in self.score["score"]["Bass"][0] if e["pitch"] is not None]), 1)

    def test_backing_candidate_leaves_space_for_the_locked_colour(self):
        self.add_line([(0, 2, 67)])
        self.e["notes"] = [n for n in self.e["notes"] if n["source"] != "backing"]
        for i, pitch in enumerate((67, 62)):
            self.e["notes"].append(dict(id=f"candidate:{i}", start=0, end=2, pitch=pitch,
                                        source="vocals", instrument="vocals", role="backing_candidate", confidence=.8))
        before = copy.deepcopy(self.e)
        self.render_line()
        self.assertTrue(validate(self.score, self.e, 1, 1)["passed"])
        inner = [ev for p in ("Alto", "Tenor") for ev in sound_events(self.score, p)]
        self.assertEqual(sorted((e["pitch"] % 12, e["end"]) for e in inner), [(2, 1920), (4, 1920)])
        self.assertIn("candidate:1", [n for e in inner for n in e["source_ids"]])
        self.assertEqual(self.e, before)

    def test_legacy_score_workload_is_tempo_aware_and_uses_sounding_attacks(self):
        arrange_bars(self.score, self.e, 1, 4)
        self.score.pop("phrase_plans")
        for p in ("Soprano", "Alto", "Tenor"):
            replace_events(self.score, p, 1, [note(64, i * GRID, GRID, "editorial")
                                               for i in range(8)], "Intentional repeated beat")
        report = validate(self.score, self.e, 1, 1)
        warned = [w for w in report["warnings"] if w["code"] == "vocal_workload" and w["part"] == "Tenor"]
        self.assertEqual((warned[0]["bar"], warned[0]["quick_repeats"], warned[0]["short_run"]), (1, 8, 8))
        self.assertIn("simultaneous_vocal_motion", [w["code"] for w in report["warnings"]])
        for a in self.e["timing"]["anchors"]:
            a["seconds"] *= 4
        self.score["timing"] = self.e["timing"]
        slow = validate(self.score, self.e, 1, 1)
        self.assertEqual(slow["workload"]["Tenor"]["short_notes"], 0)
        self.assertNotIn("simultaneous_vocal_motion", [w["code"] for w in slow["warnings"]])
        for p in PARTS:
            self.score["score"][p] = [fill_rests([], b["duration_ticks"]) for b in self.e["bars"]]
        self.score["score"]["Tenor"][0] = [dict(note(60, 0, 1920, "editorial"), tie_start=True)]
        self.score["score"]["Tenor"][1] = [dict(note(60, 0, 1920, "editorial"), tie_stop=True)]
        held = validate(self.score, self.e, 2, 2)
        work = held["workload"]["Tenor"]
        self.assertEqual((work["attacks"], work["usable_rest_gaps"], work["tessitura_midi"]), (0, 0, [60, 60]))
        self.assertEqual([w["bar"] for w in held["warnings"] if w["code"] == "long_phrase" and w["part"] == "Tenor"], [2])

    def test_choose_independent_figure_and_preserve_confirmed_backing(self):
        self.e["notes"] = [n for n in self.e["notes"] if n["source"] != "backing"]
        shadow = dict(id="shadow", source="vocals", instrument="vocals", role="backing_candidate",
                      start=0, end=.375, pitch=79, confidence=.99)
        self.e["notes"].append(shadow)
        self.add_line([(0, .375, 67), (0, .375, 62)])

        def backing_ids():
            return [i for p in self.roles for n in sound_events(self.score, p) for i in n["source_ids"]]

        self.assertEqual(self.render_line()[0]["source_ids"], ["keys:1"])
        self.assertNotIn("shadow", backing_ids())
        shadow["role"] = "backing"
        self.render_line()
        self.assertIn("shadow", backing_ids())

    def test_support_rests_when_other_singers_already_cover_the_chord(self):
        self.roles = dict.fromkeys(self.roles, "support")
        chord = self.score["harmonies"][0]["candidates"][0]
        chord.update(pcs=[7], required_pcs=[7], bass_pc=7)
        for n in self.e["notes"]:
            if n["role"] == "lead":
                n["pitch"] = 67
        def voices():
            arrange_bars(self.score, self.e, 1, 1, backing=False,
                         phrase=dict(roles=self.roles, bass="anchor"))
            return [ev["pitch"] % 12 for p in self.roles for ev in sound_events(self.score, p)]
        self.assertEqual(voices(), [])
        chord.update(pcs=[7, 11], required_pcs=[11])
        self.assertEqual(voices(), [11])

    def test_brief_dropout_respects_tempo_lyrics_and_returning_lead(self):
        source = dict(id="a", source="piano", pitch=72, confidence=.9)
        def attacks(cell_seconds, answer=False, syllable=""):
            voices = BarVoices(8*GRID, {"Soprano": 72}, [i*cell_seconds for i in range(9)])
            if answer:
                voices.cells["Lead"][4] = note(64, 0, GRID, "lead")
            roles = dict(self.roles, Soprano="answer" if answer else "line")
            rows = [(0, 4, source), (5, 8, dict(source, id="b", syllable=syllable))]
            motion_line(voices, rows, "Soprano", 8, phrase_plan(dict(roles=roles)), "flow", .6)
            return [(i, c["source_ids"]) for i, c in enumerate(voices.cells["Soprano"])
                    if c and (i == 0 or c is not voices.cells["Soprano"][i-1])]
        self.assertEqual(attacks(.10), [(0, ["a", "b"])])
        for result in (attacks(.125), attacks(.10, answer=True), attacks(.10, syllable="da")):
            self.assertEqual(result, [(0, ["a"]), (5, ["b"])])

    def test_reenter_in_a_comfortable_octave_after_a_bar_off(self):
        self.e["harmonies"][2]["candidates"][0].update(pcs=[7, 0], required_pcs=[0], bass_pc=7)
        self.e["harmonies"][3]["candidates"][0].update(pcs=[7, 11], required_pcs=[11], bass_pc=7)
        rest = dict.fromkeys(self.roles, "rest")
        for windows in ([(2, 4)], [(2, 2), (3, 4)]):
            score = empty_score(self.e, "Tenor suspension")
            replace_events(score, "Tenor", 1, [note(48, 0, 1920, "editorial")], "End the first phrase on low C.")
            score["phrase_plans"] = {str(i): phrase_plan(dict(
                roles=rest if i == 2 else dict(rest, Tenor="support"), bass="anchor")) for i in (2, 3, 4)}
            for a, b in windows:
                arrange_bars(score, self.e, a, b, backing=False)
            self.assertEqual([ev["pitch"] for ev in sound_events(score, "Tenor")], [48, 60, 59])

    def test_sparse_vp_uses_source_accents_in_simple_and_compound_meter(self):
        for numerator, denominator, unit in ((3, 4, 4), (6, 8, 6), (9, 8, 6)):
            length = numerator * 16 // denominator
            bar = dict(numerator=numerator, denominator=denominator, duration_ticks=length*GRID)
            hits = {i: (.8, {"id": f"hit:{i}"}) for i in range(length)}
            for density in (.1, .6, 1):
                kept = sparse_accents(hits, bar, density)
                self.assertIn(0, kept)
                self.assertNotIn(length-1, kept)
                self.assertEqual(len(kept), max(1, round(length/unit*density)))
                self.assertEqual(len({i//unit for i in kept}), len(kept))
                self.assertTrue(all(kept[i][1] is hits[i][1] for i in kept))

    def test_texture_counts_time_once_and_excludes_vp_from_unisons(self):
        sounding = {p: [] for p in PARTS}
        def add(part, start, end, pitch):
            sounding[part].append(dict(start=start, end=end, pitch=pitch, syllable="t" if part == "VP" else ""))
        add("Lead", 1800, 2160, 67)
        add("Alto", 1800, 2280, 67)
        add("Tenor", 1920, 2160, 67)
        add("Soprano", 1920, 2400, 79)
        add("Soprano", 2400, 2640, 74)
        add("Whistle", 2400, 2640, 74)
        add("Bass", 1920, 2400, 43)
        for i in range(4):
            add("VP", 1920+i*GRID, 1920+(i+1)*GRID, 43)
        x, warnings = ensemble_texture(self.score, sounding, 2, 2)
        self.assertEqual(x["unison_seconds"], .5)
        self.assertEqual(x["unisons_by_pair_seconds"], {
            "Lead/Alto": .25, "Lead/Tenor": .25, "Alto/Tenor": .25, "Soprano/Whistle": .25})
        self.assertEqual(x["octave_seconds_except_bass"], .375)
        self.assertEqual((x["attacks"]["Lead"], x["same_pitch_reattacks"]["VP"]), (0, 3))
        self.assertEqual([(w["bar"], w["offset"]) for w in warnings if w["code"] == "vp_repeated_hit_run"],
                         [(2, 360)])

    def test_featured_wordless_phrase_stays_with_one_singer_across_a_barline(self):
        self.e["notes"] = [n for n in self.e["notes"] if n["role"] not in ("lead","backing")]
        self.e["notes"].append(dict(id="wordless",source="vocals",instrument="vocals",role="backing",
                                    start=1.,end=2.75,pitch=74,confidence=.85,phrase_feature="vocalise",
                                    phrase_octaves={"Tenor":-1}))
        self.roles.update(Soprano="support",Tenor="line")
        arrange_bars(self.score,self.e,1,2,phrase=dict(roles=self.roles))
        line = [n for n in sound_events(self.score,"Tenor") if "wordless" in n["source_ids"]]
        self.assertEqual([(n["start"],n["end"],n["pitch"],n["role"]) for n in line],
                         [(960,2640,62,"vocal_backing")])
        self.assertFalse(any("wordless" in n["source_ids"] for p in ("Alto","Soprano") for n in sound_events(self.score,p)))


if __name__ == "__main__":
    unittest.main()
