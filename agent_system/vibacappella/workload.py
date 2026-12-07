"""Rehearsal diagnostics measured on sounding attacks after ties, at the source tempo."""
from bisect import bisect_left, bisect_right
from collections import Counter
from functools import lru_cache
from itertools import combinations

from .music import TPQ, playback_seconds
from .phrasing import CHOIR, PITCHED

SHORT_SECONDS = .20
BREATH_SECONDS = .12


def tessitura(seconds_by_pitch):
    if not seconds_by_pitch:
        return []
    total = sum(seconds_by_pitch.values())
    bounds, elapsed = [], 0
    for pitch, duration in sorted(seconds_by_pitch.items()):
        elapsed += duration
        for percentile in (.1, .9)[len(bounds):]:
            if elapsed >= total * percentile:
                bounds.append(pitch)
    return bounds


def vocal_workload(score, sounding, start, end):
    bars = score["bars"]
    starts = [bar["start_tick"] for bar in bars]
    lo, hi = starts[start-1], starts[end-1] + bars[end-1]["duration_ticks"]

    @lru_cache(maxsize=None)
    def seconds(tick):
        return playback_seconds(score, tick)

    parts, warnings, attacks = {}, [], {}
    for part in ("Lead", *CHOIR):
        by_bar, pitch_seconds = {}, Counter()
        onsets = []
        last_pitch = last_onset = last_end = None
        short_run = repeated = short_count = quiet_gaps = 0
        cursor = lo
        for ev in sounding[part]:
            a, b, pitch = ev["start"], ev["end"], ev["pitch"]
            if a >= hi:
                break
            onset, release = seconds(a), seconds(b)
            short = release - onset < SHORT_SECONDS - 1e-9
            connected = last_end is not None and onset - last_end < BREATH_SECONDS - 1e-9
            short_run = (short_run + 1 if connected else 1) if short else 0
            repeated = repeated + 1 if connected and pitch == last_pitch and onset-last_onset <= .45 else 1
            quick_leap = last_onset is not None and onset-last_onset <= .30 and abs(pitch-last_pitch) >= 7
            last_pitch, last_onset, last_end = pitch, onset, release
            if b <= lo:
                continue
            quiet_gaps += seconds(max(lo, a)) - seconds(cursor) >= BREATH_SECONDS - 1e-9
            cursor = min(b, hi)
            pitch_seconds[pitch] += seconds(cursor) - seconds(max(a, lo))
            if a < lo:
                continue
            onsets.append(a)
            short_count += short
            number = bisect_right(starts, a)
            bar = by_bar.setdefault(number, dict(attacks=0, short_run=0, quick_repeats=0, quick_leaps=0))
            bar["attacks"] += 1
            bar["short_run"] = max(bar["short_run"], short_run)
            bar["quick_repeats"] = max(bar["quick_repeats"], repeated)
            bar["quick_leaps"] += quick_leap
        quiet_gaps += seconds(hi) - seconds(cursor) >= BREATH_SECONDS - 1e-9
        peak_rate = 0
        for number, measures in by_bar.items():
            b = bars[number-1]
            duration = seconds(b["start_tick"] + b["duration_ticks"]) - seconds(b["start_tick"])
            rate = measures["attacks"] / duration
            peak_rate = max(peak_rate, rate)
            if ((rate >= 4 and measures["attacks"] >= 4) or measures["short_run"] >= 4
                    or measures["quick_repeats"] >= 4 or measures["quick_leaps"]):
                plan = score.get("phrase_plans", {}).get(str(number), {})
                role = plan.get("bass", part) if part == "Bass" else plan.get("roles", {}).get(part, part)
                warnings.append(dict(code="vocal_workload", bar=number, part=part, phrase_role=role,
                                     attacks_per_second=round(rate, 2), **measures))
        parts[part] = dict(attacks=len(onsets), short_notes=short_count,
                           peak_bar_attacks_per_second=round(peak_rate, 2),
                           usable_rest_gaps=int(quiet_gaps), tessitura_midi=tessitura(pitch_seconds))
        attacks[part] = onsets

    for bar in bars[start-1:end]:
        base = bar["start_tick"]
        stop = base + bar["duration_ticks"]
        busiest = []
        offset = 0
        for a in range(base, stop, TPQ):
            b = min(a + TPQ, stop)
            duration = seconds(b) - seconds(a)
            busy = []
            for part in CHOIR:
                onsets = attacks[part]
                count = bisect_left(onsets, b) - bisect_left(onsets, a)
                if count >= 2 and count / duration >= 3:
                    busy.append(part)
            if len(busy) > len(busiest):
                busiest, offset = busy, a - base
        if len(busiest) >= 3:
            warnings.append(dict(code="simultaneous_vocal_motion", bar=bar["number"],
                                 offset=offset, parts=busiest))
    return parts, warnings


