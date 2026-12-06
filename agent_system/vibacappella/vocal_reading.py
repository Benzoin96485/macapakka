"""Prepare and apply reversible vocal interpretations grounded in this recording's measurements."""

from bisect import bisect_right
from statistics import median

from .ensemble_score import event, source_lines
from .music import GRID, seconds_to_tick, tick_to_seconds
from .reduction import runs


def onset_measurements(case):
    seconds = [v["independent_entry"]["attack"] for v in case["views"].values() if v.get("independent_entry")]
    if case.get("paired_detectors"):
        seconds.append(case["paired_detectors"]["start"])
    return seconds


def missing_attack_views(case, pitch, onset, tolerance):
    matched = {}
    for name, view in case["views"].items():
        segments = [view] if "pitch" in view else view.get("nearby_stable_segments", [])
        for seg in segments:
            attack = seg.get("attack")
            if (seg["pitch"] == pitch and attack is not None and abs(attack - onset) <= tolerance
                    and seg["end"] - seg["start"] >= .12):
                matched[name] = round(attack, 4)
                break
    return matched


def agreed_entry(e, written, stop, source, readings):
    """Use a neighbouring metric position when two isolated vowels and the detector agree."""
    if len(readings) < 2 or source.get("onset_basis") != "detector and envelope" or "observed_start" not in source:
        return None
    times = [*readings.values(), source["observed_start"]]
    tick = written * GRID
    unit = tick_to_seconds(e, tick+GRID)-tick_to_seconds(e, tick)
    if max(times)-min(times) > min(.065, .55*unit):
        return None
    target = round(seconds_to_tick(e, median(times))/GRID)
    if target < 0 or target >= stop or abs(target-written) != 1:
        return None
    proposed, current = tick_to_seconds(e, target*GRID), tick_to_seconds(e, tick)
    if all(abs(proposed - t) + .12*unit < abs(current-t) for t in times):
        return target
    return None


def one_articulation(e, first, second, pitch):
    """A short metrical doublet needs separate recorded syllable attacks to survive as two notes."""
    a, b = tick_to_seconds(e, first * GRID), tick_to_seconds(e, second * GRID)
    views = {"game": [], "pitch": []}
    for n in e["notes"]:
        if not a - 0.045 <= n["start"] <= b + 0.055:
            continue
        if n.get("detector_attribution", {}).get("role") == "lead":
            views["game"].append(n)
        elif (
            n["source"] == "vocals"
            and n.get("estimator") not in ("recording_melody", "independent_vocal_measurement")
            and n["pitch"] == pitch
            and n["confidence"] >= 0.4
        ):
            views["pitch"].append(n)
    game, other = views.values()
    if len(game) != 1 or game[0]["pitch"] != pitch or len(other) > 1:
        return False
    return bool(other and abs(other[0]["start"] - game[0]["start"]) <= 0.10)


