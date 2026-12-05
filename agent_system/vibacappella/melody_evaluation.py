"""One-to-one, recording-time comparisons with a reference kept outside inference."""

import math

from .music import sound_events, tick_to_seconds
from .storage import digest


def match_attacks(reference, predicted, tolerance, pitch_required):
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    if not reference or not predicted:
        return {}
    delay = abs(np.array([n["time"] for n in reference])[:, None] - [n["time"] for n in predicted])
    distance = abs(np.array([n["pitch"] for n in reference])[:, None] - [n["pitch"] for n in predicted])
    ok = delay <= tolerance
    if pitch_required:
        ok &= distance == 0
    # A missed match costs more than the sum of all valid residuals.
    cost = np.where(ok, delay + 1.0e-7 * distance, (1 + tolerance) * (1 + len(reference)))
    a, b = linear_sum_assignment(cost)
    return {int(i): int(j) for i, j in zip(a, b) if ok[i, j]}


def score_part(score, part, reference, tolerance):
    notes = reference["notes"]
    windows = sorted(reference["windows"], key=lambda w: w["start"])
    if not windows or any(not w["split"] or not (0 <= w["start"] < w["end"] < math.inf) for w in windows):
        raise ValueError("Each evaluation window needs a split and finite recording times")
    if any(a["end"] > b["start"] for a, b in zip(windows, windows[1:])):
        raise ValueError("Evaluation windows must be disjoint")
    if any(
        not (0 <= n["time"] < math.inf) or type(n["pitch"]) is not int or not 0 <= n["pitch"] <= 127
        for n in notes
    ):
        raise ValueError("Reference notes need a finite recording time and a MIDI pitch")
    pred = [
        {"time": tick_to_seconds(score, n["start"]), "pitch": n["pitch"]} for n in sound_events(score, part)
    ]
    # Match before slicing. A performance just ahead of a phrase boundary belongs to the
    # reference note it matched, even when the adjacent phrase has a different split label.
    by_onset = match_attacks(notes, pred, tolerance, False)
    exact = match_attacks(notes, pred, tolerance, True)
    assigned = {j: i for i, j in by_onset.items()}
    assigned.update({j: i for i, j in exact.items()})
    output = {}
    for split in dict.fromkeys(w["split"] for w in windows):
        bounds = [w for w in windows if w["split"] == split]

        def included(t):
            return any(w["start"] <= t < w["end"] for w in bounds)

        indexes = {i for i, n in enumerate(notes) if included(n["time"])}
        played = sum(
            included(notes[assigned[j]]["time"] if j in assigned else n["time"]) for j, n in enumerate(pred)
        )
        hits = sum(i in exact for i in indexes)
        onsets = sum(i in by_onset for i in indexes)
        wrong = [abs(notes[i]["pitch"] - pred[by_onset[i]]["pitch"]) for i in indexes if i in by_onset]
        output[split] = dict(
            reference=len(indexes),
            played=played,
            matched_pitch_and_onset=hits,
            missed=len(indexes) - hits,
            extra=played - hits,
            matched_onset=onsets,
            pitch_errors_at_matched_onsets=sum(v > 0 for v in wrong),
            pitch_errors_four_semitones_or_more=sum(v >= 4 for v in wrong),
            precision=hits / played if played else 0.0,
            recall=hits / len(indexes) if indexes else 0.0,
            f1=2 * hits / (played + len(indexes)) if played + len(indexes) else 0.0,
        )
    return output


def compare_melodies(baseline, candidate, reference):
    if (
        not baseline.get("source_sha256")
        or not baseline["source_sha256"] == candidate["source_sha256"] == reference["audio_sha256"]
    ):
        raise ValueError("The reference and both scores must identify the same recording")
    tolerance = reference.get("onset_tolerance_seconds", 0.095)
    if not 0 < tolerance <= 1:
        raise ValueError("Invalid onset tolerance")
    result = {}
    for name, score in (("previous", baseline), ("candidate", candidate)):
        result[name] = {p: score_part(score, p, v, tolerance) for p, v in reference["parts"].items()}
    split = reference.get("selection_split", "held_out")
    choices = {}
    for part, splits in result["candidate"].items():
        if split not in splits:
            continue
        before, after = result["previous"][part][split], splits[split]
        if not before["reference"] and not before["played"] and not after["played"]:
            continue
        measures = ("missed", "extra", "pitch_errors_four_semitones_or_more")
        changes = {key: after[key] - before[key] for key in measures}
        promote = max(changes.values()) <= 0 and min(changes.values()) < 0
        choices[part] = {"source": "candidate" if promote else "previous", "split": split, "change": changes}
    return dict(
        audio_sha256=reference["audio_sha256"],
        score_digests=[digest(baseline), digest(candidate)],
        reference_digest=digest(reference),
        onset_tolerance_seconds=tolerance,
        results=result,
        part_selection=choices,
    )
