"""Plan the cast from acoustic sections, then realize every staff from an empty score."""

import json
from bisect import bisect_right
from itertools import pairwise
from statistics import median

from .arrange import arrange_bars
from .music import (
    GRID,
    PARTS,
    TPQ,
    contour_octave,
    empty_score,
    seconds_to_tick,
    singing_range,
    sound_events,
    tick_to_seconds,
)
from .phrasing import UPPER
from .storage import digest, sha256
from .validate import validate


def request_plan(client, store, e):
    from .agent import check_args, schema

    def enum(values):
        return dict(type="string", enum=list(values))

    fields = dict(
        section=dict(type="integer"),
        singer=enum(UPPER),
        accompaniment=enum(("answers", "sustain", "open")),
        bass=enum(("hold", "pulse")),
        percussion=enum(("rest", "pulse")),
        development=dict(type="string"),
    )
    if "ensemble_phrasing" in e:
        fields.update(voicing=enum(("duet", "trio", "full")), motion=enum(("legato", "offbeat", "echo")))
    item = dict(
        type="object",
        properties=fields,
        required=list(fields),
        additionalProperties=False,
    )
    tool = schema(
        "cast_sections",
        "Choose an ensemble plan for each supplied section.",
        {"sections": dict(type="array", items=item)},
        ["sections"],
    )
    sections = e["performance_sections"]
    instructions = (
        "Arrange for Lead, SATB, one beatboxer and optional whistle. Read the acoustically detected sections in order. "
        "Choose one upper singer to carry an exposed melodic phrase or a short answer. During lyrics leave room for the solo, "
        "use sustained backing and occasional responses in genuine gaps. Preserve vocal pads and the contour of an instrumental theme. "
        "Vary density through the song. Plan a singable bass and a recurring beatbox pulse only with evidence for drums. "
        "Only identified woodwind material is whistled. The scoring engine infers every note from the recording. "
        "Use cast_sections and give one short musical reason for each section. No pitches, bar edits or time coordinates."
    )
    if "ensemble_phrasing" in e:
        instructions += (
            " Each row is a musical phrase. Voice-count choices duet, trio and full mean two, three and four "
            "SATB singers beneath the solo or including the instrumental carrier. Let the ensemble grow into "
            "the louder phrases. For the motion choose legato held harmony, offbeat recurring inner pulse, "
            "or echo in a solo rest. Connect related phrases and let adjacent sections contrast."
        )
    plan = []
    for batch in range(0, len(sections), 12):
        rows = [
            dict(section=i + 1, **section) for i, section in enumerate(sections) if batch <= i < batch + 12
        ]
        expected = [s["section"] for s in rows]
        messages = [
            dict(role="system", content=instructions),
            dict(role="user", content=json.dumps(dict(previous=plan[-1:], sections=rows))),
        ]
        signature = digest([e["audio_sha256"], messages, tool, client.model])
        file = f"agent/recording-cast-{batch + 1:03d}.json"
        if store.path(file).exists() and store.read(file).get("signature") == signature:
            plan.extend(store.read(file)["rows"])
            continue
        for attempt in range(3):
            reply = client.complete(messages, [tool])
            try:
                call = reply["tool_calls"][0]["function"]
                if call["name"] != "cast_sections":
                    raise ValueError("Call cast_sections.")
                parsed = json.loads(call["arguments"])
                if isinstance(parsed.get("sections"), str):
                    parsed["sections"] = json.loads(parsed["sections"])
                check_args(parsed, tool["function"]["parameters"])
                ordered = sorted(parsed["sections"], key=lambda row: row["section"])
                if [row["section"] for row in ordered] != expected:
                    raise ValueError(f"Return these section identifiers exactly once: {expected}")
            except (KeyError, TypeError, IndexError, ValueError) as exc:
                if attempt == 2:
                    raise ValueError("Invalid section directions from arranger") from exc
                messages.append(dict(role="user", content=str(exc)))
                continue
            store.write(file, dict(signature=signature, model=client.model, rows=ordered))
            plan.extend(ordered)
            break
    return plan


