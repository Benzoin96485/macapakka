import unittest

from vibacappella.ensemble_score import event
from vibacappella.export import fragments
from vibacappella.metrical_reading import notate_foreground, valid_members
from vibacappella.music import GRID, TPQ
from vibacappella.phrase_texture import rhythmic_parts
from vibacappella.rehearsal_clock import notation_alignment, rubato_sections
from vibacappella.vocal_gestures import keyboard_reading


class PhraseNotationTests(unittest.TestCase):
    def test_collective_consonant_depends_on_attacks_in_more_than_one_instrumental_view(self):
        from vibacappella.phrase_texture import ensemble_attacks
        for root, meter, sec in ((48,3,.55),(53,4,.38)):
            bar=dict(number=1,start_tick=0,duration_ticks=meter*TPQ,numerator=meter,denominator=4)
            notes=[dict(source="piano",pitch=root+d,start=sec+.003*i,confidence=.8)
                   for i,d in enumerate((0,4,7,12))]
            e=dict(notes=notes,bars=[bar],timing={"anchors":[dict(tick=0,seconds=0),
                                                           dict(tick=meter*TPQ,seconds=meter*sec)]})
            self.assertEqual(ensemble_attacks(e),{})
            e["notes"].append(dict(notes[0],source="bass",pitch=root-12))
            self.assertEqual(ensemble_attacks(e),{1:4})

    def test_an_ensemble_entry_requires_registers_and_preserves_an_exposed_solo(self):
        from vibacappella.phrase_texture import choral_entries
        for pitches, pulse in (((55,59,62),False), ((59,63,66),True)):
            levels = [.01]*46
            for p in pitches:
                levels[p-41]=1.
            registers = {"piano":[levels],"accompaniment":[levels[:]]}
            scene = dict(top="Soprano",inner="Alto")
            section = dict(role="voice",bars=[1,4],vocal_occupation=.8)
            bar = dict(number=1,numerator=3,denominator=4,duration_ticks=3*TPQ)
            entries=choral_entries(bar, section, scene, registers, {"audible":pulse})
            self.assertEqual(set(entries),{"Soprano","Alto","Tenor"})
            self.assertEqual(entries["Soprano"],0 if pulse else 4)
            self.assertEqual(choral_entries(bar,dict(section,role="instrumental"),scene,registers,{}),{})
            self.assertEqual(choral_entries(bar,section,scene,{"piano":[[.01]*46]},{}),{})

    def test_temporary_key_needs_a_cadence_and_a_confirmed_short_modulation_survives(self):
        from vibacappella.harmonic_reading import written_key_marks
        for original, new, surrounding, dominant, tonic in ((0,2,"C","A7","D"),(2,4,"D","B7","E")):
            marks=[dict(bar=n,fifths=k,mode="major") for n,k in ((1,original),(5,new),(7,original))]
            e=dict(score_material={"version":6},rehearsal_marks=marks)
            def chart(symbols):
                return [dict(chords=[dict(at=0,symbol=s)]) for s in symbols]
            stable=[surrounding]*8
            self.assertEqual([m["bar"] for m in written_key_marks(e,chart(stable)) if "fifths"in m],[1])
            stable[4:6]=[dominant,tonic]
            self.assertEqual([m["bar"] for m in written_key_marks(e,chart(stable)) if "fifths"in m],[1,5,7])

    def test_metric_entry_requires_two_pitch_specific_attacks_at_both_tempi(self):
        from vibacappella.vocal_reading import agreed_entry
        for sec in (.42,.68):
            e=dict(timing={"anchors":[dict(tick=0,seconds=0),dict(tick=4*TPQ,seconds=4*sec)]})
            t=5*sec/4
            src=dict(observed_start=t-.006,onset_basis="detector and envelope")
            self.assertEqual(agreed_entry(e,4,7,src,{"a":t,"b":t+.008}),5)
            self.assertIsNone(agreed_entry(e,4,7,src,{"a":t,"b":sec}))
            self.assertIsNone(agreed_entry(e,4,7,src,{"a":t}))

    def test_take_comparison_protects_a_recorded_line_and_prefers_the_source_pulse(self):
        from vibacappella.gesture_review import acoustic_choice
        current = dict(attack_distance=.4,source_attacks=4,exposed_leaps=1,untraced_sixteenths=2,
                       silent_parts=[],sustained_pitch_conflicts=1,bars=3)
        better = dict(current, attack_distance=.22)
        self.assertTrue(acoustic_choice(current, better))
        self.assertFalse(acoustic_choice(current, dict(better, source_attacks=3)))
        self.assertFalse(acoustic_choice(current, dict(better, sustained_pitch_conflicts=2)))
        self.assertFalse(acoustic_choice(current, current))

    def test_switching_a_model_revalidates_inputs_before_reusing_a_completed_decision(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from vibacappella.storage import Store
        from vibacappella.tool_dialogue import request
        calls = []
        def complete(messages, tools):
            calls.append(1)
            return {"role":"assistant","tool_calls":[{"id":"fixture","function":{
                         "name":"cast","arguments":'{"part":"Alto"}'}}]}
        with TemporaryDirectory() as folder:
            store = Store(folder)
            first = SimpleNamespace(cfg={},model="first",complete=complete)
            next_model = SimpleNamespace(cfg={"checkpoint_model":"first"},model="second",complete=complete)
            fields = {"part":{"type":"string"}}
            def check(result):
                self.assertEqual(result["part"], "Alto")
            for client, phrase in ((first,[67,65]), (next_model,[67,65]), (next_model,[67,64])):
                request(client, store, "cast-001", "Choose a singer", phrase, fields, check)
            self.assertEqual(len(calls),2)

    def test_a_recorded_reply_can_move_keys_but_needs_a_second_view_or_recurrence(self):
        from vibacappella.phrase_texture import recorded_answers

        bars = [dict(number=i+1, start_tick=i*4*TPQ, duration_ticks=4*TPQ, numerator=4, denominator=4)
                for i in range(3)]
        for period, root in ((.38, 64), (.71, 59)):
            notes = []
            for bar, start_pitch, step in ((0,root,2), (1,root+3,2), (2,root+1,4)):
                for i in range(2):
                    t = (bar*4+i/2)*period
                    notes.append(dict(id=f"p{bar}-{i}",source="piano",pitch=start_pitch+i*step,
                                      start=t,end=t+.45*period,confidence=.9))
            e = dict(bars=bars,notes=notes,performance_sections=[dict(bars=[1,3],role="voice")],
                     timing={"anchors":[dict(tick=0,seconds=0),dict(tick=12*TPQ,seconds=12*period)]})
            self.assertEqual(set(recorded_answers(e)), {1,2})
            notes.extend([dict(n, source="guitar", id="g-"+n["id"]) for n in notes[-2:]])
            self.assertEqual(set(recorded_answers(e)), {1,2,3})

    def test_cadence_entry_needs_a_rested_singer_and_two_register_readings(self):
        from vibacappella.phrase_texture import cadence_singer
        singer = {"Soprano":[None]*36, "Alto":[None]*36, "Tenor":[None]*36}
        bars = [dict(start_tick=i*12*GRID, duration_ticks=12*GRID) for i in range(3)]
        scene = {"support":["Tenor","Alto"]}
        upper = [0.02]*46
        upper[67-41] = .65
        views = {"guitar":[upper]}
        self.assertIsNone(cadence_singer(singer, scene, bars, (67,62,55,43), views))
        views["accompaniment"] = [upper]
        self.assertEqual(cadence_singer(singer, scene, bars, (67,62,55,43), views), "Soprano")
        singer["Soprano"][0] = {"pitch":67}
        self.assertIsNone(cadence_singer(singer, scene, bars, (67,62,55,43), views))

    def test_midbar_performance_changes_use_one_cursor_and_leave_the_notes_in_place(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from xml.etree import ElementTree
        from vibacappella.export import musicxml

        times = {"anchors": [dict(tick=i*TPQ, seconds=t) for i, t in enumerate((0, .53, 1.19, 1.64))]}
        score = dict(title="Three conducting beats", bars=[dict(number=1, start_tick=0, duration_ticks=3*TPQ,
                     numerator=3, denominator=4)], metrical_notation=1, timing=times, playback_timing=times,
                     harmonies=[], printed_tempo_marks=[], score={"Lead":[[dict(event(67, "lead", 75), duration=3*TPQ)]]})
        with TemporaryDirectory() as folder:
            path = Path(folder) / "clock.musicxml"
            musicxml(score, path, ["Lead"])
            cursor = 0
            tempos = []
            for node in ElementTree.parse(path).find("part/measure"):
                if node.tag in ("forward", "backup"):
                    cursor += int(node.findtext("duration")) * (1 if node.tag == "forward" else -1)
                if node.find("sound") is not None:
                    tempos.append(cursor)
                if node.tag == "note":
                    self.assertEqual(cursor, 0)
            self.assertEqual(tempos, [0, TPQ, 2*TPQ])

    def test_missing_attack_needs_the_measured_pitch_and_a_distinct_onset(self):
        from vibacappella.vocal_reading import missing_attack_views
        for pitch, at, duration in ((61, 1.20, .18), (68, 2.11, .31)):
            segment = dict(pitch=pitch, attack=at+.01, start=at+.03, end=at+duration)
            case = dict(views={"voice": segment, "second": {"nearby_stable_segments":[segment]},
                               "bleed": dict(segment, pitch=pitch+12), "held": dict(segment, attack=None)})
            self.assertEqual(set(missing_attack_views(case, pitch, at, .07)), {"voice", "second"})

    def test_triplets_compare_audio_against_binary_spelling_at_two_tempi_and_keys(self):
        for root, seconds, span in ((60, .59, TPQ), (67, .37, 2*TPQ)):
            for triplet in (False, True):
                raw = [0, span / 3, 2 * span / 3]
                grid = [round(t / GRID) * GRID for t in raw]
                notes, observed = [], []
                for j, pos in enumerate(grid):
                    k, pitch = str(j), root+j*2
                    notes.append(dict(event(pitch, "lead", 70, sources=[k]), offset=pos,
                                      duration=(grid+[span])[j+1] - pos))
                    t = raw[j] if triplet else pos
                    observed.append(dict(id=k, start=t/TPQ*seconds))
                score = dict(bars=[dict(start_tick=0, duration_ticks=span, denominator=4)],
                             score={"Lead":[notes], "Whistle":[[]]})
                e = dict(timing={"anchors":[dict(tick=0, seconds=0), dict(tick=span, seconds=seconds*span/TPQ)]},
                         notes=observed)
                notate_foreground(score, e)
                row = score["score"]["Lead"][0]
                self.assertEqual(len(valid_members(row)), 3 if triplet else 0)
                self.assertEqual(sum(d for n in row for _, d in fragments(n)), span)
                self.assertEqual([n["pitch"] for n in row], [root, root+2, root+4])
                if triplet:
                    self.assertEqual([n["duration"] for n in row], [span//3]*3)

    def test_independent_inner_or_top_run_above_a_pedal_and_a_distributed_roll(self):
        for root, lane in ((59, "inner"), (66, "top")):
            def n(t, end, p):
                return dict(start_tick=t*GRID, end_tick=end*GRID, pitch=p,
                            source_ids=[str((t, p))], strength=.83)
            b = dict(start_tick=0, duration_ticks=3*TPQ, numerator=3, denominator=4)
            layers = dict(foot=[n(0, 4, root-19)], top=[], inner=[])
            layers[lane] = [n(t,t+1,root+k) for t,k in enumerate((0,2,4,5))]
            got = keyboard_reading(layers, [b], "block", independent_lines=True)
            self.assertEqual([v["start_tick"] for v in got[lane]], [t*GRID for t in range(4)])
            layers[lane] = [n(1,2,root), n(3,4,root+7)]
            layers["foot"].append(n(2,4,root-12))
            self.assertEqual(len(keyboard_reading(layers, [b], "block", independent_lines=True)[lane]), 1)

    def test_scored_pulse_interlocks_with_drums_and_leaves_silent_bars_open(self):
        bar = dict(denominator=4,numerator=4,duration_ticks=4*TPQ)
        scene = dict(texture="lift",inner="Alto",support=["Tenor","Alto"])
        hits = [dict(offset=t*GRID,kind=k) for t,k in [(0,"K"),(4,"pf"),(8,"K"),(12,"pf")]]
        self.assertEqual(rhythmic_parts(bar,dict(audible=True,hits=hits),scene),
                         {"Bass":[0,8],"Alto":[4,12]})
        self.assertEqual(rhythmic_parts(bar,dict(audible=False,hits=hits),scene), {})

    def test_free_phrase_keeps_shared_interior_beat_and_ends_on_source_barline(self):
        bars = [dict(number=i+1,start_tick=i*2*TPQ,duration_ticks=2*TPQ,denominator=4,numerator=2) for i in range(3)]
        secs = [0, .30, .9, 1.4, 2.4, 2.7, 3.2]
        e = dict(bars=bars, duration_seconds=secs[-1], performance_sections=[dict(bars=[1,3],role="instrumental")],
                 timing={"anchors":[dict(tick=i*TPQ,seconds=s) for i,s in enumerate(secs)]})
        self.assertEqual(rubato_sections(e),{1})
        times = {a["tick"]:a["seconds"] for a in notation_alignment(e,follow_exposed_beats=True)["anchors"]}
        self.assertAlmostEqual(times[TPQ], .3)
        self.assertAlmostEqual(times[2*TPQ], .9)
