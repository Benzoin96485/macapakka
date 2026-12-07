from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET

from vibacappella.ensemble_balance import (
    _attack_shape,
    _layer_levels,
    agreed_triad,
    opening_reading,
    structural_chords,
    supported_figures,
)
from vibacappella.ensemble_expression import LEVELS, apply_gain, control_points
from vibacappella.export import midi, musicxml, read_midi
from vibacappella.harmonic_reading import chord_name
from vibacappella.music import GRID, TPQ
from vibacappella.passage_writing import check_commission, commissions
from test_system import Base


class AcousticTests(unittest.TestCase):
    def test_measured_roll_diffuse_bed_and_scalar_tune_at_two_tempi_and_keys(self):
        import numpy as np
        import soundfile as sf

        with TemporaryDirectory() as tmp:
            sr = 16000
            for root, beat in ((60, 0.55), (65, 0.40)):
                pitches = [root + i for i in (0, 4, 7, 12, 7, 4) * 4]
                t = np.arange(round(sr * beat / 2)) / sr
                roll = np.concatenate(
                    [
                        0.4
                        * np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t)
                        * np.exp(-t * 17)
                        for p in pitches
                    ]
                )
                lane = dict(
                    top=[dict(pitch=p) for p in pitches], inner=[dict(pitch=root + 4)]
                )
                path = Path(tmp) / "texture.wav"
                sf.write(path, roll, sr)
                shape = _attack_shape(path, 0, len(roll) / sr)
                self.assertEqual(opening_reading(lane, shape), "rolled harmony")
                self.assertEqual(
                    opening_reading(dict(top=lane["top"]), shape), "exposed line"
                )
                scale = dict(
                    lane, top=[dict(pitch=root + i) for i in (0, 2, 4, 5, 7, 9, 11)]
                )
                self.assertEqual(
                    opening_reading(scale, shape), "layered instrumental phrase"
                )
                noise = np.random.default_rng(371).normal(0, 0.04, len(roll))
                sf.write(path, noise, sr)
                self.assertEqual(
                    opening_reading(lane, _attack_shape(path, 0, len(noise) / sr)),
                    "atmospheric texture",
                )

    def test_featured_upper_tune_can_sound_above_a_rolled_chord(self):
        from vibacappella.vocal_gestures import melody_over_roll

        for root, unit in [(60, TPQ), (65, 3 * TPQ // 2)]:
            compound = unit != TPQ
            bar = dict(
                start_tick=0,
                duration_ticks=4 * unit,
                numerator=12 if compound else 4,
                denominator=8 if compound else 4,
            )
            upper = [
                dict(
                    start_tick=a, end_tick=a + d, pitch=root + p, source_ids=["a", "b"]
                )
                for a, d, p in [
                    (0, unit // 4, 0),
                    (unit // 4, unit // 4, 4),
                    (unit // 2, unit // 4, 7),
                    (unit, unit, 12),
                    (2 * unit, unit, 10),
                ]
            ]
            self.assertEqual(
                [v["pitch"] for v in melody_over_roll({"top": upper}, bar)],
                [root + 12, root + 10],
            )

    def test_levels_retain_gaps_and_scale_between_loud_and_weak_views(self):
        import numpy as np
        import soundfile as sf

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "layers.wav"
            sr = 8000
            pcm = np.repeat([0.0, 0.4, 0.04], sr // 2)
            sf.write(path, pcm, sr, subtype="FLOAT")
            levels = _layer_levels(path, [0, 0.5, 1, 1.5])
            self.assertLess(levels[0], -80)
            self.assertAlmostEqual(levels[1] - levels[2], 20, places=1)

    def test_harmonic_evidence_preserves_borrowed_mode_and_weak_resolution(self):
        from vibacappella.registered_lines import FIRST_PITCH, LAST_PITCH

        for root, mode, meter in [(2, "", 3), (8, "m", 4)]:
            beats = range(0, 4 * meter, 4)
            frames = []
            for _ in range(4 * meter):
                signal = [0] * 12
                signal[root] = 100
                frames.append([signal.copy() for _ in range(4)])
            name = chord_name(root, mode, root)
            reading = dict(first=name, second=name)
            balance = dict(
                at=list(beats),
                dbfs=dict(accompaniment=[-20] * meter, bass=[-22] * meter),
                chord_readers=[{}, *[reading] * (meter - 1)],
            )
            e = dict(
                bars=[dict(denominator=4)],
                score_material=dict(
                    balance=dict(bars=[balance]), frames=[frames], registers=[{}]
                ),
            )
            self.assertEqual(agreed_triad(balance, 0, frames), (root, mode))
            false = chord_name((root + 1) % 12, "", (root + 1) % 12)
            self.assertEqual(
                structural_chords(e, 1, [dict(at=0, symbol=false)]),
                [dict(at=0, symbol=name)],
            )
            p = 60 + root
            row = dict(
                chords=[dict(at=0, symbol=name)],
                figures=[
                    dict(
                        part="Soprano",
                        notes=[
                            dict(at=0, pitch=p + 1, length=2),
                            dict(at=3, pitch=p + 2, length=1),
                            dict(at=4, pitch=p, length=4),
                        ],
                    )
                ],
            )
            self.assertEqual(
                [n["at"] for n in supported_figures(e, 1, row)[0]["notes"]], [3, 4]
            )
            # A contradicting downbeat is not overwritten by later agreement.
            balance["chord_readers"][0] = {"first": false}
            self.assertIsNone(agreed_triad(balance, 0, frames))
            # A strong recorded extension remains available to the upper singer.
            tone = [0.0] * (LAST_PITCH - FIRST_PITCH + 1)
            tone[p + 1 - FIRST_PITCH] = 10.0
            e["score_material"]["registers"][0] = {
                k: [tone] * (meter + 1) for k in ("accompaniment", "guitar")
            }
            balance["dbfs"]["guitar"] = [-26] * meter
            balance["chord_readers"][0] = reading
            self.assertEqual(
                supported_figures(e, 1, row)[0]["notes"][0]["pitch"], p + 1
            )

    def test_resume_reuses_only_a_matching_first_reading_from_the_same_model(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from vibacappella.phrase_director import checkpoint_reading
        from vibacappella.storage import Store, digest
        with TemporaryDirectory() as tmp:
            store = Store(tmp)
            e = {"bars": [1]}
            plan = {"evidence_digest": digest(e)}
            score = {"score": ["rendered first reading"]}
            cfg = {"arrangement": {"title": "fixture", "max_phrase_seconds": 10}}
            client = SimpleNamespace(model="reader")
            store.write("agent/phrase-score/first-reading.json", plan)
            store.write("agent/composition/cast-001.json", {"model": "reader"})
            store.write("work/phrase-readback/measured.json", {"score": digest(score)})
            with patch("vibacappella.phrase_director.realize_score", return_value=score):
                self.assertEqual(checkpoint_reading(client, store, cfg, e), plan)
                self.assertIsNone(checkpoint_reading(client, store, cfg, {"bars": [2]}))
                self.assertIsNone(checkpoint_reading(SimpleNamespace(model="different"), store, cfg, e))
            with patch("vibacappella.phrase_director.realize_score", return_value={}):
                self.assertIsNone(checkpoint_reading(client, store, cfg, e))

    def test_confirmed_pedal_survives_a_new_arrival_and_collective_breath(self):
        from vibacappella.harmonic_reading import chord_name
        from vibacappella.passage_writing import realize_decisions

        for root, inner in ((0, "Alto"), (5, "Tenor")):
            bars = [
                dict(number=i + 1, start_tick=3 * i * TPQ, duration_ticks=3 * TPQ)
                for i in range(3)
            ]
            e = dict(
                bars=bars,
                performance_sections=[dict(role="voice", bars=[1, 3])],
                score_material=dict(
                    version=10, keyboard={}, balance=dict(instrumental={})
                ),
            )
            names = [chord_name(root, q, root) for q in ("sus4", "", "sus2")]
            rows = [
                dict(bar=i + 1, chords=[dict(at=0, symbol=name)], figures=[])
                for i, name in enumerate(names)
            ]
            line = dict(
                first=1,
                last=3,
                root=root,
                qualities=["sus4", "", "sus2"],
                notes=[65 + root, 64 + root, 62 + root],
            )
            plan = dict(bars=rows, pedal_lines=[line], scenes=[dict(inner=inner)])
            replacement = [
                dict(rows[0], chords=[dict(at=0, symbol=names[1])]),
                dict(rows[1], figures=[dict(part="Soprano", notes=[])]),
            ]
            rests = [
                dict(part=inner, bar=2, at=0, length=5),
                dict(part=inner, bar=2, at=5, length=5),
                dict(part=inner, bar=3, at=11, length=1),
                dict(part="Bass", bar=2, at=0, length=8),
            ]
            window = [dict(entry=1)]
            out = realize_decisions(
                e, plan, window, {1: dict(bars=replacement, arcs=[], rests=rests)}
            )
            self.assertEqual(out["bars"], rows)
            self.assertEqual(out["retained_register_bars"], [1, 2])
            self.assertEqual(out["conducted_rests"], rests[2:])
            self.assertEqual(plan["bars"][0]["chords"][0]["symbol"], names[0])

    def test_long_score_keeps_funds_for_both_mandatory_passage_reads(self):
        from types import SimpleNamespace
        from vibacappella.passage_writing import preliminary_reviewer

        bars = [
            dict(number=n, start_tick=(n - 1) * 4 * TPQ, duration_ticks=4 * TPQ)
            for n in range(1, 81)
        ]
        evidence = dict(
            bars=bars,
            performance_sections=[dict(bars=[1, 80], role="voice")],
            rehearsal_marks=[
                dict(bar=n, fifths=2 if n % 8 == 1 else -2) for n in range(1, 80, 4)
            ],
            score_material=dict(version=10, balance=dict(instrumental={})),
        )
        composer = SimpleNamespace(cfg=dict(max_total_tokens=600000))
        reviewer = preliminary_reviewer(composer, evidence)
        self.assertGreater(reviewer.cfg["max_total_tokens"], 0)
        self.assertLess(
            reviewer.cfg["max_total_tokens"], composer.cfg["max_total_tokens"]
        )
        self.assertEqual(composer.cfg["max_total_tokens"], 600000)
        evidence["rehearsal_marks"] = evidence["rehearsal_marks"][:2]
        self.assertIs(preliminary_reviewer(composer, evidence), composer)

    def test_every_midphrase_modulation_gets_an_editable_arrival(self):
        bars = [
            dict(number=i + 1, start_tick=i * 4 * TPQ, duration_ticks=4 * TPQ)
            for i in range(24)
        ]
        e = dict(
            bars=bars,
            rehearsal_marks=[
                dict(bar=i, fifths=k) for i, k in ((1, 0), (9, 2), (13, -2))
            ],
            performance_sections=[
                dict(bars=[1, 4], role="instrumental"),
                dict(bars=[5, 16], role="voice"),
                dict(bars=[17, 24], role="voice"),
            ],
            score_material=dict(
                balance=dict(instrumental={"1": {"reading": "atmospheric texture"}})
            ),
        )
        windows = commissions(e)
        keys = [w for w in windows if w["kind"] == "modulation"]
        self.assertEqual([w["entry"] for w in keys], [9, 13])
        self.assertTrue(
            all(
                {w["entry"] - 1, w["entry"], w["entry"] + 1}.issubset(w["editable"])
                for w in keys
            )
        )
        owned = [b for w in windows for b in w["editable"]]
        self.assertEqual(len(owned), len(set(owned)))
        empty = dict(entry=1, bars=[], arcs=[], rests=[])
        with self.assertRaisesRegex(ValueError, "foreground"):
            check_commission(e, windows[:1], [empty], True)


class ExpressionTests(Base):
    def test_sustained_expression_in_written_score_midi_and_waveform(self):
        import numpy as np
        import mido

        score = self.arrange()
        arcs = [
            {"start": 0, "end": 2 * TPQ, "from": "p", "to": "f"},
            {"start": 2 * TPQ, "end": 3 * TPQ, "from": "f", "to": "mp"},
        ]
        score["expression"] = {"Alto": arcs}
        path = Path(self.work.name)
        xml, sequence = path / "phrasing.musicxml", path / "phrasing.mid"
        musicxml(score, xml, ["Alto"])
        midi(score, sequence, ["Alto"])
        wedges = ET.parse(xml).findall(".//wedge")
        self.assertEqual(
            [v.get("type") for v in wedges], ["crescendo", "stop", "diminuendo", "stop"]
        )
        track = mido.MidiFile(sequence).tracks[1]
        levels = [
            v.value for v in track if v.type == "control_change" and v.control == 11
        ]
        self.assertEqual(levels, [v for _, v in control_points(arcs)])
        reference = path / "reference.mid"
        midi(dict(score, expression={}), reference, ["Alto"])
        self.assertEqual(read_midi(reference), read_midi(sequence))
        score["playback_timing"] = {
            "anchors": [dict(tick=0, seconds=0), dict(tick=4 * TPQ, seconds=2)]
        }
        track = np.ones((2000, 2), np.float32)
        apply_gain(track, score, "Alto", 0, 1000)
        self.assertAlmostEqual(track[0, 0], LEVELS["p"] / LEVELS["mf"], places=5)
        self.assertAlmostEqual(track[1000, 0], LEVELS["f"] / LEVELS["mf"], places=5)
        self.assertLess(track[1500, 0], track[1250, 0])
        excerpt = np.ones((500, 2), np.float32)
        apply_gain(excerpt, score, "Alto", 0.65, 1000)
        np.testing.assert_allclose(track[650:1150], excerpt)
