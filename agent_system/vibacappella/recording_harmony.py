"""Estimate harmony from overlapping accompaniment views and the measured bass."""

from itertools import pairwise

import numpy as np

from .music import NAMES, QUALITIES, TPQ, tick_to_seconds


def unit(x):
    return x / max(1e-9, x.sum())


def pitch_classes(view, bottom, top):
    notes = np.arange(len(view)) + 24
    keep = (notes >= bottom) & (notes <= top)
    return np.bincount(notes[keep] % 12, weights=view[keep], minlength=12)


def spectra(path):
    import librosa

    y, sr = librosa.load(path, sr=11025, mono=True)
    if len(y) < 2048:
        y = np.pad(y, (0, 2048 - len(y)))
    mag = np.abs(
        librosa.cqt(y, sr=sr, fmin=librosa.midi_to_hz(24), n_bins=74, hop_length=256)
    )
    cleaned = mag.copy()
    for interval, strength in ((12, 0.58), (19, 0.28), (24, 0.13)):
        cleaned[interval:] -= strength * mag[:-interval]
    return np.maximum(0.08 * mag, cleaned) ** 1.25


def chord_chart(e, paths, mix):
    all_views = {
        s: spectra(paths[s]) for s in ("piano", "guitar", "other", "bass") if s in paths
    }
    independent = spectra(paths.get("accompaniment", mix))
    voices = [(n["start"], n["end"]) for n in e["notes"] if n["role"] == "lead"]
    templates, kinds = [], []
    for root in range(12):
        for quality, intervals in QUALITIES.items():
            vec = np.zeros(12)
            pcs = [(root + d) % 12 for d in intervals]
            vec[pcs] = 0.86
            if len(intervals) > 3:
                vec[pcs[-1]] = 0.56
            vec[root] = 1.0
            if 7 in intervals:
                vec[(root + 7) % 12] = 0.74
            templates.append(vec)
            kinds.append((root, quality, pcs))
    templates = np.asarray(templates)
    normalized = templates / np.linalg.norm(templates, axis=1)[:, None]
    roots = np.array([v[0] for v in kinds])
    cost = np.array(
        [
            0.135 * (len(v[2]) > 3)
            + 0.055 * (v[1] in ("aug", "dim", "m7b5"))
            + 0.035 * ("sus" in v[1])
            for v in kinds
        ]
    )

    def observe(lo, hi):
        a, b = [tick_to_seconds(e, x) for x in (lo, hi)]
        x = max(0, int((a + min(0.04, (b - a) / 6)) * 11025 / 256))
        y = max(x + 1, int((b - min(0.025, (b - a) / 8)) * 11025 / 256))
        chroma = np.zeros(12)
        low = np.zeros(12)
        bass = np.zeros(12)
        for source, data in all_views.items():
            view = data[:, min(x, data.shape[1] - 1) : max(x + 1, y)].mean(axis=1)
            if source == "bass":
                bass = pitch_classes(view, 24, 60)
            else:
                chroma += pitch_classes(view, 42, 96)
                low += pitch_classes(view, 28, 57)
        block = independent[:, min(x, independent.shape[1] - 1) : y]
        middle = block.mean(axis=1)
        attack = block[:, : max(1, round(block.shape[1] * 0.32))].mean(axis=1)
        wide = pitch_classes(0.68 * middle + 0.32 * attack, 40, 96)
        singing = any(start < b and stop > a for start, stop in voices)
        weight = 0.63 if "accompaniment" in paths or not singing else 0.22
        if chroma.sum() > 1e-8:
            chroma = (1 - weight) * unit(chroma + 0.10 * bass) + weight * unit(wide)
        else:
            chroma = unit(wide)
        low += pitch_classes(middle, 28, 57)
        bass_weight = bass.sum() / (bass.sum() + low.sum() + 1e-8)
        return unit(chroma), unit((0.8 + 0.8 * bass_weight) * bass + 0.72 * low)

    def rank(observations):
        c = unit(np.mean([v[0] for v in observations], axis=0))
        bass = unit(np.mean([v[1] for v in observations], axis=0))
        scores = (
            0.82 * normalized @ (c / max(1e-8, np.linalg.norm(c)))
            + 0.46 * ((templates > 0) @ c)
            + 0.44 * bass[roots]
            - cost
        )
        for i, (root, q, pcs) in enumerate(kinds):
            if len(pcs) > 3:
                color = (
                    root + next(d for d in (10, 11, 9, 2) if d in QUALITIES[q])
                ) % 12
                scores[i] -= 0.75 * max(0.0, 0.12 - c[color])
                sustained = np.mean(
                    [v[0][color] > 0.45 * v[0].max() for v in observations]
                )
                scores[i] -= 0.11 * max(0.0, 0.64 - sustained)
            if q in ("sus2", "sus4", "7sus4"):
                third = c[(root + 3) % 12] + c[(root + 4) % 12]
                suspension = c[(root + (2 if q == "sus2" else 5)) % 12]
                scores[i] -= 0.45 * max(0.0, third - 0.52 * suspension)
        choices = []
        for i in np.argsort(scores)[-5:][::-1]:
            root, q, pcs = kinds[i]
            heard = int(bass.argmax())
            foot = (
                heard
                if heard in pcs and bass[heard] > max(0.31, 1.55 * bass[root])
                else root
            )
            choices.append(
                dict(
                    root=root,
                    quality=q,
                    pcs=pcs,
                    required_pcs=[
                        (root + d) % 12 for d in QUALITIES[q] if d not in (0, 7)
                    ],
                    bass_pc=foot,
                    symbol=NAMES[root]
                    + q
                    + ("/" + NAMES[foot] if foot != root else ""),
                    score=round(float(scores[i]), 4),
                )
            )
        return choices, c

    result = []
    for bar in e["bars"]:
        a = bar["start_tick"]
        z = a + bar["duration_ticks"]
        ticks = list(range(a, z, TPQ)) + [z]
        obs = [observe(x, y) for x, y in pairwise(ticks)]
        whole, c = rank(obs)
        # A second chord has to earn its change from both chroma and bass.
        best_gain = 0.065
        spans = [(a, z, whole, c)]
        for cut in range(1, len(obs)):
            left, lc = rank(obs[:cut])
            right, rc = rank(obs[cut:])
            if left[0]["symbol"] == right[0]["symbol"]:
                continue
            diff = np.abs(lc - rc).sum()
            gain = (
                cut * left[0]["score"] + (len(obs) - cut) * right[0]["score"]
            ) / len(obs) - whole[0]["score"]
            gain += (
                0.045 * min(1.0, diff)
                if left[0]["bass_pc"] != right[0]["bass_pc"]
                else 0.0
            )
            if gain > best_gain and diff > 0.25:
                best_gain = gain
                spans = [(a, ticks[cut], left, lc), (ticks[cut], z, right, rc)]
        for x, y, candidates, c in spans:
            result.append(
                dict(
                    id=f"h:{x}",
                    start_tick=x,
                    end_tick=y,
                    locked=False,
                    confidence="provisional",
                    candidates=candidates,
                    chroma=np.round(c, 4).tolist(),
                    basis="accompaniment spectra and low-register activity",
                )
            )
    # A short melodic anacrusis rarely establishes its own bass or full chord.
    # Retain an independently articulated pickup bass when the stem actually supports it.
    if len(result) > 1 and e["bars"][0]["duration_ticks"] < TPQ:
        split = e["bars"][0]["duration_ticks"]
        end = tick_to_seconds(e, split)
        bass_attack = any(
            n["source"] == "bass"
            and n["start"] < end
            and n["confidence"] >= 0.6
            and n["end"] - n["start"] > 0.15
            for n in e["notes"]
        )
        if not bass_attack:
            result[1]["start_tick"] = 0
            result[1]["id"] = "h:0"
            result.pop(0)
    return result


