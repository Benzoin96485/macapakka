"""Commission a form, write phrase scores, and read back two realized takes through the configured LLM."""

import re

from .arrange import source_spans, whistle_register
from .music import GRID, singing_range
from .recording_tools import RecordingTools
from .tool_dialogue import request

FORMAT = "phrase-score/1"
VOICES = ("Soprano", "Alto", "Tenor", "Bass", "VP")
STRING = {"type": "string"}
INTEGER = {"type": "integer"}


def record(**fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def array(item):
    return dict(type="array", items=item)


def choice(*items):
    return dict(type="string", enum=list(items))


PATTERN = record(name=STRING, notes=STRING)
SCENE = record(
    section=INTEGER,
    mode=choice("anchored", "free"),
    pace=choice("steady", "gather", "linger", "arch"),
    character=STRING,
)
TRACKS = record(**{p: array(STRING) for p in VOICES})
PHRASE = record(section=INTEGER, dynamic=choice("p", "mp", "mf", "f"), tracks=TRACKS)
LANGUAGE = """You are composing an actual singable a cappella score. Your output sounds at the written attacks.
Write motifs as ordered pitch:duration words. A duration is an integer in sixteenths (4=quarter,
6=dotted quarter, 8=half). Example in 4/4: '1:6 3:2 5:4 r:4'. A normal 3/4 bar totals 12, 6/8 also totals 12.
Each motif fills a nominal bar. A short pickup takes its END; a short final bar takes its beginning.
A whole bar of any length can use the built-ins rest or pad. Instruments use 'r' rest. Pitched parts can use
'v' for a jointly voiced chord tone, 'b' for the recorded bass/inversion, '1 3 5 7' for chord degrees (nearest available member),
's1' to 's7' for a literal local-key scale degree (use passing tones intentionally and resolve them; especially useful for featured lines).
A literal concert pitch with octave (e.g. E4:6, F#4:2, Bb3:8) fixes the sung note and octave. Write a literal
chromatic approach or suspension if its resolution is clear. Ranges are S C4-E5, A G3-D5, T C3-A4, B C2-C4.
A leading ~ permits a tie to the preceding identical pitch; prefix ! instead for an accent. One beatboxer writes K (kick),
pf (snare), t (closed hat), ka, ts, dm or ksh; these and rests use the same duration grammar. Motif names use short ASCII letters,
digits or underscore, starting with a letter. A track lists motif names in order, cycling across the phrase. You may specify
a different name for every bar, plan a two-bar call and answer, give someone a bar off, or share a motif later in a new part.
rev(name) retrogrades the motif; echo(name) admits whole notes only in a free space in the solo/whistle; quote on an upper
staff retains the measured exposed theme. Include at least one actual authored pitched motif. For upper voices use eighths or
longer (at most 5 pitched attacks/bar in accompaniment, 6 in free phrases); Bass up to 5; VP up to 8 attacks. Avoid mechanical
unison repetitions. Keep one main moving layer at a time; contrast long background syllables against the moving line.
Prefer recurring kick and backbeat where the song needs a groove. Chord turns and local keys are provided. 'pad' on Bass supplies
the written inversion; 'pad' on an upper staff chooses a suitable chord member and ties common tones. Lead and confirmed whistle
are supplied from the recording. In an anchored instrumental/vocalise with a measured theme put quote on exactly one upper singer
throughout. In free music you may invent all SATB/VP material, including silence. Write music for human voices, not instruments."""
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}\Z")
TOKEN = re.compile(r"([!~]?)([A-G][#b]?[0-9]|s[1-7]|[1357vbr]|K|pf|ka|ts?|ksh|dm):([1-9][0-9]?)\Z")
USE = re.compile(r"(echo|rev)\(([A-Za-z][A-Za-z0-9_]*)\)\Z")
BUILTINS = {"rest", "pad", "quote"}
HITS = {"K", "pf", "ka", "t", "ts", "ksh", "dm"}


def literal_pitch(symbol):
    if not re.fullmatch(r"[A-G][#b]?[0-9]", symbol):
        return None
    natural = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    return 12 * (int(symbol[-1]) + 1) + natural[symbol[0]] + {"": 0, "#": 1, "b": -1}[symbol[1:-1]]


