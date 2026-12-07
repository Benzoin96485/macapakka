import unittest

from vibacappella.choral_reduction import protect_register, score_reading
from vibacappella.harmonic_reading import chord_name
from vibacappella.music import GRID, TPQ
from vibacappella.rolled_harmony import (
    exposed_pickup,
    fading_release,
    roll_chart,
    rolled_layers,
    supported_bass,
)


class RolledHarmonyTests(unittest.TestCase):
    def test_harmonic_change_survives_a_rolled_bar_and_a_fleeting_colour_does_not(self):
        for root, beat, meter, denom in ((0, 4, 3, 4), (5, 6, 6, 8)):
            num = 3 if denom == 4 else 2
            offsets = list(range(0, num * beat, beat))
            initial = chord_name(root, "", root)
            target = chord_name((root + 5) % 12, "m", (root + 5) % 12)
            bar = dict(
                number=1,
                start_tick=0,
                duration_ticks=num * beat * GRID,
                numerator=meter,
                denominator=denom,
            )
            symbols = [initial] + [target] * (num - 1)
            guides = dict(
                at=offsets,
                chord_readers=[{"mix": s, "accomp": s} for s in symbols],
                dbfs={"accompaniment": [-16] * num, "bass": [-22] * num},
            )
            frames = []
            for i in range(num * beat):
                f = [0] * 12
                f[root if i < beat else (root + 5) % 12] = 200
                frames.append([f] * 4)
            material = dict(
                version=10,
                keyboard={},
                balance={
                    "instrumental": {"1": {"reading": "rolled harmony"}},
                    "bars": [guides],
                },
                frames=[frames],
                registers=[{}],
            )
            changes = [
                dict(at=0, symbol=initial),
                dict(at=beat - 1, symbol=initial + "sus4"),
                dict(at=beat, symbol=target),
            ]
            e = dict(bars=[bar], score_material=material)
            self.assertEqual(roll_chart(e, bar, changes), [changes[0], changes[-1]])
            # On the full reading path, the same rolled figure can contain more than one harmonic event.
            e["bars"].append(dict(bar, number=2, start_tick=bar["duration_ticks"]))
            material["frames"].append(frames)
            material["balance"]["bars"].append(guides)
            material["registers"].append({})
            e["performance_sections"] = [
                dict(bars=[1, 1], role="instrumental"),
                dict(bars=[2, 2], role="voice"),
            ]
            rows = [dict(bar=i, chords=changes, figures=[]) for i in (1, 2)]
            scored, _ = score_reading(
                e, rows, [dict(keyboard="block"), dict(keyboard="held")]
            )
            self.assertEqual([v["at"] for v in scored[0]["chords"]], [0, beat])
            self.assertEqual(scored[0]["chords"][-1]["symbol"], target)

    def test_a_shared_upper_dyad_cannot_change_the_root_without_another_reading(self):
        from vibacappella.rolled_harmony import corroborated_roll

        for root, beat, denom in ((0, 4, 4), (2, 6, 8)):
            bar = dict(
                number=1,
                numerator=3 if denom == 4 else 6,
                denominator=denom,
                start_tick=0,
                duration_ticks=2 * beat * GRID,
            )
            prior = [dict(at=0, symbol=chord_name(root, "m", root))]
            altroot = (root + 8) % 12
            proposal = [dict(at=0, symbol=chord_name(altroot, "", altroot))]

            def observed(at, pitch):
                return dict(
                    start_tick=at * GRID,
                    end_tick=(at + beat) * GRID,
                    pitch=60 + pitch,
                    strength=0.9,
                    source_ids=["p", "a"],
                )

            voices = dict(top=[observed(0, root), observed(beat, root + 3)], inner=[])
            row = dict(
                at=[0, beat],
                chord_readers=[{}, dict(mix=proposal[0]["symbol"])],
                dbfs=dict(accompaniment=[-14, -14], bass=[-48, -48]),
            )
            frames = [[[0] * 12 for k in range(4)] for i in range(beat * 2)]
            e = dict(
                bars=[bar],
                performance_sections=[dict(bars=[1, 1])],
                score_material=dict(
                    keyboard={"1": voices}, balance=dict(bars=[row]), frames=[frames]
                ),
            )
            self.assertEqual(corroborated_roll(e, bar, proposal, prior), prior)
            votes = dict(mix=proposal[0]["symbol"], accomp=proposal[0]["symbol"])
            row["chord_readers"] = [votes.copy(), votes.copy()]
            self.assertEqual(corroborated_roll(e, bar, proposal, prior), proposal)
            row["chord_readers"] = [{}, {}]
            voices["inner"] = [observed(0, altroot)]
            self.assertEqual(corroborated_roll(e, bar, proposal, prior), proposal)
            voices["inner"] = []
            row["dbfs"]["bass"] = [-16, -16]
            for frame in frames:
                frame[0][altroot] = frame[3][altroot] = 150
            self.assertEqual(corroborated_roll(e, bar, proposal, prior), proposal)

    def test_sung_pulse_keeps_a_resolving_eighth_and_a_separate_held_guide(self):
        for root, beat, denom, meter in ((60, 4, 4, 3), (65, 6, 8, 6)):
            bar = dict(
                number=1,
                start_tick=0,
                duration_ticks=beat * 3 * GRID,
                denominator=denom,
                numerator=meter,
            )

            def note(at, length, pc, weak=False):
                return dict(
                    start_tick=at * GRID,
                    end_tick=(at + length) * GRID,
                    pitch=root + pc,
                    strength=0.66 if weak else 0.94,
                    source_ids=["p"] if weak else ["p", "a"],
                )

            top = [
                note(0, beat // 2, 4),
                note(beat // 2, beat // 2, 2),
                note(beat, beat, 0),
                note(2 * beat, beat, 7),
            ]
            harmony = [dict(at=0, symbol=chord_name(root % 12, "", root % 12))]
            raw = dict(top=top, inner=[note(0, beat * 2, -5)], foot=[])
            written = rolled_layers({}, bar, raw, harmony)
            self.assertEqual(
                [n["pitch"] for n in written["top"]], [n["pitch"] for n in top]
            )
            self.assertEqual(len(written["inner"]), 1)
            unstable = dict(
                raw,
                top=[note(0, 1, 1, True), note(1, 1, 13, True), note(beat, beat, 7)],
            )
            self.assertEqual(
                [n["pitch"] for n in rolled_layers({}, bar, unstable, harmony)["top"]],
                [root + 7],
            )
            pickup = dict(bar, duration_ticks=2 * GRID)
            raw = dict(top=[note(0, 1, 7, True), note(1, 1, 12)], inner=[], foot=[])
            self.assertTrue(exposed_pickup(pickup, raw))
            self.assertEqual(
                [n["pitch"] for n in rolled_layers({}, pickup, raw, harmony)["top"]],
                [root + 7, root + 12],
            )

    def test_weak_chromatic_blip_and_real_pickup_into_a_new_chord(self):
        from vibacappella.choral_reduction import supported_harmonic_rhythm

        for home, next_root in ((0, 5), (4, 9)):
            current = chord_name(home, "", home)
            following = chord_name(next_root, "m", next_root)
            bar = dict(number=1, numerator=4, denominator=4, duration_ticks=16 * GRID)
            levels = dict(
                at=[0, 4, 8, 12],
                chord_readers=[{}] * 4,
                dbfs=dict(bass=[-58] * 4, accompaniment=[-14] * 4),
            )
            e = dict(
                score_material=dict(
                    balance=dict(bars=[levels]), frames=[[[[0] * 12] * 4] * 16]
                )
            )
            rows = [
                dict(at=0, symbol=current),
                dict(at=8, symbol=following),
                dict(at=9, symbol=current),
            ]
            self.assertEqual(supported_harmonic_rhythm(e, bar, rows), rows[:1])
            rows = [dict(at=0, symbol=current), dict(at=15, symbol=following)]
            self.assertEqual(
                supported_harmonic_rhythm(e, bar, rows, after=following), rows
            )

    def test_decay_masks_short_resonance_but_keeps_a_real_low_note_and_an_answer(self):
        for root, symbol in ((0, "C"), (5, "F")):
            bar = dict(
                number=1,
                start_tick=0,
                duration_ticks=3 * TPQ,
                numerator=3,
                denominator=4,
            )
            levels = dict(accompaniment=[-18, -29, -34], bass=[-20, -32, -34])
            row = dict(
                at=[0, 4, 8],
                chord_readers=[dict(mix=symbol, accomp=symbol)] * 3,
                dbfs=levels,
            )
            frame = [0] * 12
            frame[root] = 130
            lower = dict(
                start_tick=TPQ,
                end_tick=2 * TPQ,
                pitch=48 + root,
                source_ids=["harmonic", "bass"],
            )
            bleed = dict(lower, pitch=lower["pitch"] + 1)
            e = dict(
                score_material=dict(
                    balance=dict(bars=[row]), frames=[[[frame] * 4] * 12]
                )
            )
            self.assertEqual(supported_bass(e, [bar], [bleed, lower]), [lower])
            top = dict(
                start_tick=TPQ,
                end_tick=2 * TPQ,
                pitch=72 + root,
                strength=0.85,
                source_ids=["keys", "mix"],
            )
            ghost = dict(top, end_tick=TPQ + GRID, source_ids=["keys"])
            raw = dict(top=[ghost], inner=[], foot=[])
            self.assertTrue(fading_release(e, bar, raw))
            self.assertFalse(
                rolled_layers(e, bar, raw, [dict(at=0, symbol=symbol)])["top"]
            )
            self.assertFalse(fading_release(e, bar, dict(raw, top=[top])))
            self.assertEqual(
                rolled_layers(
                    e, bar, dict(raw, top=[top]), [dict(at=0, symbol=symbol)]
                )["top"],
                [top],
            )
            row["chord_readers"][-1] = dict(mix="Dm", accomp="Dm")
            self.assertFalse(fading_release(e, bar, raw))

    def test_full_score_keeps_one_moving_voice_over_held_singers(self):
        from test_phrase_reading import PhraseReadingTests
        from vibacappella.music import sound_events, tick_to_seconds
        from vibacappella.recording_arranger import realize
        from vibacappella.storage import digest
        from vibacappella.validate import validate

        for shift, tempo in ((0, 0.52), (2, 0.68)):
            e, plan = PhraseReadingTests().materials(shift, tempo)
            symbol = chord_name(shift, "", shift)
            guides = dict(
                at=[0, 4, 8],
                chord_readers=[dict(mix=symbol, accomp=symbol)] * 3,
                dbfs=dict(accompaniment=[-20] * 3, bass=[-23] * 3),
            )
            material = e["score_material"]
            material.update(
                version=10,
                balance=dict(
                    instrumental={"1": dict(reading="rolled harmony")},
                    bars=[guides] * 4,
                ),
                registers=[{} for _ in e["bars"]],
            )
            top = []
            for at, stop, degree in [(0, 2, 4), (2, 4, 2), (4, 8, 0), (8, 12, 7)]:
                pitch = 72 + shift + degree
                ids = []
                for source in ("piano", "accompaniment"):
                    ident = f"{source}-{at}"
                    ids.append(ident)
                    e["notes"].append(
                        dict(
                            id=ident,
                            source=source,
                            instrument="piano",
                            role="candidate",
                            pitch=pitch,
                            start=tick_to_seconds(e, at * GRID),
                            end=tick_to_seconds(e, stop * GRID),
                            confidence=0.90,
                        )
                    )
                top.append(
                    dict(
                        start_tick=at * GRID,
                        end_tick=stop * GRID,
                        pitch=pitch,
                        strength=0.9,
                        source_ids=ids,
                    )
                )
            held = dict(
                top[0],
                pitch=64 + shift,
                start_tick=TPQ,
                end_tick=11 * GRID,
                source_ids=["inner-piano", "inner-accompaniment"],
            )
            for source, ident in zip(("piano", "accompaniment"), held["source_ids"]):
                e["notes"].append(
                    dict(
                        id=ident,
                        source=source,
                        instrument="piano",
                        role="candidate",
                        pitch=held["pitch"],
                        start=tick_to_seconds(e, TPQ),
                        end=tick_to_seconds(e, 11 * GRID),
                        confidence=0.90,
                    )
                )
            material["keyboard"]["1"] = dict(top=top, inner=[held], foot=[])
            plan["scenes"][0]["keyboard"] = "block"
            plan["evidence_digest"] = digest(e)
            score = realize(e, plan, "Sung upper turn")
            self.assertFalse(validate(score, e)["errors"])

            def opening(part):
                return [n for n in sound_events(score, part) if n["start"] < 3 * TPQ]

            self.assertEqual(
                [(n["start"] // GRID, n["pitch"] % 12) for n in opening("Soprano")],
                [(n["start_tick"] // GRID, n["pitch"] % 12) for n in top],
            )
            self.assertEqual(
                [(n["start"], n["end"]) for n in opening("Alto")], [(TPQ, 11 * GRID)]
            )
            for part in ("Tenor", "Bass"):
                self.assertEqual([n["start"] for n in opening(part)], [0], part)

    def test_an_answer_on_the_last_bar_of_a_roll_reaches_its_singer(self):
        from vibacappella.choral_reduction import block_passages
        from vibacappella.vocal_gestures import section_keyboard

        for root, symbol in ((60, "C"), (65, "F")):
            bar = dict(
                number=1,
                start_tick=0,
                duration_ticks=3 * TPQ,
                numerator=3,
                denominator=4,
            )
            note = dict(
                start_tick=TPQ,
                end_tick=2 * TPQ,
                pitch=root + 7,
                strength=0.91,
                source_ids=["piano", "mix"],
            )
            lanes = dict(top=[note], inner=[], foot=[])
            guide = dict(
                at=[0, 4, 8],
                chord_readers=[dict(mix=symbol, accomp=symbol)] * 3,
                dbfs=dict(accompaniment=[-20, -28, -32]),
            )
            e = dict(
                bars=[bar],
                performance_sections=[dict(bars=[1, 1], role="instrumental")],
                score_material=dict(
                    version=10,
                    keyboard={"1": lanes},
                    balance=dict(
                        bars=[guide], instrumental={"1": dict(reading="rolled harmony")}
                    ),
                ),
            )
            self.assertEqual(block_passages(e), {1: "rolled harmony"})
            self.assertEqual(
                section_keyboard(e, 1, dict(keyboard="block"))["top"], [note]
            )
            lanes["top"] = [dict(note, start_tick=0, end_tick=TPQ)]
            self.assertEqual(block_passages(e), {1: "final chord"})
            self.assertEqual(section_keyboard(e, 1, dict(keyboard="block"))["top"], [])

    def test_bass_octave_path_can_connect_without_moving_a_recorded_pitch(self):
        from vibacappella.ensemble_score import event

        for root in (4, 5):
            pitches = [48 + root, 38 + root, 48 + root]
            bars = [
                dict(end_tick=(i + 1) * 4 * GRID, candidates=[dict(pcs=[p % 12])])
                for i, p in enumerate(pitches)
            ]
            cells = {p: [None] * 12 for p in ("Soprano", "Alto", "Tenor", "Bass")}
            for i, p in enumerate(pitches):
                cells["Bass"][4 * i : 4 * i + 4] = [
                    event(p, "harmonic_support", 60)
                ] * 4
            protect_register(cells, bars, include_bass=True)
            path = [cells["Bass"][4 * i]["pitch"] for i in range(3)]
            self.assertTrue(all(abs(a - b) <= 7 for a, b in zip(path, path[1:])), path)
            self.assertEqual([p % 12 for p in path], [p % 12 for p in pitches])
            fixed = event(pitches[1], "instrumental_line", 66, sources=["bass"])
            cells["Bass"][4:8] = [fixed] * 4
            protect_register(cells, bars, include_bass=True)
            self.assertEqual(cells["Bass"][4]["pitch"], fixed["pitch"])
