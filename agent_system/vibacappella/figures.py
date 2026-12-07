"""Conservative observations of exposed keyboard figures, before vocal orchestration."""

from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise, product

from .music import GRID, TPQ, seconds_to_tick


def exposed_figures(evidence):
    """One candidate per pulse, one instrument per figure, one register for its contour."""
    bars = evidence["bars"]
    starts = [bar["start_tick"] for bar in bars]
    end = starts[-1] + bars[-1]["duration_ticks"]
    blocked, attacks = set(), defaultdict(lambda: defaultdict(list))
    for n in evidence["notes"]:
        a = max(0, round(seconds_to_tick(evidence, n["start"]) / GRID) * GRID)
        if a >= end:
            continue
        b = max(a + GRID, round(seconds_to_tick(evidence, n["end"]) / GRID) * GRID)
        first = bisect_right(starts, a)
        if n["role"] in ("lead", "flute", "backing") or n.get("phrase_feature"):
            blocked.update(range(first, bisect_right(starts, b - 1) + 1))
        elif first and n["source"] == "piano" and n["confidence"] >= 0.48 and b - a >= 2 * GRID:
            attacks[first][a].append(n)
    figures = {}
    for bar, groups in attacks.items():
        if bar in blocked or not 3 <= len(groups) <= 5:
            continue
        ticks = sorted(groups)
        gaps = [b - a for a, b in pairwise(ticks)]
        if min(gaps) < TPQ // 2 or max(gaps) > TPQ or max(gaps) - min(gaps) > GRID:
            continue
        best, merit = None, -1
        for path in product(*(sorted(groups[t], key=lambda n: -n["confidence"])[:3] for t in ticks)):
            steps = [b["pitch"] - a["pitch"] for a, b in pairwise(path)]
            if (
                not (all(2 <= d <= 7 for d in steps) or all(-7 <= d <= -2 for d in steps))
                or max(map(abs, steps)) < 3
            ):
                continue
            confidence = sum(n["confidence"] for n in path)
            if confidence > merit:
                best, merit = path, confidence
        if best:
            figures[bar] = [{"id": n["id"], "pitch": n["pitch"], "tick": t} for n, t in zip(best, ticks)]
    return figures
