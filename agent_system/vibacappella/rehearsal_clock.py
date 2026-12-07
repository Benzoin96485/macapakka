"""Build a metrical performance clock without overwriting recording-to-score correspondences."""

from bisect import bisect_left
from statistics import median

from .music import TPQ, check_timing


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
