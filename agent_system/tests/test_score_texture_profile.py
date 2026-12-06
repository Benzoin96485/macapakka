import unittest
from xml.etree import ElementTree

from tools.score_texture_profile import profile


class ScoreTextureProfileTests(unittest.TestCase):
    def test_joint_attacks_survive_different_divisions_ties_and_multiple_voices(self):
        # Both singers enter on beat one and a third of a quarter later. The chord
        # and second voice in the upper staff still constitute one entering part.
        document = ElementTree.fromstring("""
            <score-partwise xmlns="http://www.musicxml.org/ns/musicxml">
              <part-list>
                <score-part id="S"><part-name>Upper</part-name></score-part>
                <score-part id="B"><part-name>Lower</part-name></score-part>
              </part-list>
              <part id="S">
                <measure number="0">
                  <attributes><divisions>3</divisions></attributes>
                  <note><grace/><pitch/></note>
                  <note><pitch/><duration>1</duration></note>
                  <note><pitch/><duration>2</duration><tie type="start"/>
                    <time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>
                  </note>
                  <note><chord/><pitch/><duration>2</duration></note>
                  <backup><duration>3</duration></backup>
                  <forward><duration>1</duration></forward>
                  <note><pitch/><duration>2</duration><voice>2</voice></note>
                </measure>
                <measure number="1">
                  <note><pitch/><duration>3</duration><notations><tied type="stop"/></notations></note>
                </measure>
              </part>
              <part id="B">
                <measure number="0">
                  <attributes><divisions>6</divisions></attributes>
                  <note><pitch/><duration>2</duration></note>
                  <note><pitch/><duration>2</duration></note>
                  <note><pitch/><duration>2</duration></note>
                </measure>
                <measure number="1"><note><cue/><pitch/><duration>6</duration></note></measure>
              </part>
            </score-partwise>""")
        report = profile(document, ["S", "B"])
        self.assertEqual(report["positions_by_number_of_entering_parts"], {1: 1, 2: 2})
        self.assertEqual(report["parts"]["S"]["note_attacks"], 4)
        self.assertEqual(report["parts"]["S"]["time_modified_attacks"], {"3:2": 1})
        self.assertEqual(report["parts"]["S"]["grace_notes"], 1)
        self.assertEqual(report["parts"]["S"]["full_bar_rests"], 0)
        self.assertEqual(report["parts"]["B"]["full_bar_rests"], 1)
        second = profile(document, ["S", "B"], (2, 2))
        self.assertEqual(second["ensemble_attack_positions"], 0)
        self.assertEqual(second["parts"]["S"]["full_bar_rests"], 0)
        self.assertEqual(second["parts"]["B"]["full_bar_rests"], 1)
