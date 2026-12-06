"""Build a metrical performance clock without overwriting recording-to-score correspondences."""

from bisect import bisect_left
from statistics import median

from .music import TPQ, check_timing


def rubato_sections(e):
    """Locate exposed phrases with sustained variation of the measured pulse."""
    from .music import tick_to_seconds

    selected = set()
    for section in e["performance_sections"]:
        first, last = section["bars"]
        if section["role"] not in ("instrumental", "vocalise") or section.get("drums"):
            continue
        rates = []
        for bar in e["bars"][first - 1:last]:
            a, length = bar["start_tick"], bar["duration_ticks"]
            rates.append((tick_to_seconds(e, a + length) - tick_to_seconds(e, a)) / length)
        values = sorted(rates)
        if len(values) >= 2 and values[round((len(values)-1)*.8)] > 1.16 * values[round((len(values)-1)*.2)]:
            selected.add(first)
    return selected


def notation_alignment(e, *, follow_exposed_beats=False):
    """Fit beat phase inside measured barlines without following every microphone transient."""
    from .music import tick_to_seconds
    barlines = [bar["start_tick"] for bar in e["bars"]] + [e["timing"]["anchors"][-1]["tick"]]
    times = [tick_to_seconds(e,t) for t in barlines]
    periods = [(b-a)*TPQ/(y-x) for x,y,a,b in zip(barlines,barlines[1:],times,times[1:])]
    fitted = times[:]
    for j in range(2,len(times)-2):
        local = periods[j-2:j+2]
        pulse = median(local)
        if max(local) < 1.24 * min(local):
            predicted = (times[j-1] + (barlines[j]-barlines[j-1])*pulse/TPQ +
                         times[j+1] - (barlines[j+1]-barlines[j])*pulse/TPQ)/2
            fitted[j] += max(-.12*pulse, min(.12*pulse, .65*(predicted-times[j])))
    anchors = dict(zip(barlines, fitted))
    if follow_exposed_beats:
        free = rubato_sections(e)
        for section in e["performance_sections"]:
            first, last = section["bars"]
            if first not in free:
                continue
            for i in range(first - 1, last):
                a, z = barlines[i:i+2]
                # Warp one shared beat map for the ensemble, preserving the measured barlines.
                # Bound a single tracker excursion to a third of a beat.
                for tick in range(a + TPQ, z, TPQ):
                    phase = (tick - a) / (z - a)
                    straight = (1 - phase) * fitted[i] + phase * fitted[i + 1]
                    delta = tick_to_seconds(e, tick) - ((1 - phase) * times[i] + phase * times[i+1])
                    bound = (fitted[i+1] - fitted[i]) * TPQ / (z - a) / 3
                    anchors[tick] = straight + max(-bound, min(bound, delta))
    alignment = {"anchors":[dict(tick=t, seconds=s) for t,s in sorted(anchors.items())]}
    check_timing(alignment,e["bars"],e["duration_seconds"])
    return alignment


def notation_view(e, alignment=None, *, preserve_vocal_attacks=None):
    """Keep immutable detector timestamps and choose independently located onsets for notation."""
    if e.get("is_notation_view"):
        return e
    alignment = alignment or e.get("score_material",{}).get("notation_timing",e["timing"])
    if preserve_vocal_attacks is None:
        preserve_vocal_attacks = e.get("score_material", {}).get("version", 1) >= 2
    if preserve_vocal_attacks:
        # A local attack estimate is offered for a specific vocal decision after independent review.
        return dict(e, timing=alignment, notes=list(e["notes"]), is_notation_view=True)
    rows = [dict(n) if n["role"] == "lead" else n for n in e["notes"]]
    lead = sorted((n for n in rows if n["role"] == "lead"),key=lambda n:n["start"])
    previous = None
    for n in lead:
        raw = n["start"]
        observed = n.get("observed_start")
        if n.get("onset_basis") == "detector and envelope" and observed is not None and abs(observed-raw) <= .095:
            if (previous is None or observed > previous["start"]) and observed < n["end"]:
                n["start"] = observed
                if previous and abs(previous["end"]-raw) < .025:
                    previous["end"] = observed
        previous = n
    return dict(e,timing=alignment,notes=rows,is_notation_view=True)


