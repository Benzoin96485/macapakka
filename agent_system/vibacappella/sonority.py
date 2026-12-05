"""Review sounding harmony, the lead's embellishments and accompaniment attacks on the same clock."""

from bisect import bisect_right
from collections import Counter
from itertools import combinations, pairwise

from .music import EXPOSED_INTERVALS, sound_events, playback_seconds
from .phrasing import CHOIR, PITCHED, UPPER


def melodic_function(line, i, chord):
    if not 0 < i < len(line) - 1:
        return "melody_colour"
    left, ev, right = line[i - 1 : i + 2]
    if left["end"] != ev["start"] or ev["end"] != right["start"]:
        return "melody_colour"
    a, p, b = (n["pitch"] for n in (left, ev, right))
    if a % 12 in chord and b % 12 in chord and 0 < abs(p - a) <= 2 and 0 < abs(b - p) <= 2:
        if a == b:
            return "neighbour"
        if (p - a) * (b - p) > 0:
            return "passing"
    return "melody_colour"


def sonority_summary(report):
    return {k: report[k] for k in ("counts", "close_interval_seconds")}


def inspect_sonority(score, evidence, start, end, offset=0, limit=40, sounding=None):
    bars = score["bars"]
    if not 1 <= start <= end <= len(bars) or offset < 0 or not 1 <= limit <= 120:
        raise ValueError("Choose a score window and a valid observation page")
    lo = bars[start - 1]["start_tick"]
    last = bars[end - 1]
    hi = last["start_tick"] + last["duration_ticks"]
    starts = [b["start_tick"] for b in bars]
    sounding = sounding or {p: sound_events(score, p) for p in PITCHED}
    ids = {n["id"]: n for n in evidence["notes"]}
    harmonies = [h for h in score["harmonies"] if h["start_tick"] < hi and lo < h["end_tick"]]
    ends = [h["end_tick"] for h in harmonies]
    lead = sounding["Lead"]
    lead_starts = [n["start"] for n in lead]
    changes = {lo: {}, hi: {}}
    observations = []
    counts = Counter()
    pitches_by_bar = {}
    attacks = Counter()
    for part in PITCHED:
        for i, n in enumerate(sounding[part]):
            a, b, p = n["start"], n["end"], n["pitch"]
            if a >= hi:
                break
            if b <= lo:
                continue
            changes.setdefault(max(lo, a), {})[part] = p
            changes.setdefault(min(hi, b), {})[part] = None
            if lo <= a:
                attacks[part] += 1
                refs = [ids[k] for k in n.get("source_ids", []) if k in ids]
                if (
                    part in UPPER
                    and n["role"] == "piano"
                    and not n.get("syllable")
                    and refs
                    and all(
                        r.get("source") in ("piano", "guitar")
                        and not r.get("attribution")
                        and not r.get("phrase_feature")
                        for r in refs
                    )
                ):
                    # Keep only attacks that really occur under the lead rather than a fill in its rest.
                    previous = bisect_right(lead_starts, a) - 1
                    if previous >= 0 and a < lead[previous]["end"]:
                        pitches_by_bar.setdefault((bisect_right(starts, a), part), []).append((a, p))
            for j in range(bisect_right(ends, max(lo, a)), len(harmonies)):
                h = harmonies[j]
                if h["start_tick"] >= b:
                    break
                x, y = max(a, h["start_tick"], lo), min(b, h["end_tick"], hi)
                if x >= y:
                    continue
                c = h["candidates"][h["selected"]]
                if p % 12 in c["pcs"]:
                    continue
                if part == "Bass" and p % 12 == c["bass_pc"]:
                    kind = "written_slash_bass"
                elif part in ("Lead", "Whistle") or n["role"] == "vocal_backing":
                    kind = melodic_function(sounding[part], i, set(c["pcs"]))
                elif n["role"] == "instrumental_line" or any(ids.get(k, {}).get("phrase_feature") for k in n.get("source_ids", [])):
                    kind = "source_motif_colour"
                else:
                    kind = "accompaniment_nonchord"
                observations.append(
                    dict(
                        kind=kind,
                        bar=bisect_right(starts, x),
                        tick=x,
                        end_tick=y,
                        part=part,
                        pitch=p,
                        chord=c["symbol"],
                        role=n["role"],
                        source_ids=n.get("source_ids", []),
                        attack_tick=a,
                    )
                )
                counts[kind] += 1
    for (bar, part), line in pitches_by_bar.items():
        plan = score.get("phrase_plans", {}).get(str(bar), {})
        counterline = (
            plan.get("lead_relation") == "counterline" and plan.get("roles", {}).get(part) == "line"
        )
        if len(line) >= 3 and plan.get("articulation") != "rhythmic" and not counterline:
            turns = [(q > p) - (q < p) for (_, p), (_, q) in pairwise(line) if p != q]
            counts["busy_under_lead"] += 1
            observations.append(
                dict(
                    kind="busy_under_lead",
                    bar=bar,
                    tick=line[0][0],
                    part=part,
                    attacks=len(line),
                    turns=sum(a != b for a, b in pairwise(turns)),
                    pitches=[p for _, p in line],
                )
            )
    # Merge consecutive slices of the same sounding pair, including chord changes in the names.
    for h in harmonies:
        changes.setdefault(max(lo, h["start_tick"]), {})
    active = {}
    spans = {}
    exposed = 0.0
    for a, b in pairwise(sorted(changes)):
        active.update(changes[a])
        live = [(part, pitch) for part, pitch in active.items() if pitch is not None]
        j = bisect_right(ends, a)
        if j == len(harmonies) or harmonies[j]["start_tick"] > a:
            continue
        h = harmonies[j]
        chord = h["candidates"][h["selected"]]["symbol"]
        hit = False
        for (v, p), (w, q) in combinations(live, 2):
            kind = EXPOSED_INTERVALS.get(abs(p - q))
            if not kind or not (v in CHOIR or w in CHOIR):
                continue
            hit = True
            key = tuple(sorted(((v, p), (w, q)))) + (kind, chord)
            row = spans.get(key)
            if row and row["end_tick"] == a:
                row["end_tick"] = b
            else:
                row = dict(
                    kind=kind,
                    bar=bisect_right(starts, a),
                    tick=a,
                    end_tick=b,
                    parts=[v, w],
                    pitches=[p, q],
                    chord=chord,
                )
                observations.append(row)
                spans[key] = row
                counts[kind] += 1
        if hit:
            exposed += playback_seconds(score, b) - playback_seconds(score, a)
    observations.sort(key=lambda n: (n["tick"], n["kind"]))
    return dict(
        bars=[start, end],
        attacks=dict(attacks),
        counts=dict(counts),
        close_interval_seconds=round(exposed, 3),
        total=len(observations),
        observations=observations[offset : offset + limit],
        next_offset=offset + limit if offset + limit < len(observations) else None,
    )
