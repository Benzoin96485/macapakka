"""Read concert-pitch clips and fit singable inner lines into existing rests."""
from bisect import bisect_right
from collections import defaultdict
from functools import lru_cache
from itertools import combinations

from .music import GRID, active_notes, fill_rests, note, singing_range, sound_events, playback_seconds
from .phrasing import CHOIR, PITCHED, UPPER
from .workload import BREATH_SECONDS


def inspect_texture(score, start, end, offset=0, limit=24):
    """Measure sounding time; report the location and participants of each observation."""
    bars = score["bars"]
    if not 1 <= start <= end <= len(bars) or offset < 0 or not 1 <= limit <= 120:
        raise ValueError("Invalid clip range or observation page")
    starts = [b["start_tick"] for b in bars]
    lo, hi = starts[start-1], starts[end-1] + bars[end-1]["duration_ticks"]
    seconds = lru_cache(None)(lambda tick: playback_seconds(score, tick))
    changes = defaultdict(dict)
    changes[lo] = {}
    changes[hi] = {}
    regions = defaultdict(list)
    for part in PITCHED:
        previous = None
        for e in sound_events(score, part):
            a, b = e["start"], e["end"]
            if a >= hi:
                break
            if b > lo:
                changes[max(lo, a)][part] = e["pitch"]
                changes[min(hi, b)][part] = None
                if a >= lo and previous and previous["pitch"] == e["pitch"] and seconds(a)-seconds(previous["end"]) <= .5:
                    regions["reattack", (part,), (e["pitch"],)].append((a, a))
            previous = e
    distribution = [0.] * (len(UPPER) + 1)
    doubling = dict(unison=0., octave=0., bass_octave=0., any_octave=0.)
    live = {}
    boundaries = sorted(changes)
    for a, b in zip(boundaries, boundaries[1:]):
        live.update(changes[a])
        pitches = {p:q for p, q in live.items() if q is not None}
        upper = tuple(p for p in UPPER if p in pitches)
        elapsed = seconds(b)-seconds(a)
        distribution[len(upper)] += elapsed
        keys = []
        if len(upper) <= 1 and pitches:
            keys.append(("thin", upper, ()))
        for p, q in combinations((p for p in PITCHED if p in pitches), 2):
            distance = abs(pitches[p]-pitches[q])
            if distance % 12 == 0:
                kind = "unison" if distance == 0 else "bass_octave" if "Bass" in (p, q) else "octave"
                keys.append((kind, (p, q), (pitches[p], pitches[q])))
        active_doublings = {kind for kind, _, _ in keys if kind != "thin"}
        if active_doublings & {"octave","bass_octave"}:
            active_doublings.add("any_octave")
        for kind in active_doublings:
            doubling[kind] += elapsed
        for key in keys:
            spans = regions[key]
            if spans and spans[-1][1] == a:
                spans[-1] = (spans[-1][0], b)
            else:
                spans.append((a, b))
    observations = []
    for (kind, parts, pitches), intervals in regions.items():
        for a, b in intervals:
            first, last = bisect_right(starts, a), bisect_right(starts, max(a, b-1))
            observations.append(dict(kind=kind, bar=first, offset=a-starts[first-1],
                                     end_bar=last, end_offset=b-starts[last-1],
                                     parts=list(parts), pitches=list(pitches), seconds=round(seconds(b)-seconds(a), 3)))
    observations.sort(key=lambda item: (item["bar"], item["offset"], item["kind"], item["parts"]))
    return dict(bars=[start, end], seconds_by_active_upper_voices=[round(t, 3) for t in distribution],
                doubling_seconds={kind:round(t, 3) for kind, t in doubling.items()},
                observation_count=len(observations), observations=observations[offset:offset+limit])


def inner_pitches(score, part, a, b):
    """Chord tones which a resting S/A/T can hold throughout [a,b), independently of the foreground."""
    bars = score["bars"]
    if part not in UPPER or not 0 <= a < b <= bars[-1]["start_tick"] + bars[-1]["duration_ticks"]:
        raise ValueError("Select a soprano, alto or tenor interval inside the score")
    highlighted = True
    for bar in bars:
        start, stop = bar["start_tick"], bar["start_tick"] + bar["duration_ticks"]
        if start >= b:
            break
        if stop <= a:
            continue
        plan = score.get("phrase_plans", {}).get(str(bar["number"]), {})
        highlighted = highlighted and bool(plan.get("soprano_highlight"))
        if (plan.get("roles", {}).get(part) == "rest" or
                max(start, a) < start + plan.get("entry_ticks", 0) or
                min(stop, b) > stop - plan.get("release_ticks", 0)):
            return []
    allowed = set(range(12))
    for h in score["harmonies"]:
        if a < h["end_tick"] and b > h["start_tick"]:
            allowed.intersection_update(h["candidates"][h["selected"]]["pcs"])
    low, high = singing_range(part, highlighted)
    options = {n for n in range(low, high+1) if n % 12 in allowed}
    for other in PITCHED:
        for onset, release, ev in active_notes(score, other):
            if onset >= b:
                break
            if release <= a:
                continue
            if part == other:
                return []
            pitch = ev["pitch"]
            options.discard(pitch)
            if other != "Bass":
                options = {n for n in options if n % 12 != pitch % 12}
            if other in CHOIR:
                if CHOIR.index(part) < CHOIR.index(other):
                    options = {n for n in options if n > pitch}
                else:
                    options = {n for n in options if n < pitch}
    return sorted(options)


