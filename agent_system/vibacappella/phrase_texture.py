"""Score-time inner lines and interlocking accompaniment drawn from a recording."""

from bisect import bisect_right
from collections import Counter, defaultdict
from itertools import pairwise
from statistics import median

from .music import GRID, TPQ, seconds_to_tick, singing_range


def recorded_answers(e):
    """Find short, jointly attested instrumental replies behind a sung or wind phrase.

    A separated note is eligible when another view supports the same attack and pitch,
    or the same rhythm and contour recur within the phrase. Leave the other beats open.
    """
    bars = e["bars"]
    starts = [b["start_tick"] for b in bars]
    grouped = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for n in e["notes"]:
        if (n["source"] not in ("piano", "other", "guitar", "accompaniment")
                or n["confidence"] < .47 or not 48 <= n["pitch"] <= 88):
            continue
        tick = seconds_to_tick(e, n["start"])
        i = bisect_right(starts, tick) - 1
        if i < 0:
            continue
        relative = tick - starts[i]
        # Eighth-note gestures can include a pickup. Keep the attack close to the observation.
        at = round(relative / (2 * GRID)) * 2 * GRID
        if abs(relative - at) > .72 * GRID or at >= bars[i]["duration_ticks"]:
            continue
        if seconds_to_tick(e, n["end"]) - tick < .8 * GRID:
            continue
        grouped[i][at][n["pitch"]].append(n)
    result = {}
    for section in e["performance_sections"]:
        if section["role"] in ("instrumental", "vocalise"):
            continue
        first, last = section["bars"]
        signatures = Counter()
        candidates = []
        for i in range(first - 1, last):
            b = bars[i]
            by_half = defaultdict(list)
            # Group by two conducting beats so a reply has a definite entrance and release.
            beat = 4 * TPQ // b["denominator"]
            if b["denominator"] == 8 and b["numerator"] % 3 == 0:
                beat *= 3
            for at, pitches in sorted(grouped[i].items()):
                def weight(item):
                    pitch, obs = item
                    return (min(2, len({n["source"] for n in obs})), max(n["confidence"] for n in obs),
                            -abs(pitch - 64))
                pitch, observations = max(pitches.items(), key=weight)
                strong = len({n["source"] for n in observations}) >= 2
                end = round(seconds_to_tick(e, median(n["end"] for n in observations)) / GRID) * GRID
                start = b["start_tick"] + at
                note = dict(start_tick=start, end_tick=min(b["start_tick"] + b["duration_ticks"],
                            max(start + 2 * GRID, min(end, start + beat))), pitch=pitch,
                            source_ids=[n["id"] for n in observations],
                            strength=max(n["confidence"] for n in observations))
                by_half[at // (2 * beat)].append((note, strong))
            for group in by_half.values():
                if not 2 <= len(group) <= 4:
                    continue
                notes = [n for n, _ in group]
                steps = tuple(b["pitch"] - a["pitch"] for a, b in pairwise(notes))
                if not any(steps) or max(map(abs, steps)) > 7:
                    continue
                for left, right in pairwise(notes):
                    left["end_tick"] = min(left["end_tick"], right["start_tick"])
                pattern = (steps, tuple(n["start_tick"] - notes[0]["start_tick"] for n in notes))
                signatures[pattern] += 1
                candidates.append((i, pattern, sum(s for _, s in group), notes))
        for i, pattern, votes, notes in candidates:
            if votes < 2 and signatures[pattern] < 2:
                continue
            result.setdefault(i + 1, []).append(notes)
    return result


def answer_part(notes, cells, scene):
    """Prefer one unoccupied inner singer and a gap or a held tone in the foreground."""
    start, end = notes[0]["start_tick"] // GRID, notes[-1]["end_tick"] // GRID
    for lead in ("Lead", "Whistle"):
        line = cells[lead]
        attacks = [n for i in range(start, end) if (n := line[i]) and (not i or n is not line[i-1])]
        if len(attacks) > 1:
            return None
        if any(line[n["start_tick"] // GRID] and
               line[n["start_tick"] // GRID]["pitch"] % 12 == n["pitch"] % 12 for n in notes):
            return None
    choices = []
    for part in dict.fromkeys([scene["inner"], "Tenor", "Alto", scene["top"]]):
        if any(cells[part][start:end]):
            continue
        lo, hi = singing_range(part)
        for shift in (-24, -12, 0, 12):
            if all(lo <= n["pitch"] + shift <= hi for n in notes):
                distance = abs(median(n["pitch"] + shift for n in notes) - (lo + hi) / 2)
                choices.append((distance + abs(shift) * .15 + (part != scene["inner"]), part))
    return min(choices)[1] if choices else None


def rhythmic_parts(bar, groove, scene):
    """Give the bass the kick pattern and a single inner singer a complementary accent."""
    size = bar["duration_ticks"] // GRID
    beat = max(2, round(16 / bar["denominator"]))
    if bar["denominator"] == 8 and bar["numerator"] % 3 == 0:
        beat *= 3
    if scene["texture"] == "held" or not groove.get("audible"):
        return {}
    hits = [(h["offset"] // GRID, h["kind"]) for h in groove.get("hits", [])]
    bass = {t for t, kind in hits if kind == "K" and t % 2 == 0 and 0 <= t < size}
    middle = {t for t, kind in hits if kind == "pf" and t % 2 == 0 and 0 < t < size} - bass
    if not middle and scene["texture"] == "lift":
        middle = set(range(beat // 2, size, beat * 2)) - bass
    accents = {"Bass": sorted(bass)[:3]}
    if scene["texture"] == "lift" and scene["support"]:
        singer = scene["inner"] if scene["inner"] in scene["support"] else scene["support"][-1]
        accents[singer] = sorted(middle)[:2]
    return accents


def cadence_singer(cells, scene, bars, targets, registers):
    """Re-enter a rested singer at a phrase ending when their guide tone is audible."""
    from .ensemble_score import CHOIR
    from .registered_lines import FIRST_PITCH

    if len(bars) < 3 or not scene["support"] or not registers:
        return None
    bar = bars[-1]
    a = bars[-3]["start_tick"] // GRID
    z = (bar["start_tick"] + bar["duration_ticks"]) // GRID
    voices = []
    for i, part in enumerate(CHOIR[:3]):
        if part in scene["support"] or any(cells[part][a:z]):
            continue
        col = targets[i] - FIRST_PITCH
        votes = 0
        for view in registers.values():
            if not view:
                continue
            frame = view[-1]
            if 0 <= col < len(frame) and frame[col] >= max(.16, .22 * max(frame)):
                votes += 1
        if votes >= 2:
            voices.append((votes, -i, part))
    return max(voices)[2] if voices else None


def ensemble_attacks(e):
    """Locate collective pitched attacks close to a beat in two instrumental views."""
    bars = e["bars"]
    starts = [b["start_tick"] for b in bars]
    clusters = defaultdict(lambda: defaultdict(list))
    for n in e["notes"]:
        if n["source"] not in ("bass", "guitar", "piano", "other", "accompaniment") or n["confidence"] < .5:
            continue
        tick = seconds_to_tick(e, n["start"])
        i = bisect_right(starts, tick) - 1
        if i < 0:
            continue
        bar = bars[i]
        beat = 4*TPQ // bar["denominator"]
        if bar["denominator"] == 8 and bar["numerator"] % 3 == 0:
            beat *= 3
        at = round((tick-starts[i])/beat) * beat
        if at < bar["duration_ticks"] and abs(tick-starts[i]-at) < .14 * beat:
            clusters[i][at // GRID].append(n)
    accents = {}
    for i, beats in clusters.items():
        strong = []
        for at, notes in beats.items():
            pitches = {n["pitch"] for n in notes}
            count = len({p % 12 for p in pitches})
            if (count >= 3 and max(pitches)-min(pitches) >= 9 and len({n["source"] for n in notes}) >= 2):
                strong.append((count + (at == 0), at))
        if strong:
            accents[bars[i]["number"]] = max(strong)[1]
    return accents


def choral_entries(bar, section, scene, registers, groove):
    """Score a pedal, an upper line and a guide tone against an audible accompaniment.

    In a thin verse, the answering singer enters after the sustained pair. A layered
    or rhythmic backing brings all three upper singers in together at a phrase arrival.
    """
    from .registered_lines import FIRST_PITCH

    if section["role"] not in ("voice", "layered voices", "flute", "vocalise") or not registers:
        return {}
    votes = Counter()
    for frames in registers.values():
        if not frames:
            continue
        # The stored absolute-register spectrum begins at MIDI 41.
        levels = frames[0][48-FIRST_PITCH:79-FIRST_PITCH]
        if not levels:
            continue
        threshold = max(.15, .24 * max(levels))
        votes.update({(i+48) % 12 for i, level in enumerate(levels) if level >= threshold})
    classes = {pc for pc, count in votes.items() if count >= min(2, len(registers))}
    if len(classes) < 2:
        return {}
    beat = max(2, round(16 / bar["denominator"]))
    if bar["denominator"] == 8 and bar["numerator"] % 3 == 0:
        beat *= 3
    size = bar["duration_ticks"] // GRID
    if size < beat:
        return {}
    first, last = section["bars"]
    third = next(p for p in ("Soprano", "Alto", "Tenor") if p not in (scene["top"], scene["inner"]))
    entries = {scene["inner"]: 0, third: 0}
    full = section["role"] == "layered voices" or groove.get("audible") or len(classes) >= 3
    if full:
        entries[scene["top"]] = 0 if bar["number"] != first or groove.get("audible") else min(beat, size-beat)
    elif size >= 2 * beat and (bar["number"] == last or section.get("vocal_occupation", 1) < .7):
        entries[scene["top"]] = size-beat
    return entries