def arrangement_sources(e):
    """Keep uncertain raw notes available for review; only admit supported backing into the write path."""
    end_ticks = [h["end_tick"] for h in e["harmonies"]]
    chosen = []
    for n in e["notes"]:
        if n["role"] == "backing_candidate" or (
            n["role"] == "candidate" and n["source"] in ("guitar", "piano") and not n.get("phrase_feature")
        ):
            a = seconds_to_tick(e, n["start"])
            b = seconds_to_tick(e, n["end"])
            if n["confidence"] < 0.42 or b - a < TPQ:
                continue
            ix = min(bisect_right(end_ticks, a), len(end_ticks) - 1)
            in_chord = 0
            while ix < len(end_ticks) and e["harmonies"][ix]["start_tick"] < b:
                h = e["harmonies"][ix]
                chord = h["candidates"][0]
                if n["pitch"] % 12 in chord["pcs"]:
                    in_chord += max(0, min(b, h["end_tick"]) - max(a, h["start_tick"]))
                ix += 1
            if in_chord < 0.72 * (b - a):
                continue
            # Reduce off-eighth fragments in a provisional background part. Preserve the
            # recording estimate and source ID for validation; exposed material takes its own path.
            ticks = 2 * GRID
            lo = max(0, round(a / ticks) * ticks)
            hi = min(e["timing"]["anchors"][-1]["tick"], round(b / ticks) * ticks)
            if hi - lo < TPQ:
                continue
            n = dict(n, start=tick_to_seconds(e, lo), end=tick_to_seconds(e, hi))
        chosen.append(n)
    return dict(e, notes=chosen)


def assign_phrase(e, a, b, preference):
    first, last = e["bars"][a - 1], e["bars"][b - 1]
    start = tick_to_seconds(e, first["start_tick"])
    stop = tick_to_seconds(e, last["start_tick"] + last["duration_ticks"])
    material = sorted(
        (
            n
            for n in e["notes"]
            if n.get("phrase_feature")
            and (n["pickup_into"] == a if "pickup_into" in n else n["start"] < stop and n["end"] > start)
        ),
        key=lambda n: n["start"],
    )
    if not material:
        return preference
    pitches = [n["pitch"] for n in material]

    def fit(p):
        octave = contour_octave(pitches, p)
        lo, hi = singing_range(p)
        loss = sum(max(0, lo - (q + 12 * octave), q + 12 * octave - hi) for q in pitches)
        return loss, p != preference, abs(median(pitches) + 12 * octave - (lo + hi) / 2)

    singer = min(UPPER, key=fit)
    octaves = {p: contour_octave(pitches, p) for p in UPPER}
    for n in material:
        n["phrase_octaves"] = octaves
        if "pickup_into" in n:
            n["motif_singer"] = singer
            n["motif_written_pitch"] = n["pitch"] + 12 * octaves[singer]
    if fit(singer)[0]:
        assign_wide_motif(material, singer)
    return singer


def assign_wide_motif(notes, preferred):
    """Minimize handoffs and octave changes across a phrase wider than one singer's range."""
    costs = {}
    routes = []
    for i, n in enumerate(notes):
        options = {}
        for voice in UPPER:
            lo, hi = singing_range(voice)
            for pitch in range(lo, hi + 1):
                if (pitch - n["pitch"]) % 12 == 0:
                    octave = (pitch - n["pitch"]) // 12
                    options[voice, octave] = (
                        0.24 * (voice != preferred) + 0.035 * abs(pitch - (lo + hi) / 2) + 0.10 * abs(octave)
                    )
        if i == 0:
            costs = options
            continue
        rests = n["start"] - notes[i - 1]["end"]
        handoff = 2.0 if rests >= 0.24 else 7.0
        links = {}
        for voice, octave in options:
            step, parent = min(
                (
                    cost + handoff * (voice != old_voice) + 18 * abs(octave - old_octave),
                    (old_voice, old_octave),
                )
                for (old_voice, old_octave), cost in costs.items()
            )
            links[voice, octave] = parent
            options[voice, octave] += step
        costs = options
        routes.append(links)
    state = min(costs, key=costs.get)
    assigned = [state]
    for links in reversed(routes):
        assigned.append(links[assigned[-1]])
    for n, (voice, octave) in zip(notes, reversed(assigned)):
        n["motif_singer"] = voice
        n["motif_written_pitch"] = n["pitch"] + 12 * octave


