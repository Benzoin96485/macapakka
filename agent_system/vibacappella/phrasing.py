"""Realise a phrase cast on the score grid. One object in several cells is one held note."""
from itertools import groupby, product

from .music import EXPOSED_INTERVALS, GRID, PARTS, RANGES, TPQ, nearest_pitch, note, singing_range

UPPER = ("Soprano", "Alto", "Tenor")
CHOIR = (*UPPER, "Bass")
PITCHED = ("Lead", *CHOIR, "Whistle")
DEFAULT_ROLES = {"Soprano": "line", "Alto": "support", "Tenor": "support"}


def phrase_plan(phrase):
    phrase = phrase or {}
    roles = dict(phrase.get("roles", DEFAULT_ROLES))
    if set(roles) != set(UPPER) or any(r not in ("line", "answer", "support", "rest") for r in roles.values()):
        raise ValueError("Assign line, answer, support or rest to each of Soprano, Alto and Tenor")
    if sum(r in ("line", "answer") for r in roles.values()) > 1:
        raise ValueError("Choose one owner for the instrumental line or response")
    articulation = phrase.get("articulation", "connected")
    bass = phrase.get("bass", "source")
    entry = phrase.get("entry_ticks", 0)
    release = phrase.get("release_ticks", 0)
    if articulation not in ("connected", "rhythmic") or bass not in ("anchor", "source"):
        raise ValueError("Unknown line articulation or bass style")
    if any(type(t) is not int or t < 0 or t % GRID for t in (entry, release)):
        raise ValueError("Phrase entry and release must be nonnegative multiples of 120 ticks")
    plan = dict(roles=roles, articulation=articulation, bass=bass, entry_ticks=entry, release_ticks=release)
    if phrase.get("reason"):
        plan["reason"] = phrase["reason"]
    if phrase.get("soprano_highlight","").strip():
        plan["soprano_highlight"] = phrase["soprano_highlight"].strip()
    if phrase.get("line_source") in ("piano","guitar"):
        plan["line_source"] = phrase["line_source"]
    if "lead_relation" in phrase:
        if phrase["lead_relation"] not in ("underlay", "counterline"):
            raise ValueError("Choose an underlay or an independent counterline")
        plan["lead_relation"] = phrase["lead_relation"]
    return plan


