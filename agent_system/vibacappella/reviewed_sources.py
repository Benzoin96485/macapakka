"""Promote identified acoustic candidates into a new recording-bound evidence revision."""

from bisect import bisect_right
from copy import deepcopy

from .music import check_evidence, seconds_to_tick
from .storage import digest


def reviewed_evidence(evidence, report, selections):
    parent = digest(evidence)
    if (
        report["source_sha256"] != evidence["audio_sha256"]
        or report["evidence_digest"] != parent
        or selections["evidence_digest"] != parent
    ):
        raise ValueError("Review, selections and original evidence have different identities")
    revised = deepcopy(evidence)
    notes = {n["id"]: n for n in revised["notes"]}
    candidates = {(v, n["id"]): n for v, rows in report["additional_candidates"].items() for n in rows}
    for row in report["notes"]:
        for view, n in row["checks"].items():
            if "start" in n:
                candidates[view, n["id"]] = n
    roles = {
        "flute": "flute",
        "piano": "candidate",
        "guitar": "candidate",
        "bass": "candidate",
        "lead": "lead",
        "backing": "backing",
    }
    allowed_views = {
        "flute": ("demucs/other", "bs/accompaniment"),
        "piano": ("demucs/piano", "bs/accompaniment"),
        "guitar": ("demucs/guitar", "bs/accompaniment"),
        "bass": ("demucs/bass", "bs/accompaniment"),
        "lead": ("demucs/vocals", "bs/vocals"),
        "backing": ("demucs/vocals", "bs/vocals"),
    }
    starts = [b["start_tick"] for b in evidence["bars"]]

    def in_window(n):
        bar = bisect_right(starts, seconds_to_tick(evidence, n["start"]) + 1e-5)
        return a <= bar <= b

    choices = selections["phrases"]
    if not choices:
        raise ValueError("Choose at least one phrase for review")
    for phrase in choices:
        a, b = phrase["bars"]
        layer, view = phrase["layer"], phrase["view"]
        if (
            not 1 <= a <= b <= len(starts)
            or view not in allowed_views.get(layer, ())
            or not phrase["listening_basis"].strip()
        ):
            raise ValueError(
                "Identify the phrase, target instrument or singer, separation view and listening basis"
            )
        incoming = phrase["candidate_ids"]
        removed = phrase.get("replace_ids", [])
        if (
            not incoming
            and not removed
            or len(set(incoming)) != len(incoming)
            or len(set(removed)) != len(removed)
        ):
            raise ValueError("Provide distinct candidate or replacement IDs")
        for ref in removed:
            n = notes.get(ref)
            if (
                not n
                or not in_window(n)
                or n["source"] not in ({layer, "vocals"} if layer in ("lead", "backing") else {layer})
            ):
                raise ValueError("Replaced note belongs to another phrase or layer")
            del notes[ref]
        for ref in incoming:
            n = candidates.get((view, ref))
            key = f"reviewed:{layer}:{view}:{ref}"
            if not n or not in_window(n) or key in notes:
                raise ValueError("Selected candidate is missing, already used or outside this phrase")
            result = {
                "id": key,
                "source": layer,
                "instrument": layer,
                "role": roles[layer],
                "attribution": "reviewed_separation_candidate",
                "source_view": view,
                "source_candidate": ref,
                "source_pitch": n["pitch"],
                "pitch": n["pitch"],
                "start": n["start"],
                "end": n["end"],
                "confidence": n["confidence"],
                "listening_basis": phrase["listening_basis"],
            }
            if layer == "flute":
                conf = phrase.get("instrument_confidence")
                if not isinstance(conf, (float, int)) or not 0 <= conf <= 1:
                    raise ValueError(
                        "Record the reviewed flute identity confidence separately from pitch confidence"
                    )
                result["instrument_confidence"] = conf
            notes[key] = result
    revised["notes"] = list(notes.values())
    revised.setdefault("provenance", {}).setdefault("source_reviews", []).append(
        {"parent_evidence_digest": parent, "transcriptions": report["transcriptions"], "phrases": choices}
    )
    return check_evidence(revised)