def tonal_regions(e):
    """Persistent local keys for spelling and rehearsal, independent of chord selection."""
    bars = e["bars"]
    harmonies = e["harmonies"]
    profile = []
    for bar in bars:
        a = bar["start_tick"]
        b = a + bar["duration_ticks"]
        v = sum(
            (
                np.array(h["chroma"])
                * max(0, min(b, h["end_tick"]) - max(a, h["start_tick"]))
                for h in harmonies
                if a < h["end_tick"] and b > h["start_tick"]
            ),
            np.zeros(12),
        )
        profile.append(unit(v))
    models = []
    keys = []
    for mode, template in (
        (
            "major",
            [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
        ),
        (
            "minor",
            [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
        ),
    ):
        for root in range(12):
            v = np.roll(template, root)
            v = v - v.mean()
            models.append(v / np.linalg.norm(v))
            major = (root + 3) % 12 if mode == "minor" else root
            fifths = min((k for k in range(-7, 8) if 7 * k % 12 == major), key=abs)
            keys.append((fifths, mode))
    obs = []
    for i in range(len(profile)):
        v = np.mean(profile[max(0, i - 3) : i + 4], axis=0)
        v -= v.mean()
        obs.append(np.array(models) @ (v / max(np.linalg.norm(v), 1e-8)))
    prev = obs[0]
    links = []
    n = len(keys)
    for row in obs[1:]:
        fees = prev[:, None] - 2.2 * (1 - np.eye(n))
        ix = fees.argmax(axis=0)
        links.append(ix)
        prev = fees[ix, np.arange(n)] + row
    route = [int(prev.argmax())]
    for ix in reversed(links):
        route.append(int(ix[route[-1]]))
    route.reverse()
    return {
        i + 1: dict(fifths=keys[k][0], mode=keys[k][1])
        for i, k in enumerate(route)
        if i == 0 or k != route[i - 1]
    }
