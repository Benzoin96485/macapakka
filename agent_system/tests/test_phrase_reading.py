import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from test_composition import fixture
from vibacappella.harmonic_reading import FORMAT
from vibacappella.music import GRID, NAMES, sound_events, tick_to_seconds
from vibacappella.recording_arranger import realize
from vibacappella.rehearsal_clock import notation_alignment, recording_clock
from vibacappella.storage import digest
from vibacappella.validate import validate


class PhraseReadingTests(unittest.TestCase):
    def materials(self, tonic, quarter):
        e, _ = fixture(3, quarter, tonic)
        for h in e["harmonies"]:
            h.update(locked=False, confidence="provisional")
        count = 12
        frame = [[0] * 12 for _ in range(4)]
        for row in frame:
            for interval, strength in ((0, 400), (4, 270), (7, 280)):
                row[(tonic + interval) % 12] = strength
        e["score_material"] = dict(
            version=2,
            frames=[[frame] * count for _ in e["bars"]],
            relatives=[[] for _ in e["bars"]],
            keyboard={},
            notation_timing=notation_alignment(e),
            voice=dict(attacks={}, proposals=[]),
        )
        root = NAMES[tonic]
        rows = [dict(bar=b["number"], chords=[dict(at=0, symbol=root)], figures=[]) for b in e["bars"]]
        rows[1]["chords"] = [
            dict(at=t, symbol=root + q) for t, q in ((0, "sus4"), (3, ""), (6, "sus2"), (9, ""))
        ]
        scenes = [
            dict(
                first=s["bars"][0],
                top="Soprano",
                inner="Alto",
                support=["Soprano", "Alto", "Tenor"],
                texture="held",
                vp=[],
                reason="Sustain a bass pedal with a moving inner voice.",
            )
            for s in e["performance_sections"]
        ]
        plan = dict(
            format=FORMAT,
            evidence_digest=digest(e),
            scenes=scenes,
            bars=rows,
            vocal_edits=[],
            whistle_min_confidence=0.8,
        )
        return e, plan

    def test_subbeat_suspensions_have_real_voicings_in_two_keys_and_tempi(self):
        for tonic, quarter in ((2, 0.6), (0, 0.43)):
            with self.subTest(tonic=tonic, quarter=quarter):
                e, plan = self.materials(tonic, quarter)
                score = realize(e, plan, "unrelated fixture")
                self.assertTrue(validate(score, e)["passed"])
                self.assertEqual(score["score"], realize(e, plan, "another title")["score"])
                upper = [sound_events(score, p) for p in ("Soprano", "Alto", "Tenor")]
                for at, degree in ((0, 5), (3, 4), (6, 2), (9, 4)):
                    tick = (12 + at) * GRID
                    self.assertTrue(
                        any(
                            n["pitch"] % 12 == (tonic + degree) % 12 and n["start"] <= tick < n["end"]
                            for voice in upper
                            for n in voice
                        )
                    )
                    self.assertTrue(
                        any(
                            n["pitch"] >= 41 and n["pitch"] % 12 == tonic and n["start"] <= tick < n["end"]
                            for n in sound_events(score, "Bass")
                        )
                    )
                self.assertEqual(len(recording_clock(e)[0]["anchors"]), 2)
                self.assertNotEqual(score["timing"], e["timing"])
                broken = deepcopy(score)
                broken["harmonies"].pop()
                self.assertFalse(validate(broken, e)["passed"])

    def test_rendered_block_chord_must_keep_the_reported_bass_and_top(self):
        for transpose, tempo in ((0,0.48),(2,0.71)):
            e,plan=self.materials(transpose,tempo)
            e["score_material"]["version"]=4
            spans = {"top":[(1,2,67),(2,4,72)], "inner":[(1,4,64)], "foot":[(0,4,48)]}
            layers={}
            for lane, notes in spans.items():
                layers[lane]=[]
                for a,b,pitch in notes:
                    pitch+=transpose
                    ident=f"p-{a}-{pitch}"
                    e["notes"].append(dict(id=ident,role="candidate",source="piano",instrument="piano",pitch=pitch,
                                           start=tick_to_seconds(e,a*GRID),end=tick_to_seconds(e,b*GRID),confidence=0.85))
                    layers[lane].append(dict(start_tick=a*GRID,end_tick=b*GRID,pitch=pitch,source_ids=[ident],strength=0.85))
            e["score_material"]["keyboard"]["1"]=layers
            plan["scenes"][0]["keyboard"]="block"
            plan["evidence_digest"]=digest(e)
            score=realize(e,plan,"Roll")
            result=validate(score,e)
            self.assertEqual(result["errors"],[])
            printed=score["score"]["Soprano"][0][0]
            self.assertEqual(printed["pitch"]%12,transpose)
            self.assertEqual(printed["offset"],0)
            printed["pitch"]+=1
            self.assertIn("missing_keyboard_layer",{r["code"] for r in validate(score,e)["errors"]})

    def test_stable_tempo_change_survives_beat_jitter(self):
        bars = [
            dict(number=i + 1, start_tick=i * 1440, duration_ticks=1440, numerator=3, denominator=4)
            for i in range(24)
        ]
        anchors = []
        seconds = 0.0
        for i in range(72):
            anchors.append(dict(tick=i * 480, seconds=seconds))
            seconds += (0.6 if i < 36 else 0.4) * (1, 0.82, 1.18)[i % 3]
        anchors.append(dict(tick=72 * 480, seconds=seconds))
        e = dict(
            bars=bars,
            timing=dict(anchors=anchors),
            duration_seconds=seconds,
            performance_sections=[dict(bars=[1, 24], role="voice")],
        )
        clock, marks = recording_clock(e)
        self.assertEqual([m["bpm"] for m in marks], [100, 150])
        self.assertEqual(len(clock["anchors"]), 3)
        self.assertEqual(e["timing"]["anchors"], anchors)

    def test_keyboard_attacks_remain_separate_from_inner_and_bass(self):
        try:
            import numpy as np
            import soundfile as sf
        except ImportError:
            self.skipTest("audio runtime required")
        from vibacappella.score_material import exposed_layers

        for shift, quarter in ((0, 0.54), (2, 0.42)):
            e, plan = self.materials(shift, quarter)
            tones = [(0, 48), (0, 64), (0, 72), (3, 65), (5, 69), (8, 74), (8, 50)]
            with TemporaryDirectory() as tmp:
                pcm = np.zeros(round(e["duration_seconds"] * 22050), np.float32)
                for j, (start, p) in enumerate(tones):
                    p += shift
                    a, b = [tick_to_seconds(e, t * GRID) for t in (start, start + 2)]
                    frames = np.arange(round(a * 22050), round(b * 22050))
                    t = frames / 22050 - a
                    pcm[frames] += 0.12 * np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t) * np.exp(-4 * t)
                    e["notes"].append(
                        dict(
                            id=f"p{j}",
                            pitch=p,
                            role="candidate",
                            source="bass" if p <= 54 else "piano",
                            instrument="piano",
                            start=a,
                            end=b,
                            confidence=0.90,
                        )
                    )
                file = Path(tmp) / "instrument.wav"
                sf.write(file, pcm, 22050)
                layers, traces = exposed_layers(e, e["performance_sections"][0], file)
            e["notes"].extend(traces)
            e["score_material"]["keyboard"] = {"1": layers}
            plan["evidence_digest"] = digest(e)
            score = realize(e, plan, "Instrumental passage")
            audit = validate(score, e)
            self.assertTrue(audit["passed"], audit["errors"])
            expected_attacks = {(t, (q + shift) % 12) for t, q in tones}
            sung_attacks = {
                (n["start"] // GRID, n["pitch"] % 12)
                for part in ("Soprano", "Alto", "Tenor", "Bass")
                for n in sound_events(score, part)
                if n["role"] == "instrumental_line"
            }
            self.assertEqual(sung_attacks, expected_attacks)
            for layer in ("top", "inner", "foot"):
                counts = audit["phrase_reading"]["keyboard"][layer]
                self.assertGreater(counts["sounding"], 0)
                self.assertEqual(counts["sounding"], counts["expected"])

    def test_grouping_does_not_merge_a_genuine_second_syllable(self):
        from vibacappella.rehearsal_clock import notation_view
        from vibacappella.vocal_reading import vocal_options

        for transposition, stretch in ((0, 0.6), (2, 0.45)):
            e, plan = self.materials(transposition, stretch)
            e["notes"] = []
            for i, (a, b) in enumerate(((12, 15), (15, 18), (18, 22))):
                lo, hi = [tick_to_seconds(notation_view(e), t * GRID) for t in (a, b)]
                e["notes"].append(
                    dict(
                        id=f"v{i}",
                        role="lead",
                        source="lead",
                        instrument="vocals",
                        pitch=62 + transposition,
                        start=lo,
                        end=hi,
                        confidence=0.9,
                    )
                )
            e["score_material"]["voice"]["attacks"] = {
                "v1": dict(paired=False, game=False, transient=0, continuous=2),
                "v2": dict(paired=True, game=True, transient=2, continuous=0),
            }
            opts = vocal_options(notation_view(e))
            plan.update(vocal_edits=[i for i, o in opts.items() if o["default"]], evidence_digest=digest(e))
            after = realize(e, plan, "Independent melody")
            self.assertEqual(
                [(n["start"] // GRID, n["end"] // GRID) for n in sound_events(after, "Lead")],
                [(12, 18), (18, 22)],
            )
            self.assertTrue(validate(after, e)["passed"])

    def test_pedal_hypothesis_names_measured_inner_attacks_after_transposition(self):
        from vibacappella.harmonic_reading import pedal_movements

        for root in (2, 8):
            frames = []
            for degree in (5, 4, 2, 4):
                cell = [[2] * 12 for _ in range(4)]
                for band in (0, 3):
                    cell[band][root] = 480
                for band in (1, 2):
                    cell[band][(root + degree) % 12] = 250
                    cell[band][(root + 7) % 12] = 180
                frames.extend([cell] * 3)
            expected = " ".join(f"{i * 3}:{NAMES[(root + d) % 12]}" for i, d in enumerate((5, 4, 2, 4)))
            self.assertIn(dict(bass=NAMES[root], inner=expected), pedal_movements(frames, []))
            self.assertEqual(pedal_movements(frames[:3], []), [])

    def test_independent_vocal_waveform_pitch_can_replace_a_detector_note(self):
        import json

        try:
            import numpy as np
            import soundfile as sf
            import librosa  # noqa: F401
        except ImportError:
            self.skipTest("audio runtime required")
        from vibacappella.rehearsal_clock import notation_view
        from vibacappella.score_material import vocal_evidence
        from vibacappella.vocal_reading import vocal_options

        for transpose, quarter in ((0, 0.6), (3, 0.47)):
            e, plan = self.materials(transpose, quarter)
            e["notes"] = []
            view = notation_view(e)
            pcm = np.zeros(round(e["duration_seconds"] * 22050), dtype="float32")
            for j, (a, b, actual, error) in enumerate(((12, 17, 62, 0), (18, 23, 66, -1), (25, 32, 64, 0))):
                first, last = [tick_to_seconds(view, t * GRID) for t in (a, b)]
                pitch = actual + transpose
                n = round(last * 22050) - round(first * 22050)
                time = np.arange(n) / 22050
                phase = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) * time
                ramp = np.clip(np.minimum(time, n / 22050 - time) * 65, 0, 1)
                pcm[round(first * 22050) : round(last * 22050)] = ramp * (
                    0.23 * np.sin(phase) + 0.065 * np.sin(2 * phase)
                )
                view["notes"].append(
                    dict(
                        id=f"detected{j}",
                        source="lead",
                        instrument="vocals",
                        role="lead",
                        pitch=pitch + error,
                        start=first,
                        end=last,
                        confidence=0.85,
                    )
                )
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "voice.wav"
                sf.write(path, pcm, 22050)
                result = vocal_evidence(view, {"vocals": path})
            json.dumps(result, allow_nan=False)
            e["notes"] = view["notes"]
            e["score_material"]["voice"] = result
            options = vocal_options(notation_view(e))
            corrections = [
                k for k, v in options.items() if v["kind"] == "pitch" and v["pitch"] == 66 + transpose
            ]
            self.assertEqual(len(corrections), 1)
            plan.update(evidence_digest=digest(e), vocal_edits=corrections)
            score = realize(e, plan, "Independent vocal phrase")
            self.assertEqual(
                [n["pitch"] for n in sound_events(score, "Lead")], [n + transpose for n in (62, 66, 64)]
            )
            self.assertTrue(validate(score, e)["passed"])

    def test_moved_pickup_is_checked_against_its_measured_onset(self):
        from vibacappella.rehearsal_clock import notation_view

        e, plan = self.materials(4, 0.55)
        e["notes"] = []
        aligned = notation_view(e)
        start = tick_to_seconds(aligned, 13.21 * GRID)
        end = tick_to_seconds(aligned, 16 * GRID)
        observed = tick_to_seconds(aligned, 12.14 * GRID)
        e["notes"].append(
            dict(
                id="voice",
                pitch=64,
                start=start,
                end=end,
                source="lead",
                role="lead",
                instrument="vocals",
                confidence=0.9,
            )
        )
        e["score_material"]["voice"]["proposals"] = [
            dict(
                kind="onset",
                written_id="voice",
                written_tick=13 * GRID,
                views={
                    "vocals": {"independent_entry": {"attack": observed}},
                    "vocals_alt": {"independent_entry": {"attack": observed + 0.012}},
                },
            )
        ]
        plan.update(evidence_digest=digest(e), vocal_edits=["move-13"])
        score = realize(e, plan, "Measured pickup")
        self.assertEqual(sound_events(score, "Lead")[0]["start"], 12 * GRID)
        self.assertTrue(validate(score, e)["passed"])
        changed = deepcopy(e)
        changed["score_material"]["voice"]["proposals"][0]["views"]["vocals"]["independent_entry"][
            "attack"
        ] = end
        self.assertFalse(validate(score, changed)["passed"])

    def test_vp_uses_recorded_accent_positions_and_leaves_phrase_breaks(self):
        from vibacappella.phrase_director import drum_phases

        e, plan = self.materials(2, 0.57)
        e["groove_bars"] = {
            str(i): dict(audible=i in (1, 4), hits=[dict(offset=4 * GRID, kind="pf")] if i in (1, 4) else [])
            for i in range(1, 5)
        }
        for section, scene in zip(e["performance_sections"], plan["scenes"]):
            section["drums"] = True
            scene["vp"] = [dict(at=0, kind="K"), dict(at=4, kind="pf")]
        self.assertEqual(drum_phases(e, dict(bars=[1, 4])), ["4:pf(2/4)"])
        plan["evidence_digest"] = digest(e)
        score = realize(e, plan, "Phrase with two quiet bars")
        self.assertEqual(
            [any(n["pitch"] is not None for n in bar) for bar in score["score"]["VP"]],
            [True, False, False, True],
        )

    def test_uncertain_flute_pickup_requires_instrument_activity_at_the_attack(self):
        from vibacappella.rehearsal_clock import notation_view
        from vibacappella.vocal_reading import vocal_options

        e, plan = self.materials(0, 0.52)
        view = notation_view(e)
        onset = tick_to_seconds(view, 12 * GRID)
        e.setdefault("provenance", {}).setdefault("foreground", {}).update(
            flute_identity="acoustic detector", flute_regions=[[onset + 0.065, onset + 1, 0.82]]
        )
        e["notes"] = [
            dict(
                id="edge",
                role="flute",
                instrument="flute",
                source="flute",
                pitch=72,
                confidence=0.55,
                instrument_confidence=0.82,
                start=onset,
                observed_start=onset,
                end=onset + 0.13,
                uncertainties=["competing_pitch"],
            )
        ]
        options = vocal_options(notation_view(e))
        self.assertTrue(options["wind-12"]["default"])
        e["provenance"]["foreground"]["flute_identity"] = "provided stem"
        self.assertEqual(vocal_options(notation_view(e)), {})

    def test_register_line_across_bars_is_heard_in_two_sources_and_one_singer(self):
        try:
            import numpy as np
            import soundfile as sf
        except ImportError:
            self.skipTest("audio runtime required")
        from vibacappella.registered_lines import apply_pedals, lines_over_pedals, measure_registers
        from vibacappella.rehearsal_clock import notation_view

        for root, quarter in ((2, 0.53), (3, 0.42)):
            e, plan = self.materials(root, quarter)
            for section in e["performance_sections"]:
                section["role"] = "voice"
            view = notation_view(e)
            pitches = [60 + root + degree for degree in (2, 4, 5, 4)]
            fs = 22050
            with TemporaryDirectory() as temp:
                stems = {}
                for name, level, partial in (("piano", 0.2, 0.03), ("other", 0.13, 0.07)):
                    samples = np.zeros(round((e["duration_seconds"] + 0.2) * fs), dtype="float32")
                    for bar, pitch in zip(e["bars"], pitches):
                        a, z = [
                            round(tick_to_seconds(view, t) * fs)
                            for t in (bar["start_tick"], bar["start_tick"] + bar["duration_ticks"])
                        ]
                        t = np.arange(z - a) / fs
                        freq = 440 * 2 ** ((pitch - 69) / 12)
                        low = 440 * 2 ** ((48 + root - 69) / 12)
                        samples[a:z] += (
                            level * np.sin(2 * np.pi * freq * t)
                            + partial * np.sin(4 * np.pi * freq * t)
                            + 0.09 * np.sin(2 * np.pi * low * t)
                        ) * np.clip(np.minimum(t, (z - a) / fs - t) * 50, 0, 1)
                    stems[name] = Path(temp) / (name + ".wav")
                    sf.write(stems[name], samples, fs)
                registers = measure_registers(view, dict(stems, accompaniment=stems["piano"]), stems["other"])
            for reg in registers:
                self.assertEqual(set(reg), {"piano", "other"})
            e["score_material"].update(version=3, registers=registers)
            lines = lines_over_pedals(e, plan["bars"])
            self.assertEqual([line["notes"] for line in lines], [pitches])
            self.assertEqual(lines[0]["qualities"], ["sus2", "", "sus4", ""])
            apply_pedals(plan["bars"], lines)
            plan.update(evidence_digest=digest(e), pedal_lines=lines)
            score = realize(e, plan, "Moving line in three")
            result = validate(score, e)
            self.assertTrue(result["passed"], result["errors"])
            self.assertEqual(result["phrase_reading"]["confirmed_register_bars"], 4)
            for p, bar in zip(pitches, score["score"]["Alto"]):
                self.assertGreaterEqual(
                    sum(n["duration"] for n in bar if n["pitch"] is not None and n["pitch"] % 12 == p % 12),
                    6 * GRID,
                )
            broken = deepcopy(score)
            for n in broken["score"]["Alto"][2]:
                if n["pitch"] is not None:
                    n["pitch"] += 2
            self.assertIn(
                "missing_sung_register_line", {err["code"] for err in validate(broken, e)["errors"]}
            )
            for reg in registers:
                reg.pop("other")
            self.assertEqual(lines_over_pedals(e, plan["bars"]), [])
            self.assertIn("unconfirmed_register_line", {err["code"] for err in validate(score, e)["errors"]})

    def test_isolated_upper_entrance_needs_recorded_motif_or_a_sung_neighbour(self):
        from types import SimpleNamespace
        from vibacappella.phrase_director import connected_figures

        e, plan = self.materials(2, 0.53)
        for section, cast in zip(e["performance_sections"], plan["scenes"]):
            section["role"] = "voice"
            cast["support"] = ["Tenor"]
        pitches = (69, 67, 71)
        fig = dict(part="Soprano", notes=[dict(at=i * 3, length=2, pitch=p) for i, p in enumerate(pitches)])
        book = SimpleNamespace(e=e, instrument={i: [] for i in range(1, 5)})
        plan["bars"][2]["figures"] = [fig]
        self.assertEqual(connected_figures(book, plan), [dict(bar=3, part="Soprano", notes=3)])
        for j, p in enumerate((62, 60, 64)):
            book.instrument[2].append((j * 3, dict(role="lead", source="lead", pitch=p, confidence=0.9)))
        plan["bars"][2]["figures"] = [fig]
        self.assertEqual(connected_figures(book, plan), [])
        book.instrument[2] = []
        plan["bars"][1]["figures"] = [fig]
        self.assertEqual(connected_figures(book, plan), [])
        self.assertEqual(plan["bars"][1]["figures"], [fig])

    def test_sixteenth_doublet_requires_single_attack_in_both_detectors(self):
        from vibacappella.vocal_reading import one_articulation

        for root, quarter in ((0, 0.49), (4, 0.61)):
            e, _ = self.materials(root, quarter)
            pitch = 62 + root
            a, b = [tick_to_seconds(e, t * GRID) for t in (16, 17)]
            game = dict(
                start=a, source="vocals", pitch=pitch, confidence=0.8, detector_attribution=dict(role="lead")
            )
            other = dict(
                start=a + 0.015, source="vocals", pitch=pitch, confidence=0.7, estimator="basic_pitch"
            )
            e["notes"] = [game, other]
            self.assertTrue(one_articulation(e, 16, 17, pitch))
            e["notes"].append(dict(other, start=b))
            self.assertFalse(one_articulation(e, 16, 17, pitch))
            e["notes"] = [game]
            self.assertFalse(one_articulation(e, 16, 17, pitch))
