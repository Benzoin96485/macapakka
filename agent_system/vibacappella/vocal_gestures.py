"""Reduce recorded keyboard attacks to singable lines and verify their printed realizations."""

from itertools import groupby, pairwise
from statistics import median

from .music import GRID, TPQ

TREATMENTS = ("outline", "block", "articulated")


def melodic_attacks(batch, neighbours, lo, hi):
    """A moving upper line against a pedal or homorhythmic chord has its own consonants."""
    if len(batch) < 2:
        return False
    pitches = [n["pitch"] for n in batch]
    if len(set(pitches)) < 2:
        return False
    times = [n["start_tick"] for n in batch]
    other = {n["start_tick"] for lane in neighbours for n in lane if lo <= n["start_tick"] < hi}
    # Staggered onsets between registers can all belong to one rolled chord.
    if other - set(times) - {lo}:
        return False
    steps = [abs(b - a) for a, b in pairwise(pitches)]
    if len(batch) >= 3:
        intervals = [b - a for a, b in pairwise(times)]
        return max(steps) <= 7 and max(intervals) == min(intervals)
    return (max(steps) <= 5 and len(other) <= 1
            and all(len(n["source_ids"]) >= 2 for n in batch))


def keyboard_reading(layers, bars, treatment, *, independent_lines=False):
    """Choose measured pitches at shared attacks. A sparse, evenly spaced tune keeps its subdivisions."""
    if treatment not in TREATMENTS:
        raise ValueError("Choose outline, block or articulated for the keyboard")
    result = {lane: [] for lane in layers}
    for bar in bars:
        a, z = bar["start_tick"], bar["start_tick"] + bar["duration_ticks"]
        beat_unit = 4 * TPQ // bar["denominator"]
        compound = bar["denominator"] == 8 and bar["numerator"] >= 6 and bar["numerator"] % 3 == 0
        unit = 3 * beat_unit if compound else beat_unit
        by_lane = {k: [n for n in v if a <= n["start_tick"] < z] for k, v in layers.items()}
        for lane, notes in by_lane.items():
            for beat, obs in groupby(notes, lambda n: (n["start_tick"] - a) // unit):
                batch = list(obs)
                lo = a + beat * unit
                hi = min(z, lo + unit)
                polyphonic = any(
                    lo <= n["start_tick"] < hi for k, values in by_lane.items() if k != lane for n in values
                )
                offsets = [n["start_tick"] - lo for n in batch]
                half = beat_unit if compound else max(GRID, unit // (2 * GRID) * GRID)
                on_halves = all(t % half == 0 for t in offsets)
                # Deliberately spaced melodic attacks survive even the block-chord treatment.
                measured_line = (
                    lane == "top"
                    and len(batch) <= 2
                    and on_halves
                    and len({n["pitch"] for n in batch}) == len(batch)
                )
                spread = polyphonic and (len(batch) > 1 or offsets[0] < half)
                quick_tune = (
                    treatment == "articulated"
                    and lane == "top"
                    and not polyphonic
                    and len(batch) >= 3
                    and len({n["pitch"] for n in batch}) >= 3
                    and len(set(b - a for a, b in pairwise(offsets))) == 1
                )
                if independent_lines and lane in ("top", "inner"):
                    quick_tune |= melodic_attacks(batch, [v for k, v in by_lane.items() if k != lane], lo, hi)
                if measured_line or quick_tune or (treatment == "articulated" and on_halves):
                    groups = [[n] for n in batch]
                elif treatment != "block" and (lane == "top" or not polyphonic) and len(batch) >= 2:
                    groups = [list(v) for _, v in groupby(batch, lambda n: (n["start_tick"] - lo) // half)]
                else:
                    groups = [batch]
                for g in groups:

                    def weight(n):
                        hold = min(unit, n["end_tick"] - n["start_tick"]) / unit
                        return (
                            n["strength"]
                            + 0.48 * hold
                            + 0.23 * ((n["start_tick"] - lo) % half == 0)
                            + (0.08 if lane == "top" and n is batch[-1] else 0)
                        )

                    best = max(g, key=weight)
                    offset = g[0]["start_tick"] - lo
                    if measured_line or quick_tune or treatment == "articulated" and on_halves:
                        start = lo + offset
                    elif spread and len(groups) == 1 and offset < half:
                        start = lo
                    else:
                        start = min(hi - GRID, lo + (offset // half) * half)
                    # Tie a rolled chord over its decays; allow a genuine silence between gestures.
                    release = min(hi, max(n["end_tick"] for n in g))
                    end = min(
                        hi,
                        max(
                            min(hi, start + half),
                            lo + round((release - lo) / half) * half,
                        ),
                    )
                    if quick_tune:
                        end = best["end_tick"]
                    elif max(n["end_tick"] for n in g) > hi:
                        end = max(n["end_tick"] for n in g)
                    same = [v for v in g if v["pitch"] == best["pitch"]]
                    result[lane].append(
                        dict(
                            best,
                            start_tick=start,
                            end_tick=end,
                            source_ids=list(dict.fromkeys(k for n in same for k in n["source_ids"])),
                        )
                    )
    for lane in result.values():
        for n, following in pairwise(lane):
            gap = following["start_tick"] - n["end_tick"]
            if gap < 0 or 0 < gap <= GRID:
                n["end_tick"] = following["start_tick"]
    return result


def melody_over_roll(lanes, bar):
    """Keep a distinct, sustained top tune over a rolled bed in the same measure."""
    base = bar["start_tick"]
    end = base + bar["duration_ticks"]
    beat = 4 * TPQ // bar["denominator"]
    if bar["denominator"] == 8 and bar["numerator"] >= 6 and bar["numerator"] % 3 == 0:
        beat *= 3
    notes = [n for n in lanes.get("top", ()) if base <= n["start_tick"] < end
             and n["end_tick"] - n["start_tick"] >= beat * 3 // 4 and len(n["source_ids"]) >= 2]
    kept = set()
    for i, (a, b) in enumerate(pairwise(notes)):
        gap = b["start_tick"] - a["start_tick"]
        if (0 < abs(b["pitch"] - a["pitch"]) <= 5 and beat * 3 // 4 <= gap <= 2 * beat
                and a["end_tick"] + beat // 2 >= b["start_tick"]):
            kept.update((i, i+1))
    return [dict(notes[i], end_tick=min(end, notes[i]["end_tick"])) for i in sorted(kept)]


def section_keyboard(e, key, scene, readings=None):
    raw = e["score_material"]["keyboard"].get(str(key))
    if not raw or e["score_material"].get("version", 1) < 4:
        return raw
    first, last = next(s["bars"] for s in e["performance_sections"] if s["bars"][0] == int(key))
    treatment = scene.get("keyboard", "outline")
    balance = e["score_material"].get("balance")
    if balance:
        identity = balance["instrumental"].get(str(key), {}).get("reading")
        if identity == "rolled harmony" and e["score_material"]["version"] >= 10:
            from .rolled_harmony import fading_release, rolled_layers, source_chords

            result = {lane: [] for lane in ("top", "inner", "foot")}
            for bar in e["bars"][first - 1 : last]:
                if bar["number"] == len(e["bars"]) and fading_release(e, bar, raw):
                    break
                chords = (
                    readings[bar["number"] - 1]["chords"]
                    if readings
                    else source_chords(e, bar)
                )
                for lane, notes in rolled_layers(e, bar, raw, chords).items():
                    result[lane].extend(notes)
            return result
        if identity == "atmospheric texture":
            return {lane: [] for lane in raw}
        if identity != "rolled harmony" and treatment == "block":
            treatment = "outline"
    result = keyboard_reading(raw, e["bars"][first - 1 : last], treatment,
                              independent_lines=e["score_material"]["version"] >= 5)
    if e["score_material"]["version"] >= 7:
        from .choral_reduction import block_passages
        blocks = block_passages(e)
        spans = [(bar["start_tick"], bar["start_tick"]+bar["duration_ticks"]) for bar in e["bars"][first-1:last]
                 if bar["number"] in blocks or (not balance and treatment == "block")]
        for lane in result:
            result[lane] = [dict(n,end_tick=min([n["end_tick"]]+[a for a,_ in spans if a>n["start_tick"]]))
                            for n in result[lane] if not any(a<=n["start_tick"]<b for a,b in spans)]
        reduce_isolated_flourishes(result, e["bars"][first-1:last])
        if e["score_material"]["version"] >= 10 and result.get("foot"):
            from .rolled_harmony import supported_bass

            result["foot"] = supported_bass(e,e["bars"][first-1:last],result["foot"])
        if balance and identity == "rolled harmony":
            for bar in e["bars"][first-1:last]:
                if blocks.get(bar["number"]) == "rolled harmony":
                    result["top"].extend(melody_over_roll(raw, bar))
            result["top"].sort(key=lambda n: n["start_tick"])
    return result


def reduce_isolated_flourishes(layers, bars):
    """Keep repeated rhythmic motifs and exposed solo runs. Reduce a solitary rolled chord to one vowel."""
    from collections import Counter
    for lane, partner in (("top","inner"),("inner","top")):
        line=layers[lane]
        groups=[]
        patterns=Counter()
        for bar in bars:
            start=bar["start_tick"]
            beat=4*TPQ//bar["denominator"]
            if bar["denominator"]==8 and bar["numerator"]%3==0:
                beat*=3
            stop=start+bar["duration_ticks"]
            for a in range(start,stop,beat):
                z=min(a+beat,stop)
                batch=[n for n in line if a<=n["start_tick"]<z]
                if not batch:
                    continue
                signature=tuple((n["start_tick"]-batch[0]["start_tick"],n["pitch"]-batch[0]["pitch"]) for n in batch)
                patterns[signature]+=1
                poly=any(n["start_tick"]<z and n["end_tick"]>a for n in layers[partner])
                groups.append((a,z,batch,signature,poly))
        out=[]
        for a,z,batch,pattern,poly in groups:
            if len(batch)<3 or not poly or patterns[pattern]>1:
                out.extend(batch)
                continue
            best=max(batch,key=lambda n:(n["end_tick"]-n["start_tick"],n.get("strength",0),-n["start_tick"]))
            out.append(dict(best,start_tick=a,end_tick=max(z,best["end_tick"])))
        # Moving a rolled figure to the beat can overlap the preceding sustain.
        # A singer releases that note when the next attack enters.
        for i, (note, following) in enumerate(zip(out, out[1:])):
            if note["end_tick"] > following["start_tick"]:
                out[i] = dict(note, end_tick=following["start_tick"])
        layers[lane]=out


def licensed_keyboard(e, score):
    """Construct licenses from original observations and the cast, independently of printed notes."""
    licenses = {}
    for key in e["score_material"]["keyboard"]:
        scene = score["section_directions"][key]
        selected = section_keyboard(e, key, scene)
        for lane, part in (
            ("top", scene["top"]),
            ("inner", scene["inner"]),
            ("foot", "Bass"),
        ):
            for n in selected[lane]:
                for source in n["source_ids"]:
                    licenses[part, source] = (
                        n["start_tick"],
                        n["end_tick"],
                        n["pitch"] % 12,
                    )
    return licenses


def join_unaccented(row, bar_edges, pulses):
    """Join a sustained syllable across arranging roles, keeping independent metrical pulses."""
    start = 0
    while start < len(row):
        before = row[start]
        end = start + 1
        while end < len(row) and row[end] is before:
            end += 1
        if before and start and row[start - 1] and row[start - 1]["pitch"] == before["pitch"]:
            previous = row[start - 1]
            roles = {before["role"], previous["role"]}
            if (
                start not in pulses
                and "vocal_backing" not in roles
                and (
                    start not in bar_edges
                    or before["role"] != previous["role"]
                    or end - start < 3
                    or before["role"] == "harmonic_support"
                )
            ):
                # The first attack owns the syllable. Keep the evidence from every same-pitch continuation.
                previous["source_ids"] = list(dict.fromkeys(previous["source_ids"] + before["source_ids"]))
                row[start:end] = [previous] * (end - start)
        start = end


def typical_subdivision(e):
    """Estimate how fast the foreground usually articulates, excluding rests and long silences."""
    durations = [
        n["notation_end"] - n["notation_tick"]
        for n in e.get("notes", [])
        if n.get("role") in ("lead", "flute") and "notation_end" in n and "notation_tick" in n
    ]
    if not durations:
        return 2
    return (
        1
        if sum(d <= GRID for d in durations) > len(durations) * 0.22 and median(durations) <= 2 * GRID
        else 2
    )


def singable_readings(book, plan):
    """Require independent evidence for fast harmonic rhythm, chromatic thirds and rapid authored figures."""
    from .harmonic_reading import INTERVALS, chord_name, parse, rank_triads
    from .registered_lines import FIRST_PITCH

    e = book.e
    changes = []
    small = typical_subdivision(e)
    protected = {i for line in plan.get("pedal_lines", []) for i in range(line["first"], line["last"] + 1)}
    for row, bar, frames in zip(plan["bars"], e["bars"], e["score_material"]["frames"], strict=True):
        num = bar["number"]
        size = len(frames)
        beat = max(2, round(16 / bar["denominator"]))
        heard = book.instrument[num]
        bands = e["score_material"].get("registers", [])
        register = bands[num - 1] if bands else {}

        def corroborated(at, pc):
            sources = {
                n["source"]
                for t, n in heard
                if abs(at - t) <= 1
                and n["pitch"] % 12 == pc
                and n["source"] in ("accompaniment", "other", "piano", "guitar", "bass")
                and n["confidence"] >= 0.55
            }
            return len(sources) >= 2

        def stronger(a, b, pc, competitor, low, high):
            votes = 0
            for measurements in register.values():
                subset = measurements[1 + a // beat : 2 + (b - 1) // beat] or measurements[:1]
                levels = [median(f[p - FIRST_PITCH] for f in subset) for p in range(low, high + 1)]
                # Compare at adjacent pitches in the same register and reject inaudible separations.
                rivals = [
                    (levels[p - low], levels[p + (competitor - pc + 6) % 12 - 6 - low])
                    for p in range(low, high + 1)
                    if p % 12 == pc and low <= p + (competitor - pc + 6) % 12 - 6 <= high
                ]
                if not rivals:
                    continue
                own, other = max(rivals, key=lambda v: max(v))
                if own >= max(0.20, 2.8 * other, 0.16 * max(levels)):
                    votes += 1
            return votes >= 2

        if num not in protected:
            old = row["chords"]
            kept = []
            for idx, h in enumerate(old):
                at = h["at"]
                stop = old[idx + 1]["at"] if idx + 1 < len(old) else size
                root, quality, bass = parse(h["symbol"])
                symbol = h["symbol"]
                local = frames[at:stop]
                if not local:
                    continue
                low = [sum(0.65 * f[0][pc] + 0.35 * f[3][pc] for f in local) / len(local) for pc in range(12)]
                actual = max(range(12), key=low.__getitem__)
                # Only challenge a chromatic bass against both low-band and absolute-register evidence.
                if (
                    (actual - bass) % 12 in (1, 11)
                    and low[actual] > 2 * max(1, low[bass])
                    and stronger(at, stop, actual, bass, 41, 60)
                ):
                    if bass != root:
                        bass = actual
                        symbol = chord_name(root, quality, bass)
                    else:
                        choices = [q for r, q in rank_triads(local) if r == actual]
                        if choices:
                            root, quality, bass = actual, choices[0], actual
                            symbol = chord_name(root, quality, bass)
                if quality in ("", "m"):
                    current = (root + (3 if quality == "m" else 4)) % 12
                    other = (root + (4 if quality == "m" else 3)) % 12
                    if stronger(at, stop, other, current, 53, 77):
                        symbol = chord_name(root, "" if quality == "m" else "m", bass)
                # Reject a short or off-pulse chord hypothesis unless the changing chord member itself attacks.
                pcs = set()
                if kept:
                    prev, q, _ = parse(kept[-1]["symbol"])
                    pcs = {(root + d) % 12 for d in INTERVALS[parse(symbol)[1]]} - {
                        (prev + d) % 12 for d in INTERVALS[q]
                    }
                confirmed = any(corroborated(at, pc) for pc in pcs)
                if kept and small > 1 and not confirmed:
                    if stop - at < small or (stop - at < beat and len(old) >= 3 and at % beat):
                        continue
                    if at % small:
                        at = min(size - small, small * round(at / small))
                if kept and at <= kept[-1]["at"]:
                    continue
                if not kept or parse(kept[-1]["symbol"]) != parse(symbol):
                    kept.append(dict(at=at, symbol=symbol))
            if kept != old:
                changes.append(dict(bar=num, harmony_before=old, harmony_after=kept))
                row["chords"] = kept
        if small == 1:
            continue
        for fig in row["figures"]:
            old = fig["notes"]
            values = []
            for n in sorted(old, key=lambda x: x["at"]):
                a, z, p = n["at"], n["at"] + n["length"], n["pitch"]
                if not corroborated(a, p % 12):
                    if z - a < small and a % small:
                        continue
                    a = min(size - 1, small * round(a / small))
                    z = min(size, max(a + small, small * round(z / small)))
                if a >= z or values and a < values[-1]["at"] + values[-1]["length"]:
                    continue
                values.append(dict(at=a, length=z - a, pitch=p))
            if old != values:
                changes.append(dict(bar=num, part=fig["part"], before=old, after=values))
                fig["notes"] = values
    return changes
