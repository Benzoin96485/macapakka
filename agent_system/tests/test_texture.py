import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from vibacappella.agent import MusicTools
from vibacappella.config import load_config
from vibacappella.demo import fixture
from vibacappella.export import audit_notation, midi, musicxml
from vibacappella.music import PARTS, empty_score, fill_rests, note, sound_events
from vibacappella.storage import Store
from vibacappella.texture import add_inner_line, inspect_texture


class TestClipVoicing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as folder:
            cls.evidence = fixture(Path(folder)/"song.wav")

    def setUp(self):
        self.score = empty_score(self.evidence, "Voicing")
        self.score["arranged_bars"] = [1, 2, 3, 4]
        for p in PARTS:
            self.score["score"][p] = [fill_rests([], b["duration_ticks"]) for b in self.score["bars"]]

    def put(self, part, bar, *events):
        self.score["score"][part][bar-1] = fill_rests(events, 1920)

    def test_tied_clip_and_reattack_at_left_boundary_at_variable_tempo(self):
        self.score["timing"]["anchors"] = [dict(tick=0,seconds=0),dict(tick=1920,seconds=1),
                                            dict(tick=7680,seconds=13)]
        self.put("Alto",1,dict(note(62,0,1920,"editorial"),tie_start=True))
        self.put("Alto",2,dict(note(62,0,960,"editorial"),tie_stop=True))
        self.put("Lead",1,note(74,960,960,"lead"))
        self.put("Lead",2,note(74,0,480,"lead"))
        self.put("Bass",2,note(50,0,1920,"bass"))
        self.put("VP",2,note(62,0,480,"vp_editorial"))
        clip = inspect_texture(self.score,2,2)
        self.assertEqual(clip["seconds_by_active_upper_voices"],[2,2,0,0])
        self.assertEqual(clip["doubling_seconds"],dict(unison=0, octave=1, bass_octave=2, any_octave=2))
        notes = clip["observations"]
        octave, = [e for e in notes if e["kind"]=="octave"]
        self.assertEqual((octave["parts"],octave["bar"],octave["offset"],octave["end_offset"],octave["seconds"]),
                         (["Lead","Alto"],2,0,480,1))
        self.assertEqual([e["parts"] for e in notes if e["kind"]=="reattack"],[["Lead"]])
        self.assertEqual(inspect_texture(self.score,2,2,offset=1,limit=1)["observations"],notes[1:2])

    def test_agent_round_trip_across_barline_and_adjacent_editorial_vowel(self):
        # D is shared by Cadd9 and G7/B. Carry it across the barline and into an existing pad.
        self.put("Alto",2,note(62,480,480,"harmonic_support",syllable="oo"))
        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            store.write("score.json",self.score)
            agent = MusicTools(store,load_config(),self.evidence,1,2,"arranger")
            result = agent.dispatch("add_inner_line",dict(part="Alto",bar=1,offset=1440,
                                    notes=[dict(pitch=62,duration=960)],reason="Carry D across the change."))
            self.assertEqual(result["clip"]["bars"],[1,2])
            edited = store.read("score.json")
            self.assertEqual(edited["revision"],1)
            self.assertEqual([(e["start"],e["end"],e["source_ids"]) for e in sound_events(edited,"Alto")],
                             [(1440,2880,[])])
            clip = agent.dispatch("inspect_texture",dict(start=2,end=2))
            self.assertFalse(any(e["kind"]=="reattack" for e in clip["observations"]))
            xml, mid = Path(tmp)/"score.musicxml",Path(tmp)/"score.mid"
            musicxml(edited,xml)
            midi(edited,mid)
            self.assertEqual(audit_notation(edited,xml,mid),[])
            with self.assertRaises(ValueError):
                agent.dispatch("inspect_texture",dict(start=1,end=3))
            self.assertEqual(store.read("revisions/score-00001.json"),edited)

    def test_rejected_proposal_leaves_every_part_and_decision_intact(self):
        self.put("Lead",1,note(74,480,480,"lead"))
        self.score["phrase_plans"] = {"2":dict(release_ticks=240)}
        for bar,pos,notes,last in [
                (1,0,[(64,480),(62,480)],2),  # Second note would shadow the lead.
                (1,0,[(61,480)],2),            # Outside Cadd9.
                (1,1680,[(64,480)],2),         # E becomes foreign in the second harmony.
                (2,1440,[(62,480)],2),         # Covers a reserved phrase release.
                (1,1440,[(62,960)],1)]:        # End exceeds the caller's window.
            original = copy.deepcopy(self.score)
            with self.subTest(bar=bar,notes=notes), self.assertRaises(ValueError):
                add_inner_line(self.score,"Alto",bar,pos,[dict(pitch=p,duration=n) for p,n in notes],
                               "Add one response.",last_bar=last)
            self.assertEqual(self.score,original)

    def test_keep_source_attacks_breaths_and_neighbours_outside_the_window(self):
        for role,ids,syllable,off,first in [
                ("vocal_backing",["v:1"],"",0,1),("harmonic_support",[],"love",0,1),
                ("harmonic_support",[],"oo",120,1),("harmonic_support",[],"oo",0,2)]:
            self.put("Alto",1,note(62,1440,480-off,role,ids,syllable=syllable))
            original = copy.deepcopy(self.score)
            with self.subTest(role=role,off=off,first=first),self.assertRaises(ValueError):
                add_inner_line(self.score,"Alto",2,0,[dict(pitch=62,duration=480)],"One vowel.",first_bar=first)
            self.assertEqual(self.score,original)
        self.put("Alto",1,note(62,1440,480,"harmonic_support",syllable="oo"))
        with self.assertRaisesRegex(ValueError,"breath"):
            add_inner_line(self.score,"Alto",2,0,[dict(pitch=62,duration=1920)],"One vowel.",max_phrase_seconds=2)
        self.assertFalse(self.score["score"]["Alto"][0][-1].get("tie_start"))