def release_breaths(s, max_seconds):
    """Give support singers actual rests, preserving sources, inversions, and chord changes."""
    from .music import fill_rests

    lead = sound_events(s, "Lead")
    gaps = [
        (left["end"], right["start"])
        for left, right in pairwise(lead)
        if 0.38 <= tick_to_seconds(s, right["start"]) - tick_to_seconds(s, left["end"]) <= 2.2
    ]
    boundaries = {b["start_tick"] for before, b in pairwise(s["bars"]) if b["section"] != before["section"]}
    # One upper singer releases into a sung breath while the other parts can keep the harmony.
    phrase_cuts = set()
    sustained = [
        (bar["start_tick"] + n["offset"] + n["duration"], part, n["duration"])
        for part in UPPER
        for bar, row in zip(s["bars"], s["score"][part])
        for n in row
        if n["role"] == "harmonic_support" and n["duration"] >= TPQ
    ]
    counts = {p: 0 for p in UPPER}
    for left, right in gaps:
        choices = [
            (counts[p], abs(right - t), -duration, p, t)
            for t, p, duration in sustained
            if left + 2 * GRID <= t <= right and t not in boundaries
        ]
        if choices:
            _, _, _, part, t = min(choices)
            counts[part] += 1
            phrase_cuts.add((part, t))
    for part in (*UPPER, "Bass"):
        since = None
        staves = s["score"][part]
        for bi, (bar, staff) in enumerate(zip(s["bars"], staves)):
            base = bar["start_tick"]
            for ev in staff:
                t = base + ev["offset"]
                end = t + ev["duration"]
                if ev["pitch"] is None:
                    if tick_to_seconds(s, end) - tick_to_seconds(s, t) >= 0.13:
                        since = None
                    continue
                if since is None:
                    since = tick_to_seconds(s, t)
                if (
                    (tick_to_seconds(s, end) - since < max_seconds * 0.78 and (part, end) not in phrase_cuts)
                    or ev["role"] != "harmonic_support"
                    or ev["duration"] < TPQ
                ):
                    continue
                cut = 2 * GRID
                if any(end - cut <= h["start_tick"] < end for h in s["harmonies"]):
                    continue
                if ev.pop("tie_start", False) and bi + 1 < len(staves):
                    staves[bi + 1][0].pop("tie_stop", None)
                ev["duration"] -= cut
                since = None
            staff[:] = fill_rests([ev for ev in staff if ev["pitch"] is not None], bar["duration_ticks"])


