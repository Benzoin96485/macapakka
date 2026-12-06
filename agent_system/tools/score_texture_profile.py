"""Measure written ensemble attacks in a partwise MusicXML score, in score time."""

import argparse
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
from xml.etree import ElementTree


def part_rhythm(part, first=1, last=None):
    """Count sounding bars and new attacks. Positions are in rational quarter notes."""
    positions = set()
    measures = part.findall("measure")
    measured = rests = longest_rest = consecutive_rest = 0
    attacks = grace_notes = 0
    ratios = Counter()
    divisions = None
    for index, measure in enumerate(measures):
        if last is not None and index >= last:
            break
        included = index + 1 >= first
        at = Fraction(0)
        chord_start = at
        sounding = False
        for item in measure:
            if item.tag == "attributes":
                value = item.findtext("divisions")
                if value is not None:
                    divisions = Fraction(value)
                continue
            if not included or item.tag not in ("note", "backup", "forward"):
                continue
            voiced = item.find("pitch") is not None or item.find("unpitched") is not None
            cue = item.find("cue") is not None
            if item.find("grace") is not None:
                if voiced and not cue:
                    grace_notes += 1
                    sounding = True
                continue
            if divisions is None or divisions <= 0:
                raise ValueError(f"Missing positive divisions in {part.get('id')}, measure {index + 1}")
            duration = Fraction(item.findtext("duration")) / divisions
            if item.tag == "backup":
                at -= duration
                if at < 0:
                    raise ValueError(f"Backup crosses the start of measure {index + 1}")
                continue
            if item.tag == "forward":
                at += duration
                continue
            if item.find("chord") is None:
                chord_start = at
                at += duration
            if not voiced or cue:
                continue
            sounding = True
            ties = item.findall("tie") + item.findall("notations/tied")
            if any(t.get("type") in ("stop", "continue") for t in ties):
                continue
            positions.add((index, chord_start))
            attacks += 1
            timing = item.find("time-modification")
            if timing is not None:
                ratios[(timing.findtext("actual-notes"), timing.findtext("normal-notes"))] += 1
        if not included:
            continue
        measured += 1
        if sounding:
            consecutive_rest = 0
        else:
            rests += 1
            consecutive_rest += 1
            longest_rest = max(longest_rest, consecutive_rest)
    return positions, dict(
        measures=measured,
        note_attacks=attacks,
        attack_positions=len(positions),
        full_bar_rests=rests,
        longest_rest_in_bars=longest_rest,
        grace_notes=grace_notes,
        time_modified_attacks={f"{a}:{n}": count for (a, n), count in ratios.items()},
    )


def profile(document, ensemble, bars=None):
    # Namespaces are optional in partwise MusicXML.
    for element in document.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    if document.tag != "score-partwise":
        raise ValueError("Expected a partwise MusicXML score")
    names = {p.get("id"): p.findtext("part-name") for p in document.findall("part-list/score-part")}
    parts = {p.get("id"): p for p in document.findall("part")}
    if not ensemble or len(set(ensemble)) != len(ensemble) or set(ensemble) - parts.keys():
        raise ValueError(f"Choose distinct part IDs for the ensemble from {names}")
    # Within one score, the same printed measure must refer to the same place for every singer.
    bar_order = [[m.get("number") for m in parts[p].findall("measure")] for p in ensemble]
    if any(order != bar_order[0] for order in bar_order):
        raise ValueError("Selected parts have different measure sequences")
    if bars is not None and not 1 <= bars[0] <= bars[1] <= len(bar_order[0]):
        raise ValueError("Choose an inclusive range within the printed measure sequence")
    first, last = bars if bars is not None else (1, None)
    entrants = Counter()
    inventory = {}
    for ident, part in parts.items():
        positions, counts = part_rhythm(part, first, last)
        inventory[ident] = dict(name=names[ident], **counts)
        if ident in ensemble:
            entrants.update(positions)
    distribution = Counter(entrants.values())
    return dict(
        parts=inventory,
        measure_span_in_file=[first, last if last is not None else len(bar_order[0])],
        ensemble=list(ensemble),
        ensemble_attack_positions=len(entrants),
        positions_by_number_of_entering_parts={
            count: distribution[count] for count in range(1, len(ensemble) + 1)
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("score", type=Path, help="An uncompressed, partwise MusicXML score")
    parser.add_argument("--parts", nargs="+", required=True, help="MusicXML part IDs to compare within this score")
    parser.add_argument("--bars", type=int, nargs=2, metavar=("FIRST", "LAST"),
                        help="Inclusive one-based measure positions in this file, counting pickups")
    args = parser.parse_args()
    print(json.dumps(profile(ElementTree.parse(args.score).getroot(), args.parts, args.bars), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
