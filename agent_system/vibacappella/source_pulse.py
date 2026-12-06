"""Reconcile brief downbeat overcounts with adjacent bar lengths and independent drum attacks."""

from statistics import median

from .music import TPQ, tick_to_seconds


def drum_period(hits, a, z, pulse):
    """Count repeated attacks of the same drum one pulse apart, independently of downbeat phase."""
    amount = total = 0.0
    for kind in ("K", "pf", "t"):
        lane = [(h["time"], h["strength"]) for h in hits if h["kind"] == kind and a <= h["time"] < z]
        if len(lane) < 3:
            continue
        for i, (t, strength) in enumerate(lane):
            if t + pulse >= z:
                break
            match = max(
                (
                    w * max(0, 1 - abs(s - t - pulse) / (0.13 * pulse))
                    for s, w in lane[i + 1 :]
                    if s < t + 1.13 * pulse
                ),
                default=0,
            )
            amount += strength * match
            total += strength
    return amount / max(1, total)


def reconcile_downbeats(timing, bars, hits):
    if not hits or len(bars) < 6:
        return timing, bars, []
    edges = [b["start_tick"] for b in bars] + [timing["anchors"][-1]["tick"]]
    times = [tick_to_seconds({"timing": timing}, t) for t in edges]
    spans = [b - a for a, b in zip(times, times[1:])]
    changes = {}
    i = 2
    while i + 2 < len(bars):
        full = bars[i]["duration_ticks"]
        meter = (bars[i]["numerator"], bars[i]["denominator"])
        if full != meter[0] * TPQ * 4 // meter[1]:
            i += 1
            continue
        left = median(spans[i - 2 : i])
        j = i
        while j < len(bars) - 2 and 0.51 * left <= spans[j] <= 0.81 * left:
            j += 1
        if j == i:
            i += 1
            continue
        neighbors = spans[i - 2 : i] + spans[j : j + 2]
        typical = median(neighbors)
        new_count = round((times[j] - times[i]) / typical)
        same_meter = all(
            (b["numerator"], b["denominator"]) == meter and b["duration_ticks"] == full
            for b in bars[i - 2 : j + 2]
        )
        if (
            same_meter
            and 0 < new_count < j - i
            and max(neighbors) < 1.14 * min(neighbors)
            and abs((times[j] - times[i]) / new_count / typical - 1) < 0.075
        ):
            pulses = meter[0] // 3 if meter[1] == 8 and meter[0] % 3 == 0 and meter[0] >= 6 else meter[0]
            period = (times[j] - times[i]) / (new_count * pulses)
            votes = drum_period(hits, times[i], times[j], period)
            fast = drum_period(hits, times[i], times[j], period * new_count / (j - i))
            if votes > max(0.20, fast + 0.10):
                changes[i] = dict(
                    old_count=j - i,
                    new_count=new_count,
                    seconds=[times[i], times[j]],
                    pulse=round(period, 4),
                    drum_agreement=[round(votes, 3), round(fast, 3)],
                )
        i = j
    if not changes:
        return timing, bars, []
    rebuilt, anchors = [], []
    pos = i = 0
    while i < len(bars):
        bar = bars[i]
        if i in changes:
            case = changes[i]
            a, z = case["seconds"]
            count = case["new_count"]
            full = bar["duration_ticks"]
            beat = TPQ * 4 // bar["denominator"]
            for j in range(count):
                rebuilt.append(dict(bar, number=len(rebuilt) + 1, start_tick=pos + j * full))
            for step in range(0, full * count, beat):
                anchors.append(dict(tick=pos + step, seconds=a + (z - a) * step / (full * count)))
            i += case["old_count"]
            pos += count * full
        else:
            rebuilt.append(dict(bar, number=len(rebuilt) + 1, start_tick=pos))
            anchors.extend(
                dict(tick=h["tick"] + pos - edges[i], seconds=h["seconds"])
                for h in timing["anchors"]
                if edges[i] <= h["tick"] < edges[i + 1]
            )
            pos += bar["duration_ticks"]
            i += 1
    anchors.append(dict(tick=pos, seconds=times[-1]))
    return dict(timing, anchors=anchors), rebuilt, list(changes.values())
