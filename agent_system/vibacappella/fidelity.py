"""Compare source attacks, printed durations and sounding voices across phrase boundaries."""

from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import groupby

from .export import fragments
from .figures import exposed_figures
from .music import (
    GRID,
    SOPRANO_COMFORT_TOP,
    TPQ,
    effective_evidence,
    seconds_to_tick,
    sound_events,
    playback_seconds,
)
from .phrasing import CHOIR, UPPER


def section_ranges(bars):
    for label, group in groupby(bars, key=lambda b: b.get("section") or "Unmarked"):
        members = list(group)
        yield label, members[0]["number"], members[-1]["number"]


def transition_at(score, bar):
    """Inspect the two sides of a downbeat, including gaps in the actual voicing."""
    if not 2 <= bar <= len(score["bars"]):
        raise ValueError("Choose a boundary with a preceding and a following bar")
    edge = score["bars"][bar - 1]["start_tick"]
    chords = [
        next(
            (
                h["candidates"][h["selected"]]
                for h in score["harmonies"]
                if h["start_tick"] <= t < h["end_tick"]
            ),
            None,
        )
        for t in (edge - 1, edge)
    ]
    shared = sorted(set(chords[0]["pcs"]).intersection(chords[1]["pcs"])) if all(chords) else []
    voices = {}
    for part in CHOIR:
        left, right = score["score"][part][bar - 2 : bar]
        a = next((n for n in reversed(left) if n["pitch"] is not None), None)
        b = next((n for n in right if n["pitch"] is not None), None)
        rest_before = score["bars"][bar - 2]["duration_ticks"] - (a["offset"] + a["duration"]) if a else None
        voices[part] = {
            "out_pitch": a and a["pitch"],
            "in_pitch": b and b["pitch"],
            "release_before_ticks": rest_before,
            "entry_after_ticks": b and b["offset"],
            "step": b["pitch"] - a["pitch"] if a and b else None,
            "carried": bool(
                a
                and b
                and a.get("tie_start")
                and b.get("tie_stop")
                and a["pitch"] == b["pitch"]
                and rest_before == b["offset"] == 0
            ),
        }
    tail = [v["release_before_ticks"] for v in voices.values() if v["release_before_ticks"] is not None]
    return {
        "bar": bar,
        "chords": [c and c["symbol"] for c in chords],
        "common_pcs": shared,
        "voices": voices,
        "last_choir_release_before_ticks": min(tail) if tail else None,
        "tied_common_tones": [p for p, v in voices.items() if v["carried"] and v["in_pitch"] % 12 in shared],
    }


