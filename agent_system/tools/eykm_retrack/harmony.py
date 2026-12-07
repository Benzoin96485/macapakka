"""Rank chords from independent accompaniment views and attack-locked bass notes."""

from collections import Counter
import numpy as np
from features import PARENT, WORK
from timing import PICKUP, BODY, seconds
from vibacappella.music import NAMES, QUALITIES, TPQ
from vibacappella.storage import read_json


def unit(array):
    return array / max(1.0e-9, array.sum())


def fold(mag, low, high):
    midi = np.arange(len(mag)) + 24
    stripped = mag.copy()
    stripped[12:] -= 0.55 * mag[:-12]
    stripped[19:] -= 0.30 * mag[:-19]
    stripped[24:] -= 0.14 * mag[:-24]
    mag = np.maximum(0.16 * mag, stripped)
    mask = (midi >= low) & (midi <= high)
    return unit(np.bincount(midi[mask] % 12, weights=mag[mask] ** 1.24, minlength=12))


def chart(timing, bars, raw):
    spectra = dict(np.load(PARENT / "work/harmonic-spectra.npz"))
    spectra.update(dict(np.load(WORK / "chord-views.npz")))
    qt = np.arange(spectra["bass"].shape[1]) * 256 / 11025
    profile = np.load(PARENT / "work/profiles.npz")
    t = profile["sec"]
    notes = raw["notes"]
    observations = {}
    for stem in ("bass", "piano", "other", "guitar"):
        ns = [n for n in notes if n["source"] == stem]
        observations[stem] = [np.array([n[k] for n in ns]) for k in ("start", "end", "pitch", "confidence")]
    old = read_json(PARENT / "score.json")
    oldtimes = np.array(
        [
            np.interp(
                h["start_tick"],
                [v["tick"] for v in old["timing"]["anchors"]],
                [v["seconds"] for v in old["timing"]["anchors"]],
            )
            for h in old["harmonies"]
        ]
    )
    prev_root = [h["candidates"][h["selected"]]["root"] for h in old["harmonies"]]

    def capture(start, stop):
        x, y = seconds(timing, [start, stop])
        a, b = np.searchsorted(qt, [x + 0.025, y - 0.008])
        si, ei = np.searchsorted(t, [x, y])
        b = max(b, a + 1)
        mix = max(0.0001, np.percentile(profile["mix_rms"][si:ei], 68))
        sources = {}
        strengths = {}
        for name in ("accompaniment", "bass", "other", "piano", "guitar"):
            val = np.mean(spectra[name][:, a:b], axis=1)
            if name == "accompaniment":
                sources[name] = fold(val, 40, 84)
                continue
            rms = np.percentile(profile[name + "_rms"][si:ei], 68)
            strengths[name] = float(
                np.clip((rms / max(0.001, mix) - 0.022) / 0.13, 0, 1) * np.clip(rms / 0.002, 0, 1)
            )
            a0, b0, ps, cc = observations[name]
            d = np.maximum(0, np.minimum(b0, y) - np.maximum(a0, x))
            lo, hi = (28, 58) if name == "bass" else (41, 84)
            idx = (d > 0) & (ps >= lo) & (ps <= hi)
            counts = np.bincount(ps[idx] % 12, weights=d[idx] * cc[idx] ** 1.5, minlength=12)
            sources[name] = (
                unit(0.65 * fold(val, lo, hi) + 0.35 * unit(counts)) if counts.sum() else fold(val, lo, hi)
            )
        weights = {
            "accompaniment": 0.87,
            "piano": 1.05 * strengths["piano"],
            "guitar": 0.40 * strengths["guitar"],
            "other": 0.44 * strengths["other"],
        }
        c = unit(sum(v * sources[n] for n, v in weights.items()))
        pitched = unit(sum(weights[n] * sources[n] for n in ("piano", "guitar", "other")))
        bass_main = fold(np.mean(spectra["accompaniment"][:, a:b], axis=1), 31, 53)
        bass = unit(
            0.88 * strengths["bass"] * sources["bass"] + (0.97 - 0.72 * strengths["bass"]) * bass_main
        )
        root = prev_root[max(0, np.searchsorted(oldtimes, (x + y) / 2) - 1)]
        return dict(
            c=c,
            other=pitched,
            piano=sources["piano"],
            bass=bass,
            root=root,
            piano_reliability=strengths["piano"],
            bass_reliability=strengths["bass"],
        )

    def find(notes):
        c = unit(np.mean([r["c"] for r in notes], axis=0))
        bass = unit(np.mean([r["bass"] for r in notes], axis=0))
        other = unit(np.mean([r["other"] for r in notes], axis=0))
        profile = np.array([r["c"] for r in notes])
        prior = Counter(r["root"] for r in notes)
        bass_pc = int(np.argmax(bass))
        opts = []
        for root in range(12):
            for quality, ints in QUALITIES.items():
                pcs = sorted((root + j) % 12 for j in ints)
                template = np.zeros(12)
                for j in ints:
                    template[(root + j) % 12] = {
                        0: 1.0,
                        7: 0.76,
                        3: 0.84,
                        4: 0.84,
                        5: 0.82,
                        2: 0.75,
                        6: 0.6,
                        8: 0.61,
                        9: 0.50,
                        10: 0.57,
                        11: 0.48,
                    }[j]
                priority = (
                    0.29 * bass[root] + 0.055 * sum(bass[k] for k in pcs) + 0.10 * prior[root] / len(notes)
                )
                fit = (
                    0.72 * np.dot(c, template) / max(1e-9, np.linalg.norm(c) * np.linalg.norm(template))
                    + 0.54 * sum(c[k] for k in pcs)
                    + priority
                )
                if len(ints) == 4:
                    color = next(j for j in (11, 10, 9, 2) if j in ints)
                    pc = (root + color) % 12
                    persistence = np.mean(profile[:, pc] > 0.46 * profile.max(axis=1))
                    evidence = min(c[pc], other[pc]) if other.sum() else c[pc]
                    # An extension must persist beyond a single piano attack, leakage or a passing sung pitch.
                    fit -= 0.128 + 0.85 * max(0, 0.115 - evidence) + 0.095 * max(0, 0.55 - persistence)
                if quality in ("aug", "dim", "m7b5"):
                    fit -= 0.077
                if quality in ("sus2", "sus4", "7sus4"):
                    fit -= 0.032
                    resolving = c[(root + 3) % 12] + c[(root + 4) % 12]
                    fit -= 0.35 * max(0, resolving - c[(root + (2 if quality == "sus2" else 5)) % 12])
                chosenbass = (
                    bass_pc
                    if bass_pc != root and bass[bass_pc] > 0.44 and bass[bass_pc] > bass[root] * 1.75
                    else root
                )
                if chosenbass not in pcs and (
                    bass[chosenbass] < 0.65 or np.mean([n["bass_reliability"] for n in notes]) < 0.66
                ):
                    chosenbass = root
                opts.append(
                    dict(
                        root=root,
                        quality=quality,
                        symbol=NAMES[root]
                        + quality
                        + ("/" + NAMES[chosenbass] if chosenbass != root else ""),
                        pcs=pcs,
                        required_pcs=[int((root + j) % 12) for j in ints if j not in (0, 7)],
                        bass_pc=chosenbass,
                        score=round(float(fit), 5),
                    )
                )
        return sorted(opts, key=lambda c: -c["score"])[:4], c

    rows = []

    def add(start, stop, choices, c, basis):
        rows.append(
            dict(
                id="h:" + str(start),
                start_tick=start,
                end_tick=stop,
                locked=False,
                confidence="provisional",
                candidates=choices,
                chroma=[round(float(q), 4) for q in c],
                basis=basis,
            )
        )

    # Each observed opening bass and top line defines a whole gesture. The anacrusis belongs to its first harmony.
    opening = [(0, "m"), (7, "m"), (8, ""), (3, ""), (5, "m"), (10, ""), (8, ""), (7, "")]
    for idx, (root, quality) in enumerate(opening):
        st = 0 if idx == 0 else PICKUP + 3 * idx * TPQ
        en = PICKUP + 3 * (idx + 1) * TPQ
        pcs = [(root + k) % 12 for k in QUALITIES[quality]]
        selected = dict(
            root=root,
            quality=quality,
            symbol=NAMES[root] + quality,
            pcs=pcs,
            required_pcs=[pcs[1]],
            bass_pc=root,
            score=1.0,
        )
        add(
            st,
            en,
            [selected],
            np.isin(np.arange(12), pcs) / 3,
            "Exposed opening keyboard, rolled chord before metrically accented melody; see source beats",
        )
    for bar in bars:
        st = bar["start_tick"]
        d = bar["duration_ticks"]
        if st < BODY:
            continue
        cells = [capture(st + j * TPQ // 2, st + (j + 1) * TPQ // 2) for j in range(6)]
        whole, c = find(cells)
        best = (whole[0]["score"], [(st, st + d, whole, c)])
        for split in (2, 3, 4):
            l, lc = find(cells[:split])
            r, rc = find(cells[split:])
            if l[0]["symbol"] == r[0]["symbol"]:
                continue
            # Require a harmonic change large enough to justify rearticulating backing parts.
            contrast = np.linalg.norm(lc - rc)
            cost = 0.058 if l[0]["root"] != r[0]["root"] else 0.083
            strength = (split * l[0]["score"] + (6 - split) * r[0]["score"]) / 6 - cost + 0.06 * contrast
            if strength > best[0]:
                best = (
                    strength,
                    [(st, st + split * TPQ // 2, l, lc), (st + split * TPQ // 2, st + d, r, rc)],
                )
        for a, b, opts, pc in best[1]:
            add(
                a,
                b,
                opts,
                pc,
                "Spectral fundamentals and sustained stem pitches; optional harmonic change on a measured beat or half beat",
            )
    return rows
