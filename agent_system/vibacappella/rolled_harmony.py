"""Score the audible contour above a rolled bed, on the notated conducting pulse."""

from bisect import bisect_right
from itertools import pairwise

from .ensemble_balance import agreed_triad
from .harmonic_reading import INTERVALS, parse
from .music import GRID, TPQ


def pulse(bar):
    unit = 4 * TPQ // bar["denominator"]
    return (
        unit * 3
        if bar["denominator"] == 8
        and bar["numerator"] >= 6
        and bar["numerator"] % 3 == 0
        else unit
    )


def roll_chart(e, bar, chords):
    """Retain independently supported changes within the bar, at a rate the choir can articulate."""
    base = bar["number"] - 1
    beat = pulse(bar) // GRID
    end = bar["duration_ticks"] // GRID
    row = e["score_material"]["balance"]["bars"][base]
    frames = e["score_material"]["frames"][base]
    result = [chords[0]]
    for i, change in enumerate(chords[1:], 1):
        at = change["at"]
        length = (chords[i + 1]["at"] if i + 1 < len(chords) else end) - at
        root, quality, bass = parse(change["symbol"])
        consensus = agreed_triad(row, at, frames)
        evidence = row["chord_readers"][bisect_right(row["at"], at) - 1]
        agreed_root = consensus is not None and consensus[0] == root
        single = any(parse(v)[:2] == (root, quality) for v in evidence.values())
        low = frames[at : at + length]
        low_support = sum(
            f[0][bass] > 0 and f[0][bass] >= 0.78 * max(f[0]) for f in low
        )
        if (
            length < beat
            or at % beat
            or at - result[-1]["at"] < beat
            or not (agreed_root or (single and 2 * low_support > len(low)))
        ):
            continue
        if parse(result[-1]["symbol"]) != (root, quality, bass):
            result.append(change)
    return result


def corroborated_roll(e, bar, proposed, first_reading):
    """An arranger changing the heard bass needs positive evidence for the new harmony."""
    if not first_reading or proposed == first_reading:
        return proposed
    material = e["score_material"]
    index = bar["number"] - 1
    row = material["balance"]["bars"][index]
    frames = material["frames"][index]
    first = next(
        s["bars"][0]
        for s in e["performance_sections"]
        if s["bars"][0] <= bar["number"] <= s["bars"][1]
    )
    raw = material["keyboard"].get(str(first), {})
    strong = [
        n
        for lane in ("top", "inner")
        for n in raw.get(lane, ())
        if len(n["source_ids"]) >= 2
        and n["strength"] >= 0.65
        and n["end_tick"] - n["start_tick"] >= pulse(bar) // 2
    ]
    offsets = sorted({c["at"] for c in proposed + first_reading})
    end = bar["duration_ticks"] // GRID
    result = []

    def at(changes, offset):
        return next(c["symbol"] for c in reversed(changes) if c["at"] <= offset)

    def members(parsed):
        return {(parsed[0] + i) % 12 for i in INTERVALS[parsed[1]]}

    for start, stop in zip(offsets, offsets[1:] + [end]):
        new, heard = at(proposed, start), at(first_reading, start)
        nxt, prior = parse(new), parse(heard)
        proposed_pcs, prior_pcs = members(nxt), members(prior)
        # Keep expressive extensions on the same rooted sonority. A changed
        # fundamental, inversion or opposing major/minor third is a fresh claim.
        needs_evidence = (
            nxt[0] != prior[0]
            or nxt[2] != prior[2]
            or (
                (3 in INTERVALS[nxt[1]] and 4 in INTERVALS[prior[1]])
                or (4 in INTERVALS[nxt[1]] and 3 in INTERVALS[prior[1]])
            )
        )
        if needs_evidence:
            beats = [i for i, t in enumerate(row["at"]) if start <= t < stop]
            agreements = sum(
                agreed_triad(row, row["at"][i], frames) == nxt[:2] for i in beats
            )
            bass = nxt[2]
            db = row["dbfs"]
            audible = db.get("bass") and any(
                db["bass"][i] >= db["accompaniment"][i] - 16 for i in beats
            )
            low = frames[start:stop]
            fundamentals = sum(
                f[0][bass] > 0
                and f[0][bass] >= 0.75 * max(f[0])
                and f[3][bass] > 0
                and f[3][bass] >= 0.82 * max(f[3])
                for f in low
            )
            confirmed_bass = (
                audible and 2 * fundamentals > len(low) and bass != prior[2]
            )
            a, z = bar["start_tick"] + start * GRID, bar["start_tick"] + stop * GRID
            pitches = {
                n["pitch"] % 12
                for n in strong
                if min(n["end_tick"], z) - max(n["start_tick"], a) >= pulse(bar) // 2
            }
            spelled = len(pitches & proposed_pcs) >= 3 and len(
                pitches & proposed_pcs
            ) > len(pitches & prior_pcs)
            if not (
                agreements
                and 2 * agreements >= len(beats)
                or confirmed_bass
                or (spelled and nxt[2] == nxt[0])
            ):
                new = heard
        if not result or parse(result[-1]["symbol"]) != parse(new):
            result.append(dict(at=start, symbol=new))
    return result


