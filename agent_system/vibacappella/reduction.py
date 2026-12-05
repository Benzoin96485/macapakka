"""Arrange a recording as a foreground reduction with independently auditionable accompaniments."""

from bisect import bisect_right
from collections import Counter
from functools import lru_cache
from itertools import groupby, product

from .arrange import source_spans
from .ensemble_score import (
    CHOIR,
    HOME,
    cast_motif,
    event,
    notated_motif,
    source_lines,
    write_staves,
)
from .music import (
    DRUMS,
    GRID,
    PARTS,
    defining_pcs,
    empty_score,
    seconds_to_tick,
    singing_range,
    sound_events,
    tick_to_seconds,
)
from .storage import digest

FORMAT = "recording-reduction/1"
TAKES = ("outline", "chorale", "answer")
UPPER = CHOIR[:3]


def runs(row):
    """Sounding events in local sixteenths. Adjacent equal pitches can be distinct attacks."""
    start = 0
    for _, group in groupby(row, key=id):
        values = list(group)
        end = start + len(values)
        if values[0] is not None:
            yield start, end, values[0]
        start = end


def fingerprint(cells):
    return digest({p: list(runs(cells[p])) for p in PARTS})


def recorded_lines(evidence, times, whistle_min_confidence=0.8, *, move_attacks=False):
    """Flag a corroborated attack displacement. Old experimental specs can replay the proposed moves."""
    length = len(times) - 1
    cells = {p: [None] * length for p in ("Lead", "Whistle")}
    source_lines(evidence, cells, whistle_min_confidence)
    raw = {n["id"]: n for n in evidence["notes"]}
    corrections = []
    for part, staff in cells.items():
        notes = list(runs(staff))
        starts = [a for a, _, _ in notes]
        for i, (a, b, ev) in enumerate(notes):
            n = raw[ev["source_ids"][0]]
            observed = n.get("observed_start")
            if observed is None or n.get("onset_basis") != "detector and envelope":
                continue
            previous_end = notes[i - 1][1] if i else 0
            floor = (starts[i - 1] + 1 if a == previous_end else previous_end + 1) if i else 0
            floor = max(floor, a - 1)
            ceil = min(a + 1, b - 1)
            if floor > ceil:
                continue
            new = min(range(floor, ceil + 1), key=lambda j: abs(times[j] - observed))
            gain = abs(times[a] - observed) - abs(times[new] - observed)
            if gain > max(0.025, 0.2 * abs(times[new] - times[a])):
                starts[i] = new
                corrections.append(
                    dict(
                        part=part,
                        source_id=n["id"],
                        observed_seconds=observed,
                        from_tick=a * GRID,
                        to_tick=new * GRID,
                    )
                )
        if not move_attacks:
            continue
        row = [None] * length
        for i, (_, b, ev) in enumerate(notes):
            # A legato handoff moves both faces of the same boundary. Real intervening rests survive.
            if i + 1 < len(notes) and b == notes[i + 1][0]:
                b = starts[i + 1]
            row[starts[i] : b] = [ev] * (b - starts[i])
        cells[part] = row
    return cells, corrections


def audit_foreground(score, evidence, first=1, last=None, whistle_min_confidence=0.8):
    """Read the finished staves against the detected melody and exposed source material."""
    bars = evidence["bars"]
    lo = bars[first - 1]["start_tick"]
    final = bars[(last or len(bars)) - 1]
    hi = final["start_tick"] + final["duration_ticks"]
    length = evidence["timing"]["anchors"][-1]["tick"] // GRID
    times = [tick_to_seconds(evidence, i * GRID) for i in range(length + 1)]
    experimental = score.get("composition_format") == FORMAT and score.get("attack_policy", "move") == "move"
    protected, corrections = recorded_lines(evidence, times, whistle_min_confidence, move_attacks=experimental)
    differences = {}
    for part, cells in protected.items():
        expected = {
            (a * GRID, b * GRID, n["pitch"], tuple(n["source_ids"]))
            for a, b, n in runs(cells)
            if lo <= a * GRID < hi
        }
        actual = {
            (n["start"], n["end"], n["pitch"], tuple(n["source_ids"]))
            for n in sound_events(score, part)
            if lo <= n["start"] < hi
        }
        differences[part] = dict(
            expected=len(expected), missing=len(expected - actual), extra=len(actual - expected)
        )
    played = {}
    for p in UPPER:
        for n in sound_events(score, p):
            if lo <= n["start"] < hi and n["source_ids"]:
                played.setdefault((n["start"], n["pitch"] % 12), set()).update(n["source_ids"])
    count = kept = 0
    for section in evidence["performance_sections"]:
        for n in notated_motif(evidence, section["bars"][0]).get("material", []):
            if lo <= n["start_tick"] < hi:
                count += 1
                kept += bool(
                    played.get((n["start_tick"], n["pitch"] % 12), set()).intersection(n["source_ids"])
                )
    return dict(
        protected=differences,
        theme_attacks=count,
        theme_attacks_kept=kept,
        proposed_attack_moves=sum(lo <= c["to_tick"] < hi for c in corrections),
        corroborated_attack_moves=sum(lo <= c["to_tick"] < hi for c in corrections) if experimental else 0,
    )