def vocal_options(e, whistle_min_confidence=0.8):
    length = e["timing"]["anchors"][-1]["tick"] // GRID
    cells = {p: [None] * length for p in ("Lead", "Whistle")}
    source_lines(e, cells, whistle_min_confidence)
    line = list(runs(cells["Lead"]))
    starts = [b["start_tick"] // GRID for b in e["bars"]]
    evidence = e["score_material"]["voice"]
    corroborate = e["score_material"].get("version", 1) >= 2
    metrical = e["score_material"].get("version", 1) >= 5
    independent = min(2, max(1, len(evidence.get("views", []))))
    lookup = {n["id"]: n for n in e["notes"]}
    options = {}

    def add(kind, a, b, original, reason, default=False, **kw):
        if not 0 <= a < b <= length:
            return
        key = f"{kind}-{a}"
        options[key] = dict(
            id=key,
            kind=kind,
            bar=bisect_right(starts, a),
            start=a,
            end=b,
            original=original,
            reason=reason,
            default=bool(default),
            **kw,
        )

    prev = None
    for a, b, n in line:
        ident = n["source_ids"][0]
        attack = evidence["attacks"].get(ident, {})
        if prev and prev[1] == a and prev[2]["pitch"] == n["pitch"] and attack:
            odd = (a - starts[bisect_right(starts, a) - 1]) % 2 == 1
            weak = not (attack["paired"] or attack["game"] or attack["transient"])
            if (
                e["score_material"].get("version", 1) >= 3
                and prev[1] - prev[0] == 1
                and odd
                and one_articulation(e, prev[0], a, n["pitch"])
            ):
                add(
                    "join",
                    a,
                    b,
                    ident,
                    "one recorded attack in a consecutive same-note doublet",
                    True,
                    preceding=prev[2]["source_ids"][0],
                    measured=attack,
                )
                prev = (a, b, n)
                continue
            if corroborate and (not weak or attack["continuous"] < independent):
                prev = (a, b, n)
                continue
            if (odd or min(b - a, prev[1] - prev[0]) <= 2 or attack["continuous"]) and not attack["paired"]:
                add(
                    "join",
                    a,
                    b,
                    ident,
                    "same pitch; attack evidence in the two views",
                    weak,
                    preceding=prev[2]["source_ids"][0],
                    measured=attack,
                )
        prev = (a, b, n)
    by_start = {a: (b, n) for a, b, n in line}
    for case in evidence["proposals"]:
        kind = case["kind"]
        a = case["written_tick"] // GRID if case["written_tick"] is not None else None
        original = case.get("written_id")
        measured = case.get("measured_source")
        paired = case.get("paired_detectors", {})
        votes = {
            k: [
                v.get("finding"),
                v.get("semitones_from_reference"),
                v.get("sustained_across_attack"),
            ]
            for k, v in case["views"].items()
        }
        if measured and kind in ("pitch", "missing"):
            n = lookup[measured]
            start = a if a in by_start else max(0, round(seconds_to_tick(e, n["start"]) / GRID))
            end = (
                by_start[a][0]
                if a in by_start
                else min(length, max(start + 1, round(seconds_to_tick(e, n["end"]) / GRID)))
            )
            if kind == "missing" and start < length and cells["Lead"][start] is not None:
                existing = cells["Lead"][start]
                if existing["pitch"] == n["pitch"] or (start and cells["Lead"][start - 1] is not existing):
                    continue
            agree = sum(
                v[0] == "stable_offset"
                and case.get("written_pitch") is not None
                and v[1] == n["pitch"] - case["written_pitch"]
                for v in votes.values()
            )
            if 48 <= n["pitch"] <= 84 and (paired or agree or kind == "missing"):
                extra = {}
                default = bool(paired and agree >= 2)
                if metrical and kind == "missing":
                    window = min(.09, .6 * (tick_to_seconds(e, (start+2)*GRID) - tick_to_seconds(e, start*GRID)))
                    heard = missing_attack_views(case, n["pitch"], n["start"], window)
                    extra["waveform_attacks"] = heard
                    resting = not any(cells["Lead"][start:end])
                    default = bool(resting and case.get("section") in ("voice", "layered voices") and
                                   (len(heard) >= 2 or heard and paired))
                add(
                    kind,
                    start,
                    end,
                    original,
                    "recording pitch and detector consensus",
                    default,
                    source=measured,
                    pitch=n["pitch"],
                    paired=bool(paired),
                    measured=votes,
                    **extra,
                )
        elif kind == "onset" and a in by_start:
            times = onset_measurements(case)
            if corroborate:
                attack_cells = [round(seconds_to_tick(e, t) / GRID) for t in times]
                if len(times) < 2 or max(attack_cells, default=0) - min(attack_cells, default=0) > 1:
                    continue
            if times:
                target = round(seconds_to_tick(e, median(times)) / GRID)
                if target != a and abs(target - a) <= 2 and 0 <= target < by_start[a][0]:
                    entries = [v["independent_entry"]["attack"] for v in case["views"].values()
                               if v.get("independent_entry")]
                    default = (metrical and len(entries) >= 2 and max(times)-min(times) < .065 and
                               not evidence["attacks"].get(original, {}).get("transient") and
                               all(abs(tick_to_seconds(e, target*GRID) - t) < abs(tick_to_seconds(e, a*GRID) - t)
                                   for t in entries))
                    add(
                        "move",
                        a,
                        by_start[a][0],
                        original,
                        "observed vocal onset",
                        default,
                        target=target,
                        sources=len(times),
                    )
        elif kind == "extra" and a in by_start and f"join-{a}" not in options:
            if corroborate:
                support = evidence["attacks"].get(original, {})
                if support.get("paired") or support.get("transient") or len(votes) < independent:
                    continue
            add(
                "omit",
                a,
                by_start[a][0],
                original,
                "competing silence or held note",
                False,
                measured=votes,
            )
    if e["score_material"].get("version", 1) >= 6:
        for a, b, n in line:
            ident = n["source_ids"][0]
            times = evidence["attacks"].get(ident, {}).get("pitched_entries", {})
            target = agreed_entry(e, a, b, lookup[ident], times)
            if target is not None and not any(f"{kind}-{a}" in options for kind in ("omit", "join", "pitch")):
                add("move", a, b, ident, "same-pitch attack in two isolated voices and detector envelope",
                    True, target=target, sources=len(times)+1, waveform_attacks=times)
    whistle = list(runs(cells["Whistle"]))
    for i, (a, b, n) in enumerate(whistle):
        if e.get("provenance", {}).get("foreground", {}).get("flute_identity") == "provided stem":
            continue
        source = lookup[n["source_ids"][0]]
        regions = e.get("provenance", {}).get("foreground", {}).get("flute_regions", [])
        measured = source.get("observed_start", source["start"])
        if (
            corroborate
            and regions
            and "competing_pitch" in source.get("uncertainties", [])
            and source["end"] - source["start"] < 0.2
            and not any(lo - 0.025 <= measured <= hi + 0.025 for lo, hi, *_ in regions)
        ):
            add(
                "wind",
                a,
                b,
                source["id"],
                "uncertain short attack outside the instrument detection region",
                True,
                overlap_with_lead=False,
            )
            continue
        isolated = (not i or a - whistle[i - 1][1] > 4) and (
            i + 1 == len(whistle) or whistle[i + 1][0] - b > 4
        )
        same = any(v and v["pitch"] % 12 == n["pitch"] % 12 for v in cells["Lead"][a:b])
        if isolated and (b - a <= 2 or same):
            add(
                "wind",
                a,
                b,
                n["source_ids"][0],
                "isolated instrument attribution",
                same and b - a <= 2,
                overlap_with_lead=same,
            )
    if e["score_material"].get("version", 1) >= 4:
        # Wordless countervoices can accompany a wind solo. Offer reversible casting only
        # inside sustained, independently identified wind with a sparse lexical context.
        prov = e.get("provenance", {})
        lexical = [word for word in prov.get("word_activity", {}).get("intervals", []) if not word["vowel"]]
        identity = prov.get("foreground", {})
        tags = identity.get("vocal_timbre", [])
        for a, b, n in line:
            source = lookup[n["source_ids"][0]]
            t = (source["start"] + source["end"]) / 2
            region = next(
                (
                    (x, y)
                    for x, y, confidence in identity.get("flute_regions", [])
                    if x <= t <= y and confidence >= whistle_min_confidence
                ),
                None,
            )
            if not region or not tags or len(lexical) < 6:
                continue
            x, y = region
            # Allow instrumental breaths. In a duet a syllabic entrance and its sustained tail stay on Lead.
            wind = sum(
                max(
                    0,
                    min(t + 1.5, lookup[v["source_ids"][0]]["end"])
                    - max(t - 1.5, lookup[v["source_ids"][0]]["start"]),
                )
                for _, _, v in whistle
            )
            if wind < 0.55 or sum(abs(w["start"] - source["start"]) < 2.2 for w in lexical) >= 3:
                continue
            if any(
                abs(w["start"] - source["start"]) < 0.22 and w["end"] >= source["end"] - 0.09 for w in lexical
            ):
                continue
            _, wind_tag, sung_tag = min(tags, key=lambda v: abs(v[0] - t))
            if sung_tag < 0.10 and wind_tag < 0.45:
                continue
            add(
                "underlay",
                a,
                b,
                source["id"],
                "wind solo with a separate wordless vocal candidate",
                True,
                pitch=n["pitch"],
                measured=dict(
                    wind_seconds=round(wind, 2),
                    voice_timbre=round(sung_tag, 2),
                    flute_in_vocal_stem=round(wind_tag, 2),
                ),
            )
    return options


def apply_vocal_reading(e, cells, options, selected):
    if len(set(selected)) != len(selected) or set(selected) - options.keys():
        raise ValueError("Unknown or duplicate recording interpretation")
    lookup = {n["id"]: n for n in e["notes"]}
    roles = {}
    for op in sorted(
        (options[key] for key in selected),
        key=lambda x: (x["kind"] == "underlay", x["start"], x["kind"]),
    ):
        a, b, kind = op["start"], op["end"], op["kind"]
        row = cells["Whistle" if kind == "wind" else "Lead"]
        original = op["original"]
        if original and (not row[a] or original not in row[a]["source_ids"]):
            continue
        if kind == "join":
            if not a or not row[a - 1] or row[a - 1]["pitch"] != row[a]["pitch"]:
                continue
            previous = row[a - 1]
            previous["source_ids"] = list(dict.fromkeys(previous["source_ids"] + row[a]["source_ids"]))
            row[a:b] = [previous] * (b - a)
        elif kind == "move":
            new = op["target"]
            previous = row[a - 1] if a else None
            if new < a and previous and any(n is not previous for n in row[new:a]):
                continue
            current = row[a]
            if new > a:
                row[a:new] = [previous] * (new - a)
            row[new:b] = [current] * (b - new)
        elif kind in ("pitch", "missing"):
            src = lookup[op["source"]]
            ev = event(src["pitch"], "lead", 82, "", [src["id"]], src["confidence"])
            if kind == "missing":
                while b > a + 1 and row[b - 1] and row[b - 1] is not row[a]:
                    b -= 1
            row[a:b] = [ev] * (b - a)
            roles[src["id"]] = dict(role="lead", reason=op["reason"])
        else:
            if kind == "underlay":
                roles[original] = dict(role="backing_candidate", reason=op["reason"])
            row[a:b] = [None] * (b - a)
    return roles