def source_chords(e, bar):
    """Supply guide harmony for cast previews before the arranger writes the chart."""
    material = e["score_material"]
    row = material["balance"]["bars"][bar["number"] - 1]
    return [
        dict(at=at, symbol=next(iter(r.values())))
        for at, r in zip(row["at"], row["chord_readers"])
        if r and len({parse(s)[:2] for s in r.values()}) == 1
    ]


def exposed_pickup(bar, raw):
    a, length = bar["start_tick"], bar["duration_ticks"]
    return (
        length < pulse(bar)
        and any(a <= n["start_tick"] < a + length for n in raw.get("top", ()))
        and not any(
            a <= n["start_tick"] < a + length
            for k in ("inner", "foot")
            for n in raw.get(k, ())
        )
    )


def fading_release(e, bar, lanes):
    """A single steadily dying sonority at the end can be sung as one release."""
    i = bar["number"] - 1
    row = e["score_material"]["balance"]["bars"][i]
    db = row["dbfs"]["accompaniment"]
    if len(db) < 2 or db[-1] > db[0] - 8:
        return False
    agreement = [agreed_triad(row, at) for at in row["at"]]
    if agreement[0] is None or any(v != agreement[0] for v in agreement):
        return False
    start, end = bar["start_tick"], bar["start_tick"] + bar["duration_ticks"]
    beat = pulse(bar)
    return not any(
        start + beat <= n["start_tick"] < end
        and n["end_tick"] - n["start_tick"] >= beat
        and len(n["source_ids"]) >= 2
        for n in lanes.get("top", ())
    )