@lru_cache(maxsize=2048)
def positions(part, pcs):
    lo, hi = singing_range(part)
    return tuple(p for p in range(lo, hi + 1) if p % 12 in pcs)


def motion(left, right):
    steps = [b - a if a is not None and b is not None else 0 for a, b in zip(left, right)]
    travel = sum(0.55 * abs(d) + 1.6 * max(0, abs(d) - 5) for d in steps)
    for i, j in ((0, 1), (1, 2), (2, 3), (0, 3)):
        if steps[i] * steps[j] > 0 and (left[i] - left[j]) % 12 == (right[i] - right[j]) % 12 in (0, 7):
            travel += 3
    return travel


def voice_path(layers):
    """Find a joint SATB line through the phrase rather than revoicing each slice in isolation."""
    costs = {tuple(HOME): 0.0}
    parents = []
    for choices in layers:
        links, updated = {}, {}
        for row, local in choices:
            value, prior = min(((v + motion(p, row), p) for p, v in costs.items()), key=lambda x: x[0])
            links[row], updated[row] = prior, value + local
        parents.append(links)
        costs = updated
    state = min(costs, key=costs.get)
    path = []
    for links in reversed(parents):
        path.append(state)
        state = links[state]
    return path[::-1]


class Reduction:
    def __init__(self, evidence, max_seconds, whistle_min_confidence=0.8, attack_policy="review"):
        self.e = evidence
        self.max_seconds = max_seconds
        self.sections = evidence["performance_sections"]
        bars = evidence["bars"]
        covered = [i for s in self.sections for i in range(s["bars"][0], s["bars"][1] + 1)]
        if covered != list(range(1, len(bars) + 1)) or any(
            s["bars"][0] > s["bars"][1] for s in self.sections
        ):
            raise ValueError("Recording phrases must partition every bar in order")
        self.bar_edges = [b["start_tick"] // GRID for b in bars] + [
            evidence["timing"]["anchors"][-1]["tick"] // GRID
        ]
        length = self.bar_edges[-1]
        self.times = [tick_to_seconds(evidence, i * GRID) for i in range(length + 1)]
        self.foreground = {p: [None] * length for p in PARTS}
        if attack_policy not in ("review", "move"):
            raise ValueError("Unknown recorded-attack policy")
        self.attack_policy = attack_policy
        recorded, self.corrections = recorded_lines(evidence, self.times, whistle_min_confidence,
                                                     move_attacks=attack_policy == "move")
        self.foreground.update(recorded)
        self.owners = []
        for section in self.sections:
            first, last = section["bars"]
            motif = notated_motif(evidence, first)
            owner, notes = cast_motif(motif, "Alto") if motif.get("material") else (None, [])
            self.owners.append(owner)
            for n in notes:
                a, b = n["start_tick"] // GRID, n["end_tick"] // GRID
                if not self.bar_edges[first - 1] <= a < b <= self.bar_edges[last]:
                    raise ValueError("An exposed theme extends outside its measured phrase")
                role = {"piano": "piano", "guitar": "piano", "vocalise": "vocal_backing"}.get(
                    motif["source"], "instrumental_line"
                )
                syllable = "lu" if role != "vocal_backing" else "oo"
                ev = event(n["written"], role, 76, syllable, n["source_ids"], 0.72)
                self.foreground[owner][a:b] = [ev] * (b - a)
        self.chord_edges = [h["end_tick"] // GRID for h in evidence["harmonies"]]
        self.bass = []
        self.backing = []
        self.active = [False] * length
        for a, b, n in source_spans(evidence):
            a, b = a // GRID, min(length, b // GRID)
            if a >= b or n["role"] == "ignore" or n["confidence"] < 0.40:
                continue
            self.active[a:b] = [True] * (b - a)
            if n["source"] == "bass":
                self.bass.append((a, b, n))
            elif n["role"] in ("backing", "backing_candidate") and b - a >= 3 and n["confidence"] >= 0.62:
                self.backing.append((a, b, n))
        self.drum_hits = []
        for hit in evidence.get("drums", []):
            i = round(seconds_to_tick(evidence, hit["time"]) / GRID)
            if 0 <= i < length:
                self.drum_hits.append((i, hit))

    def bounds(self, index):
        first, last = self.sections[index]["bars"]
        return self.bar_edges[first - 1], self.bar_edges[last]

    def choices(self, a, b, harmony, index, take):
        chord = harmony["candidates"][0]
        strict = harmony.get("locked") or harmony.get("confidence") not in ("provisional", "low")
        pcs = tuple(chord["pcs"])
        foreground = Counter()
        for part in ("Lead", "Whistle", *UPPER):
            foreground.update(ev["pitch"] for ev in self.foreground[part][a:b] if ev)
        bass = [(x, y, n) for x, y, n in self.bass if x < b and y > a]
        backing = [(x, y, n) for x, y, n in self.backing if x < b and y > a]
        bass_weight = Counter()
        backing_weight = Counter()
        for table, weights in ((bass, bass_weight), (backing, backing_weight)):
            for x, y, n in table:
                weights[n["pitch"] % 12] += (min(b, y) - max(a, x)) * n["confidence"] / (b - a)
        owner = self.owners[index]
        upper = [p for p in UPPER if p != owner]
        if take == "outline":
            upper = [upper[-1]] if strict or (not owner and (backing or foreground)) else []
        elif take == "answer" or self.sections[index]["relative_level"] < 0.72:
            upper = upper[-2:]
        if strict:
            n = min(3, len(defining_pcs(chord)) + 1)
            upper = [p for p in UPPER if p != owner][-max(n, len(upper)) :]
        sound = any(self.active[a:b]) or bool(foreground) or strict
        if not sound:
            upper = []
        with_bass = sound and (strict or bool(bass) or (take != "outline" and bool(foreground)))
        # The original bass can articulate a chord member above an inferred root.
        bass_pc = chord["bass_pc"]
        if bass_weight and not strict:
            heard = max(bass_weight, key=bass_weight.get)
            if heard in pcs and bass_weight[heard] > 0.45:
                bass_pc = heard
        choices = []
        for p in CHOIR:
            if p in upper:
                choices.append((*positions(p, pcs), None))
            elif p == "Bass" and with_bass:
                choices.append(positions(p, (bass_pc,)))
            else:
                choices.append((None,))
        spotlight = [v["pitch"] for v in self.foreground[owner][a:b] if v] if owner else []
        selected = []
        for row in product(*choices):
            pitched = [v for v in row if v is not None]
            if any(hi <= lo for hi, lo in zip(pitched, pitched[1:])):
                continue
            if spotlight:
                j = CHOIR.index(owner)
                if any(p is not None and p <= max(spotlight) for p in row[:j]) or any(
                    p is not None and p >= min(spotlight) for p in row[j + 1 :]
                ):
                    continue
            present = {p % 12 for p in pitched}
            present.update(p % 12 for p, amount in foreground.items() if amount >= (b - a) * 0.3)
            loss = (65 if strict else 7) * len(defining_pcs(chord) - present)
            loss += 1.8 * len(set(pcs) - present)
            for j, pitch in enumerate(row):
                if pitch is None:
                    loss += 9 if CHOIR[j] in upper else 0
                    continue
                loss += 0.26 * abs(pitch - HOME[j])
                if j == 3:
                    continue
                loss -= 3 * min(1, backing_weight[pitch % 12])
                for lead, amount in foreground.items():
                    gap = abs(pitch - lead)
                    penalty = 33 if gap == 0 else 22 if gap in (1, 13) else 6 if gap == 11 else 0
                    loss += penalty * amount / (b - a)
            for hi, lo in zip(pitched, pitched[1:]):
                loss += 1.5 * (hi - lo == 12) + max(0, hi - lo - 14) * 0.6
            selected.append((row, loss))
        # The small set of best vertical positions leaves the horizontal solver several registers.
        return sorted(selected, key=lambda choice: choice[1])[:20], bass, backing

    def percussion(self, row, lo, hi, take):
        if take == "outline":
            return
        accents = {}
        for pos, hit in self.drum_hits:
            if not lo <= pos < hi:
                continue
            i = bisect_right(self.bar_edges, pos) - 1
            groove = self.e.get("groove_bars", {}).get(str(i + 1), {})
            if not groove.get("audible"):
                continue
            supported = any(
                g["kind"] == hit["kind"] and abs(self.bar_edges[i] + g["offset"] / GRID - pos) <= 1
                for g in groove["hits"]
            )
            if not supported and (take != "answer" or hit["strength"] < 0.68):
                continue
            weight = hit["strength"] + 0.5 * supported
            if pos not in accents or weight > accents[pos][0]:
                accents[pos] = (weight, hit)
        picked = []
        for pos, (_, hit) in sorted(accents.items(), key=lambda item: -item[1][0]):
            if all(abs(pos - other) >= 2 for other, _ in picked):
                picked.append((pos, hit))
        for pos, hit in picked:
            loud = min(90, round(53 + 25 * min(1, hit["strength"])))
            row[pos - lo] = event(DRUMS[hit["kind"]], "vp_source", loud, hit["kind"], [hit["id"]], 0.75)

    def candidate(self, index, take):
        if take not in TAKES:
            raise ValueError(f"Unknown accompaniment {take!r}")
        lo, hi = self.bounds(index)
        length = hi - lo
        cells = {p: row[lo:hi] for p, row in self.foreground.items()}
        cuts = sorted(
            {
                lo,
                hi,
                *(t for t in self.chord_edges if lo < t < hi),
                *(t for t in self.bar_edges if lo < t < hi),
            }
        )
        spans = list(zip(cuts, cuts[1:]))
        layers, observations = [], []
        for a, b in spans:
            chord = self.e["harmonies"][bisect_right(self.chord_edges, a)]
            options, bass, backing = self.choices(a, b, chord, index, take)
            if not options:
                raise ValueError("No ordered positions for the foreground and bass")
            layers.append(options)
            observations.append((bass, backing))
        level = min(1, self.sections[index]["relative_level"])
        for (a, b), row, (bass, backing) in zip(spans, voice_path(layers), observations):
            # Give one singer a measured backing-vocal entrance and release. A brief
            # partial or a doubled octave is insufficient to take over a whole line.
            backing_voice = None
            if take != "outline":
                candidates = [
                    ((min(b, y) - max(a, x)) * n["confidence"] / (1 + abs(pitch - n["pitch"]) / 6), part)
                    for part, pitch in zip(UPPER, row[:3])
                    if pitch is not None
                    for x, y, n in backing
                    if pitch % 12 == n["pitch"] % 12 and min(b, y) - max(a, x) >= 3
                ]
                if candidates:
                    backing_voice = max(candidates)[1]
            harmony = self.e["harmonies"][bisect_right(self.chord_edges, a)]
            for part, pitch in zip(CHOIR, row):
                if pitch is None:
                    continue
                start, end = a - lo, b - lo
                sources = bass if part == "Bass" else backing
                matching = [(x, y, n) for x, y, n in sources if n["pitch"] % 12 == pitch % 12]
                velocity = round(48 + 14 * level + 4 * (part == "Bass"))
                sung = "dm" if part == "Bass" else "oo"
                # Give a source credit only for the sounding portion supported by that observation.
                matches = [(max(a, x), min(b, y), n) for x, y, n in matching]
                points = {a, b}
                if take == "answer" and part == "Bass":
                    points.update(x for x, y, n in matches if x + 2 <= b and y - x >= 2)
                if part == backing_voice:
                    matches = [(x, y, n) for x, y, n in matches if y - x >= 3]
                    points.update(t for x, y, _ in matches for t in (x, y))
                edges = sorted(points)
                for x, y in zip(edges, edges[1:]):
                    if y <= x:
                        continue
                    src = max(
                        (n for u, v, n in matches if u <= x and y <= v),
                        key=lambda n: n["confidence"],
                        default=None,
                    )
                    if part == backing_voice and src is None and not harmony.get("locked"):
                        continue
                    role = ("bass" if part == "Bass" else "vocal_backing") if src else "harmonic_support"
                    ev = event(
                        pitch,
                        role,
                        velocity,
                        sung,
                        [src["id"]] if src else (),
                        src["confidence"] if src else 0.5,
                    )
                    pos, stop = x - lo, y - lo
                    prior = cells[part][pos - 1] if pos else None
                    source_onset = src and any(u == x and n is src for u, _, n in matching)
                    if (
                        prior
                        and prior["pitch"] == pitch
                        and prior["role"] == role
                        and prior["source_ids"] == ev["source_ids"]
                        and not source_onset
                    ):
                        ev = prior
                    cells[part][pos:stop] = [ev] * (stop - pos)
                if take == "answer" and part == "Soprano" and self.owners[index] is None:
                    # The answering upper line enters in a recorded solo gap. The two other parts carry the harmony.
                    for t in range(start, end):
                        if cells["Lead"][t] or cells["Whistle"][t]:
                            cells[part][t] = None
        if take == "answer":
            self.answer(cells, lo)
        self.percussion(cells["VP"], lo, hi, take)
        for p in CHOIR:
            if p != self.owners[index]:
                self.breathe(cells[p], lo, length)
        return cells

    def answer(self, cells, lo):
        """Echo the last two sung durations and contour in a real rest, within the sounding chord."""
        if not any(cells["Lead"]):
            return
        last = []
        row = cells["Lead"]
        part = "Soprano"
        for a, b, ev in runs(row):
            last = [*last[-1:], (a, b, ev["pitch"])]
            if len(last) < 2:
                continue
            start = b + 1
            durations = [max(2, min(4, y - x)) for x, y, _ in last]
            stop = start + sum(durations)
            if stop > len(row) or any(row[b:stop]) or any(cells["Whistle"][b:stop]):
                continue
            if any(self.foreground[p][lo + t] for p in UPPER for t in range(start, stop)):
                continue
            prior = None
            for (_, _, src), d in zip(last, durations):
                chord = self.e["harmonies"][bisect_right(self.chord_edges, lo + start)]["candidates"][0]
                floor = max(
                    (v["pitch"] for p in CHOIR[1:] for v in cells[p][start : start + d] if v), default=0
                )
                choices = [p for p in positions(part, tuple(chord["pcs"])) if floor < p]
                if choices:
                    target = HOME[0] if prior is None else prior + src - last[0][2]
                    pitch = min(choices, key=lambda p: abs(p - target))
                    cells[part][start : start + d] = [event(pitch, "editorial", 60, "du")] * d
                    prior = pitch
                start += d

    def breathe(self, row, lo, length):
        """Schedule actual releases on the recording clock, including a breath at a phrase seam."""
        times = self.times[lo : lo + length + 1]
        onset = None
        last_end = None
        for i in range(length):
            if row[i] is None:
                continue
            if last_end is None or times[i] - times[last_end] >= 0.15:
                onset = i
            if times[i + 1] - times[onset] > self.max_seconds:
                start = i
                while start > onset and times[i + 1] - times[start] < 0.15:
                    start -= 1
                row[start : i + 1] = [None] * (i + 1 - start)
                last_end, onset = None, None
            else:
                last_end = i + 1
        if row[-1] and onset is not None and times[-1] - times[onset] >= 1.0:
            start = length - 1
            while start > onset and times[-1] - times[start] < 0.16:
                start -= 1
            row[start:] = [None] * (length - start)

    def score(self, plan, title):
        if plan.get("format") != FORMAT or plan.get("evidence_digest") != digest(self.e):
            raise ValueError("The reduction specification belongs to different evidence")
        cells = {p: [] for p in PARTS}
        directions = {}
        for i, (section, choice) in enumerate(zip(self.sections, plan["phrases"], strict=True)):
            if choice["bars"] != section["bars"] or choice["section"] != i + 1:
                raise ValueError("The reduction specification must follow the recording's phrase order")
            phrase = self.candidate(i, choice["take"])
            if fingerprint(phrase) != choice["performance_digest"]:
                raise ValueError(f"Phrase {i + 1} differs from its auditioned performance")
            for p in PARTS:
                cells[p].extend(phrase[p])
            directions[str(section["bars"][0])] = dict(
                bars=section["bars"],
                mode="anchored",
                pace="steady",
                take=choice["take"],
                development=choice["reason"],
            )
        score = empty_score(self.e, title)
        write_staves(score, cells)
        # The recording origin may include silence. MIDI tick zero is the first written grid position.
        origin = self.e["timing"]["anchors"][0]["seconds"]
        score["playback_timing"] = {
            "anchors": [
                dict(tick=x["tick"], seconds=x["seconds"] - origin) for x in self.e["timing"]["anchors"]
            ]
        }
        score.update(
            composition_format=FORMAT,
            section_directions=directions,
            revision=1,
            recording_attack_adjustments=self.corrections if self.attack_policy == "move" else [],
            arranged_bars=[b["number"] for b in score["bars"]],
        )
        if self.attack_policy == "review":
            score.update(attack_policy="review", recording_attack_questions=self.corrections)
        return score