def decode(notes):
    words = notes.split()
    if not 1 <= len(words) <= 32:
        raise ValueError("A motif must contain 1 to 32 pitch:duration words")
    result = []
    for word in words:
        m = TOKEN.fullmatch(word)
        if not m:
            raise ValueError(f"Invalid motif token {word!r}; use pitch:integer e.g. 3:4")
        flag, pitch, length = m.groups()
        result.append((pitch, int(length), flag))
    return result


def library(patterns):
    out = {}
    for p in patterns:
        name = p["name"]
        if not NAME.fullmatch(name) or name in out or name in BUILTINS:
            raise ValueError(f"Duplicate or invalid motif name {name!r}")
        out[name] = decode(p["notes"])
    return out


def freedom(e):
    sections = e["performance_sections"]
    spans = source_spans(e)
    flute_ids = whistle_register(e["notes"])
    protected = [(a, b) for a, b, n in spans if n["role"] == "lead" or n["id"] in flute_ids]
    result = []
    for i, section in enumerate(sections):
        first, last = section["bars"]
        a = e["bars"][first - 1]["start_tick"]
        bar = e["bars"][last - 1]
        b = bar["start_tick"] + bar["duration_ticks"]
        material = e["ensemble_phrasing"]["motifs"].get(str(first), {}).get("material", [])
        clear = not any(lo < b and hi > a for lo, hi in protected)
        edge = i in (0, len(sections) - 1) and section["role"] == "instrumental"
        # A missing extracted motif alone is insufficient evidence that a middle passage is sound effects.
        tonal = set()
        if clear and not edge and not material:
            for lo, hi, note in spans:
                if (
                    hi - lo >= 2 * GRID
                    and note["confidence"] >= 0.60
                    and note["source"] not in ("drums", "noise")
                    and note["role"] not in ("ignore",)
                ):
                    tonal.update(range(max(a, lo), min(b, hi), GRID))
        effect = section["role"] in ("effects", "sound_effect") or (
            section["role"] == "instrumental"
            and not material
            and not section.get("drums")
            and section.get("backing_occupation", 0) < 0.05
            and len(tonal) * GRID < 0.18 * (b - a)
        )
        result.append(bool(clear and (edge or effect)))
    return result


