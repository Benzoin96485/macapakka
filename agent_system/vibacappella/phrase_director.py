"""Commission the full cast, transcribe each phrase, then read back and revise the sung score."""

from bisect import bisect_right
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction

from .agent import schema
from .composition import INTEGER, STRING, array, choice, record
from .ensemble_balance import balance_brief, structural_windows, upper_prominence
from .harmonic_reading import FORMAT, check_reading, pedal_movements, rank_triads
from .music import DRUMS, GRID, NAMES, PARTS, seconds_to_tick, singing_range, tick_to_seconds
from .recording_tools import RecordingTools
from .rehearsal_clock import notation_view
from .storage import digest
from .tool_dialogue import request
from .vocal_reading import vocal_options
from .vocal_score import UPPER, confirm_scene, realize_score
from .choral_reduction import block_passages, listening_risks, trace_bar, wind_evidence
from .gesture_review import (
    acoustic_choice,
    alternative_reading,
    by_bar,
    choose_take,
    compare_bar,
    measured_take,
    render_reading,
)
from .vocal_gestures import (
    TREATMENTS,
    section_keyboard,
    singable_readings,
    typical_subdivision,
)

HIT = record(at=INTEGER, kind=choice(*DRUMS))
SCENE = record(
    first=INTEGER,
    top=choice(*UPPER),
    inner=choice(*UPPER),
    support=array(choice(*UPPER)),
    texture=choice("held", "pulse", "lift"),
    vp=array(HIT),
    reason=STRING,
)
FIGURE = record(part=choice(*UPPER), notes=array(record(at=INTEGER, length=INTEGER, pitch=INTEGER)))
BAR = record(bar=INTEGER, chords=array(record(at=INTEGER, symbol=STRING)), figures=array(FIGURE))
GRAMMAR = """Offsets and lengths are SIXTEENTHS from the start of each bar, including pickups. Write concert pitch.
Chord qualities: plain major as F, m, 5, dim, aug, 7, maj7, m7, m7b5, sus4, sus2, 7sus4, 6, m6, add9, madd9.
Express a pedal's moving inner voice as actual chord states at the sung attack positions, including sub-beat changes when heard.
Use a slash only for a persistently evidenced structural bass. An isolated melody tone or overtone should not become a held chord extension.
Every bar reading begins at 0. Optional figures are actual accompaniment notes in MIDI pitch, S 60–76, A 55–74, T 48–69.
Write them for a specific audible independent line, suspension or a musically connected answer. Leave figures empty where the cast suffices.
Lead, top, inner and bass observations are in the original recording's time. The rehearsal clock is separate."""


VOCAL_STYLE = """Read the phrase as singers. A piano roll normally has one collective consonant and sustained
chord members. Let the top contour, structural low note, distinct melodic arpeggios and the arrival in a new key speak.
Compare observed note lengths with the phrase's pulse. Use a new subdivision when a real motif, a syllable or an
independent recorded attack justifies singing it. Sustain common tones across chord labels. Test the actual bass
against the slowest changing fundamentals and the soprano against the preceding and following phrase.
Give an upper singer a connected line or a musically timed rest. Underlay decisions place a wordless countervoice
under an identified wind solo. Keep a genuine simultaneous lyric on Lead and the wind tune on Whistle."""


def harmonic_grammar(e):
    if not e["score_material"].get("balance"):
        return GRAMMAR
    return GRAMMAR.replace(
        "Express a pedal's moving inner voice as actual chord states at the sung attack positions, including sub-beat changes when heard.",
        "A moving upper voice can be a sung figure over one triad. Keep a change of chord only when the other sounding voices support it.",
    )


def named(profile, top):
    return " ".join(
        f"{NAMES[p]}{round(profile[p] / 10)}"
        for p in sorted(range(12), key=profile.__getitem__, reverse=True)[:top]
    )