def make_clock(e, scenes):
    anchors = e["timing"]["anchors"]
    ticks = [q["tick"] for q in anchors[:-1]]
    bpms = [
        60 * (b["tick"] - a["tick"]) / (TPQ * (b["seconds"] - a["seconds"]))
        for a, b in zip(anchors, anchors[1:])
    ]
    base = median(bpms)
    bars = e["bars"]
    tempi = []
    for bar in bars:
        a = bar["start_tick"]
        b = a + bar["duration_ticks"]
        near = bpms[max(0, bisect_left(ticks, a) - 3) : bisect_left(ticks, b) + 3]
        tempi.append(median(near) if near else base)
    changes = []
    printed = []
    boundaries = set()
    for section, scene in zip(e["performance_sections"], scenes, strict=True):
        first, last = section["bars"]
        lo = bars[first - 1]["start_tick"]
        hi = bars[last - 1]["start_tick"] + bars[last - 1]["duration_ticks"]
        boundaries.add(lo)
        pace = scene["pace"]
        if scene["mode"] == "free":
            if first > 1:
                bpm = median(tempi[max(0, first - 5) : first - 1])
            elif last < len(bars):
                bpm = median(tempi[last : last + 4])
            else:
                bpm = base
            curve = {
                "steady": (1.0, 1.0, 1.0),
                "gather": (0.82, 0.93, 1.0),
                "linger": (1.0, 0.94, 0.76),
                "arch": (0.89, 1.04, 0.86),
            }[pace]
            for tick in range(lo, hi, TPQ):
                x = 2 * (tick - lo) / max(TPQ, hi - lo - TPQ)
                j = 0 if x < 1 else 1
                factor = curve[j] + (curve[j + 1] - curve[j]) * (x - j)
                changes.append((tick, round(bpm * factor)))
        else:
            for i in range(first - 1, last):
                # A median over adjacent beats and bars rejects isolated tracker/downbeat errors.
                bpm = round(median(tempi[max(first - 1, i - 1) : min(last, i + 2)]))
                if changes and abs(bpm - changes[-1][1]) < 2:
                    bpm = changes[-1][1]
                changes.append((bars[i]["start_tick"], bpm))
    clock = []
    seconds = 0.0
    prior_tick = 0
    prior_bpm = None
    for tick, bpm in changes:
        bpm = max(20, min(360, bpm))
        if bpm == prior_bpm and tick not in boundaries:
            continue
        if prior_bpm:
            seconds += (tick - prior_tick) * 60 / (prior_bpm * TPQ)
        clock.append(dict(tick=tick, seconds=seconds))
        if (
            not printed
            or (tick in boundaries and abs(printed[-1]["bpm"] - bpm) >= 2)
            or (tick in {b["start_tick"] for b in bars} and abs(printed[-1]["bpm"] - bpm) >= 4)
        ):
            printed.append(dict(tick=tick, bpm=bpm))
        prior_tick, prior_bpm = tick, bpm
    end = anchors[-1]["tick"]
    clock.append(dict(tick=end, seconds=seconds + (end - prior_tick) * 60 / (prior_bpm * TPQ)))
    result = {"anchors": clock}
    check_timing(result, bars, clock[-1]["seconds"])
    return result, printed



