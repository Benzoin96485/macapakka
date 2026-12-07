"""Compare note attacks, supported sound time, and rhythm against independent references."""

from collections import Counter
import numpy as np
from scipy.optimize import linear_sum_assignment
from features import RUN, PARENT, WORK
from timing import PICKUP, TPQ, seconds, OPENING_NOTES
from vibacappella.storage import read_json, write_json, digest
from vibacappella.music import sound_events


def events(score, parts):
    line = []
    for part in parts:
        for n in sound_events(score, part):
            a, b = seconds(score["timing"], [n["start"], n["end"]])
            line.append((a, b, n["pitch"], part, n))
    return sorted(line, key=lambda r: r[0])


def comparable(reference, score, part, windows, transpose):
    rows = events(score, [part])
    line = [(a, b, p + transpose) for a, b, p, _, _ in rows if any(lo <= a < hi for lo, hi in windows)]
    truth = [
        (n["start"], n["end"], n.get("source_pitch", n["pitch"]) if part == "Whistle" else n["pitch"])
        for n in reference
    ]

    def align(class_only):
        pred = np.array(line)
        target = np.array(truth)
        delay = np.abs(target[:, 0, None] - pred[:, 0])
        pd = target[:, 2, None] - pred[:, 2]
        correct = (pd % 12 == 0) if class_only else (pd == 0)
        eligible = correct & (delay <= 0.095)
        cost = np.where(eligible, delay, 1.0e4)
        a, b = linear_sum_assignment(cost)
        matched = int(eligible[a, b].sum())
        return dict(
            matched=matched,
            recall=matched / len(truth),
            precision=matched / len(line),
            f1=2 * matched / (len(truth) + len(line)),
        )

    t = np.arange(0.005, 299.1, 0.01)

    def grid(r):
        arr = np.full(len(t), -1)
        for a, b, p in r:
            arr[np.searchsorted(t, a) : np.searchsorted(t, b)] = p
        return arr

    x, y = grid(line), grid(truth)
    present = y >= 0
    both = (x >= 0) & present
    return dict(
        reference_attacks=len(truth),
        scored_attacks=len(line),
        onset_tolerance_seconds=0.095,
        exact_attacks=align(False),
        octave_independent_attacks=align(True),
        coverage=float(both.sum() / present.sum()),
        correct_pitch_time_of_reference=float(np.mean(x[present] == y[present])),
        correct_class_time_of_reference=float(
            np.mean((x[present] >= 0) & (x[present] % 12 == y[present] % 12))
        ),
    )


def chord_agreement(document, reference):
    """Compare content over time; the archived project chart is an unverified second reading."""
    import re

    sample = np.arange(20.005, 265.0, 0.01)

    def labels(s):
        t = []
        codes = []
        for h in s["harmonies"]:
            c = h["candidates"][h["selected"]]
            letter, sign = re.match(r"^([A-G])([#b]?)", c["symbol"]).groups()
            root = (dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)[letter] + {"": 0, "#": 1, "b": -1}[sign]) % 12
            t.append(seconds(s["timing"], h["start_tick"]))
            codes.append((root, c["bass_pc"], sum(1 << pc for pc in set(c["pcs"]))))
        return np.array(codes)[np.clip(np.searchsorted(t, sample, side="right") - 1, 0, len(codes) - 1)]

    equal = labels(document) == labels(reference)
    return dict(
        source_seconds=[20, 265],
        root=float(equal[:, 0].mean()),
        bass=float(equal[:, 1].mean()),
        pitch_set=float(equal[:, 2].mean()),
        pitch_set_and_bass=float(equal[:, 1:].all(axis=1).mean()),
    )


def compare():
    reference = read_json(PARENT.parent / "eykm-prime-full-phrases-01/evidence.json")
    previous = read_json(PARENT / "score.json")
    current = read_json(RUN / "score.json")
    assert digest(current) == read_json(RUN / "frozen.json")["score_digest"]
    h = reference["provenance"]["full_phrase_reference"]
    bars = reference["bars"]
    clock = reference["timing"]
    windows = [
        tuple(
            seconds(
                clock, [bars[a - 1]["start_tick"], bars[b - 1]["start_tick"] + bars[b - 1]["duration_ticks"]]
            )
        )
        for a, b in h["human_solo_ranges"]
    ]
    solo = [n for n in reference["notes"] if n.get("attribution") == "aligned_user_solo_staff"]
    flute = [
        n
        for n in reference["notes"]
        if n.get("attribution") == "recording_contour_transcription" and n["role"] == "flute"
    ]
    d = {}
    for key, score, octave in [("before", previous, 0), ("after", current, 12)]:
        d[key] = {
            "human_solo": comparable(solo, score, "Lead", windows, 0),
            "archived_flute_transcription": comparable(flute, score, "Whistle", [(66, 91)], octave),
        }
        d[key]["archived_harmony_chart"] = chord_agreement(
            score, read_json(PARENT.parent / "eykm-prime-full-phrases-01/score.json")
        )
        # Compare only source motif attacks traceable by role/PC in the exposed melodic line.
        newt, _ = __import__("timing").clock()
        anchors = [(float(seconds(newt, PICKUP + round(q * TPQ))), p) for q, p in OPENING_NOTES]
        keyboard = [
            r for r in events(score, ["Alto", "Soprano", "Tenor"]) if r[4]["role"] == "piano" and r[0] < 14.0
        ]
        mat = np.array(
            [
                [
                    abs(x - y) if (p - k) % 12 == 0 and abs(x - y) < 0.20 else 1000
                    for y, _, k, _, _ in keyboard
                ]
                for x, p in anchors
            ]
        )
        a, b = linear_sum_assignment(mat)
        valid = mat[a, b] < 1000
        errors = mat[a[valid], b[valid]]
        d[key]["opening_attacks_compared_to_reviewed_recording"] = dict(
            total=len(anchors), matched_200ms=len(errors), within_35ms=int(np.sum(errors <= 0.035))
        )
        vp = events(score, ["VP"])
        bybar = Counter()
        for bar in score["bars"]:
            count = sum(
                bar["start_tick"] <= n["start"] < bar["start_tick"] + bar["duration_ticks"] for *_, n in vp
            )
            bybar[count] += 1
        d[key]["vp"] = dict(
            attacks=len(vp),
            peak_per_bar=max(bybar),
            bars_with_eight_or_more=sum(n for k, n in bybar.items() if k >= 8),
        )
    d["method"] = {
        "lead_reference": "Previously aligned human solo staff. Only four lyric ranges. Single matches require pitch and onset within 95 ms.",
        "flute_reference": "Earlier project transcription of the recording, not independent human ground truth. New written whistle is intentionally one octave below source throughout.",
        "intro_reference": "Piano melody attacks selected on the recording while building the local tempo map; measures fit to those same attacks, not an out-of-sample accuracy estimate.",
    }
    write_json(WORK / "comparison.json", d)
    return d


if __name__ == "__main__":
    import json

    print(json.dumps(compare(), indent=2))