def ensemble_texture(score, sounding, start, end):
    """Measure unisons as elapsed music time; three voices on one pitch count once."""
    bars = score["bars"]
    starts = [b["start_tick"] for b in bars]
    lo, hi = starts[start-1], starts[end-1] + bars[end-1]["duration_ticks"]

    @lru_cache(maxsize=None)
    def seconds(tick):
        return playback_seconds(score, tick)

    spans, attacks, repeats, warnings = {}, {}, {}, []
    for part in (*PITCHED, "VP"):
        events = [ev for ev in sounding[part] if ev["start"] < hi and ev["end"] > lo]
        spans[part] = [(max(lo, ev["start"]), min(hi, ev["end"]), ev["pitch"]) for ev in events]
        attacks[part] = sum(ev["start"] >= lo for ev in events)
        repeats[part] = 0
        run = 1
        for a, b in zip(events, events[1:]):
            same = b["pitch"] == a["pitch"] and seconds(b["start"])-seconds(a["end"]) <= .5
            repeats[part] += int(same)
            run = run + 1 if same and seconds(b["start"])-seconds(a["start"]) < .35 else 1
            if part == "VP" and run == 4:
                bar = bisect_right(starts, b["start"])
                warnings.append(dict(code="vp_repeated_hit_run", bar=bar, offset=b["start"]-starts[bar-1],
                                     syllable=b["syllable"]))

    exact, octaves, by_pair = [], [], {}
    for p, q in combinations(PITCHED, 2):
        left, right = spans[p], spans[q]
        i = j = 0
        regions = []
        while i < len(left) and j < len(right):
            a, b, pitch = left[i]
            x, y, other = right[j]
            onset, release = max(a, x), min(b, y)
            if onset < release and pitch == other:
                if regions and regions[-1][1:] == (onset, pitch):
                    regions[-1] = (regions[-1][0], release, pitch)
                else:
                    regions.append((onset, release, pitch))
            elif onset < release and (pitch-other) % 12 == 0 and "Bass" not in (p, q):
                octaves.append((onset, release))
            i += b <= y
            j += y <= b
        if regions:
            by_pair[p + "/" + q] = round(sum(seconds(b)-seconds(a) for a, b, _ in regions), 3)
        for a, b, pitch in regions:
            exact.append((a, b))
            bar = bisect_right(starts, a)
            warnings.append(dict(code="voice_unison", parts=[p, q], pitch=pitch, bar=bar,
                                 offset=a-starts[bar-1], end_bar=bisect_right(starts, b-1),
                                 duration_ticks=b-a, seconds=round(seconds(b)-seconds(a), 3)))

    def elapsed(intervals):
        last_end, total = lo, 0.
        for a, b in sorted(intervals):
            if b > last_end:
                total += seconds(b) - seconds(max(a, last_end))
                last_end = b
        return round(total, 3)

    return dict(unison_seconds=elapsed(exact), unisons_by_pair_seconds=by_pair,
                octave_seconds_except_bass=elapsed(octaves), attacks=attacks,
                same_pitch_reattacks=repeats), warnings
