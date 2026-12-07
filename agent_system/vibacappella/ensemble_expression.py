"""Sung dynamics share one score-time envelope across notation, MIDI and rehearsal audio."""

from collections import defaultdict

from .music import GRID, playback_seconds

LEVELS = {"pp": 40, "p": 53, "mp": 66, "mf": 82, "f": 100, "ff": 115}
BACKING = ("Soprano", "Alto", "Tenor", "Bass")


def control_points(arcs):
    """Hold a level to the next marking, with linear swells on score time."""
    points = {}
    previous = LEVELS["mf"]
    for arc in arcs:
        start, end = arc["start"], arc["end"]
        a, b = LEVELS[arc["from"]], LEVELS[arc["to"]]
        if start and start - 1 not in points:
            points[start - 1] = previous
        points[start] = a
        for tick in range(start + GRID // 2, end, GRID // 2):
            points[tick] = round(a + (b - a) * (tick - start) / (end - start))
        points[end] = b
        previous = b
    if points:
        points.setdefault(0, LEVELS["mf"])
    return sorted(points.items())


def apply_gain(track, score, part, origin, sr):
    import numpy as np

    points = control_points(score.get("expression", {}).get(part, []))
    if points:
        positions = [(playback_seconds(score, t) - origin) * sr for t, _ in points]
        gains = [v / LEVELS["mf"] for _, v in points]
        track *= np.interp(np.arange(len(track)), positions, gains).astype("float32")[
            :, None
        ]


def directions(arcs):
    """At a shared endpoint close the old wedge before beginning the next."""
    cues = defaultdict(dict)
    for arc in arcs:
        a, b = cues[arc["start"]], cues[arc["end"]]
        rising = LEVELS[arc["to"]] > LEVELS[arc["from"]]
        a["dynamic"] = arc["from"]
        if arc["from"] != arc["to"]:
            a["begin"] = "crescendo" if rising else "diminuendo"
            b["end"] = "stop"
            b["dynamic"] = arc["to"]
    return sorted(cues.items())


def print_measure(elem, measure, cues, base, end, last_measure):
    cursor = base
    for tick, cue in cues:
        if not (base <= tick < end or (last_measure and tick == end)):
            continue
        if tick > cursor:
            elem(elem(measure, "forward"), "duration", tick - cursor)
            cursor = tick
        for key in ("end", "dynamic", "begin"):
            if key in cue:
                typ = elem(
                    elem(measure, "direction", placement="below"), "direction-type"
                )
                if key == "dynamic":
                    elem(elem(typ, "dynamics"), cue[key])
                else:
                    elem(typ, "wedge", type=cue[key], number="1")
    if cursor > base:
        elem(elem(measure, "backup"), "duration", cursor - base)
