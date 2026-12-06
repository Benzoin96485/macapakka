"""Spell a recorded group of three on the shared beat, preserving its source identities."""

from .music import GRID, TPQ, seconds_to_tick


def triplet_spans(events, ticks, beat, length):
    """Return three equal written attacks when their observed timing favours that division.

    The source attacks are in unrounded score ticks. A triplet must close on the same
    metrical boundary, with a substantially better fit than the nearest binary reading.
    """
    result = {}
    i = 0
    while i + 2 < len(events):
        group = events[i:i + 3]
        if any(n["pitch"] is None or n.get("tie_stop") or not n.get("source_ids") for n in group):
            i += 1
            continue
        at = group[0]["offset"]
        ids = [n["source_ids"][0] for n in group]
        if at % beat or any(k not in ticks for k in ids) or len(set(ids)) != 3:
            i += 1
            continue
        observed = [ticks[k] for k in ids]
        for span in (beat, 2 * beat):
            if span not in (TPQ, 2 * TPQ) or at + span > length:
                continue
            end = group[-1]["offset"] + group[-1]["duration"]
            if end < at + span or group[-1]["offset"] >= at + span:
                continue
            ideal = [at + j * span // 3 for j in range(3)]
            differences = [abs(t - p) for t, p in zip(observed, ideal)]
            if any(abs(n["offset"] - p) > GRID / 2 for n, p in zip(group, ideal)):
                continue
            binary = sum(abs(t - round(t / GRID) * GRID) for t in observed[1:])
            if (differences[0] > .115 * beat or max(differences[1:]) > .16 * (span / 3)
                    or sum(differences[1:]) + .09 * GRID >= binary):
                continue
            result[i] = span
            break
        i += 3 if i in result else 1
    return result


def spell_triplets(events, ticks, beat, length):
    groups = triplet_spans(events, ticks, beat, length)
    out = []
    i = 0
    while i < len(events):
        span = groups.get(i)
        if not span:
            out.append(events[i])
            i += 1
            continue
        base = events[i]["offset"]
        for j, n in enumerate(events[i:i+3]):
            member = dict(n, offset=base + j * span // 3, duration=span // 3, triplet=j + 1)
            out.append(member)
        end = n["offset"] + n["duration"]
        if end > base + span:
            member["tie_start"] = True
            out.append(dict(n, offset=base + span, duration=end - base - span, tie_stop=True))
        i += 3
    return out


def notate_foreground(score, e):
    sources = {n["id"]: n for n in e["notes"]}
    def onset(k):
        n = sources[k]
        if (e.get("score_material", {}).get("version", 1) >= 6 and n.get("onset_basis") == "detector and envelope"
                and abs(n.get("observed_start", n["start"]) - n["start"]) <= .09):
            return n.get("observed_start", n["start"])
        return n["start"]
    for part in ("Lead", "Whistle"):
        for i, bar in enumerate(score["bars"]):
            row = score["score"][part][i]
            ticks = {k: seconds_to_tick(e, onset(k)) - bar["start_tick"]
                     for n in row for k in n.get("source_ids", ()) if k in sources}
            score["score"][part][i] = spell_triplets(row, ticks, 4 * TPQ // bar["denominator"],
                                                     bar["duration_ticks"])


def valid_members(events):
    """Validate the complete bracket, including beam position, duration, and both neighbours."""
    positions = set()
    for i, n in enumerate(events):
        if n.get("triplet") != 1:
            continue
        group = events[i:i+3]
        d = n["duration"]
        if (d in (TPQ // 3, 2 * TPQ // 3) and n["offset"] % TPQ == 0 and len(group) == 3
                and all(e.get("triplet") == j+1 and e["duration"] == d and e["pitch"] is not None
                        and e["offset"] == n["offset"] + j * d for j, e in enumerate(group))):
            positions.update(range(i, i+3))
    return positions