def add_inner_line(score, part, bar, offset, notes, reason, velocity=60, vowel="oo", last_bar=None,
                   max_phrase_seconds=10, first_bar=1):
    """Insert a connected editorial line, including cross-bar ties, only into available rests."""
    bars = score["bars"]
    last = len(bars) if last_bar is None else last_bar
    if part not in UPPER or not 1 <= first_bar <= bar <= last <= len(bars):
        raise ValueError("Choose Soprano, Alto or Tenor inside the clip")
    if type(offset) != int or offset % GRID or not 0 <= offset < bars[bar-1]["duration_ticks"]:
        raise ValueError("Offset must be a grid position in the start bar")
    if not notes or not reason.strip() or type(velocity) != int or not 1 <= velocity <= 127:
        raise ValueError("Provide pitches, a musical reason and a MIDI velocity")
    start = bars[bar-1]["start_tick"] + offset
    t = start
    limit = bars[last-1]["start_tick"] + bars[last-1]["duration_ticks"]
    staged = defaultdict(list)
    additions = []
    starts = [m["start_tick"] for m in bars]
    for item in notes:
        pitch, length = item["pitch"], item["duration"]
        if type(pitch) != int or type(length) != int or length < 2*GRID or length % GRID or t+length > limit:
            raise ValueError("Notes must fit the clip and last at least two grid units")
        options = inner_pitches(score, part, t, t+length)
        if pitch not in options:
            raise ValueError(f"No independent chord tone at MIDI {pitch} in {part} at tick {t}. Available pitches: {options}")
        additions.append((t, t+length, pitch))
        for i in range(bisect_right(starts, t)-1, bisect_right(starts, t+length-1)):
            m = bars[i]
            a, b = max(t, m["start_tick"]), min(t+length, m["start_tick"]+m["duration_ticks"])
            ev = note(pitch, a-m["start_tick"], b-a, "editorial", velocity=velocity,
                      syllable=vowel if a == start else "")
            if a > t:
                ev["tie_stop"] = True
            if b < t+length:
                ev["tie_start"] = True
            staged[i].append(ev)
        t += length
    existing = [(e["start"], e["end"], e["pitch"]) for e in sound_events(score, part)]
    combined = sorted(existing + additions)
    first = combined.index(additions[0])
    after = first + len(additions)
    joins = {}
    for i in range(max(1, first), min(len(combined), after+1)):
        left, right = combined[i-1:i+1]
        gap = playback_seconds(score, right[0]) - playback_seconds(score, left[1])
        if gap <= .5 and left[2] == right[2]:
            # Continue an existing editorial vowel only at a touching edge inside the editable clip.
            leading = i == first
            tick = right[0]
            nbr = bisect_right(starts, tick-1 if leading else tick)-1
            row = score["score"][part][nbr]
            edge = next((e for e in row if e["pitch"] == left[2] and bars[nbr]["start_tick"] +
                         e["offset"] + (e["duration"] if leading else 0) == tick), None)
            plan = score.get("phrase_plans", {}).get(str(nbr+1), {})
            if (left[1] != tick or i not in (first, after) or not first_bar <= nbr+1 <= last or
                    not edge or edge["role"] not in ("harmonic_support", "editorial") or edge["source_ids"] or
                    edge["syllable"] not in ("", vowel) or plan.get("articulation") == "rhythmic"):
                raise ValueError("This line would reattack the same pitch; sustain or leave a breath")
            updated = dict(edge)
            if leading:
                updated["tie_start"] = True
                first_event = staged[min(staged)][0]
                first_event.update(tie_stop=True, syllable="")
            else:
                staged[max(staged)][-1]["tie_start"] = True
                updated.update(tie_stop=True, syllable="")
            joins[nbr, edge["offset"]] = updated
        if gap < 2 and abs(left[2]-right[2]) > 9:
            raise ValueError("This line would create a large leap for the singer")
    head, tail = first, after-1
    while head and playback_seconds(score, combined[head][0])-playback_seconds(score, combined[head-1][1]) < BREATH_SECONDS-1e-9:
        head -= 1
    while tail+1 < len(combined) and playback_seconds(score, combined[tail+1][0])-playback_seconds(score, combined[tail][1]) < BREATH_SECONDS-1e-9:
        tail += 1
    if playback_seconds(score, combined[tail][1])-playback_seconds(score, combined[head][0]) > max_phrase_seconds + 1e-9:
        raise ValueError("Keep a breath in this singer's phrase")
    for i in sorted(set(staged) | {n for n, _ in joins}):
        old = [joins.get((i, e["offset"]), e) for e in score["score"][part][i] if e["pitch"] is not None]
        score["score"][part][i] = fill_rests([*old, *staged[i]], bars[i]["duration_ticks"])
    change = dict(tool="add_inner_line", part=part, bar=bar, offset=offset, notes=notes, reason=reason)
    score["decisions"].append(change)
    return change