def supported_bass(e, bars, notes):
    """Keep a low note on a fading accompaniment only when the fundamental is audible."""
    material = e["score_material"]
    starts = [bar["start_tick"] for bar in bars]
    kept = []
    for n in notes:
        b = bars[bisect_right(starts, n["start_tick"]) - 1]
        row = material["balance"]["bars"][b["number"] - 1]
        at = (n["start_tick"] - b["start_tick"]) // GRID
        beat = bisect_right(row["at"], at) - 1
        db = row["dbfs"]["accompaniment"]
        levels = row["dbfs"].get("bass")
        pc = n["pitch"] % 12
        span = max(1, (n["end_tick"] - n["start_tick"]) // GRID)
        frames = material["frames"][b["number"] - 1][at : at + span]
        decaying = db[beat] <= max(db[: beat + 1]) - 8
        low = sum(f[0][pc] > 0 and f[0][pc] >= 0.70 * max(f[0]) for f in frames)
        bass = sum(f[3][pc] > 0 and f[3][pc] >= 0.78 * max(f[3]) for f in frames)
        voiced = levels is not None and levels[beat] >= db[beat] - 16
        agreement = agreed_triad(row, at)
        member = not agreement or (pc - agreement[0]) % 12 in INTERVALS[agreement[1]]
        if (not decaying and member) or (
            2 * low >= len(frames)
            and low
            and (
                (voiced and 2 * bass >= len(frames))
                or (member and len(n["source_ids"]) >= 2)
            )
        ):
            kept.append(n)
    return kept


def rolled_layers(e, bar, raw, chords):
    """Sing the top or an independent inner note; leave rapid chord members to sustained harmony."""
    base = bar["start_tick"]
    stop = base + bar["duration_ticks"]
    beat = pulse(bar)
    changes = [(base + c["at"] * GRID, parse(c["symbol"])) for c in chords]
    starts = [t for t, _ in changes]

    def fits(note, tick):
        i = bisect_right(starts, tick) - 1
        if i < 0:
            return True
        root, quality, _ = changes[i][1]
        return (note["pitch"] - root) % 12 in INTERVALS[quality]

    out = {"top": [], "inner": [], "foot": []}
    top = [n for n in raw.get("top", ()) if base <= n["start_tick"] < stop]
    if exposed_pickup(bar, raw):
        credible = [n for n in top if n["strength"] >= 0.54]
        if len(credible) == 2 and abs(credible[0]["pitch"] - credible[1]["pitch"]) <= 7:
            out["top"] = [
                dict(n, end_tick=min(n["end_tick"], z))
                for n, z in zip(credible, (credible[1]["start_tick"], stop))
            ]
        elif credible:
            n = max(credible, key=lambda v: v["strength"])
            out["top"] = [dict(n, end_tick=min(n["end_tick"], stop))]
        return out
    for a in range(base, stop, beat):
        z = min(a + beat, stop)
        heard = [n for n in top if a <= n["start_tick"] < z]
        if not heard:
            continue
        if e.get("score_material"):
            row = e["score_material"]["balance"]["bars"][bar["number"] - 1]
            slot = bisect_right(row["at"], (a - base) // GRID) - 1
            levels = row["dbfs"]["accompaniment"]
            if levels[slot] <= max(levels[: slot + 1]) - 8 and not any(
                n["end_tick"] - n["start_tick"] >= beat // 2
                and len(n["source_ids"]) >= 2
                for n in heard
            ):
                continue
        # An octave jumping around inside a fast roll is often resonance. Prefer
        # an attacked pitch with duration, agreement in multiple views or a repeated pulse.
        candidates = [
            n
            for n in heard
            if fits(n, n["start_tick"])
            and n["strength"] >= 0.60
            and (
                len(n["source_ids"]) >= 2
                or n["end_tick"] - n["start_tick"] >= beat // 2
            )
        ]
        if not candidates:
            continue

        def weight(n):
            pos = n["start_tick"]
            repetition = any(
                q["pitch"] == n["pitch"] and pos - beat <= q["start_tick"] < pos
                for q in top
            )
            return (
                min(1, (n["end_tick"] - pos) / beat)
                + 0.55 * n["strength"]
                + 0.28 * (len(n["source_ids"]) >= 2)
                + 0.22 * (pos == a)
                + 0.12 * repetition
            )

        n = max(candidates, key=weight)
        span = n["end_tick"] - n["start_tick"]
        # A held syncopation keeps its onset; an unpitched gap is not license to
        # anticipate an isolated note. A compact roll receives one shared attack.
        onset = (
            a
            if len(heard) > 1 and span < beat and heard[0]["start_tick"] - a <= GRID
            else n["start_tick"]
        )
        if not fits(n, onset):
            onset = n["start_tick"]
        end = min(stop, max(z, n["end_tick"]))
        for tick, _ in changes:
            if onset < tick < end and not fits(n, tick):
                end = tick
                break
        out["top"].append(dict(n, start_tick=onset, end_tick=end))
        # A measured, stepwise eighth which resolves into the next chord member
        # belongs to the tune, including when that middle note lies outside the triad.
        half = a + beat // 2
        middle = next(
            (
                m
                for m in heard
                if m["start_tick"] == half
                and m is not n
                and len(m["source_ids"]) >= 2
                and m["end_tick"] - half >= beat // 2
            ),
            None,
        )
        following = next((m for m in top if z <= m["start_tick"] <= z + GRID), None)
        if (
            middle
            and following
            and onset == a
            and n["start_tick"] == a
            and 0 < abs(n["pitch"] - middle["pitch"]) <= 2
            and 0 < abs(following["pitch"] - middle["pitch"]) <= 2
            and fits(following, following["start_tick"])
        ):
            out["top"][-1]["end_tick"] = half
            out["top"].append(dict(middle, end_tick=z))
    for a, b in pairwise(out["top"]):
        a["end_tick"] = min(a["end_tick"], b["start_tick"])
    # The independent inner voice needs a longer sounding note than the top.
    # A distinct held pedal may sound under more than one melodic attack.
    for n in raw.get("inner", ()):
        a, z = n["start_tick"], min(stop, n["end_tick"])
        if not (
            base <= a < stop
            and z - a >= beat
            and len(n["source_ids"]) >= 2
            and n["strength"] >= 0.68
        ):
            continue
        if (
            fits(n, a)
            and all(fits(n, t) for t in starts if a < t < z)
            and not any(
                q["pitch"] % 12 == n["pitch"] % 12
                and min(z, q["end_tick"]) - max(a, q["start_tick"]) >= (z - a) / 2
                for q in out["top"]
            )
        ):
            out["inner"].append(dict(n, end_tick=z))
    return out