def recording_clock(e):
    """Estimate rehearsal tempi from several bars. Raw recording anchors remain available for alignment."""
    from .music import tick_to_seconds

    bars = e["bars"]
    duration = [tick_to_seconds(e, b["start_tick"] + b["duration_ticks"]) - tick_to_seconds(e, b["start_tick"])
                for b in bars]
    rates = [60 * b["duration_ticks"] / (TPQ * d) for b, d in zip(bars, duration, strict=True)]
    smoothed = [median(rates[max(0, i - 3):i + 4]) for i in range(len(bars))]
    free = set()
    for s in e["performance_sections"]:
        lo, hi = s["bars"][0] - 1, s["bars"][1]
        local = sorted(rates[lo:hi])
        spread = local[round((len(local)-1)*.8)] / local[round((len(local)-1)*.2)]
        if s["role"] == "instrumental" and spread > 1.16:
            free.update(range(lo, hi))
    changes = []
    i = 0
    while i < len(bars):
        start = i
        if i in free:
            while i < len(bars) and i in free:
                i += 1
            region = rates[start:i]
            center = median(region)
            last = None
            for j in range(start, i):
                near = rates[max(start, j-1):min(i, j+2)]
                target = .55 * median(near) + .30 * min(center * 1.5, rates[j]) + .15 * center
                target = max(center * .55, min(center * 1.40, target))
                if last is not None:
                    target = max(last / 1.16, min(last * 1.16, target))
                # A long, exposed release needs time for the sung harmony to ring.
                # Keep the plateau and its neighbours independent of this isolated hold.
                if e.get("score_material", {}).get("version", 1) >= 4 and rates[j] < 0.60 * center:
                    changes.append((bars[j]["start_tick"], round(rates[j], 1)))
                    continue
                last = round(target, 1)
                changes.append((bars[j]["start_tick"], last))
        else:
            center = smoothed[i]
            i += 1
            while i < len(bars) and i not in free:
                if abs(smoothed[i] / center - 1) > .055:
                    future = [v for k, v in enumerate(smoothed[i:i+3], i) if k not in free]
                    if len(future) >= 2 and all((v / center - 1) * (smoothed[i] / center - 1) > .055**2 for v in future):
                        break
                i += 1
            changes.append((bars[start]["start_tick"], round(median(rates[start:i]), 1)))
    if e.get("score_material", {}).get("version", 1) >= 5:
        exposed = rubato_sections(e)
        aligned = notation_view(e)
        # Use one conducting beat for every staff. Resume the measured tempo at each exit.
        original = dict(changes)
        for section in e["performance_sections"]:
            first, last = section["bars"]
            if first not in exposed:
                continue
            for bar in bars[first-1:last]:
                a, z = bar["start_tick"], bar["start_tick"] + bar["duration_ticks"]
                for tick in range(a, z, TPQ):
                    end = min(z, tick + TPQ)
                    period = tick_to_seconds(aligned, end) - tick_to_seconds(aligned, tick)
                    original[tick] = round(60 * (end - tick) / (TPQ * period), 2)
            if last < len(bars):
                tick = bars[last]["start_tick"]
                original.setdefault(tick, next(bpm for t, bpm in reversed(changes) if t <= tick))
        changes = sorted(original.items())
    clock, marks = [], []
    bar_starts = {b["start_tick"] for b in bars}
    sec, prev_tick, prior = 0., 0, None
    for tick, bpm in changes:
        bpm = max(15., min(360., bpm))
        if bpm == prior:
            continue
        if prior is not None:
            sec += (tick - prev_tick) * 60 / (TPQ * prior)
        clock.append(dict(tick=tick, seconds=sec))
        if (not marks or abs(bpm / marks[-1]["bpm"] - 1) > .055) and (
            e.get("score_material", {}).get("version", 1) < 5 or tick in bar_starts
        ):
            marks.append(dict(tick=tick, bpm=bpm))
        prev_tick, prior = tick, bpm
    end = bars[-1]["start_tick"] + bars[-1]["duration_ticks"]
    sec += (end - prev_tick) * 60 / (TPQ * prior)
    clock.append(dict(tick=end, seconds=sec))
    result = {"anchors": clock}
    check_timing(result, bars, sec)
    if e.get("score_material", {}).get("version", 1) >= 7:
        # Sub-beat realisation belongs to MuseScore playback. Give singers a common
        # rubato sign and one metronome reference when the regular pulse returns.
        hidden = set()
        for section in e["performance_sections"]:
            first, last = section["bars"]
            if first in exposed:
                hidden.update(b["start_tick"] for b in bars[first-1:last] if b["start_tick"])
        marks = [m for m in marks if m["tick"] not in hidden]
    return result, marks