def pitched(p):
    return NAMES[p % 12] + str(p // 12 - 1)


class PhraseEvidence:
    def __init__(self, e, whistle_confidence=0.8):
        e = notation_view(e)
        self.e = e
        self.rolls = {}
        if e["score_material"].get("version", 1) >= 10:
            from .rolled_harmony import rolled_layers, source_chords

            for section in e["performance_sections"]:
                first, last = section["bars"]
                material = e["score_material"]
                if (
                    material["balance"]["instrumental"]
                    .get(str(first), {})
                    .get("reading")
                    != "rolled harmony"
                ):
                    continue
                for bar in e["bars"][first - 1 : last]:
                    layers = rolled_layers(
                        e, bar, material["keyboard"][str(first)], source_chords(e, bar)
                    )
                    self.rolls[bar["number"]] = {
                        lane: [
                            [
                                int((n["start_tick"] - bar["start_tick"]) / GRID),
                                pitched(n["pitch"]),
                                int((n["end_tick"] - n["start_tick"]) / GRID),
                            ]
                            for n in notes
                        ]
                        for lane, notes in layers.items()
                        if notes
                    }
        self.starts = [b["start_tick"] // GRID for b in e["bars"]]
        self.instrument = defaultdict(list)
        for n in e["notes"]:
            t = round(seconds_to_tick(e, n["start"]) / GRID)
            bar = bisect_right(self.starts, t)
            if not bar or t >= e["timing"]["anchors"][-1]["tick"] // GRID:
                continue
            if (
                n["source"]
                in (
                    "piano",
                    "guitar",
                    "other",
                    "bass",
                    "accompaniment",
                    "lead",
                    "flute",
                )
                and n["confidence"] >= 0.4
            ):
                self.instrument[bar].append((t - self.starts[bar - 1], n))
        self.options = vocal_options(e, whistle_confidence)
        self.default = {k for k, v in self.options.items() if v["default"]}
        self.compact = {}
        self.details = {}
        for bar in e["bars"]:
            num = bar["number"]
            row = e["score_material"]["frames"][num - 1]
            frames = []
            for i in range(0, len(row), 2):
                block = row[i : i + 2]
                profiles = [[sum(f[v][p] for f in block) / len(block) for p in range(12)] for v in range(4)]
                frames.append([named(profile, top) for profile, top in zip(profiles, (3, 4, 4, 2))])
            notes = sorted(self.instrument[num], key=lambda item: (item[0], -item[1]["confidence"]))
            keys = [[at, pitched(n["pitch"])] for at, n in notes if n["source"] == "piano"]
            lead = [[at, pitched(n["pitch"])] for at, n in notes if n["role"] == "lead"]
            self.compact[num] = dict(
                bar=num,
                length=len(row),
                half_beats=frames,
                alternatives=sorted({NAMES[root] + quality for root, quality in rank_triads(row)}),
                piano_attacks=" ".join(f"{at}:{p}" for at, p in dict.fromkeys(map(tuple, keys))),
                vocal_attacks=" ".join(f"{at}:{p}" for at, p in lead),
            )
            movement = pedal_movements(
                row,
                [(at, n["pitch"] % 12) for at, n in notes if n["source"] == "piano"],
            )
            if movement:
                self.compact[num]["possible_pedal_motion"] = movement
            self.details[num] = dict(
                bar=num,
                sixteenths=[[named(prof, 6) for prof in cell] for cell in row],
                attacks=[
                    [
                        at,
                        n["source"],
                        pitched(n["pitch"]),
                        round(n["end"] - n["start"], 2),
                        n["id"],
                    ]
                    for at, n in notes
                ],
            )

    def register_peaks(self, n, beats=False):
        material = self.e["score_material"].get("registers")
        if not material:
            return {}
        from .registered_lines import FIRST_PITCH

        result = {}
        for view, frames in material[n - 1].items():
            if max(frames[0]) < 0.16:
                continue
            spans = []
            for frame in frames[1:] if beats else frames[:1]:
                peaks = [
                    i
                    for i, v in enumerate(frame)
                    if v >= max(0.12, max(frame) * 0.09) and v >= max(frame[max(0, i - 1) : i + 2])
                ]
                spans.append(
                    " ".join(
                        f"{pitched(i + FIRST_PITCH)}({frame[i]:.1f})"
                        for i in sorted(peaks, key=frame.__getitem__, reverse=True)[:5]
                    )
                )
            result[view] = " / ".join(spans)
        return result

    def options_for(self, first, last):
        return {k: v for k, v in self.options.items() if first <= v["bar"] <= last}

    def brief(self, n):
        row = dict(self.compact[n])
        if n in self.rolls:
            row["sung_roll_outline_at_pitch_duration"] = self.rolls[n]
        if self.e["score_material"].get("balance"):
            row["recorded_balance"] = balance_brief(self.e, n)
        matches = self.e["score_material"]["relatives"][n - 1]
        if matches:
            fit, j, shift = matches[0]
            related = self.compact[j]
            row["recurrence"] = dict(
                bar=j,
                transpose_to_here=shift,
                similarity=fit,
                piano_attacks=related["piano_attacks"],
                vocal_attacks=related["vocal_attacks"],
                mid=" / ".join(v[2] for v in related["half_beats"][::2]),
            )
        return row

    def review(self, n):
        row = self.compact[n]
        result = dict(
            bar=n,
            hypotheses=row["alternatives"],
            registered_beats=[" / ".join(frame) for frame in row["half_beats"][::2]],
            keyboard=row["piano_attacks"],
        )
        if self.e["score_material"].get("balance"):
            result["recorded_balance"] = balance_brief(self.e, n)
        if n in self.rolls:
            result["sung_roll_outline_at_pitch_duration"] = self.rolls[n]
        if "possible_pedal_motion" in row:
            result["possible_pedal_motion"] = row["possible_pedal_motion"]
        related = self.e["score_material"]["relatives"][n - 1]
        if related:
            _, j, shift = related[0]
            result["related_bar_and_shift"] = [j, shift]
        return result


def decision_evidence(legal):
    fields = (
        "id",
        "original",
        "target",
        "pitch",
        "default",
        "paired",
        "sources",
        "measured",
        "waveform_attacks",
        "overlap_with_lead",
    )
    return [{k: row[k] for k in fields if k in row} for row in legal.values()]


class PassageTools:
    guidance = """Use inspect_passage for independent register readings and exact instrumental attacks at each sixteenth.
You can compare a recurrence at its original key. For disputed singing you can also request a fresh local pitch measurement
or transcribe an excerpt. Readings are acoustic observations, not proof of instrument identity."""
    max_probes = 2

    def __init__(self, recording, data):
        self.recording, self.data = recording, data
        self.recent, self.stage_calls = [], {}
        self.identity = recording.signature()
        if data.e["score_material"].get("version", 1) >= 4:
            self.max_probes = 3
            self.per_tool_limits = {"inspect_passage": 1}
            self.guidance = (
                "Your brief already includes register peaks. One detailed register lookup is available. "
                "Use the remaining observations to transcribe uncertain attacks, check a pitch against "
                "the recording, or inspect the actual score."
            )

        if data.e["score_material"].get("balance"):
            self.guidance += " Use inspect_ensemble_balance to hear which layers lead, swell or release around a handover; dBFS is on a shared scale."

    def reserve_for_completion(self, label):
        """Reserve one submission per remaining phrase and a final evidence check before optional probes."""
        if self.data.e["score_material"].get("version", 1) < 4 or "-" not in label:
            return 0
        stage, number = label.split("-", 1)
        if not number.isdigit():
            return 0
        sections = self.data.e["performance_sections"]
        remaining = sum(s["bars"][1] >= int(number) for s in sections)
        groups = (len(sections)+1)//2
        harmony = (len(self.data.e["bars"])+11)//12
        # Reserve enough submissions for contextual verification as well as the paired readbacks.
        final_reserve = 23000
        if self.data.e["score_material"].get("version", 1) >= 7:
            final_reserve = max(final_reserve, 12000 * ((len(sections) + 5) // 6))
        if self.data.e["score_material"].get("version", 1) >= 10:
            final_reserve += 8500 * len(structural_windows(self.data.e))
        # The reserve includes the written phrase, acoustic profiles and schema in each submission.
        if stage == "transcribe":
            return 4800*remaining + 5800*harmony + 7200*groups + final_reserve
        if stage == "readback":
            return 7200*((remaining+1)//2) + final_reserve
        return 0

    def context(self):
        return {
            "views": self.recording.views,
            "profile_columns": [
                "accompaniment low",
                "accompaniment mid",
                "keyboard mid",
                "bass low",
            ],
        }

    def signature(self):
        return [self.identity, self.recording.score_ids, "phrase-recording/2"]

    def schemas(self):
        return [
            *([schema("inspect_ensemble_balance", "Compare recorded beat levels in dBFS and the two independent harmony readings across a phrase.",
                      {"first_bar":INTEGER,"last_bar":INTEGER},["first_bar","last_bar"])]
               if self.data.e["score_material"].get("balance") else []),
            *([schema("inspect_wind_phrase","Read measured wind pitches, alternate pitches, recording times and separator views.",
                      {"first_bar":INTEGER,"last_bar":INTEGER},["first_bar","last_bar"]),
               schema("trace_sung_bar","Trace attacks and tied notes to their sources and check their overlap with the bass.",
                      {"bar":INTEGER},["bar"])] if self.data.e["score_material"].get("version",1)>=7 else []),
            schema(
                "inspect_passage",
                "Read all sixteenth-note register spectra and timed source events for one bar.",
                {"bar": INTEGER},
                ["bar"],
            ),
            *[
                s
                for s in self.recording.schemas()
                if s["function"]["name"] in ("check_note_pitch", "transcribe_passage", "inspect_score")
            ],
        ]

    def dispatch(self, name, args):
        if name == "inspect_ensemble_balance":
            a, z = args["first_bar"], args["last_bar"]
            e = self.data.e
            if not (type(a) is int and type(z) is int and 1 <= a <= z <= len(e["bars"]) and z - a < 8):
                raise ValueError("Choose one to eight consecutive bars")
            return dict(units="dBFS, one shared scale across layers; offsets from the bar in sixteenths",
                        bars=[dict(balance_brief(e,n), upper_pitch_strength=upper_prominence(e,n),
                                   **({"sung_roll_outline":self.data.rolls[n]} if n in self.data.rolls else {})) for n in range(a,z+1)],
                        windows=[w for w in structural_windows(e) if w["first"] <= z and w["last"] >= a])
        if name == "inspect_wind_phrase":
            a,z=args["first_bar"],args["last_bar"]
            if not (type(a) is int and type(z) is int and 1<=a<=z<=len(self.data.starts) and z-a<8):
                raise ValueError("Choose one to eight consecutive bars")
            rows=wind_evidence(self.data.e,a,z)
            ev = self.data.e
            first = ev["bars"][a-1]["start_tick"]
            last = ev["bars"][z-1]
            lo = tick_to_seconds(ev, first)
            hi = tick_to_seconds(ev, last["start_tick"]+last["duration_ticks"])
            readings = []
            for reading in ev.get("provenance",{}).get("foreground",{}).get("wind_readings",[]):
                if reading["seconds"][0] < hi and reading["seconds"][1] > lo:
                    detail = {k:v for k,v in reading.items() if k != "frame_candidates"}
                    detail["frame_candidates"] = [n for n in reading.get("frame_candidates",[])
                                                  if n["end"] > lo and n["seconds"] < hi]
                    readings.append(detail)
            return dict(method="timed wind contour",total=len(rows),rows=rows,independent_readings=readings)
        if name == "trace_sung_bar":
            i=args["bar"]
            score=self.recording.scores.get("post_edit",self.recording.scores.get("first_reading"))
            if not score or type(i) is not int or not 1<=i<=len(self.data.starts):
                raise ValueError("Choose a bar in an available rendered score")
            return dict(method="written attacks, ties and bass overlap",
                        rows=[trace_bar(self.data.e,score,j) for j in range(max(1,i-1),min(len(self.data.starts),i+2)+1)])
        if name == "inspect_passage":
            if type(args.get("bar")) is not int or args["bar"] not in self.data.details:
                raise ValueError("Choose a bar in the recording")
            detail = self.data.details[args["bar"]]
            result = dict(
                bar=detail["bar"],
                sixteenths=[" / ".join(f) for f in detail["sixteenths"]],
                attacks=[" ".join(map(str, n)) for n in detail["attacks"]],
            )
            if self.data.e["score_material"].get("registers"):
                result["absolute_register_by_beat"] = self.data.register_peaks(args["bar"], beats=True)
            if "audible" in detail:
                result["audible"] = {k: "".join(map(str, v["attacks"])) for k, v in detail["audible"].items()}
            return result
        return self.recording.dispatch(name, args)


def validate_bars(bars, rows):
    check_reading(bars, rows)
    for b, row in zip(bars, rows):
        occupied = set()
        for fig in row["figures"]:
            p = fig["part"]
            low, high = singing_range(p)
            for n in fig["notes"]:
                a, z = n["at"], n["at"] + n["length"]
                if not 0 <= a < z <= b["duration_ticks"] // GRID or not low <= n["pitch"] <= high:
                    raise ValueError(f"Place the {p} figure within its range and bar {b['number']}")
                slots = {(p, i) for i in range(a, z)}
                if occupied & slots:
                    raise ValueError("Authored notes for one singer cannot overlap")
                occupied.update(slots)


def chosen_edits(defaults, answer, legal):
    use, omit = set(answer["apply"]), set(answer["retract"])
    if (use | omit) - set(legal) or use & omit:
        raise ValueError("Choose disjoint apply / retract ids from these vocal and whistle observations")
    return (set(defaults) | use) - omit


def written_bars(score, first, last):
    rows = []
    for i in range(first, last + 1):
        parts = {}
        for part in PARTS:
            values = [
                f"{Fraction(n['offset'], GRID)}:{Fraction(n['duration'], GRID)}:{pitched(n['pitch'])}"
                + ("~" if n.get("tie_stop") else "")
                for n in score["score"][part][i - 1]
                if n["pitch"] is not None
            ]
            if values:
                parts[part] = " ".join(values)
        rows.append(dict(bar=i, parts=parts))
    return rows


def drum_phases(e, section):
    """Describe where recurrent recorded drum accents fall in this meter."""
    first, last = section["bars"]
    votes = Counter()
    for num in range(first, last + 1):
        for hit in e.get("groove_bars", {}).get(str(num), {}).get("hits", []):
            votes[(hit["offset"] // GRID, hit["kind"])] += 1
    return [f"{at}:{kind}({hits}/{last - first + 1})" for (at, kind), hits in votes.most_common(6)]


def available_tokens(client, store):
    if store.path("budget.json").is_file() and client.cfg.get("max_total_tokens"):
        return client.cfg["max_total_tokens"] - store.read("budget.json")["tokens"]
    return float("inf")


def review_takes(client, store, label, instruction, data, fields, verify, tools, *, comparisons, reserve):
    if not comparisons:
        return request(client, store, label, instruction, data, fields, verify, tools)
    instruction += (" Fractions in the printed score are exact sixteenth-note units; 4/3 is a triplet eighth. "
                    "The phrase comparison distinguishes independently sourced attacks from untraced short notes.")
    if available_tokens(client, store) >= reserve or store.path("agent/composition/" + label + ".json").is_file():
        try:
            return request(client, store, label, instruction, dict(data, phrase_comparisons=comparisons),
                           fields, verify, tools)
        except RuntimeError as error:
            if "LLM budget exhausted" not in str(error):
                raise
    # The same two real renders and all written parts remain available under a finite model budget.
    picked = [r["first"] for r in comparisons if acoustic_choice(r["first_take"], r["second_take"])]
    answer = dict(replace_bars=[], replace_scenes=[], use_alternate=picked, apply=[], retract=[],
                  reason="Compared both rendered phrases to recorded accents, traced lines, leaps and pitch conflicts.",
                  reviewer="recording and score measurements", phrase_comparisons=comparisons)
    verify(answer)
    return answer


def review_harmony(client, store, book, plan):
    """Read structural bass and inner motion across complete progressions before voicing the choir."""
    rows = plan["bars"]
    proposed = [r["chords"] for r in rows]
    key = "unmeasured"
    keys = {}
    marks = {r["bar"]: r for r in book.e.get("rehearsal_marks", []) if "fifths" in r}
    for n in range(1, len(rows) + 1):
        if n in marks:
            mark = marks[n]
            key = f"{mark['fifths']} fifths, {mark.get('mode', 'major')}"
        keys[n] = key
    replacements = []
    for first in range(1, len(rows) + 1, 12):
        last = min(first + 11, len(rows))
        context = []
        for n in range(max(1, first - 1), min(len(rows), last + 1) + 1):
            row = book.compact[n]
            info = dict(
                bar=n,
                signature=keys[n],
                reading=proposed[n - 1],
                low_and_inner=[" / ".join((v[0], v[1], v[2])) for v in row["half_beats"]],
                bass_attacks=" ".join(
                    f"{at}:{pitched(note['pitch'])}"
                    for at, note in book.instrument[n]
                    if note["source"] == "bass"
                ),
                keyboard=row["piano_attacks"],
                melody=row["vocal_attacks"],
            )
            if book.e["score_material"].get("balance"):
                info["recorded_balance"] = balance_brief(book.e, n)
            if book.e["score_material"].get("registers"):
                info["absolute_register"] = book.register_peaks(n)
            if "possible_pedal_motion" in row:
                info["possible_motion"] = row["possible_pedal_motion"]
            nearby = book.e["score_material"]["relatives"][n - 1]
            if nearby:
                _, other, shift = nearby[0]
                info["recurrence"] = dict(bar=other, transpose=shift, chords=proposed[other - 1])
            context.append(info)

        def verify(answer):
            numbers = [x["bar"] for x in answer["replace"]]
            if sorted(set(numbers)) != numbers or any(i < first or i > last for i in numbers):
                raise ValueError("Replace complete readings for distinct requested bars in order")
            check_reading([book.e["bars"][i - 1] for i in numbers], answer["replace"])

        answer = request(
            client,
            store,
            f"harmony-{first:03}",
            "Independently adjudicate the underlying harmonic progression before voice allocation. "
            "Hear a pedal across barlines: compare the inner degree on each attack in the accompaniment and piano against "
            "its original register, bass, melody, cadence and transposed returns. Retain or resolve suspensions where the "
            "supporting voice actually moves. A passing tone over a triad does not require a new chord or extended chord. "
            "A slash needs a structural bass. Prefer a simple sustained interpretation where the sounding notes support it. "
            "Check entrances and modulations against both neighbours. Return only revised full bar readings, with a brief "
            "account of the instrumental evidence. Offsets are sixteenths, the first state is 0. " + harmonic_grammar(book.e),
            dict(first=first, last=last, bars=context),
            dict(
                replace=array(record(bar=INTEGER, chords=array(record(at=INTEGER, symbol=STRING)))),
                reason=STRING,
            ),
            verify,
        )
        for item in answer["replace"]:
            rows[item["bar"] - 1]["chords"] = item["chords"]
        replacements.append(dict(bars=[first, last], **answer))
    store.write("agent/phrase-score/harmony-review.json", replacements)


def connected_figures(book, plan):
    """Keep an isolated upper entrance when it quotes a call or matches a recorded line."""
    owner = {}
    for sect, scene in zip(book.e["performance_sections"], plan["scenes"], strict=True):
        for n in range(sect["bars"][0], sect["bars"][1] + 1):
            owner[n] = (sect, scene)
    rows = plan["bars"]

    def has_part(i, part):
        if not 1 <= i <= len(rows):
            return False
        section, cast = owner[i]
        return (
            part in cast["support"]
            or any(f["part"] == part and f["notes"] for f in rows[i - 1]["figures"])
            or section["role"] != "voice"
            and part in (cast["top"], cast["inner"])
        )

    removed = []
    for i, row in enumerate(rows, 1):
        section, _ = owner[i]
        if section["role"] != "voice":
            continue
        retained = []
        for fig in row["figures"]:
            part = fig["part"]
            notes = sorted(fig["notes"], key=lambda n: n["at"])
            if has_part(i - 1, part) or has_part(i + 1, part) or not notes:
                retained.append(fig)
                continue
            hits = sum(
                any(
                    abs(at - v["at"]) <= 1
                    and n["pitch"] % 12 == v["pitch"] % 12
                    and n["source"] in ("piano", "guitar", "other", "accompaniment", "backing")
                    and n["confidence"] >= 0.55
                    for at, n in book.instrument[i]
                )
                for v in notes
            )
            recent = [
                n["pitch"]
                for j in range(max(1, i - 2), i + 1)
                for at, n in sorted(book.instrument[j], key=lambda pair: pair[0])
                if n["role"] == "lead" and (j < i or at < notes[0]["at"])
            ]
            intervals = [b["pitch"] - a["pitch"] for a, b in zip(notes, notes[1:])]
            prior = [b - a for a, b in zip(recent, recent[1:])]
            echoed = bool(intervals) and any(
                prior[j : j + len(intervals)] == intervals for j in range(len(prior))
            )
            if echoed or (hits >= 2 and 3 * hits >= 2 * len(notes)):
                retained.append(fig)
            else:
                removed.append(dict(bar=i, part=part, notes=len(notes)))
        row["figures"] = retained
    return removed


def first_reading(client, store, cfg, e, tools, book, overview, style, scene_schema):
    sections, bars = e["performance_sections"], e["bars"]
    modern = e["score_material"].get("version", 1) >= 4
    stable = e["score_material"].get("version", 1) >= 7
    functions = block_passages(e) if stable else {}
    scenes = []
    for ix in range(0, len(sections), 12):
        batch = sections[ix : ix + 12]

        def check(answer):
            if [s["first"] for s in answer["scenes"]] != [s["bars"][0] for s in batch]:
                raise ValueError("Submit the requested first bars in order")
            for s, scene in zip(batch, answer["scenes"]):
                confirm_scene(scene, bars[s["bars"][0] - 1 : s["bars"][1]])

        answer = request(
            client,
            store,
            f"cast-{ix + 1:03}",
            "Plan actual vocal roles across this a cappella song. A quiet entry may use one inner voice; give upper singers "
            "connected entries, let each contribute early where musically justified and develop repeated phrases. "
            "Assign separate top and inner singers for keyboard, preferably vertically ordered. Support lists additional "
            "sustained singers during instrumental phrases and the desired accompanying singers during sung phrases. "
            "Bass has its own staff. Choose held, pulse, or lift articulation. Author a repeatable one-bar VP pattern "
            "as ordered {at,kind} in sixteenths for the measured meter, or [] for silence. Use an intelligible downbeat and "
            "a recurring contrasting accent using the observed drum phases offset:kind(votes/bars); let the solo and meter govern simplification. Only drum-active passages will use it. Consider phrase seams and modulations."
            + (
                (
                    " Choose keyboard=block for rolled harmony, outline to retain a moving tune, articulated for a distinct faster figure. "
                    + style
                )
                if modern
                else ""
            ),
            dict(form=overview, requested=overview[ix : ix + 12], prior=scenes[-2:]),
            {"scenes": array(scene_schema)},
            check,
        )
        scenes.extend(answer["scenes"])
    plan = dict(
        format=FORMAT,
        evidence_digest=digest(e),
        whistle_min_confidence=cfg["arrangement"]["whistle_min_confidence"],
        scenes=scenes,
        bars=[],
        vocal_edits=[],
    )
    edits = set(book.default)
    fields = dict(bars=array(BAR), apply=array(STRING), retract=array(STRING), reason=STRING)
    for ix, (s, scene) in enumerate(zip(sections, scenes, strict=True)):
        first, last = s["bars"]
        legal = book.options_for(first, last)

        def check(answer):
            validate_bars(bars[first - 1 : last], answer["bars"])
            chosen_edits(edits, answer, legal)

        context = dict(
            cast=scene,
            role=s["role"],
            bars=[book.brief(n) for n in range(first, last + 1)],
            columns=["instrumental low", "instrumental mid", "piano mid", "bass low"],
            preceding=plan["bars"][-2:],
            following=book.compact.get(last + 1, {}).get("half_beats", [])[:1],
            vocal_decisions=decision_evidence(legal),
        )
        if stable:
            context["conducting_gestures"] = {i:purpose for i,purpose in functions.items() if first<=i<=last}
            context["wind_contour"] = wind_evidence(book.e,first,last)
        if modern:
            for compact in context["bars"]:
                n = compact["bar"]
                peaks = book.register_peaks(n)
                compact["register"] = {
                    name: peaks[name] for name in ("guitar", "accompaniment") if name in peaks
                }
                compact["wind"] = " ".join(
                    f"{at}:{pitched(note['pitch'])}"
                    for at, note in book.instrument[n]
                    if note["role"] == "flute"
                )
        answer = request(
            client,
            store,
            f"transcribe-{first:03}",
            "Act as a transcriber and arranger. Read each bar's ordered acoustic profiles and instrument attacks in context. "
            "Find the underlying harmonic function and the actual changing inner notes. Compare repetitions under transposition. "
            "A strong bass partial can be a fifth, and a late passing seventh should not sustain through the whole bar. "
            "Keep clearly measured instrumental runs in the top and inner lines assigned in the cast. Where the observed "
            "upper note moves under a stationary root, inspect the individual attacks if the half-beat profile blurs them. "
            "Read the whole vocal phrase. Apply or retract the listed vocal decisions when supported by independent attacks, "
            "syllables, continuous pitches and rests. Defaults are already active. Empty lists preserve them. "
            + harmonic_grammar(e)
            + style,
            context,
            fields,
            check,
            tools,
        )
        plan["bars"].extend(answer["bars"])
        edits = chosen_edits(edits, answer, legal)
    plan["vocal_edits"] = sorted(edits)
    if e["score_material"].get("version", 1) >= 2:
        review_harmony(client, store, book, plan)
    if e["score_material"].get("registers"):
        from .registered_lines import apply_pedals, lines_over_pedals

        plan["pedal_lines"] = lines_over_pedals(e, plan["bars"])
        apply_pedals(plan["bars"], plan["pedal_lines"])
        plan["isolated_figure_review"] = connected_figures(book, plan)
    if modern:
        plan["singing_revisions"] = singable_readings(book, plan)
    return plan


def checkpoint_reading(client, store, cfg, e):
    """Resume the first reading of this run only when its actual rehearsal still reproduces."""
    file = "agent/phrase-score/first-reading.json"
    measured = "work/phrase-readback/measured.json"
    cast = "agent/composition/cast-001.json"
    if not all(store.path(path).is_file() for path in (file, measured, cast)):
        return None
    saved = store.read(file)
    if saved["evidence_digest"] != digest(e) or store.read(cast).get("model") != client.model:
        return None
    arr = cfg["arrangement"]
    score = realize_score(e, saved, arr["title"], arr["max_phrase_seconds"])
    return saved if digest(score) == store.read(measured)["score"] else None


def direct(client, store, cfg, e):
    book = PhraseEvidence(e, cfg["arrangement"]["whistle_min_confidence"])
    recording = RecordingTools(store, store, cfg, book.e)
    tools = PassageTools(recording, book)
    sections = e["performance_sections"]
    bars = e["bars"]
    modern = e["score_material"].get("version", 1) >= 4
    scene_schema = record(**SCENE["properties"], keyboard=choice(*TREATMENTS)) if modern else SCENE
    style = VOCAL_STYLE if modern else ""
    if e["score_material"].get("version", 1) >= 5:
        style += (" Compose an ensemble phrase with a named rhythmic job for each accompanying singer. "
                  "Pulse transfers recorded kicks to Bass; lift also gives an upper singer the answering accent. "
                  "Reserve held for a sustained bed, a quieter verse, or an exposed cadence. Let pedal, "
                  "moving guide tone and short instrumental reply take turns. Preserve complete contours. "
                  "The singers share a single conducting gesture through exposed rubato.")
    if e["score_material"].get("version", 1) >= 6:
        style += (" The sounding pitched accompaniment can license a three-voice backing under the solo. "
                  "Choose which singer carries the sustained guide tone, which has the rhythmic answer, and which "
                  "quotes the source. Write a full-choir arrival where the recording has a collective accent. "
                  "Carry a common tone or lead by step into a new key, and preserve genuine exposed solos.")
    stable = e["score_material"].get("version",1)>=7
    balanced = bool(e["score_material"].get("balance"))
    if balanced:
        style += (" Distinguish a rolled chord from a featured tune and an abstract opening. For a diffuse introduction, "
                  "compose a short singable motif or staggered answer in the recording's register, pulse and atmosphere. "
                  "Let a single foreground emerge against quieter sustained vowels. Preserve clearly played melodic detail. "
                  "Read absolute stem levels and the independent chord guides before assigning a register peak to Bass or a chord. "
                  "Give each modulation a preparation, common tone or stepwise guide, and a clear arrival; shape the preceding breath. "
                  "Use inspect_ensemble_balance and compare the result on both sides of the entrance.")
    elif stable:
        style += (" At a rolled keyboard introduction, instrumental handover, modulation approach or closing cadence, "
                  "reduce to shared sustained chord members. A ringing overtone is not a new bass or syllable. "
                  "Use one harmonic arrival for the final release. Check the last sung pitch against the next entrance. "
                  "The wind's actual pitched line has priority over coincident vocal or piano peaks. "
                  "Use inspect_wind_phrase for rival pitches and trace_sung_bar after a score is rendered.")
    if e["score_material"].get("version", 1) >= 10:
        style += (
            " In a roll, sing the ringing upper contour over held inner parts. Keep an audible change of harmony "
            "on its own beat, or one stable harmony while a neighbour or passing note resolves. Check both sides of a barline "
            "against the sounding bass, guide tones and melody. Only call for a new chord when the accompaniment changes."
        )
    functions = block_passages(e) if stable else {}
    overview = []
    for s in sections:
        first = s["bars"][0]
        lanes = e["score_material"]["keyboard"].get(str(first), {})
        overview.append(
            dict(
                bars=s["bars"],
                role=s["role"],
                **({"source_character": e["score_material"]["balance"]["instrumental"].get(str(first)),
                    "first_bar_balance": balance_brief(e, first)} if balanced else {}),
                level=s["relative_level"],
                drums=s["drums"],
                recorded_drum_phases=drum_phases(e, s),
                related=s.get("related_phrase"),
                **({"conducting_gestures": {i:purpose for i,purpose in functions.items() if first<=i<=s["bars"][1]}}
                   if stable else {}),
                measured_layers={k: len(v) for k, v in lanes.items()},
                meter=[bars[first - 1]["numerator"], bars[first - 1]["denominator"]],
            )
        )
    if modern:
        for section, entry in zip(sections, overview, strict=True):
            key = section["bars"][0]
            entry["typical_minimum_cells"] = typical_subdivision(e)
            if str(key) in e["score_material"]["keyboard"]:
                entry["keyboard_takes"] = {
                    name: {
                        lane: len(vals) for lane, vals in section_keyboard(e, key, {"keyboard": name}).items()
                    }
                    for name in TREATMENTS
                }
    plan = checkpoint_reading(client, store, cfg, e) if balanced else None
    if plan is None:
        plan = first_reading(client, store, cfg, e, tools, book, overview, style, scene_schema)
    edits = set(plan["vocal_edits"])
    arr = cfg["arrangement"]
    from .passage_writing import preliminary_reviewer
    reviewer = preliminary_reviewer(client, e)
    draft = realize_score(e, plan, arr["title"], arr["max_phrase_seconds"])
    store.write("agent/phrase-score/first-reading.json", plan)
    measured = render_reading(store, cfg, draft, "phrase-readback")
    alternatives = {}
    if modern:
        alternate = alternative_reading(plan, e)
        alt_score = realize_score(e, alternate, arr["title"], arr["max_phrase_seconds"])
        alt_mix = render_reading(store, cfg, alt_score, "phrase-alternative")
        left, right = by_bar(draft), by_bar(alt_score)
        alternatives = {
            i + 1: compare_bar(draft, alt_score, left, right, measured, alt_mix, i) for i in range(len(bars))
        }
    for n, detail in book.details.items():
        detail["audible"] = {name: rows[n - 1] for name, rows in measured["measured"].items()}
    recording.set_scores(first_reading=draft, **({"alternative": alt_score} if modern else {}))
    if modern:
        from .sonority import arrangement_conflicts
        conflicts = arrangement_conflicts(draft, e, 1, len(bars))
    metrical = e["score_material"].get("version", 1) >= 5
    alternate_issues = arrangement_conflicts(alt_score, e, 1, len(bars)) if metrical else []
    final = deepcopy(plan)
    reviews = []
    for ix in range(0, len(sections), 2):
        group = sections[ix : ix + 2]
        first, last = group[0]["bars"][0], group[-1]["bars"][1]
        legal = book.options_for(first, last)

        def verify(answer):
            numbers = [r["bar"] for r in answer["replace_bars"]]
            if len(set(numbers)) != len(numbers) or any(n < first or n > last for n in numbers):
                raise ValueError("Replace only distinct bars within this phrase group")
            validate_bars([bars[n - 1] for n in numbers], answer["replace_bars"])
            permitted = {s["bars"][0]: s["bars"] for s in group}
            used = set()
            for scene in answer["replace_scenes"]:
                key = scene["first"]
                if key not in permitted or key in used:
                    raise ValueError("Use the start of a requested phrase once for recasting")
                used.add(key)
                l, r = permitted[key]
                confirm_scene(scene, bars[l - 1 : r])
            selected = answer.get("use_alternate", [])
            if len(set(selected)) != len(selected) or set(selected) - permitted.keys():
                raise ValueError("Choose distinct first bars of the offered alternative phrases")
            chosen_edits(edits, answer, legal)

        comparisons = []
        if metrical:
            for section in group:
                a, z = section["bars"]
                comparisons.append(dict(first=a,
                    first_take=measured_take(draft, left, measured, conflicts, a, z),
                    second_take=measured_take(alt_score, right, alt_mix, alternate_issues, a, z)))
        remaining_groups = (len(sections) - ix + 1) // 2
        answer = review_takes(
            reviewer,
            store,
            f"readback-{first:03}",
            "Independently examine the actual sung score in sixteenths offset:length:pitch with ~ for ties from prior against "
            "the original recording profiles. You may replace full bar readings or restage a phrase, and change vocal "
            "interpretations. Check the active low note against the root, positions of suspensions and their resolutions, "
            "whether a passing seventh is being sung throughout, voice leading at modulation, redundant same-note consonants, "
            "unmotivated entrances, monotonous long absences and whether VP reinforces the meter. Retain well-supported "
            "material. A replacement bar supplies the complete chords and figures for that bar. Apply/retract ids affect "
            "the existing vocal decisions. Audible arrays are spectral attack strengths 0–9 for each sixteenth, "
            "measured in the original and an actual piano rehearsal render, aligned by musical position. The passage "
            "tool also has each individual printed singer's render measurements. Give a short checkable verdict. "
            + harmonic_grammar(e)
            + style
            + (
                " Compare the two rendered takes. use_alternate takes an entire phrase by its first bar;"
                " replacements then override that take. Check flagged sustained chromatic bass and same-register "
                "pitch evidence before accepting a harmony or an authored fill. Prefer fewer unnecessary consonants while keeping useful lines."
                if modern
                else ""
            ),
            dict(
                **(
                    {
                        "alternative": [
                            dict(
                                bar=n,
                                written=alternatives[n]["written_changes"],
                                short=[len(alternatives[n][v]["short"]) for v in ("before", "after")],
                                S_rest=[
                                    ("Soprano" in alternatives[n][v]["empty"]) for v in ("before", "after")
                                ],
                                mixed_attacks="".join(
                                    map(
                                        str,
                                        alt_mix["measured"]["Full_Mix"][n - 1]["attacks"],
                                    )
                                ),
                            )
                            for n in range(first, last + 1)
                        ],
                        "alternative_cast": alternate["scenes"][ix : ix + 2],
                        "written_pitch_conflicts": [r for r in conflicts if first <= r["bar"] <= last],
                    }
                    if modern
                    else {}
                ),
                cast=plan["scenes"][ix : ix + 2],
                original=[book.review(n) for n in range(first, last + 1)],
                written=written_bars(draft, max(1, first - 1), min(len(bars), last + 1)),
                harmonies=plan["bars"][first - 1 : last],
                registered_inner_lines=[
                    line
                    for line in plan.get("pedal_lines", [])
                    if line["first"] <= last and line["last"] >= first
                ],
                audible=[
                    {
                        k: "".join(map(str, v["attacks"]))
                        for k, v in book.details[n]["audible"].items()
                        if k in ("original", "Full_Mix", "vocals", "Lead", "drums", "VP")
                    }
                    for n in range(first, last + 1)
                ],
                vocal_decisions=decision_evidence(legal),
                active_edits=sorted(edits & legal.keys()),
            ),
            dict(
                replace_bars=array(BAR),
                replace_scenes=array(scene_schema),
                **({"use_alternate": array(INTEGER)} if modern else {}),
                apply=array(STRING),
                retract=array(STRING),
                reason=STRING,
            ),
            verify,
            tools,
            comparisons=comparisons, reserve=35000 + 6000 * remaining_groups,
        )
        for key in answer.get("use_alternate", []):
            choose_take(final, alternate, sections, key)
        for row in answer["replace_bars"]:
            final["bars"][row["bar"] - 1] = row
        for scene in answer["replace_scenes"]:
            j = next(j for j, s in enumerate(final["scenes"]) if s["first"] == scene["first"])
            final["scenes"][j] = scene
        edits = chosen_edits(edits, answer, legal)
        reviews.append(dict(bars=[first, last], **answer))
    if plan.get("pedal_lines"):
        from .registered_lines import apply_pedals
        apply_pedals(final["bars"], plan["pedal_lines"])
    if e["score_material"].get("registers"):
        final["isolated_figure_review"] += connected_figures(book, final)
    final["vocal_edits"] = sorted(edits)
    extra = {}
    if modern:
        final["singing_revisions"] += singable_readings(book, final)
        candidate = realize_score(e, final, arr["title"], arr["max_phrase_seconds"])
        post_edit_plan = deepcopy(final) if stable else None
        current_mix = render_reading(store, cfg, candidate, "phrase-review")
        current = by_bar(candidate)
        post_edit_conflicts = arrangement_conflicts(candidate, e, 1, len(bars))
        alternate_conflicts = arrangement_conflicts(alt_score, e, 1, len(bars))
        findings = listening_risks(candidate) if stable else []
        if stable:
            recording.set_scores(first_reading=draft,alternative=alt_score,post_edit=candidate)
        # The last reader sees only risk-bearing passages, with context and the measured alternative.
        risk = []
        for sect in sections:
            a, z = sect["bars"]
            rows = current[a - 1 : z]
            burden = sum(2 * len(r["short"]) + len(r["offbeat"]) + len(r["leaps"]) for r in rows)
            burden += sum(v.get("tied", 0) + v.get("rest", 0)
                          for r in rows for v in r.get("printed_sixteenths", {}).values())
            burden += sum("Soprano" in r["empty"] for r in rows) if z - a >= 2 else 0
            pitch_count = sum(a <= issue["bar"] <= z for issue in post_edit_conflicts)
            priority = sum(a<=f["bar"]<=z for f in findings)
            if stable:
                priority += int(any(str(i) in candidate["choral_blocks"] for i in range(a,z+1)))
                priority += int(bool(wind_evidence(book.e,a,z)))
            if burden or pitch_count or priority:
                risk.append(((priority,pitch_count, burden), a, z))
        if stable:
            targets = [row for row in risk if row[0][0] or row[0][1]]
        else:
            targets = sorted(sorted(risk, reverse=True)[:5], key=lambda x: x[1])
        selected = []
        verification_methods = []
        if targets:

            contexts = []
            for _, a, z in targets:
                contexts.append(
                    dict(
                        span=[a, z],
                        original=[book.review(i) for i in range(a, z + 1)],
                        current=written_bars(candidate, a, z),
                        alternative=written_bars(alt_score, a, z),
                        **({"with_neighbours":written_bars(candidate,max(1,a-2),min(len(bars),z+2)),
                            "stability_checks":[f for f in findings if a-2<=f["bar"]<=z+2],
                            "wind_observations":wind_evidence(book.e,a,z)} if stable else {}),
                        current_pitch_conflicts=[r for r in post_edit_conflicts if a <= r["bar"] <= z],
                        alternative_pitch_conflicts=[r for r in alternate_conflicts if a <= r["bar"] <= z],
                        observations=[
                            dict(
                                bar=i,
                                issue=current[i - 1],
                                mix=[
                                    "".join(
                                        map(
                                            str,
                                            m["measured"]["Full_Mix"][i - 1]["attacks"],
                                        )
                                    )
                                    for m in (current_mix, alt_mix)
                                ],
                                recording="".join(
                                    map(
                                        str,
                                        current_mix["measured"]["original"][i - 1]["attacks"],
                                    )
                                ),
                            )
                            for i in range(a, z + 1)
                        ],
                    )
                )
            answer = dict(use_alternate=[],unresolved=[])
            size = 3 if stable else len(contexts)
            for i in range(0,len(contexts),size):
                batch = contexts[i:i+size]
                offered = [c["span"][0] for c in batch]
                def check_final(submission):
                    chosen = submission["use_alternate"]
                    if len(set(chosen)) != len(chosen) or set(chosen)-set(offered):
                        raise ValueError("Choose only an offered phrase start")
                label = f"verify-{offered[0]:03}" if stable else "verify-gestures"
                try:
                    result = request(
                        reviewer, store, label,
                        "Compare the actual post-edit score and its measured rehearsal with the alternative. "
                        "Preserve the source tune and modulation. Select the alternate only for an improvement over "
                        "the current sung phrase. Explain any remaining flagged pitch against the source or name it "
                        "in unresolved. " + style, dict(phrases=batch),
                        dict(use_alternate=array({"type":"integer","enum":offered}),unresolved=array(STRING)),
                        check_final, tools if stable else None,
                    )
                    method = "model"
                except RuntimeError as error:
                    if not stable or "LLM budget exhausted" not in str(error):
                        raise
                    # Both scored takes and their PCM measurements already exist. Reuse
                    # the same phrase comparison and reject new risks on either side.
                    picks = []
                    alternative_risks = listening_risks(alt_score)
                    for context in batch:
                        a,z=context["span"]
                        window=(max(1,a-2),min(len(bars),z+2))
                        before=measured_take(candidate,current,current_mix,post_edit_conflicts,*window)
                        after=measured_take(alt_score,right,alt_mix,alternate_conflicts,*window)
                        existing={(f["bar"],f["part"],f["code"]) for f in findings if window[0]<=f["bar"]<=window[1]}
                        replacement={(f["bar"],f["part"],f["code"]) for f in alternative_risks if window[0]<=f["bar"]<=window[1]}
                        if not replacement-existing and acoustic_choice(before,after):
                            picks.append(a)
                    result=dict(use_alternate=picks,unresolved=[])
                    method = "score and rendered waveform"
                if stable:
                    verification_methods.append(dict(spans=[b["span"] for b in batch],method=method))
                for field in answer:
                    answer[field].extend(result[field])
            selected = answer["use_alternate"]
            for key in selected:
                choose_take(final, alternate, sections, key)
        else:
            answer = {"use_alternate": [], "unresolved": []}
        approved = realize_score(e, final, arr["title"], arr["max_phrase_seconds"]) if selected else candidate
        if stable:
            rejected = []
            if selected:
                proposed = listening_risks(approved)
                for first in selected:
                    a,z=next(s["bars"] for s in sections if s["bars"][0]==first)
                    old={(f["bar"],f["part"],f["code"]) for f in findings if a-2<=f["bar"]<=z+2}
                    new={(f["bar"],f["part"],f["code"]) for f in proposed if a-2<=f["bar"]<=z+2}
                    if new-old:
                        rejected.append(first)
                if rejected:
                    for key in rejected:
                        choose_take(final, post_edit_plan, sections, key)
                    selected=[k for k in selected if k not in rejected]
                    approved=realize_score(e,final,arr["title"],arr["max_phrase_seconds"])
            if balanced:
                from .passage_writing import write_and_review
                before_mix = render_reading(store, cfg, approved, "phrase-selected") if selected else current_mix
                if e["score_material"].get("version", 1) >= 10:
                    final["roll_references"] = {
                        num: draft["harmonic_reading"][int(num)-1]["chords"]
                        for num, kind in draft["choral_blocks"].items() if kind == "rolled harmony"
                    }
                final, approved, receipt = write_and_review(client, store, cfg, e, final, approved, before_mix, tools)
                answer["passage_writing"] = receipt
            residual = listening_risks(approved)
            wind_checks = []
            for section in sections:
                a,z=section["bars"]
                disputed=[n["id"] for n in wind_evidence(book.e,a,z) if n["risks"]]
                if disputed:
                    wind_checks.append(dict(bars=[a,z],uncertain_observations=disputed))
            answer = dict(answer,use_alternate=selected, rejected_neighbour_regressions=rejected,
                          all_staff_checks=[1,len(bars)], written_risks=residual,
                          verification_methods=verification_methods,
                          uncertain_wind=wind_checks,
                          unresolved=answer["unresolved"]+
                            [f"bar {f['bar']} {f['part']}: {f['code']}" for f in residual])
        final_folder = "phrase-final" if selected or balanced else "phrase-review"
        audible = render_reading(store, cfg, approved, final_folder) if selected or balanced else current_mix
        final_rows = by_bar(approved)

        def receipt(folder, mix):
            return dict(
                folder=folder,
                score=mix["score"],
                mix=mix["rehearsal_mix"],
                measurements=digest(mix),
            )

        feedback = dict(
            final_score=digest(approved),
            verification=answer,
            takes={
                "first": receipt("phrase-readback", measured),
                "alternative": receipt("phrase-alternative", alt_mix),
                "post_edit": receipt("phrase-review", current_mix),
                "final": receipt(final_folder, audible),
            },
            bars=[
                compare_bar(draft, approved, left, final_rows, measured, audible, i) for i in range(len(bars))
            ],
            reviewed_spans=[[a, z] for _, a, z in targets],
        )
        store.write("agent/phrase-score/gesture-review.json", feedback)
        extra["gesture_review"] = digest(feedback)
    store.write(
        "agent/phrase-score/readback.json",
        dict(
            **extra,
            first_score=digest(draft),
            first_mix=measured["rehearsal_mix"],
            measurements=measured["signature"],
            reviews=reviews,
            probe_usage=tools.stage_calls,
            **(
                {"harmony_review": digest(store.read("agent/phrase-score/harmony-review.json"))}
                if e["score_material"].get("version", 1) >= 2
                else {}
            ),
        ),
    )
    store.write("agent/phrase-score/spec.json", final)
    return final
