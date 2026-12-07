"""Recording-bound form, phrase working ranges and cross-section melodic recalls."""

from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import groupby, pairwise

from .fidelity import section_ranges
from .music import GRID, TPQ, seconds_to_tick
from .storage import digest

LAYERS = ("lead", "backing", "flute", "keyboard", "guitar", "bass")


def layer_of(n):
    if n["role"] in ("lead", "flute"):
        return n["role"]
    if n["role"] in ("backing", "backing_candidate"):
        return "backing"
    return {"piano": "keyboard", "bass": "bass", "guitar": "guitar"}.get(n["source"])


def observed_lines(evidence, starts):
    rows = []
    for n in evidence["notes"]:
        layer = layer_of(n)
        if not layer:
            continue
        a = max(0, round(seconds_to_tick(evidence, n["start"]) / GRID) * GRID)
        b = max(a + GRID, round(seconds_to_tick(evidence, n["end"]) / GRID) * GRID)
        if a >= evidence["bars"][-1]["start_tick"] + evidence["bars"][-1]["duration_ticks"]:
            continue
        basis = n.get("attribution") or "transcriber_candidate"
        # Raw backing detections can contain multiple singers and octave aliases.
        # Only a named, coherent line can provide phrase-cut or recurrence evidence.
        melodic = n["role"] in ("lead", "flute") or n.get("phrase_feature") in ("piano_theme", "vocalise")
        rows.append(
            dict(
                start=a,
                end=b,
                bar=bisect_right(starts, a),
                layer=layer,
                basis=basis,
                pitch=n.get("source_pitch", n["pitch"]),
                id=n["id"],
                melodic=melodic,
            )
        )
    return sorted(rows, key=lambda r: (r["start"], r["layer"], r["pitch"]))


def phrase_ranges(first, last, size, boundaries):
    """Partition a section without cutting a known sustained line when a nearby release works."""
    best = {first - 1: (0.0, None)}
    for end in range(first, last + 1):
        choices = []
        for start in range(max(first, end - size + 1), end + 1):
            length = end - start + 1
            # A very short last window can usually be balanced across its two neighbours.
            cost = 2 + 0.23 * (size - length) ** 2
            if end < last:
                crossing, gap = boundaries[end + 1]
                cost += 8 * bool(crossing) - min(gap / TPQ, 1.0) * 1.5
            choices.append((best[start - 1][0] + cost, start))
        best[end] = min(choices)
    windows = []
    end = last
    while end >= first:
        start = best[end][1]
        windows.append([start, end])
        end = start - 1
    return windows[::-1]


def melodic_recall(sections, rows):
    """Find a contiguous return in a coherent source line, allowing one fixed transposition."""
    index = defaultdict(list)
    for section in sections:
        a, b = section["bars"]
        best = None
        pending = []
        melodic = [n for n in rows if a <= n["bar"] <= b and n["melodic"]]
        for layer in sorted({n["layer"] for n in melodic}):
            line = [x for x in melodic if x["layer"] == layer]
            # Polyphonic or widely separated observations interrupt a melody.
            sequences = [[]]
            for _, attacks in groupby(line, key=lambda n: n["start"]):
                at = list(attacks)
                if len(at) != 1:
                    sequences.append([])
                    continue
                n = at[0]
                current = sequences[-1]
                if current and (n["start"] < current[-1]["end"] or n["start"] - current[-1]["end"] > TPQ):
                    sequences.append([])
                sequences[-1].append(n)
            for seq in sequences:
                if len(seq) < 5:
                    continue
                intervals = [(v["pitch"] - u["pitch"], v["start"] - u["start"]) for u, v in pairwise(seq)]
                for i in range(len(seq) - 4):
                    signature = tuple(intervals[i : i + 4])
                    if len({n["pitch"] for n in seq[i : i + 5]}) < 3:
                        continue
                    for old_section, old, old_intervals, j in index[(layer, signature)]:
                        count = 5
                        while (
                            i + count < len(seq)
                            and j + count < len(old)
                            and intervals[i + count - 1] == old_intervals[j + count - 1]
                        ):
                            count += 1
                        if best is None or count > best["attacks"]:
                            best = {
                                "from_section": old_section,
                                "layer": layer,
                                "attacks": count,
                                "from_bars": [old[j]["bar"], old[j + count - 1]["bar"]],
                                "here_bars": [seq[i]["bar"], seq[i + count - 1]["bar"]],
                                "transpose_semitones": seq[i]["pitch"] - old[j]["pitch"],
                                "first_source_ids": [old[j]["id"], seq[i]["id"]],
                            }
                    pending.append(((layer, signature), (a, seq, intervals, i)))
        section["melodic_recall"] = best
        for key, entry in pending:
            index[key].append(entry)