def briefs(e):
    rows = []
    spans = source_spans(e)
    flute = whistle_register(e["notes"])
    featured = [(a, b, n) for a, b, n in spans if n["role"] == "lead" or n["id"] in flute]
    eligible = freedom(e)
    key_marks = [m for m in e.get("rehearsal_marks", []) if "fifths" in m]
    for i, section in enumerate(e["performance_sections"]):
        first, last = section["bars"]
        bars = []
        for bar in e["bars"][first - 1 : last]:
            lo = bar["start_tick"]
            hi = lo + bar["duration_ticks"]
            mot = [
                (round((max(a, lo) - lo) / GRID), n["pitch"], round((min(b, hi) - max(a, lo)) / GRID))
                for a, b, n in featured
                if lo < b and hi > a
            ]
            harmony = [
                (round((max(lo, h["start_tick"]) - lo) / GRID), h["candidates"][0]["symbol"])
                for h in e["harmonies"]
                if lo < h["end_tick"] and hi > h["start_tick"]
            ]
            groove = [
                (int(h["offset"] // GRID), h["kind"])
                for h in e.get("groove_bars", {}).get(str(bar["number"]), {}).get("hits", [])
                if not h.get("ornament")
            ]
            bars.append(
                dict(
                    bar=bar["number"],
                    meter=f"{bar['numerator']}/{bar['denominator']}",
                    units=bar["duration_ticks"] // GRID,
                    harmony=harmony,
                    foreground=mot,
                    groove=groove,
                )
            )
        m = e["ensemble_phrasing"]["motifs"].get(str(first), {})
        key = next((k for k in reversed(key_marks) if k["bar"] <= first), {})
        rows.append(
            dict(
                section=i + 1,
                free_allowed=eligible[i],
                **section,
                keys=[
                    {k: v for k, v in x.items() if k in ("bar", "mode", "fifths")}
                    for x in [key, *[k for k in key_marks if first < k["bar"] <= last]]
                    if x
                ],
                theme=[
                    (n["pitch"], round((n["end_tick"] - n["start_tick"]) / GRID))
                    for n in m.get("material", [])
                ][:24],
                measures=bars,
            )
        )
    return rows


def direct(client, store, rows, probes=None):
    compact = [
        {
            **{k: v for k, v in r.items() if k != "measures"},
            "meter": sorted({b["meter"] for b in r["measures"]}),
            "chord_arc": [b["harmony"][0][1] for b in r["measures"]],
        }
        for r in rows
    ]

    def verify(ans):
        if not library(ans["themes"]):
            raise ValueError("Supply a recurring pitched theme")
        if [s["section"] for s in ans["scenes"]] != [r["section"] for r in rows]:
            raise ValueError("Return exactly one scene for each supplied section in order")
        for s, r in zip(ans["scenes"], rows):
            if s["mode"] == "free" and not r["free_allowed"]:
                raise ValueError(f"Scene {s['section']} has a protected foreground")
            if s["mode"] != "free" and s["pace"] != "steady":
                raise ValueError("Use steady pace for anchored phrases")

    return request(
        client,
        store,
        "direct",
        LANGUAGE
        + """
Act as the musical director. Give the piece a specific recurring idea and a dynamic arc. Write 1-3 short, named,
usable theme patterns, then one scene per supplied phrase. Explore a genuinely original free opening/coda or sound effect
when eligible, preparing the first sung phrase and resolving the last. In anchored scenes choose steady; in free scenes
gather eases into tempo, linger slows, arch swells then relaxes. Each character direction should explain what develops and who owns it.""",
        compact,
        dict(themes=array(PATTERN), scenes=array(SCENE)),
        verify, probes,
    )


def validate_phrase(phrase, row, scene, patterns):
    if phrase["section"] != row["section"]:
        raise ValueError("The phrase section number must match the requested section")
    used = set()
    for part, seq in phrase["tracks"].items():
        if not 1 <= len(seq) <= len(row["measures"]):
            raise ValueError(f"{part}: give 1 to {len(row['measures'])} measure instructions")
    for i, bar in enumerate(row["measures"]):
        numerator, denominator = map(int, bar["meter"].split("/"))
        units = numerator * 16 // denominator
        quotes = 0
        for part, seq in phrase["tracks"].items():
            op = seq[i % len(seq)]
            if op in BUILTINS:
                if op == "quote":
                    if part in ("Bass", "VP") or not row["theme"]:
                        raise ValueError(
                            f"quote requires an exposed source theme and an upper singer ({part})"
                        )
                    quotes += 1
                if op == "pad" and part == "VP":
                    raise ValueError("Use rest or a percussion motif for VP")
                continue
            m = USE.fullmatch(op)
            name = m[2] if m else op
            if name not in patterns:
                raise ValueError(f"Undefined motif {name!r}")
            used.add(name)
            words = patterns[name]
            if sum(n for p, n, f in words) != units:
                raise ValueError(
                    f"{name} at bar {bar['bar']} must total {units} sixteenths for {bar['meter']}"
                )
            pitched = [(p, n) for p, n, f in words if p != "r"]
            if any((p in HITS) != (part == "VP") for p, n in pitched):
                raise ValueError(f"{part} cannot perform {name}: wrong pitched/drum vocabulary")
            if part != "VP":
                low, high = singing_range(part)
                for symbol, _ in pitched:
                    pitch = literal_pitch(symbol)
                    if pitch is not None and not low <= pitch <= high:
                        raise ValueError(f"{part}: literal pitch {symbol} is outside its singing range")
            if part != "VP" and any(n < 2 for p, n in pitched):
                raise ValueError(f"{part}: give sung attacks at least an eighth in {name}")
            if len(pitched) > (8 if part == "VP" else 6 if scene["mode"] == "free" else 5):
                raise ValueError(f"{part}: too many attacks in {name}")
        required = (
            scene["mode"] == "anchored" and row["role"] in ("instrumental", "vocalise") and row["theme"]
        )
        if (required and quotes != 1) or quotes > 1:
            raise ValueError("Assign quote to exactly one upper singer for the anchored exposed theme")
    return used


def write_phrases(client, store, rows, direction, evidence, probes=None):
    plans = []
    themes = direction["themes"]
    for i in range(0, len(rows), 2):
        window = rows[i : i + 2]
        scenes = direction["scenes"][i : i + 2]

        def verify(ans):
            patterns = library(themes + ans["motifs"])
            if len(ans["phrases"]) != len(window):
                raise ValueError("Write every requested phrase")
            used = set()
            for phrase, row, scene in zip(ans["phrases"], window, scenes):
                used |= validate_phrase(phrase, row, scene, patterns)
            # Check literal registers, the fixed theme and neighbouring singers before committing a window.
            from .phrase_score import check_window

            check_window(evidence, scenes, ans["phrases"], themes, ans["motifs"])
            if not used or not any(
                any(p != "r" and p not in HITS for p, n, f in patterns[name]) for name in used
            ):
                raise ValueError("Write at least one actual pitched pattern for this window")

        ans = request(
            client,
            store,
            f"compose-{i + 1:03d}",
            LANGUAGE
            + """
Write the requested consecutive scenes. Supply additional local motifs and a bar-program for each of the five tracks.
The form and shared themes are fixed. Use the shared themes or deliberate variations. Nearby vocal onsets and lengths are in
sixteenths; pitches are MIDI (60=C4). Read the melody's gaps and recurring beatbox accents. Use echo for short replies.
Keep upper parts in dialogue, and make a clear shaped line at a free opening/ending. Do not literally loop the same
bar on every staff for the whole section. Use silence, held common tones, different registers and cadences.""",
            dict(
                themes=themes,
                form=direction["scenes"],
                previous=plans[-1:] if plans else [],
                write=window,
            ),
            dict(motifs=array(PATTERN), phrases=array(PHRASE)),
            verify, probes,
        )
        for phrase in ans["phrases"]:
            plans.append(dict(**phrase, motifs=ans["motifs"]))
    return plans


def readback(score, rows):
    """Give the critic sounding notes (ties merged), the vocal gaps, and a real vertical slice of each phrase."""
    from .music import sound_events

    events = {p: sound_events(score, p) for p in (*VOICES, "Lead", "Whistle")}
    result = []
    for row in rows:
        first, last = row["bars"]
        bar = score["bars"][first - 1]
        end = score["bars"][last - 1]
        lo, hi = bar["start_tick"], end["start_tick"] + end["duration_ticks"]
        parts = {}
        for part, staff in events.items():
            notes = [n for n in staff if lo <= n["start"] < hi]
            sounding = [n for n in staff if n["end"] > lo and n["start"] < hi]
            parts[part] = dict(
                attacks=len(notes),
                occupied=round(
                    sum(min(n["end"], hi) - max(n["start"], lo) for n in sounding) / (hi - lo), 2
                ),
                range=[min(n["pitch"] for n in sounding), max(n["pitch"] for n in sounding)]
                if sounding
                else [],
                entry=[
                    [(n["start"] - lo) // GRID, n["pitch"], (n["end"] - n["start"]) // GRID]
                    for n in notes[:5]
                ],
                leaps_gt_7=sum(abs(b["pitch"] - a["pitch"]) > 7 for a, b in zip(notes, notes[1:])),
                immediately_repeated=sum(
                    b["pitch"] == a["pitch"] and b["start"] == a["end"] for a, b in zip(notes, notes[1:])
                ),
            )
        result.append(
            dict(
                section=row["section"],
                bars=row["bars"],
                parts=parts,
                guarded_support=sum(lo <= x["start"] < hi for x in score["harmonic_support_added"]),
            )
        )
    return result


def compose_plan(client, store, e, title, max_seconds, cfg=None):
    from copy import deepcopy
    from .phrase_score import realize_composition
    from .validate import validate

    probes = RecordingTools(store, store, cfg or store.read("config.json"), e)
    rows = briefs(e)
    form = direct(client, store, rows, probes)
    base = dict(format=FORMAT, form=form, phrases=write_phrases(client, store, rows, form, e, probes))

    def simulate(plan):
        score = realize_composition(e, plan, title, max_seconds)
        return score, validate(score, e, max_phrase_seconds=max_seconds)

    score, report = simulate(base)
    probes.set_scores(draft=score)
    reading = readback(score, rows)

    def diagnostic(report):
        return dict(
            errors=report["errors"][:25],
            warnings=[w for w in report["warnings"] if w["code"] != "unverified_harmony"][:26],
        )

    def alternative(ans):
        plan = deepcopy(base)
        touched = set()
        for change in ans["alternatives"]:
            i = change["section"] - 1
            if not 0 <= i < len(rows) or i in touched:
                raise ValueError("Return each changed scene once, using a valid section number")
            touched.add(i)
            tracks = plan["phrases"][i]["tracks"]
            part_names = set()
            for edit in change["lines"]:
                if edit["part"] in part_names:
                    raise ValueError("Write each changed part only once per alternative")
                part_names.add(edit["part"])
                tracks[edit["part"]] = edit["sequence"]
            plan["phrases"][i]["motifs"].extend(change["motifs"])
            patterns = library(form["themes"] + plan["phrases"][i]["motifs"])
            validate_phrase(plan["phrases"][i], rows[i], form["scenes"][i], patterns)
        if not touched:
            raise ValueError("Write at least one testable alternative")
        return plan, sorted(touched)

    alternative_fields = dict(
        alternatives=array(
            record(
                section=INTEGER,
                reason=STRING,
                motifs=array(PATTERN),
                lines=array(record(part=choice(*VOICES), sequence=array(STRING))),
            )
        )
    )
    cached_takes = {}

    def test_take(ans):
        plan, touched = alternative(ans)
        alt, qa = simulate(plan)
        if qa["errors"]:
            raise ValueError(f"Alternative score errors: {qa['errors'][:8]}")
        changed = []
        for i in touched:
            first, last = rows[i]["bars"]

            # Compare what actually sounds, ignoring names which do not change a note.
            def fingerprint(s):
                return [
                    [
                        [
                            (
                                n["pitch"],
                                n["offset"],
                                n["duration"],
                                n.get("velocity"),
                                n.get("tie_stop", False),
                            )
                            for n in bar
                        ]
                        for bar in s["score"][p][first - 1 : last]
                    ]
                    for p in VOICES
                ]

            if fingerprint(score) != fingerprint(alt):
                changed.append(i)
        if not changed:
            raise ValueError("The alternative sounds identical. Change a sounding motif or a rest")
        cached_takes.update(plan=plan, score=alt, qa=qa, changed=changed)

    take = request(
        client,
        store,
        "develop",
        LANGUAGE
        + """
You are the rehearsal arranger. Review the compiled score below. For 1-3 musical phrases, write a contrasting playable
alternative, especially for an underwritten opening, inert upper voices, unresolved support, long stretches without air
or a backbeat that crowds the solo. You can rewrite any of the five tracks in each trial. Develop existing motivic material.
Use the actual pitch/duration readback. Identify what a singer would hear and what you change. Address any score errors.
Do not change the protected lead or whistle, or add a new motive name identical to an existing one.""",
        dict(
            themes=form["themes"],
            form=form["scenes"],
            scores=base["phrases"],
            readback=reading,
            diagnostics=diagnostic(report),
        ),
        alternative_fields,
        test_take, probes,
    )
    alt = cached_takes["plan"]
    changed = cached_takes["changed"]
    probes.set_scores(draft=score, alternative=cached_takes["score"])
    alt_reading = readback(cached_takes["score"], rows)

    def select(ans):
        choices = ans["decisions"]
        if [v["section"] for v in choices] != [i + 1 for i in changed]:
            raise ValueError("Select original or alternative for each changed section in supplied order")
        result = deepcopy(base)
        for item in choices:
            i = item["section"] - 1
            if item["take"] == "alternative":
                result["phrases"][i] = alt["phrases"][i]
        final, qa = simulate(result)
        if qa["errors"]:
            raise ValueError(
                f"Selected parts fail in context: {qa['errors'][:8]}. Choose a valid combination."
            )
        return result

    decision = request(
        client,
        store,
        "select",
        """You are judging two concrete symbolic performances of the same phrase.
The readback is the compiled result in musical time, not an audio stream. Compare pitch, rhythm, phrase arrival,
solo space, bass/backbeat and the registered trajectory in context. Select the musically better take independently for each section.
Give a short precise musical reason referencing what appears in its readback.""",
        dict(
            candidates=[
                dict(
                    section=i + 1,
                    intent=form["scenes"][i],
                    original=reading[i],
                    alternative=alt_reading[i],
                )
                for i in changed
            ],
            proposed_changes=take["alternatives"],
            original_checks=diagnostic(report),
            alternative_checks=diagnostic(cached_takes["qa"]),
        ),
        dict(
            decisions=array(
                record(section=INTEGER, take=choice("original", "alternative"), reason=STRING)
            )
        ),
        select, probes,
    )
    # Both candidates and the verdict are retained so a future replay needs no API call.
    store.write(
        "agent/composition/takes.json",
        dict(
            original=reading,
            alternative=alt_reading,
            changed_sections=[i + 1 for i in changed],
            decisions=decision["decisions"],
            recording_tool_calls=probes.stage_calls,
        ),
    )
    return select(decision)