def realize(e, plan, title, max_phrase_seconds=10):
    if isinstance(plan, dict) and plan.get("format") == "recording-score/2":
        from .vocal_score import realize_score
        return realize_score(e, plan, title, max_phrase_seconds)
    if isinstance(plan, dict) and plan.get("format") == "recording-reduction/1":
        from .reduction import Reduction
        return Reduction(e, max_phrase_seconds, plan["whistle_min_confidence"],
                         plan.get("attack_policy", "move")).score(plan, title)
    if isinstance(plan, dict) and plan.get("format") == "phrase-score/1":
        from .phrase_score import realize_composition
        return realize_composition(e, plan, title, max_phrase_seconds)
    if "ensemble_phrasing" in e:
        from .ensemble_score import realize_ensemble
        return realize_ensemble(e, plan, title, max_phrase_seconds)
    score = empty_score(e, title)
    source = arrangement_sources(e)
    # Per-phrase octave choices are part of realization, never a change to frozen observations.
    source["notes"] = [dict(n) if n.get("phrase_feature") else n for n in source["notes"]]
    sections = e["performance_sections"]
    if [r["section"] for r in plan] != list(range(1, len(sections) + 1)):
        raise ValueError("The cast does not cover the recording's sections")
    owners = [assign_phrase(source, *section["bars"], d["singer"]) for section, d in zip(sections, plan)]
    for section, d, owner in zip(sections, plan, owners):
        a, b = section["bars"]
        instrumental = section["role"] in ("instrumental", "vocalise")
        roles = {p: "support" for p in UPPER}
        if instrumental:
            roles[owner] = "line"
        elif d["accompaniment"] == "answers" and section["role"] != "flute":
            roles[owner] = "answer"
        elif d["accompaniment"] == "open":
            roles[owner] = "rest"
        phrase = dict(
            roles=roles,
            lead_relation="underlay",
            articulation="connected",
            bass="source" if d["bass"] == "pulse" and section["drums"] else "anchor",
            reason=d["development"],
        )
        texture = {"open": "sparse", "sustain": "sustain", "answers": "flow"}[d["accompaniment"]]
        density = 0.45 if texture == "sparse" else 0.62
        vp = "sparse" if d["percussion"] == "pulse" else "silent"
        arrange_bars(
            score,
            source,
            a,
            b,
            texture=texture,
            vp_style=vp,
            density=density,
            phrase=phrase,
        )
        score.setdefault("section_directions", {})[str(a)] = dict(
            bars=[a, b],
            foreground=owner if instrumental else "Whistle" if section["role"] == "flute" else "Lead",
            cast=phrase,
            texture=texture,
            vp_style=vp,
            density=density,
            development=d["development"],
        )
    release_breaths(score, max_phrase_seconds)
    score["revision"] = 1
    score["performance_cast"] = plan
    return score