def confirmed_silences(evidence, rows):
    """Only an explicit, attributed observation may stand for absence across a phrase."""
    records = evidence.get("phrase_silences", [])
    for r in records:
        a, b = r["bars"]
        if (
            not 1 <= a <= b <= len(evidence["bars"])
            or r["layer"] not in LAYERS
            or not r.get("basis", "").strip()
            or r.get("source_kind") not in ("reviewed_mix_and_stems", "aligned_reference")
        ):
            raise ValueError("A silence needs a valid bar span, layer and source observation")
        lo = evidence["bars"][a - 1]["start_tick"]
        end = evidence["bars"][b - 1]
        hi = end["start_tick"] + end["duration_ticks"]
        if any(n["start"] < hi and n["end"] > lo and n["layer"] == r["layer"] for n in rows):
            raise ValueError("A declared silence overlaps source observations for this layer")
    return records


def build_form(evidence, size=4, audio_review=None, review_targets=()):
    """The form is derived from evidence alone. A finished arrangement cannot certify itself."""
    if not 1 <= size <= 8:
        raise ValueError("Working ranges must span one to eight bars")
    identity = digest(evidence)
    if audio_review is not None and (
        audio_review.get("source_sha256") != evidence["audio_sha256"]
        or audio_review.get("evidence_digest") != identity
    ):
        raise ValueError("The acoustic observations belong to another evidence revision")
    bars = evidence["bars"]
    starts = [bar["start_tick"] for bar in bars]
    rows = observed_lines(evidence, starts)
    named = [n for n in rows if n["melodic"]]
    silences = confirmed_silences(evidence, rows)
    targets = [*evidence.get("review_targets", []), *review_targets]
    for target in targets:
        span = target.get("bars") if isinstance(target, dict) else None
        if (
            not isinstance(span, (list, tuple))
            or len(span) != 2
            or any(type(v) is not int for v in span)
            or not 1 <= span[0] <= span[1] <= len(bars)
            or target.get("layer") not in LAYERS
            or not isinstance(target.get("reason"), str)
            or not target["reason"].strip()
        ):
            raise ValueError("A source review target needs an in-range span, layer and listening question")
    measured = {n["id"]: n for n in (audio_review or {}).get("notes", [])}
    boundaries = {}
    for i, t in enumerate(starts, 1):
        crossing = [n["id"] for n in named if n["start"] < t < n["end"]]
        before = max((n["end"] for n in named if t - 2 * TPQ <= n["end"] <= t), default=None)
        after = min((n["start"] for n in named if t <= n["start"] <= t + 2 * TPQ), default=None)
        gap = after - before if not crossing and before is not None and after is not None else 0
        boundaries[i] = crossing, gap
    sections = []
    phrases = []
    review_queue = []
    for label, first, last in section_ranges(bars):
        section = {
            "label": label,
            "bars": [first, last],
            "section_basis": "unmarked"
            if label.lower() in ("auto", "unmarked", "unknown")
            else "input_annotation",
        }
        sections.append(section)
        for a, b in phrase_ranges(first, last, size, boundaries):
            lo, hi = starts[a - 1], starts[b - 1] + bars[b - 1]["duration_ticks"]
            active = [n for n in rows if n["start"] < hi and lo < n["end"]]
            triggered = [n for n in active if n["start"] >= lo]
            layers = {}
            for layer in LAYERS:
                candidates = [n for n in triggered if n["layer"] == layer]
                carried = sum(n["layer"] == layer and n["start"] < lo for n in active)
                counts = Counter(n["basis"] for n in candidates)
                observations = [measured[n["id"]] for n in candidates if n["id"] in measured]
                silence = next(
                    (
                        r["basis"]
                        for r in silences
                        if r["layer"] == layer and r["bars"][0] <= a and r["bars"][1] >= b
                    ),
                    None,
                )
                if counts or carried:
                    state = "observed"
                else:
                    state = "documented_silence" if silence else "unknown"
                layers[layer] = {
                    "state": state,
                    "attacks": len(candidates),
                    "carried_notes": carried,
                    "bases": dict(counts),
                    "silence_basis": silence,
                    "checked_events": sum(n["available_views"] > 0 for n in observations),
                    "two_view_attacks": sum(n["view_attacks"] == 2 for n in observations),
                }
                named_attacks = [n for n in candidates if n["melodic"]]
                unresolved = [
                    n["id"] for n in named_attacks if measured.get(n["id"], {}).get("view_attacks", 0) < 2
                ]
                if unresolved:
                    review_queue.append(
                        dict(
                            bars=[a, b],
                            layer=layer,
                            state=state,
                            questions=[],
                            expected_attacks=len(named_attacks),
                            unconfirmed_attacks=len(unresolved),
                            example_ids=unresolved[:4],
                            check="listen_in_context",
                        )
                    )
            foreground = next(
                (
                    layer
                    for layer in ("lead", "flute", "backing", "keyboard")
                    if any(n["layer"] == layer and n["melodic"] for n in active)
                ),
                None,
            )
            following = boundaries.get(b + 1, ([], 0))
            phrases.append(
                {
                    "bars": [a, b],
                    "section_start": first,
                    "foreground_evidence": foreground,
                    "layers": layers,
                    "carry_in": boundaries[a][0],
                    "carry_out": following[0],
                    "end_basis": "section_end"
                    if b == last
                    else (
                        "continuation"
                        if following[0]
                        else "observed_gap"
                        if following[1] >= GRID
                        else "working_boundary"
                    ),
                }
            )
    melodic_recall(sections, rows)
    for target in targets:
        a, b = target["bars"]
        layer = target["layer"]
        lo, hi = starts[a - 1], starts[b - 1] + bars[b - 1]["duration_ticks"]
        active = [n for n in rows if n["layer"] == layer and n["start"] < hi and lo < n["end"]]
        candidate_ids = [n["id"] for n in active if n["start"] >= lo]
        unresolved = [i for i in candidate_ids if measured.get(i, {}).get("view_attacks", 0) < 2]
        silence = any(r["layer"] == layer and r["bars"][0] <= a <= b <= r["bars"][1] for r in silences)
        state = "observed" if active else "documented_silence" if silence else "unknown"
        review_queue.append(
            dict(
                bars=[a, b],
                layer=layer,
                state=state,
                questions=[target["reason"]],
                expected_attacks=len(candidate_ids),
                unconfirmed_attacks=len(unresolved),
                example_ids=unresolved[:4],
                check="find_source" if state == "unknown" else "listen_in_context",
            )
        )
    return {
        "version": 1,
        "source_sha256": evidence["audio_sha256"],
        "evidence_digest": identity,
        "window_bars": size,
        "acoustic_review_available": audio_review is not None,
        "sections": sections,
        "phrases": phrases,
        "review_queue": sorted(
            review_queue, key=lambda r: (not r["questions"], r["state"] != "unknown", r["bars"], r["layer"])
        ),
    }


def context_for(form, start, end):
    phrases = [p for p in form["phrases"] if p["bars"][0] <= end and p["bars"][1] >= start]
    sections = [s for s in form["sections"] if s["bars"][0] <= end and s["bars"][1] >= start]
    return {
        "sections": sections,
        "phrases": phrases,
        "review_queue": [r for r in form["review_queue"] if r["bars"][0] <= end and r["bars"][1] >= start],
    }


def targets_for(store, evidence):
    profile = (
        store.read("work/review-targets.json") if store.path("work/review-targets.json").is_file() else {}
    )
    if profile and (
        profile["source_sha256"] != evidence["audio_sha256"]
        or profile["evidence_digest"] != digest(evidence)
    ):
        raise ValueError("The listening questions belong to another recording or evidence revision")
    return profile.get("targets", [])


def form_for_run(store, evidence, size):
    audio = (
        store.read("work/source-review.json") if store.path("work/source-review.json").is_file() else None
    )
    return build_form(evidence, size, audio, targets_for(store, evidence))
