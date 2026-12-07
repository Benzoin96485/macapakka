"""Small references independent of any release recording."""

import unittest

try:
    import numpy as np
    from vibacappella.ensemble_harmony import decode
    from vibacappella.ensemble_phrases import lower_ostinato, select_motif
except ImportError:
    np = None
from vibacappella.ensemble_score import realize_ensemble
from vibacappella.music import GRID, QUALITIES, TPQ, sound_events
from vibacappella.validate import validate


def example(root, meter, period, progression):
    bars, chart, notes, labels = [], [], [], []
    beat = 0
    for i, (step, quality) in enumerate(progression):
        tick = beat * TPQ
        bars.append(
            dict(
                number=i + 1,
                start_tick=tick,
                duration_ticks=meter * TPQ,
                numerator=meter,
                denominator=4,
                section="Control",
            )
        )
        pc = (root + step) % 12
        pcs = [(pc + d) % 12 for d in QUALITIES[quality]]
        chroma = np.full(12, 0.01)
        chroma[pcs] = [0.55, 0.25, 0.16]
        name = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"][pc]
        chord = dict(
            symbol=name + quality,
            root=pc,
            quality=quality,
            pcs=pcs,
            required_pcs=pcs[1:2],
            bass_pc=pc,
        )
        chart.append(
            dict(
                id=f"h:{tick}",
                start_tick=tick,
                end_tick=tick + meter * TPQ,
                candidates=[chord],
                chroma=(chroma / chroma.sum()).tolist(),
                locked=False,
                confidence="provisional",
            )
        )
        labels.append(
            [
                beat * period,
                (beat + meter) * period,
                name + (":min" if quality == "m" else ":maj"),
            ]
        )
        notes.append(
            dict(
                id=f"b{i}",
                role="candidate",
                instrument="bass",
                source="bass",
                start=beat * period,
                end=(beat + meter) * period,
                pitch=36 + pc,
                confidence=0.95,
            )
        )
        beat += meter
    return dict(
        audio_sha256="fixture",
        notes=notes,
        bars=bars,
        harmonies=chart,
        drums=[],
        timing=dict(anchors=[dict(tick=b * TPQ, seconds=b * period) for b in range(beat + 1)]),
        duration_seconds=beat * period,
    ), labels


def observed(source, pitch, start, end, i, conf=0.89):
    return dict(
        source=source,
        instrument=source,
        role="candidate",
        pitch=pitch,
        start=start,
        end=end,
        id=f"{source}:{i}",
        confidence=conf,
    )