def inspect_fidelity(score, evidence, start=1, end=None):
    end = end or len(score["bars"])
    if not 1 <= start <= end <= len(score["bars"]):
        raise ValueError("Invalid fidelity window")
    if (
        score["source_sha256"] != evidence["audio_sha256"]
        or score["bars"] != evidence["bars"]
        or score["timing"] != evidence["timing"]
    ):
        raise ValueError("Score and source evidence must share recording and time map")
    evidence = effective_evidence(score, evidence)
    bars = score["bars"]
    starts = [b["start_tick"] for b in bars]
    lo, hi = starts[start - 1], starts[end - 1] + bars[end - 1]["duration_ticks"]
    plans = score.get("phrase_plans", {})
    rhythm, exposure = [], []
    by_source = defaultdict(list)
    for part in (*UPPER, "Bass", "Lead", "Whistle"):
        for n in sound_events(score, part):
            if n["start"] >= hi or n["end"] <= lo:
                continue
            for ref in n["source_ids"]:
                by_source[ref].append((part, n))
            if part not in UPPER:
                continue
            bar = max(1, bisect_right(starts, n["start"]))
            if part == "Soprano" and n["pitch"] > SOPRANO_COMFORT_TOP:
                for number in range(max(start, bar), min(end, bisect_right(starts, n["end"] - 1)) + 1):
                    a, b = (
                        max(n["start"], starts[number - 1]),
                        min(n["end"], starts[number - 1] + bars[number - 1]["duration_ticks"]),
                    )
                    exposure.append(
                        {
                            "bar": number,
                            "pitch": n["pitch"],
                            "offset": a - starts[number - 1],
                            "attack": a == n["start"],
                            "seconds": round(playback_seconds(score, b) - playback_seconds(score, a), 3),
                            "highlight": plans.get(str(number), {}).get("soprano_highlight", ""),
                        }
                    )
            if n["start"] < lo:
                continue
            offset, length = n["start"] - starts[bar - 1], n["end"] - n["start"]
            release_bar = bisect_right(starts, n["end"] - 1)
            issues = []
            if length <= GRID:
                issues.append("short_attack")
            if offset % (TPQ // 2):
                issues.append("sixteenth_entry")
            if (n["end"] - starts[release_bar - 1]) % (TPQ // 2):
                issues.append("sixteenth_release")
            if issues:
                rhythm.append(
                    {
                        "bar": bar,
                        "part": part,
                        "pitch": n["pitch"],
                        "offset": offset,
                        "sounding_ticks": length,
                        "seconds": round(
                            playback_seconds(score, n["end"]) - playback_seconds(score, n["start"]), 3
                        ),
                        "issues": issues,
                        "role": n["role"],
                        "sources": n["source_ids"],
                        "articulation": plans.get(str(bar), {}).get("articulation"),
                    }
                )
    written = []
    for part in UPPER:
        for bar in range(start, end + 1):
            for n in score["score"][part][bar - 1]:
                if n["pitch"] is None or n["duration"] <= 0 or n["duration"] % GRID or n["offset"] % GRID:
                    continue
                pieces = fragments(n)
                if any(d == GRID for _, d in pieces) and (
                    len(pieces) > 1 or n.get("tie_start") or n.get("tie_stop")
                ):
                    written.append(
                        {
                            "bar": bar,
                            "part": part,
                            "pitch": n["pitch"],
                            "offset": n["offset"],
                            "sixteenths": [a for a, d in pieces if d == GRID],
                        }
                    )
    figures = []
    for bar, seq in sorted(exposed_figures(evidence).items()):
        if not start <= bar <= end:
            continue
        sequence = []
        for src in seq:
            matches = by_source.get(src["id"], [])
            exact = [(p, n) for p, n in matches if n["start"] == src["tick"]]
            sounding = [(p, n) for p, n in matches if n["start"] <= src["tick"] < n["end"]]
            match = exact or sounding or matches
            p, n = match[0] if match else (None, None)
            sequence.append(
                dict(
                    **src,
                    voice=p,
                    written_pitch=n and n["pitch"],
                    attack=bool(exact),
                    register_change=n["pitch"] - src["pitch"] if n else None,
                )
            )
        shifts = {s["register_change"] for s in sequence}
        figures.append(
            {
                "bar": bar,
                "notes": sequence,
                "contour_preserved": len(shifts) == 1 and all(q is not None and q % 12 == 0 for q in shifts),
                "all_attacks": all(s["attack"] for s in sequence),
                "single_owner": len({s["voice"] for s in sequence}) == 1
                and all(s["voice"] for s in sequence),
            }
        )
    key_changes = []
    previous = None
    for mark in sorted(score.get("rehearsal_marks", []), key=lambda m: m["bar"]):
        if "fifths" not in mark:
            continue
        key = (mark["fifths"], mark.get("mode", "major"))
        if previous and key != previous and max(2, start) <= mark["bar"] <= min(len(bars), end + 1):
            key_changes.append(dict(**transition_at(score, mark["bar"]), out_key=previous, in_key=key))
        previous = key
    layers = defaultdict(Counter)
    reference_lines = []
    for n in evidence["notes"]:
        tick = round(seconds_to_tick(evidence, n["start"]) / GRID) * GRID
        if lo <= tick < hi:
            number = bisect_right(starts, tick)
            layers[number][(n["source"], n.get("attribution", "transcriber_candidate"))] += 1
            if n.get("phrase_feature") or n.get("attribution") or n["role"] in ("flute", "lead", "backing"):
                rendered_notes = [
                    {"part": part, "pitch": ev["pitch"], "attack_tick": ev["start"]}
                    for part, ev in by_source.get(n["id"], [])
                ]
                reference_lines.append(
                    {
                        "bar": number,
                        "id": n["id"],
                        "source": n["source"],
                        "tick": tick,
                        "recording_pitch": n.get("source_pitch", n["pitch"]),
                        "target_pitch": n["pitch"],
                        "played": rendered_notes,
                        "new_attack": any(ev["attack_tick"] == tick for ev in rendered_notes),
                        **({"observed_start": n.get("observed_start"), "written_seconds": n["start"],
                            "onset_basis": n["onset_basis"], "alternative_pitch": n.get("alternative_pitch"),
                            "uncertainties": n.get("uncertainties", [])} if "onset_basis" in n else {}),
                    }
                )
    sections = []
    for label, a, b in section_ranges(bars):
        a, b = max(a, start), min(b, end)
        if a > b:
            continue
        counts = sum((layers[i] for i in range(a, b + 1)), Counter())
        sections.append(
            {
                "section": label,
                "bars": [a, b],
                "observations": [
                    {"source": k[0], "basis": k[1], "count": v} for k, v in sorted(counts.items())
                ],
                "human_listening_verified": False,
            }
        )
    key_bars = {k["bar"] for k in key_changes}
    boundaries = [
        transition_at(score, a)
        for _, a, _ in section_ranges(bars)
        if max(2, start) <= a <= min(len(bars), end + 1) and a not in key_bars
    ]
    return {
        "scope": [start, end],
        "reference_lines": reference_lines,
        "figures": figures,
        "rhythm": rhythm,
        "printed_tied_sixteenths": written,
        "section_boundaries": boundaries,
        "key_map_available": previous is not None,
        "soprano_above_E5": exposure,
        "key_changes": key_changes,
        "sections": sections,
        "human_listening_verified": False,
    }


def summary(review):
    return {
        "scope": review["scope"],
        "uncertain_melody_attacks": sum(bool(n.get("uncertainties")) for n in review["reference_lines"]),
        "incomplete_figure_bars": [
            f["bar"]
            for f in review["figures"]
            if not (f["all_attacks"] and f["contour_preserved"] and f["single_owner"])
        ],
        "short_sounding_attacks": sum("short_attack" in r["issues"] for r in review["rhythm"]),
        "sixteenth_entries": sum("sixteenth_entry" in r["issues"] for r in review["rhythm"]),
        "printed_tied_sixteenth_events": len(review["printed_tied_sixteenths"]),
        "soprano_unmarked_high_bars": sorted(
            {r["bar"] for r in review["soprano_above_E5"] if not r["highlight"]}
        ),
        "key_changes": [
            {
                "bar": k["bar"],
                "chords": k["chords"],
                "choir_release_ticks": k["last_choir_release_before_ticks"],
                "carried": k["tied_common_tones"],
            }
            for k in review["key_changes"]
        ],
    }


def carry_common_tone(score, bar, part, duration, reason, max_phrase_seconds=10):
    """Continue an existing editorial chord tone into a rest in the next bar."""
    from .music import fill_rests
    from .phrasing import PITCHED
    from .workload import BREATH_SECONDS

    if part not in UPPER or not reason.strip() or duration not in (TPQ // 2, TPQ):
        raise ValueError("Choose an inner singer, an eighth or a quarter, and a musical reason")
    boundary = transition_at(score, bar)
    left, right = score["score"][part][bar - 2 : bar]
    if (
        part in boundary["tied_common_tones"]
        and right[0]["duration"] == duration
        and right[0]["role"] == "harmonic_support"
    ):
        existing = next(
            (
                e
                for e in reversed(score["decisions"])
                if e.get("tool") == "carry_common_tone"
                and e["bar"] == bar
                and e["part"] == part
                and e["duration"] == duration
                and e["reason"] == reason
                and e["pitch"] == right[0]["pitch"]
            ),
            None,
        )
        if existing:
            return existing
    before = [e.copy() for e in left if e["pitch"] is not None]
    after = [e.copy() for e in right if e["pitch"] is not None]
    plan = score.get("phrase_plans", {}).get(str(bar), {})
    if (
        not before
        or before[-1]["role"] != "harmonic_support"
        or before[-1]["source_ids"]
        or before[-1].get("tie_start")
        or after
        and after[0]["offset"] < duration + GRID
        or plan.get("roles", {}).get(part) == "rest"
        or plan.get("entry_ticks", 0)
    ):
        raise ValueError("Choose an editorial outgoing support and an available incoming rest")
    tone = before[-1]
    pitch = tone["pitch"]
    edge = score["bars"][bar - 1]["start_tick"]
    a = score["bars"][bar - 2]["start_tick"] + tone["offset"] + tone["duration"]
    b = edge + duration
    if (
        not 0 <= edge - a <= TPQ
        or duration > score["bars"][bar - 1]["duration_ticks"]
        or pitch % 12 not in boundary["common_pcs"]
        or any(
            pitch % 12 not in h["candidates"][h["selected"]]["pcs"]
            for h in score["harmonies"]
            if a < h["end_tick"] and h["start_tick"] < b
        )
    ):
        raise ValueError("No shared chord tone within one beat of the boundary")
    for other in PITCHED:
        if other == part:
            continue
        for ev in sound_events(score, other):
            if ev["end"] <= a or ev["start"] >= b:
                continue
            q = ev["pitch"]
            if q == pitch or (other in CHOIR and ((CHOIR.index(other) < CHOIR.index(part)) != (q > pitch))):
                raise ValueError("The held note would double or cross another voice")
    # Bound the uninterrupted phrase on both sides, even with a breath shorter than 120 ms.
    on, off = a, b
    sounding = sound_events(score, part)
    for ev in reversed([n for n in sounding if n["end"] <= a]):
        if playback_seconds(score, on) - playback_seconds(score, ev["end"]) >= BREATH_SECONDS:
            break
        on = ev["start"]
    for ev in (n for n in sounding if n["start"] >= b):
        if playback_seconds(score, ev["start"]) - playback_seconds(score, off) >= BREATH_SECONDS:
            break
        off = ev["end"]
    if playback_seconds(score, off) - playback_seconds(score, on) > max_phrase_seconds:
        raise ValueError("The common tone would remove a needed breath")
    tone["duration"] += edge - a
    tone["tie_start"] = True
    continuation = dict(tone, offset=0, duration=duration, syllable="", tie_stop=True)
    continuation.pop("tie_start")
    left_row = fill_rests(before, score["bars"][bar - 2]["duration_ticks"])
    right_row = fill_rests([continuation, *after], score["bars"][bar - 1]["duration_ticks"])
    score["score"][part][bar - 2 : bar] = [left_row, right_row]
    edit = {
        "tool": "carry_common_tone",
        "bar": bar,
        "part": part,
        "pitch": pitch,
        "duration": duration,
        "reason": reason,
    }
    score["decisions"].append(edit)
    return edit
