"""Decode a harmonic path on the performance clock before casting any singer."""

from bisect import bisect_right
from collections import Counter

import numpy as np

from .music import NAMES, QUALITIES, TPQ, tick_to_seconds
from .recording_harmony import unit

LETTER = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SCALES = ((0, 2, 4, 5, 7, 9, 11), (0, 2, 3, 5, 7, 8, 10))
KINDS = [(r, q) for r in range(12) for q in ("", "m", "dim", "sus4", "sus2", "5")]
SHARP = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def recognize_chords(path, method):
    from madmom.audio.chroma import DeepChromaProcessor
    from madmom.features.chords import (
        CNNChordFeatureProcessor,
        CRFChordRecognitionProcessor,
        DeepChromaChordRecognitionProcessor,
    )

    features, decode = {
        "chords_cnn": (CNNChordFeatureProcessor, CRFChordRecognitionProcessor),
        "chords_chroma": (DeepChromaProcessor, DeepChromaChordRecognitionProcessor),
    }[method]
    return [[float(a), float(b), str(chord)] for a, b, chord in decode()(features()(str(path)))]


def chord_guides(paths, mix, backend):
    if backend == "spectral":
        return {}
    try:
        return {
            "mixture_cnn": recognize_chords(mix, "chords_cnn"),
            "accompaniment_deep_chroma": recognize_chords(
                paths.get("accompaniment", mix), "chords_chroma"
            ),
        }
    except ImportError:
        if backend == "madmom":
            raise
        return {}


def votes_for(guides, a, b):
    votes = Counter()
    for rows in guides.values():
        for start, stop, label in rows:
            length = min(stop, b) - max(start, a)
            if length <= 0 or label == "N":
                continue
            name, _, quality = label.partition(":")
            root = (LETTER[name[0]] + name.count("#") - name.count("b")) % 12
            votes[root, "m" if quality == "min" else ""] += length / (b - a)
    return votes


def best_path(observations, switch_cost):
    trace = []
    previous = np.asarray(observations[0], dtype=float)
    for observation in observations[1:]:
        transitions = previous[:, None] - switch_cost
        index = transitions.argmax(axis=0)
        trace.append(index)
        previous = transitions[index, np.arange(len(previous))] + observation
    path = [int(previous.argmax())]
    for index in reversed(trace):
        path.append(int(index[path[-1]]))
    return path[::-1]