@unittest.skipUnless(np is not None, "audio extras")
class EnsembleTests(unittest.TestCase):
    def test_clear_arpeggio_is_kept_despite_brief_high_partials(self):
        for key, meter, period in [(55, 3, 0.49), (62, 4, 0.68)]:
            e, _ = example(key, meter, period, [(0, "m")] * 3)
            degrees = [0, 3, 7, 5, 3, 0]
            when = [0, 1, 1.5, 2.5, 3.5, 4.5]
            for i, (beat, d) in enumerate(zip(when, degrees)):
                stop = when[i + 1] if i + 1 < len(when) else beat + 1
                e["notes"].append(observed("piano", key + d, beat * period, stop * period, i))
                e["notes"].append(
                    observed(
                        "other",
                        key + d + 24,
                        beat * period,
                        (beat + 0.16) * period,
                        i,
                        0.52,
                    )
                )
            motif = select_motif(e, 0, meter * TPQ * 3)
            self.assertEqual(motif["source"], "piano")
            self.assertEqual(
                [(n["start_tick"], n["pitch"]) for n in motif["material"]],
                [(int(b * TPQ), key + d) for b, d in zip(when, degrees)],
            )
            self.assertEqual(lower_ostinato(e, motif, 0, 3), [])

    def test_pedal_and_repeated_lower_pattern_stay_on_distinct_staves(self):
        e, _ = example(2, 4, 0.62, [(0, "")] * 4)
        e["notes"].append(observed("other", 74, 0, e["duration_seconds"], "pedal"))
        for k in range(8):
            e["notes"].append(
                observed("guitar", [50, 57][k % 2], k * 1.24, k * 1.24 + 0.32, k, [0.89, 0.36][k % 2])
            )
        motif = select_motif(e, 0, 16 * TPQ)
        ost = lower_ostinato(e, motif, 0, 4)
        self.assertEqual([n["pc"] for n in ost], [2, 9] * 4)
        motif["ostinato"] = ost
        e["ensemble_phrasing"] = dict(motifs={"1": motif})
        e["performance_sections"] = [dict(bars=[1, 4], role="instrumental", relative_level=0.6)]
        directions = [
            dict(
                section=1,
                singer="Soprano",
                percussion="rest",
                bass="hold",
                accompaniment="sustain",
                motion="legato",
                voicing="trio",
                development="One sustained voice over the repeating guitar.",
            )
        ]
        score = realize_ensemble(e, directions, "Untitled")
        review = validate(score, e)
        self.assertFalse(review["errors"])
        self.assertFalse(any(w["code"] == "voice_crossing" for w in review["warnings"]))
        self.assertEqual(
            {v["pitch"] % 12 for v in sound_events(score, "Tenor") if v["role"] == "editorial"},
            {2, 9},
        )
        self.assertTrue(all(n["end"] - n["start"] >= 2 * GRID for n in sound_events(score, "Alto")))
        self.assertEqual(
            score["score"],
            realize_ensemble(e, directions, "A different title")["score"],
        )

    def test_a_carrier_doubling_the_bass_still_sounds_the_exposed_fifth(self):
        e, _ = example(7, 3, 0.54, [(0, "")])
        c = e["harmonies"][0]["candidates"][0]
        c.update(symbol="G5", quality="5", pcs=[7, 2], required_pcs=[])
        n = observed("other", 79, 0, e["duration_seconds"], "pedal")
        e["notes"].append(n)
        e["ensemble_phrasing"] = dict(
            motifs={
                "1": dict(
                    source="other",
                    material=[dict(start_tick=0, end_tick=3 * TPQ, pitch=79, source_ids=[n["id"]])],
                )
            }
        )
        e["performance_sections"] = [dict(bars=[1, 1], role="instrumental", relative_level=0.08)]
        plan = [
            dict(
                section=1,
                singer="Soprano",
                voicing="duet",
                motion="legato",
                bass="hold",
                accompaniment="sustain",
                percussion="rest",
                development="Exposed open interval.",
            )
        ]
        s = realize_ensemble(e, plan, "Untitled")
        self.assertEqual(
            {
                n["pitch"] % 12
                for part in ("Soprano", "Alto", "Tenor", "Bass")
                for n in sound_events(s, part)
                if n["start"] == 0
            },
            {7, 2},
        )
        self.assertFalse(validate(s, e)["errors"])

    def test_sequence_retains_borrowed_iv_and_persistent_key_change(self):
        progression = (
            [(0, ""), (5, ""), (7, ""), (0, "")] * 2
            + [(5, "m"), (0, "")]
            + [(2, ""), (7, ""), (9, ""), (2, "")] * 3
        )
        for root, meter, period in ((2, 3, 0.53), (7, 4, 0.69)):
            e, labels = example(root, meter, period, progression)
            chart, keys = decode(e, {"model_a": labels, "model_b": labels})
            for i, (degree, quality) in enumerate(progression):
                t = (i + 0.5) * meter * TPQ
                c = next(h["candidates"][0] for h in chart if h["start_tick"] <= t < h["end_tick"])
                self.assertEqual((c["root"], c["quality"]), ((degree + root) % 12, quality))
            self.assertEqual((7 * keys[1]["fifths"]) % 12, root)
            self.assertEqual((7 * keys[max(keys)]["fifths"]) % 12, (root + 2) % 12)
            self.assertEqual(len(keys), 2)
