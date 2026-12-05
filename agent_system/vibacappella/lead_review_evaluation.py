"""Evaluate frozen review findings against a separate, recording-aligned lead reference."""

from .lead_review import scored_lead
from .melody_evaluation import match_attacks


def review_accuracy(score, review, reference, tolerance=0.095):
    kinds = ("pitch", "onset", "missing", "extra")
    truth = reference["notes"]
    written = [dict(time=n["start"], pitch=n["pitch"], id=n["id"]) for n in scored_lead(score)]
    used_ref, used_score, errors, assigned = set(), set(), [], {}

    def pair(limit, require_pitch, kind=None):
        left = [i for i in range(len(truth)) if i not in used_ref]
        right = [j for j in range(len(written)) if j not in used_score]
        matches = match_attacks([truth[i] for i in left], [written[j] for j in right], limit, require_pitch)
        for u, v in matches.items():
            i, j = left[u], right[v]
            used_ref.add(i)
            used_score.add(j)
            assigned[written[j]["id"], round(written[j]["time"], 4)] = truth[i]["time"]
            if kind:
                errors.append(
                    dict(
                        kind=kind,
                        time=truth[i]["time"],
                        written=written[j],
                        reference_pitch=truth[i]["pitch"],
                    )
                )

    pair(tolerance, True)
    pair(tolerance, False, "pitch")
    # The displaced-onset category has a bounded same-pitch search. Larger
    # displacements are recorded as separate missing and extra attacks.
    pair(max(0.25, tolerance), True, "onset")
    errors.extend(
        dict(kind="missing", time=n["time"], reference_pitch=n["pitch"])
        for i, n in enumerate(truth)
        if i not in used_ref
    )
    errors.extend(
        dict(kind="extra", time=n["time"], written=n) for j, n in enumerate(written) if j not in used_score
    )
    splits = {}
    for split in dict.fromkeys(w["split"] for w in reference["windows"]):
        windows = [w for w in reference["windows"] if w["split"] == split]

        def included(t):
            return any(w["start"] <= t < w["end"] for w in windows)

        target = [err for err in errors if included(err["time"])]
        groups = {}
        for label, allowed in (
            ("likely_error", {"likely_error"}),
            ("also_uncertain", {"likely_error", "uncertain"}),
            ("all_candidates", {"likely_error", "uncertain", "likely_as_written"}),
        ):
            findings = [r for r in review["findings"] if r["kind"] in kinds and r["verdict"] in allowed]
            rows = {}
            for kind in kinds:
                wanted = [e for e in target if e["kind"] == kind]
                flagged = [r for r in findings if r["kind"] == kind]
                if kind == "missing":
                    # Match globally before slicing, so an early flag at a window edge retains its reference.
                    all_missing = [e for e in errors if e["kind"] == "missing"]
                    hits = match_attacks(
                        [dict(time=e["time"], pitch=e["reference_pitch"]) for e in all_missing],
                        [dict(time=r["time"], pitch=r["candidate_pitch"]) for r in flagged],
                        tolerance,
                        True,
                    )
                    by_flag = {j: all_missing[i]["time"] for i, j in hits.items()}
                    selected = [
                        (r, j in by_flag)
                        for j, r in enumerate(flagged)
                        if included(by_flag.get(j, r["time"]))
                    ]
                else:
                    expected = {(e["written"]["id"], round(e["written"]["time"], 4)) for e in wanted}
                    selected = []
                    for r in flagged:
                        key = (r["written_id"], r["time"])
                        if included(assigned.get(key, r["time"])):
                            selected.append((r, key in expected))
                            expected.discard(key)
                hits = sum(ok for _, ok in selected)
                rows[kind] = dict(
                    reference_errors=len(wanted),
                    flagged=len(selected),
                    matched=hits,
                    false_alarms=len(selected) - hits,
                    missed=len(wanted) - hits,
                    matched_case_ids=[r["id"] for r, ok in selected if ok],
                )
                if kind == "pitch":
                    alternative = {
                        (e["written"]["id"], round(e["written"]["time"], 4)): e["reference_pitch"]
                        for e in wanted
                    }
                    rows[kind]["matched_with_correct_candidate_pitch"] = sum(
                        ok and r["candidate_pitch"] == alternative[(r["written_id"], r["time"])]
                        for r, ok in selected
                    )
            counts = {
                k: sum(row[k] for row in rows.values())
                for k in ("reference_errors", "flagged", "matched", "false_alarms", "missed")
            }
            groups[label] = dict(
                **counts,
                precision=counts["matched"] / counts["flagged"] if counts["flagged"] else None,
                recall=counts["matched"] / len(target) if target else None,
                by_kind=rows,
            )
        splits[split] = groups
    return dict(
        onset_tolerance_seconds=tolerance,
        displaced_onset_search_seconds=max(0.25, tolerance),
        spot_checks="Untyped control cases are excluded from the error-detection metrics.",
        results=splits,
    )