def run_recording_arranger(client, store, cfg, e):
    from .form import form_for_run

    store.write("form.json", form_for_run(store, e, cfg["arrangement"]["window_bars"]))
    tool_usage = {}
    reduction = e.get("composition_format") == "recording-reduction/1"
    phrase_reading = e.get("composition_format") == "recording-score/2"
    if phrase_reading:
        from .phrase_director import direct
        plan = direct(client, store, cfg, e)
        tool_usage["phrase_review_digest"] = digest(store.read("agent/phrase-score/readback.json"))
        tool_usage["input_lineage"] = {"separation": cfg["analysis"]["separation"],
            "decoded_pcm_sha256": sha256(store.path("work/input.wav")), "audio_views": e["provenance"]["stems"]}
    elif reduction:
        from .conductor import plan_reduction
        from .lead_review import audit_lead
        review = audit_lead(store, store, cfg, e, client)
        tool_usage["lead_review_digest"] = digest(review)
        tool_usage["lead_review_usage"] = store.read("agent/lead-review/usage.json")
        plan = plan_reduction(client, store, e, cfg["arrangement"]["max_phrase_seconds"],
                              cfg["arrangement"]["whistle_min_confidence"], lead_review=review)
        tool_usage["auditions_digest"] = digest(store.read("agent/reduction/auditions.json"))
        tool_usage["input_lineage"] = {
            "separation": cfg["analysis"]["separation"],
            "supplied_audio_views": {k: cfg["analysis"][k] for k in
                                     ("stems_dir", "alternate_vocal_stem", "accompaniment_stem") if cfg["analysis"].get(k)},
            "decoded_pcm_sha256": sha256(store.path("work/input.wav")),
        }
        if cfg["analysis"]["separation"] == "paired":
            tool_usage["input_lineage"]["second_separator"] = store.read("work/roformer/views.json")
    elif e.get("composition_format") == "phrase-score/1":
        from .composition import compose_plan

        plan = compose_plan(
            client, store, e, cfg["arrangement"]["title"], cfg["arrangement"]["max_phrase_seconds"], cfg
        )
        tool_usage["recording_tool_calls"] = store.read("agent/composition/takes.json")["recording_tool_calls"]
    else:
        plan = request_plan(client, store, e)
    score = realize(e, plan, cfg["arrangement"]["title"], cfg["arrangement"]["max_phrase_seconds"])
    report = validate(score, e, max_phrase_seconds=cfg["arrangement"]["max_phrase_seconds"],
                      whistle_min_confidence=cfg["arrangement"].get("whistle_min_confidence", 0.8))
    store.write("validation.json", report)
    if report["errors"]:
        raise ValueError(f"Recording arrangement failed validation: {report['errors'][:5]}")
    if store.path("generation.json").is_file():
        previous = store.read("generation.json")
        if previous.get("score_digest") != digest(score):
            store.write(f"revisions/generation-{previous['score_digest']}.json", previous)
    if phrase_reading and e["score_material"].get("version", 1) >= 4:
        from .gesture_review import verify_review
        verify_review(store, score, store.read("agent/phrase-score/readback.json"))
    store.write("score.json", score)
    from pathlib import Path

    from .llm import provider_receipt

    if phrase_reading and e["score_material"].get("version", 1) >= 5:
        from .storage import read_json
        receipts = store.path("agent/composition").glob("*.json")
        tool_usage["decision_models"] = sorted({receipt["model"] for p in receipts if not p.name.endswith(".turns.json")
                                                and "model" in (receipt := read_json(p))})
    code = {
        name: sha256(Path(__file__).with_name(name + ".py"))
        for name in (
            "recording_arranger",
            "ensemble_score",
            *(("phrase_director", "vocal_score", "vocal_reading", "harmonic_reading", "rehearsal_clock", "score_material",
               "recording_tools", "tool_dialogue", "lead_audio", "lead_review", "probe_worker", "phrase_audio", "registered_lines",
               "vocal_gestures", "gesture_review", "sonority", "choral_reduction", "phrase_texture", "metrical_reading") if phrase_reading else
              ("reduction", "conductor", "tool_dialogue", "lead_review", "lead_audio", "probe_worker") if reduction else
              ("composition", "phrase_score", "rehearsal_clock", "recording_tools", "probe_worker", "tool_dialogue") if isinstance(plan,dict) else ()),
            *(("rolled_harmony",) if phrase_reading and e["score_material"].get("version",1) >= 10 else ()),
            *(("ensemble_balance", "ensemble_expression", "passage_writing") if phrase_reading
              and e["score_material"].get("version", 1) >= 9 else ()),
            "agent",
            "arrange",
            "figures",
            "phrasing",
            "music",
            "validate",
            "export",
            "render",
            *(("phrase_texture", "metrical_reading", "native_score", "reduction") if phrase_reading
              and e["score_material"].get("version", 1) >= 5 else ()),
        )
    }
    store.write(
        "generation.json",
        dict(
            audio_sha256=e["audio_sha256"],
            evidence_digest=digest(e),
            model=client.model,
            section_plan=plan,
            score_digest=digest(score),
            previous_score_inputs=[],
            reference_score_inputs=[],
            timing_input=cfg["analysis"].get("timing_file") or "recording",
            stems=e["provenance"]["stems"],
            source=("registered recording measurements, phrase transcription and readback of sounding voices" if phrase_reading else
                    "recording reduction and ranked phrase performances" if reduction else
                    "recording analysis and authored phrase score" if isinstance(plan,dict) else "recording analysis and section plan"),
            analysis_code=e["provenance"].get("analysis_code", {}),
            arrangement_code=code,
            staff_attacks={p: len(sound_events(score, p)) for p in PARTS},
            provider_usage=provider_receipt(store),
            **tool_usage,
        ),
    )
    store.log("recording_arrangement", score_digest=digest(score), model=client.model)
