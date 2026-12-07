"""Musical contracts for the commissioned phrase score, independent of any song."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from vibacappella.audition import score_excerpt
from vibacappella.composition import FORMAT, briefs, freedom, library, validate_phrase
from vibacappella.export import audit_notation, midi, musicxml, tempo_events
from vibacappella.music import PARTS, TPQ, GRID, playback_seconds, tick_to_seconds, sound_events
from vibacappella.phrase_score import check_window, realize_composition
from vibacappella.storage import digest
from vibacappella.validate import validate


def fixture(meter=4, period=0.55, tonic=0):
    bar_ticks = meter * TPQ
    bars = [
        dict(
            number=i + 1,
            start_tick=i * bar_ticks,
            duration_ticks=bar_ticks,
            numerator=meter,
            denominator=4,
            section="Phrase",
        )
        for i in range(4)
    ]
    times = [0.4]
    for i in range(4 * meter):
        times.append(times[-1] + period * (0.36 if i == meter + 1 else 1.64 if i == meter + 2 else 1.0))
    chord = dict(
        root=tonic,
        quality="",
        symbol="C" if tonic == 0 else "D",
        pcs=[tonic, tonic + 4, tonic + 7],
        bass_pc=tonic,
        required_pcs=[tonic + 4],
    )

    def section(bars, role):
        return dict(
            bars=bars, role=role, drums=False, relative_level=0.4, backing_occupation=0, name=role
        )

    e = dict(
        audio_sha256="independent-test",
        timing={"anchors": [dict(tick=i * TPQ, seconds=t) for i, t in enumerate(times)]},
        bars=bars,
        performance_sections=[
            section([1, 1], "instrumental"),
            section([2, 3], "voice"),
            section([4, 4], "instrumental"),
        ],
        notes=[],
        drums=[],
        ensemble_phrasing={"motifs": {}},
        rehearsal_marks=[dict(bar=1, fifths=0 if not tonic else 2, mode="major")],
        duration_seconds=times[-1],
        harmonies=[
            dict(
                id=str(i),
                start_tick=i * bar_ticks,
                end_tick=(i + 1) * bar_ticks,
                candidates=[chord],
                locked=True,
                confidence="high",
            )
            for i in range(4)
        ],
    )
    e["notes"] = [
        dict(
            id="voice",
            source="lead",
            instrument="vocals",
            role="lead",
            start=times[meter],
            end=times[meter + 2],
            pitch=64 + tonic,
            confidence=0.95,
        )
    ]
    themes = [
        dict(name="call", notes=f"1:4 3:4 5:{meter * 4 - 8}"),
        dict(name="answer", notes=f"r:8 5:{meter * 4 - 8}"),
    ]
    scenes = [
        dict(section=i + 1, mode=m, pace=pa, character="phrase")
        for i, (m, pa) in enumerate([("free", "gather"), ("anchored", "steady"), ("free", "linger")])
    ]
    phrases = []
    for i in range(3):
        tracks = {p: ["rest"] for p in ("Soprano", "Alto", "Tenor", "Bass", "VP")}
        if i == 0:
            tracks["Alto"] = ["call"]
        elif i == 1:
            tracks.update(Alto=["echo(answer)", "pad"], Tenor=["pad"], Bass=["pad"])
        phrases.append(dict(section=i + 1, dynamic="mf", tracks=tracks, motifs=[]))
    return e, dict(format=FORMAT, form=dict(themes=themes, scenes=scenes), phrases=phrases)


class PhraseScore(unittest.TestCase):
    def test_attacks_in_the_second_half_of_an_analysis_cell_keep_their_source(self):
        for meter, period, tonic in ((3, 0.42, 2), (4, 0.71, 0)):
            with self.subTest(meter=meter):
                e, plan = fixture(meter, period, tonic)
                # A short pickup and an independent sustained note enter at different sub-beat positions.
                material = []
                for i, (start, end, heard, pitch) in enumerate((
                    (0, 2 * GRID, 0.20 * GRID, 64 + tonic),
                    (2 * GRID, 4 * GRID, 3.45 * GRID, 62 + tonic),
                    (4 * GRID, 8 * GRID, 5.85 * GRID, 65 + tonic),
                )):
                    key = f"keyboard-{i}"
                    e["notes"].append(dict(id=key, source="piano", role="piano", instrument="piano",
                                           start=tick_to_seconds(e, heard), end=tick_to_seconds(e, end),
                                           pitch=pitch, confidence=0.9))
                    material.append(dict(start_tick=start, end_tick=end, pitch=pitch, source_ids=[key]))
                e["ensemble_phrasing"]["motifs"]["1"] = dict(source="piano", material=material)
                plan["phrases"][0]["tracks"]["Alto"] = ["quote"]
                before = digest(e)
                score = realize_composition(e, plan, "source-aligned quotations")
                self.assertFalse(validate(score, e)["errors"])
                self.assertEqual(digest(e), before)
                notes = [n for n in sound_events(score, "Alto") if n["role"] == "piano"]
                self.assertEqual([n["start"] for n in notes], [0, 3 * GRID, 6 * GRID])
                self.assertEqual([n["source_ids"] for n in notes], [n["source_ids"] for n in material])
                self.assertEqual([n["pitch"] % 12 for n in notes], [n["pitch"] % 12 for n in material])

    def test_meter_transposition_protection_and_independent_rehearsal_time(self):
        for meter, period, root in [(3, 0.72, 2), (4, 0.55, 0)]:
            with self.subTest(meter=meter):
                e, plan = fixture(meter, period, root)
                snapshot = digest(e)
                s = realize_composition(e, plan, "unrelated recording")
                self.assertEqual(digest(e), snapshot)
                self.assertEqual(digest(s), digest(realize_composition(e, plan, s["title"])))
                self.assertEqual(s["timing"], e["timing"])
                lead = sound_events(s, "Lead")
                self.assertEqual(
                    [(n["start"], n["pitch"], n["source_ids"]) for n in lead],
                    [(meter * TPQ, 64 + root, ["voice"])],
                )
                self.assertEqual(
                    [n["pitch"] % 12 for n in sound_events(s, "Alto") if n["start"] < meter * TPQ],
                    [root, root + 4, root + 7],
                )
                self.assertTrue(
                    all(n["end"] <= 3 * meter * TPQ for p in PARTS for n in sound_events(s, p))
                )
                self.assertFalse(validate(s, e)["errors"])
                self.assertEqual(freedom(e), [True, False, True])
                self.assertNotEqual(tick_to_seconds(s, meter * TPQ), playback_seconds(s, meter * TPQ))
                rates = [
                    round(60_000_000 / us)
                    for t, us in tempo_events(s)
                    if meter * TPQ <= t < 3 * meter * TPQ
                ]
                self.assertEqual(len(set(rates)), 1)
                clip = score_excerpt(s, 2, 3)
                self.assertAlmostEqual(
                    playback_seconds(clip, 2 * meter * TPQ),
                    playback_seconds(s, 3 * meter * TPQ) - playback_seconds(s, meter * TPQ),
                )
                with TemporaryDirectory() as d:
                    xml, mid = Path(d) / "score.musicxml", Path(d) / "score.mid"
                    musicxml(s, xml)
                    midi(s, mid)
                    self.assertEqual(audit_notation(s, xml, mid), [])
                    self.assertIn("Poco accel.", xml.read_text())

    def test_expressive_pitch_and_rhythm_really_change_what_sounds(self):
        e, plan = fixture()
        row = plan["phrases"][0]
        row["motifs"] = [dict(name="sigh", notes="G4:6 F#4:2 G4:8")]
        row["tracks"]["Soprano"] = ["sigh"]
        row["tracks"]["Alto"] = ["rest"]
        s = realize_composition(e, plan, "control")
        self.assertEqual(
            [(n["pitch"], (n["end"] - n["start"]) // GRID) for n in sound_events(s, "Soprano")],
            [(67, 6), (66, 2), (67, 8)],
        )
        row["tracks"]["Soprano"] = ["rev(sigh)"]
        alt = realize_composition(e, plan, "control")
        self.assertEqual([n["start"] // GRID for n in sound_events(alt, "Soprano")], [0, 8, 10])
        self.assertEqual(sound_events(s, "Lead"), sound_events(alt, "Lead"))
        row["tracks"]["Alto"] = ["sigh"]
        with self.assertRaisesRegex(ValueError, "crossing|incompatible"):
            check_window(
                e,
                [plan["form"]["scenes"][0]],
                [{k: v for k, v in row.items() if k != "motifs"}],
                [],
                row["motifs"],
            )

    def test_protected_foreground_and_invalid_meter_fail_before_publication(self):
        e, plan = fixture()
        e["performance_sections"][0]["role"] = "effects"
        e["notes"].append(
            dict(
                id="flute",
                source="other",
                role="candidate",
                instrument="flute",
                instrument_confidence=0.95,
                confidence=0.92,
                start=tick_to_seconds(e, 0),
                end=tick_to_seconds(e, TPQ),
                pitch=72,
            )
        )
        self.assertFalse(freedom(e)[0])
        with self.assertRaisesRegex(ValueError, "permissions"):
            realize_composition(e, plan, "flute control")
        prog = plan["phrases"][0]
        with self.assertRaisesRegex(ValueError, "must total"):
            validate_phrase(
                prog, briefs(e)[0], plan["form"]["scenes"][0], library([dict(name="call", notes="s2:4")])
            )
        e["performance_sections"][1]["role"] = "effects"
        self.assertFalse(freedom(e)[1])
        e["notes"].clear()
        self.assertTrue(freedom(e)[1])


if __name__ == "__main__":
    unittest.main()