class BarVoices:
    def __init__(self, duration, previous, cell_times, highlight=""):
        self.cells = {p: [None] * (duration // GRID) for p in PARTS}
        self.previous = previous
        self.cell_times = cell_times
        self.highlight = highlight

    def brief_dropout(self, start, end):
        return end == start + 1 and self.cell_times[end] - self.cell_times[start] < .12

    def crossings(self, part, pitch, start, end):
        index = CHOIR.index(part)
        above = sum(c["pitch"] < pitch for p in CHOIR[:index] for c in self.cells[p][start:end] if c)
        below = sum(c["pitch"] > pitch for p in CHOIR[index+1:] for c in self.cells[p][start:end] if c)
        return above + below

    def register(self, part, pc, start, end, target):
        """Choose one octave for the whole note, including any crossing moving voice."""
        lo, hi = singing_range(part, self.highlight)
        choices = (p for p in range(lo, hi + 1) if p % 12 == pc)
        return min(choices, key=lambda p: (self.crossings(part, p, start, end),
                                           self.unisons(part, p, start, end), abs(p - target)))

    def unisons(self, part, pitch, start, end):
        return sum(any(self.cells[p][i] and self.cells[p][i]["pitch"] == pitch for p in PITCHED if p != part)
                   for i in range(start, end))

    def doubled_class(self, parts, pitch, start, end):
        return sum(any(self.cells[p][i] and self.cells[p][i]["pitch"] % 12 == pitch % 12 for p in parts)
                   for i in range(start, end))

    def place(self, part, start, end, pitch, role, sources=(), syllable="", velocity=64):
        ev = note(pitch, 0, GRID, role, [n["id"] for n in sources], velocity,
                  syllable, max((n["confidence"] for n in sources), default=.5))
        self.cells[part][start:end] = [ev] * (end - start)
        self.previous[part] = pitch

    def transcription(self, part, start, end, n, role):
        free = [i for i in range(start, end) if self.cells[part][i] is None]
        if not free:
            return
        lo, hi = RANGES[part]
        pitch = n["pitch"]
        if not lo <= pitch <= hi:
            pitch = nearest_pitch(pitch % 12, part, self.previous[part])
        ev = note(pitch, 0, GRID, role, [n["id"]], 80 if part == "Lead" else 64,
                  n.get("syllable", ""), n["confidence"])
        for i in free:
            self.cells[part][i] = ev
        self.previous[part] = pitch


def select_line(rows, part, previous, spacing, rhythmic, bridge_gap=None):
    """Reduce polyphonic detections to one contour, keeping attacks on source onsets."""
    selected = []
    for start, group in groupby(rows, key=lambda row: row[0]):
        candidates = list(group)
        def salience(row):
            _, end, n = row
            pitch = nearest_pitch(n["pitch"] % 12, part, previous)
            distance = abs(pitch - previous) + .5 * abs(pitch - n["pitch"])
            return n["confidence"] + .10 * min(end - start, 6) - .045 * distance
        _, end, n = max(candidates, key=salience)
        pc = n["pitch"] % 12
        same = [r for r in candidates if r[2]["pitch"] % 12 == pc]
        end = max(r[1] for r in same)
        sources = [r[2] for r in same]
        # Overlapping detections of one sustained pitch frequently disagree on ID or stem.
        if (selected and not rhythmic and selected[-1][2] % 12 == pc
                and (start <= selected[-1][1] or (bridge_gap and bridge_gap(selected[-1][1], start)))
                and not any(x.get("syllable") for x in sources + selected[-1][3])):
            selected[-1][1] = max(selected[-1][1], end)
            selected[-1][3].extend(sources)
        elif (selected and not rhythmic and selected[-1][2] % 12 == pc and end - start == 1
              and 0 < start - selected[-1][1] <= 2 and start % (TPQ // GRID)
              and not any(x.get("syllable") for x in sources)):
            # A weak, detached one-cell echo adds an attack without developing the line.
            continue
        elif selected and start - selected[-1][0] < spacing:
            continue
        else:
            selected.append([start, end, n["pitch"], sources])
        previous = nearest_pitch(pc, part, previous)
    return selected


def motion_line(voices, local, part, stop, plan, texture, density):
    entry = plan.get("entry_ticks", 0) // GRID
    rows = [(a, min(b, stop), n) for a, b, n in local if entry <= a < stop
            and n["source"] in ("piano", "guitar") and n["confidence"] >= (.45 if texture == "sparse" else .15)]
    yielding = (plan.get("lead_relation") == "underlay" and plan["articulation"] == "connected"
                and any(voices.cells["Lead"][:stop]))
    if plan["roles"][part] == "answer" or yielding:
        # An answer ends when the lead re-enters. Its attack must be present in the source.
        gaps = []
        for a, b, n in rows:
            end = next((i for i in range(a, b) if voices.cells["Lead"][i]), b)
            if end > a and (not yielding or end - a >= TPQ // (2 * GRID)):
                gaps.append((a, end, n))
        rows = gaps
    rhythmic = plan["articulation"] == "rhythmic"
    if not rhythmic:
        source = plan.get("line_source")
        if source:
            rows = [row for row in rows if row[2]["source"] == source]
            # An isolated subdivision just before a stronger, longer eighth-grid
            # attack should not win merely because the greedy selector sees it first.
            anchors = {a for a,b,n in rows if a % 2 == 0 and b-a >= 2 and n["confidence"] >= .55}
            rows = [(a,b,n) for a,b,n in rows if a+1 not in anchors or a % 2 == 0 or b-a > 2
                    or n.get("syllable") or n.get("attribution") == "reviewed_separation_candidate"]
    if not rhythmic:
        # Select a different source gesture when this one mostly shadows the melody or
        # a backing vocal. Changing its octave would still double the same material.
        occupied = [p for p in PITCHED if p != part and p != "Bass"]
        independent = []
        for _, group in groupby(rows, key=lambda row: row[0]):
            candidates = [(r, voices.doubled_class(occupied, r[2]["pitch"], r[0], r[1])) for r in group]
            alternatives = [r for r, count in candidates if r[2].get("syllable") or 2 * count <= r[1]-r[0]]
            # A lone line can briefly coincide with the lead. Keep its independent
            # beginning or resolution, but omit an untexted figure doubled throughout.
            independent.extend(alternatives or [r for r, count in candidates if count < r[1]-r[0]])
        rows = independent
    # A connected line selects fewer onsets in sparse/sustained textures. A rhythmic
    # motif explicitly requested by the arranger keeps distinct, even rapid, attacks.
    beat = TPQ // GRID
    spacing = 1 if rhythmic else max(1, round(beat * ({"flow": 1, "sustain": 1.5, "sparse": 2}[texture] - .75 * density)))
    def bridge(a, b):
        if (plan["roles"][part] == "answer" or yielding) and any(voices.cells["Lead"][a:b]):
            return False
        return voices.brief_dropout(a, b)
    selected = select_line(rows, part, voices.previous[part], spacing, rhythmic, bridge)
    for i, (a, b, raw, sources) in enumerate(selected):
        end = min(b, selected[i + 1][0]) if i + 1 < len(selected) else b
        # Apply this after merging holds and clipping to the next attack. Off-eighth
        # remnants below the breath threshold add a consonant to a connected line.
        if (not rhythmic and a % 2 and voices.brief_dropout(a, end)
                and not any(n.get("syllable") for n in sources)
                and not (end == len(voices.cell_times)-1 and any(n["end"] > voices.cell_times[-1]+.04 for n in sources))):
            continue
        target = nearest_pitch(raw % 12, part, voices.previous[part])
        pitch = voices.register(part, raw % 12, a, end, (target * 2 + raw) / 3)
        voices.place(part, a, end, pitch, "piano", sources, sources[0].get("syllable", ""))


def bass_span(voices, local, start, end, chord, style, density, pulses=None):
    pc = chord["bass_pc"]
    rows = [(a, min(b, end), n) for a, b, n in local
            if n["source"] == "bass" and a < end and b > start]
    anchor = [n for a, b, n in rows if a <= start < b and n["pitch"] % 12 == pc]
    motion = []
    if style == "source":
        # Keep a bass gesture when a plausible bass-register detection follows the inversion.
        spacing = max(1, round((TPQ / GRID) * (1.25 - .75 * density)))
        moving = [row for row in rows if row[0] >= start + spacing
                  and row[2]["pitch"] <= RANGES["Bass"][1] + 12 and row[2]["confidence"] >= .3]
        if pulses is not None:
            moving = [r for r in moving if r[0] in pulses and r[2]["pitch"]%12 in chord["pcs"]
                      and r[1]-r[0]>=2]
        motion = select_line(moving, "Bass", voices.previous["Bass"], spacing, rhythmic=True)
    first = motion[0][0] if motion else end
    target = .55 * voices.previous["Bass"] + .45 * sum(RANGES["Bass"]) / 2
    if anchor:
        source_pitch = min((n["pitch"] for n in anchor), key=lambda p: abs(p - target))
        if RANGES["Bass"][0] <= source_pitch <= RANGES["Bass"][1]:
            target = (target + source_pitch) / 2
    pitch = nearest_pitch(pc, "Bass", target)
    preceding = voices.cells["Bass"][start-1] if start else None
    held = (preceding and preceding["pitch"] == pitch and anchor
            and any(n["id"] in preceding["source_ids"] for n in anchor)
            and not any(a == start and n["pitch"] % 12 == pc for a, _, n in rows))
    if held:
        voices.cells["Bass"][start:first] = [preceding] * (first - start)
        preceding["source_ids"] = list(dict.fromkeys(preceding["source_ids"] + [n["id"] for n in anchor]))
    else:
        voices.place("Bass", start, first, pitch, "bass" if anchor else "harmonic_support",
                     anchor, "dum", velocity=62)
    for i, (a, b, raw, sources) in enumerate(motion):
        release = min(b, motion[i + 1][0]) if i + 1 < len(motion) else b
        pitch = nearest_pitch(raw % 12, "Bass", voices.previous["Bass"])
        voices.place("Bass", a, release, pitch, "bass", sources, "dum", velocity=64)


def longest_gap(cells, start, end, reserved=()):
    def free(i):
        return cells[i] is None and i not in reserved
    gaps = (list(indices) for available, indices in groupby(range(start, end), key=free) if available)
    return max(gaps, key=len, default=[])


def room_for_colours(voices, support, part, a, b, pc, chords):
    """A provisional doubling may yield its singer to a defining harmony tone."""
    for start, end, chord in chords:
        if b <= start or a >= end:
            continue
        present = {v["pitch"] % 12 for p in CHOIR for v in voices.cells[p][start:end] if v}
        missing = set(chord.get("required_pcs", chord["pcs"])) - present - {pc}
        if missing:
            room = sum(len(longest_gap(voices.cells[p], start, end, range(a, b) if p == part else ()))
                       >= min(end - start, TPQ // (2 * GRID)) for p in support)
            if room < len(missing):
                return False
    return True


def backing_voices(voices, local, support, entry, stop, chords, owners, connected):
    provisional = {n["id"] for _, _, n in local if n["role"] == "backing_candidate"}
    for a, b, n in local:
        if a >= stop or b <= entry or n["role"] not in ("backing", "backing_candidate"):
            continue
        a = max(a, entry)
        end = min(b, stop)
        if (n["role"] == "backing_candidate" and not n.get("syllable")
                and voices.doubled_class(("Lead", "Whistle"), n["pitch"], a, end) == end-a):
            continue
        options = []
        for p in support:
            if any(voices.cells[p][a:end]):
                continue
            if n["role"] == "backing_candidate" and not room_for_colours(
                    voices, support, p, a, end, n["pitch"] % 12, chords):
                continue
            owner, old_pitch = owners.get(n["id"], (None, None))
            target = old_pitch if p == owner else voices.previous[p]
            pitch = voices.register(p, n["pitch"] % 12, a, end, target)
            options.append((voices.crossings(p, pitch, a, end), voices.unisons(p, pitch, a, end),
                            owner is not None and p != owner,
                            abs(pitch - n["pitch"]) + abs(pitch - voices.previous[p]), p, pitch))
        if options:
            _, unisons, _, _, part, pitch = min(options)
            if n["role"] == "backing_candidate" and unisons == end - a:
                continue
            cells = voices.cells[part]
            left = a
            if a > entry and cells[a-1] is None and voices.brief_dropout(a-1, a):
                left -= 1
            earlier = cells[left-1] if left > entry else None
            if (connected and earlier and earlier["pitch"] == pitch and earlier["role"] == "vocal_backing"
                    and not (earlier["syllable"] or n.get("syllable")) and n["id"] in provisional
                    and provisional.issuperset(earlier["source_ids"])):
                cells[left:end] = [earlier] * (end-left)
                earlier["source_ids"] = list(dict.fromkeys([*earlier["source_ids"], n["id"]]))
                earlier["confidence"] = max(earlier["confidence"], n["confidence"])
                voices.previous[part] = pitch
                continue
            voices.place(part, a, end, pitch, "vocal_backing", [n], n.get("syllable", ""))


def harmonic_support(voices, support, start, end, chord, texture, underlay=False):
    """Voice the defining colours over substantial spans. Leave holes around backing phrases."""
    sounding = [{voices.cells[p][i]["pitch"] % 12 for p in CHOIR if voices.cells[p][i]}
                for i in range(start, end)]
    tones = set(chord["pcs"])
    required = set(chord.get("required_pcs", chord["pcs"]))
    missing = required.difference(*sounding)
    foreground = [{voices.cells[p][i]["pitch"] % 12 for p in ("Lead", "Whistle") if voices.cells[p][i]}
                  for i in range(start, end)]
    options = {}
    for p in support:
        gap = longest_gap(voices.cells[p], start, end)
        if len(gap) >= min(end - start, TPQ // (2 * GRID)):
            options[p] = gap[0], gap[-1] + 1
    # Compare complete voicings so a convenient octave for one singer cannot force
    # the next singer across the foreground. A partial gap is used only for a missing colour.
    choices = []
    for p, (a, b) in options.items():
        whole = (a, b) == (start, end)
        pcs = tones if whole else missing
        lo, hi = singing_range(p, voices.highlight)
        pitches = [q for q in range(lo, hi+1) if q % 12 in pcs]
        choices.append([*pitches, None])

    # Evaluate each sustained addition against the material already sounding just once.
    fixed = {}
    for (part, (a, b)), pitches in zip(options.items(), choices):
        sounding_pitches = [ev["pitch"] for other in PITCHED if other != part
                            for ev in voices.cells[other][a:b] if ev] if underlay else []
        for pitch in pitches:
            if pitch is not None:
                tension = sum(abs(pitch - q) in EXPOSED_INTERVALS for q in sounding_pitches)
                fixed[part, pitch] = voices.crossings(part, pitch, a, b), voices.unisons(part, pitch, a, b), tension

    def cost(pitches):
        audible = [pcs.copy() for pcs in sounding]
        placed = []
        crossings = unisons = exposed = doubled = motion = 0
        for (p, (a, b)), pitch in zip(options.items(), pitches):
            if pitch is None:
                continue
            cross, same, tension = fixed[p, pitch]
            crossings += cross
            unisons += same
            exposed += tension
            for x, y, higher in placed:
                overlap = max(0, min(b, y) - max(a, x))
                crossings += overlap * (higher < pitch)
                unisons += overlap * (higher == pitch)
                if underlay:
                    exposed += overlap * (abs(higher-pitch) in EXPOSED_INTERVALS)
            placed.append((a, b, pitch))
            for i in range(a-start, b-start):
                doubled += pitch % 12 in audible[i] or pitch % 12 in foreground[i]
                audible[i].add(pitch % 12)
            motion += abs(pitch - voices.previous[p]) + .3 * abs(pitch - sum(RANGES[p]) / 2) + 1
        # A defining note needs to register in the phrase. If the line already carries
        # it for half the span, doubling every remaining cell adds little musical value.
        colour_deficit = sum(max(0, (end-start+1)//2 - sum(pc in pcs for pcs in audible)) for pc in required)
        optional_gaps = sum(len(tones - pcs - front) for pcs, front in zip(audible, foreground))
        return (len(required.difference(*audible)), crossings, unisons, colour_deficit,
                optional_gaps + 2 * doubled + 2 * exposed, motion)

    for (part, (a, b)), pitch in zip(options.items(), min(product(*choices), key=cost)):
        if pitch is not None:
            voices.place(part, a, b, pitch, "harmonic_support", syllable="oo",
                         velocity=48 if texture == "sparse" else 56)