def local_keys(rows, bar_count):
    """Fit a persistent key to melody, accompaniment and independent chord votes together."""
    profile = np.zeros((bar_count, 12))
    for row in rows:
        profile[row["bar"]] += row["key_profile"] * row["beats"]
    templates = []
    for mode, weights in enumerate(
        (
            [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
            [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
        )
    ):
        for tonic in range(12):
            template = np.roll(weights, tonic)
            template -= template.mean()
            templates.append(template / np.linalg.norm(template))
    # Chord function distinguishes keys sharing most scale tones (e.g. IV versus I).
    affinity = np.zeros((bar_count, 24))
    major = {
        (0, ""): 1.0,
        (7, ""): 0.77,
        (5, ""): 0.72,
        (9, "m"): 0.62,
        (2, "m"): 0.48,
        (4, "m"): 0.36,
    }
    minor = {
        (0, "m"): 1.0,
        (7, ""): 0.72,
        (7, "m"): 0.58,
        (5, "m"): 0.64,
        (8, ""): 0.64,
        (3, ""): 0.55,
        (10, ""): 0.50,
    }
    for r in rows:
        for k in range(24):
            table = minor if k >= 12 else major
            weight = sum(r["votes"].values())
            if weight:
                affinity[r["bar"], k] += (
                    r["beats"]
                    * sum(w * table.get(((p - k) % 12, q), -0.58) for (p, q), w in r["votes"].items())
                    / weight
                )
    covered = np.array([sum(r["beats"] for r in rows if r["bar"] == i) for i in range(bar_count)])
    affinity /= np.maximum(1.0, covered[:, None])
    observations = []
    for i in range(bar_count):
        v = np.sum(profile[max(0, i - 2) : i + 3], axis=0)
        v -= v.mean()
        observations.append(
            np.asarray(templates) @ v / max(1e-9, np.linalg.norm(v))
            + 0.82 * affinity[i]
            + 0.76 * affinity[max(0, i - 3) : i + 4].mean(axis=0)
        )
    return best_path(observations, 1.65 * (1 - np.eye(24)))


def decode(e, guides):
    original = e["harmonies"]
    ends = [h["end_tick"] for h in original]
    notes = [
        n
        for n in e["notes"]
        if n["source"] in ("bass", "piano", "guitar", "other", "accompaniment") or n["role"] == "lead"
    ]
    rows = []
    for bi, bar in enumerate(e["bars"]):
        lo = bar["start_tick"]
        hi = lo + bar["duration_ticks"]
        for t in range(lo, hi, TPQ):
            end = min(hi, t + TPQ)
            a, b = tick_to_seconds(e, t), tick_to_seconds(e, end)
            raw = original[bisect_right(ends, t)]
            chroma = np.asarray(raw["chroma"])
            voices = np.zeros(12)
            bass = np.zeros(12)
            instruments = np.zeros(12)
            for n in notes:
                overlap = min(b, n["end"]) - max(a, n["start"])
                if overlap <= 0 or n["confidence"] < 0.38:
                    continue
                target = voices if n["role"] == "lead" else bass if n["source"] == "bass" else instruments
                target[n["pitch"] % 12] += overlap / (b - a) * n["confidence"] ** 2
            votes = votes_for(guides, a, b)
            voted = np.zeros(12)
            for (root, quality), weight in votes.items():
                for interval, strength in zip(QUALITIES[quality], (1, 0.65, 0.48)):
                    voted[(root + interval) % 12] += weight * strength
            keys = (
                0.50 * unit(chroma) + 0.35 * unit(instruments) + 0.50 * unit(voices) + 0.85 * unit(voted)
            )
            rows.append(
                dict(
                    t=t,
                    end=end,
                    bar=bi,
                    beats=(end - t) / TPQ,
                    raw=raw,
                    chroma=chroma,
                    mid=unit(instruments),
                    bass=bass,
                    votes=votes,
                    key_profile=keys,
                )
            )
    keys = local_keys(rows, len(e["bars"]))
    emissions = []
    for row in rows:
        key = keys[row["bar"]]
        scale = {(key % 12 + d) % 12 for d in SCALES[key // 12]}
        chroma, mid, bass, votes = (row[k] for k in ("chroma", "mid", "bass", "votes"))
        profile = unit(0.70 * chroma + 0.30 * mid)
        bass = bass / max(0.8, bass.sum())
        scores = []
        for root, quality in KINDS:
            intervals = QUALITIES.get(quality, (0, 7))
            pcs = [(root + d) % 12 for d in intervals]
            triad = quality in ("", "m")
            root_support = sum(w for (r, q), w in votes.items() if r == root)
            third_energy = max(profile[(root + i) % 12] for i in (3, 4))
            direct = votes[root, quality] if triad else 0
            score = 1.48 * direct + 0.46 * root_support + 0.78 * bass[root] + 0.70 * profile[root]
            score += 2.0 * sum(profile[p] for p in pcs) / len(pcs) ** 0.43
            score -= 0.37 * sum(p not in scale for p in pcs) + 0.21 * (root not in scale)
            if triad:
                score += 0.20 + 0.65 * profile[pcs[1]]
            elif quality == "5":
                score += 0.36 - 3.5 * third_energy - 0.30 * root_support
            elif quality.startswith("sus"):
                score += 0.02 + 0.75 * profile[pcs[1]] - 1.5 * third_energy
            else:
                score -= 0.22
            scores.append(score * row["beats"])
        emissions.append(scores)
    # A pickup or a single ambiguous frame cannot introduce its own passing chord.
    change = np.array([[0 if p == q else 1.05 if p[0] == q[0] else 1.32 for q in KINDS] for p in KINDS])
    path = best_path(emissions, change)
    segments = []
    for ix, k in enumerate(path):
        if ix == 0 or k != path[ix - 1] or keys[rows[ix]["bar"]] != keys[rows[ix - 1]["bar"]]:
            segments.append([])
        segments[-1].append((ix, k))
    result = []
    marks = {}
    for bi, key in enumerate(keys):
        if bi and key == keys[bi - 1]:
            continue
        major = (key % 12 + (3 if key >= 12 else 0)) % 12
        fifths = min((v for v in range(-7, 8) if 7 * v % 12 == major), key=abs)
        marks[bi + 1] = dict(fifths=fifths, mode="minor" if key >= 12 else "major")
    for segment in segments:
        chunk = [rows[i] for i, _ in segment]
        root, quality = KINDS[segment[0][1]]
        key = keys[chunk[0]["bar"]]
        thirds = [(root + 3) % 12, (root + 4) % 12]
        # Neural major/minor models always supply a third. Leave an exposed open sonority
        # open when neither the sustained instrument notes nor spectrum supports that third.
        spec = np.average([r["chroma"] for r in chunk], axis=0, weights=[r["beats"] for r in chunk])
        mid = np.mean([r["mid"] for r in chunk], axis=0)
        third_missing = max(mid[thirds]) < 0.055 and max(spec[thirds]) < 0.48 * max(
            spec[root], spec[(root + 7) % 12]
        )
        root_votes = sum(sum(w for (r, q), w in row["votes"].items() if r == root) for row in chunk)
        agreement = sum(row["votes"][root, quality] for row in chunk) / max(1, len(guides) * len(chunk))
        upper = np.array([0.65 * spec[(root + d) % 12] + 0.35 * mid[(root + d) % 12] for d in (2, 5)])
        if quality in ("", "m") and third_missing:
            if max(upper) > 0.15 and max(upper) > 2.1 * max(mid[thirds]) and root_votes:
                quality = ("sus2", "sus4")[int(upper.argmax())]
            elif agreement < 0.72:
                quality = "5"
        if quality in ("", "m", "sus4"):
            extensions = Counter()
            for row in chunk:
                winner = row["raw"]["candidates"][0]
                if winner["root"] == root:
                    extensions[winner["quality"]] += row["beats"]
            ext, weight = extensions.most_common(1)[0] if extensions else (quality, 0)
            base = set(QUALITIES[quality])
            extra = set(QUALITIES.get(ext, ())) - base
            if (
                base < set(QUALITIES.get(ext, ()))
                and len(extra) == 1
                and weight >= 0.66 * sum(r["beats"] for r in chunk)
            ):
                pc = (root + next(iter(extra))) % 12
                if spec[pc] > 0.09 and mid[pc] > 0.08:
                    quality = ext
        pcs = [(root + d) % 12 for d in QUALITIES.get(quality, (0, 7))]
        candidates_bass = np.sum([r["bass"] * r["beats"] for r in chunk], axis=0)
        foot = int(candidates_bass.argmax())
        if foot not in pcs or candidates_bass[foot] < max(
            0.42 * sum(r["beats"] for r in chunk), 1.65 * candidates_bass[root]
        ):
            foot = root
        names = SHARP if marks[max(b for b in marks if b <= chunk[0]["bar"] + 1)]["fifths"] > 0 else NAMES
        symbol = names[root] + quality + ("/" + names[foot] if foot != root else "")
        choice = dict(
            root=root,
            quality=quality,
            pcs=pcs,
            bass_pc=foot,
            symbol=symbol,
            required_pcs=[p for p in pcs if (p - root) % 12 not in (0, 7)],
        )
        result.append(
            dict(
                id=f"h:{chunk[0]['t']}",
                start_tick=chunk[0]["t"],
                end_tick=chunk[-1]["end"],
                locked=False,
                confidence="provisional",
                candidates=[choice],
                chroma=np.round(spec, 4).tolist(),
                basis="sequence of recording frames, bass, sung melody and local key",
                guide_agreement_coverage=round(
                    float(
                        np.mean(
                            [
                                min(
                                    1,
                                    sum(v for (p, q), v in r["votes"].items() if p == root)
                                    / max(1, len(guides)),
                                )
                                for r in chunk
                            ]
                        )
                    ),
                    3,
                ),
            )
        )
    return result, marks
