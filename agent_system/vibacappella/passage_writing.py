"""Commission and hear back exposed openings, phrase handovers and each change of key."""

import json
from collections import defaultdict
from copy import copy, deepcopy

from .choral_reduction import listening_risks
from .composition import INTEGER, STRING, array, choice, record
from .ensemble_balance import balance_brief, structural_windows, upper_prominence
from .ensemble_expression import BACKING, LEVELS
from .gesture_review import render_reading
from .music import GRID
from .storage import digest
from .tool_dialogue import request
from .vocal_score import realize_score

ARC = record(
    part=choice("SATB", *BACKING),
    bar=INTEGER,
    at=INTEGER,
    end_bar=INTEGER,
    end_at=INTEGER,
    start_level=choice(*LEVELS),
    end_level=choice(*LEVELS),
)
REST = record(part=choice(*BACKING, "VP"), bar=INTEGER, at=INTEGER, length=INTEGER)


def commissions(e):
    windows = sorted(structural_windows(e), key=lambda w: w["entry"])
    # A bar has one writer, even when a key change is very near a section boundary.
    for w in windows:
        w["editable"] = []
    for bar in range(1, len(e["bars"]) + 1):
        candidates = [w for w in windows if w["first"] <= bar <= w["last"]]
        if candidates:

            def priority(w):
                return (
                    w["entry"] == bar,
                    w["kind"] == "modulation",
                    w["kind"] != "phrase handover",
                    -abs(bar - w["entry"]),
                )

            max(candidates, key=priority)["editable"].append(bar)
    return [w for w in windows if w["editable"]]


def batches(windows):
    ordinary = []
    for w in windows:
        if w["kind"] in ("modulation", "atmospheric texture"):
            if ordinary:
                yield ordinary
                ordinary = []
            yield [w]
        else:
            ordinary.append(w)
            if len(ordinary) == 3:
                yield ordinary
                ordinary = []
    if ordinary:
        yield ordinary


def arc_ticks(e, arc):
    bars = e["bars"]
    return (
        bars[arc["bar"] - 1]["start_tick"] + GRID * arc["at"],
        bars[arc["end_bar"] - 1]["start_tick"] + GRID * arc["end_at"],
    )


def check_commission(e, group, submitted, writing):
    from .phrase_director import validate_bars

    if [w["entry"] for w in group] != [d["entry"] for d in submitted]:
        raise ValueError("Return one decision per requested entry in order")
    for w, decision in zip(group, submitted, strict=True):
        owned = set(w["editable"])
        numbers = [b["bar"] for b in decision["bars"]]
        if numbers != sorted(set(numbers)) or not owned.issuperset(numbers):
            raise ValueError("Write only distinct editable measures, in order")
        validate_bars([e["bars"][i - 1] for i in numbers], decision["bars"])
        for rest in decision["rests"]:
            n = rest["bar"]
            if (
                n not in owned
                or not 0
                <= rest["at"]
                < rest["at"] + rest["length"]
                <= e["bars"][n - 1]["duration_ticks"] // GRID
            ):
                raise ValueError("Place the breath inside an editable bar")
        occupied = defaultdict(list)
        for arc in decision["arcs"]:
            first, last = arc["bar"], arc["end_bar"]
            if first > last or not owned.issuperset(range(first, last + 1)):
                raise ValueError(
                    "Write a dynamic curve within adjacent editable measures"
                )
            for n, at in [(first, arc["at"]), (last, arc["end_at"])]:
                if not 0 <= at <= e["bars"][n - 1]["duration_ticks"] // GRID:
                    raise ValueError("Use an endpoint inside its actual measure length")
            a, z = arc_ticks(e, arc)
            if z <= a:
                raise ValueError("A curve must occupy positive musical time")
            for part in BACKING if arc["part"] == "SATB" else [arc["part"]]:
                if any(b > a and x < z for x, b in occupied[part]):
                    raise ValueError("Write one dynamic at a time for each singer")
                occupied[part].append((a, z))
        if writing and w["kind"] == "atmospheric texture":
            if not any(f["notes"] for b in decision["bars"] for f in b["figures"]):
                raise ValueError(
                    "Compose the singable foreground of this diffuse opening as an actual figure"
                )


def realize_decisions(e, plan, windows, decisions):
    out = deepcopy(plan)
    expression = defaultdict(list)
    rests = []
    for w in windows:
        d = decisions[w["entry"]]
        for row in d["bars"]:
            out["bars"][row["bar"] - 1] = row
        rests.extend(d["rests"])
        for arc in d["arcs"]:
            a, z = arc_ticks(e, arc)
            for p in BACKING if arc["part"] == "SATB" else [arc["part"]]:
                expression[p].append(
                    {
                        "start": a,
                        "end": z,
                        "from": arc["start_level"],
                        "to": arc["end_level"],
                    }
                )
    out["expression"] = {
        p: sorted(arcs, key=lambda arc: arc["start"]) for p, arcs in expression.items()
    }
    out["conducted_rests"] = rests
    return out


def written_risks(score, windows):
    issues = {(r["bar"], r["part"], r["code"]) for r in listening_risks(score)}
    for w in windows:
        if w["kind"] != "atmospheric texture":
            continue
        if not any(
            n["pitch"] is not None and n["role"] == "editorial"
            for p in BACKING
            for b in w["editable"]
            for n in score["score"][p][b - 1]
        ):
            issues.add(
                (
                    w["entry"],
                    "SATB",
                    "composed opening figure absent from the sung score",
                )
            )
    return issues


def write_and_review(client, store, cfg, e, plan, before, previous_mix, tools):
    from .phrase_director import BAR, available_tokens, harmonic_grammar, written_bars

    decisions = {}
    windows = commissions(e)
    fields = dict(
        passages=array(
            record(
                entry=INTEGER,
                bars=array(BAR),
                arcs=array(ARC),
                rests=array(REST),
                intention=STRING,
                residual=STRING,
            )
        )
    )
    brief = (
        "Write for real singers. Examine the melody, bass and upper background in their actual registers. "
        "Use the independent chord readings and levels in dBFS (less negative is louder). Keep a clearly audible tune. "
        "For diffuse sound with no pitched foreground, invent one small connected singable motif in the source's atmosphere "
        "and rhythm; let quieter singers enter, hold or answer at different times. A clearly struck rolled chord may be voiced together. "
        "At a handover, shape a foreground, a quieter supporting bed and space for the pickup: a long crescendo, release, "
        "or paced arpeggio only where useful. Preserve borrowed harmony; distinguish a loud passing tone from the chord. "
        "For each modulation explain which singer holds a common tone or approaches by step, which bass establishes the arrival, "
        "and place preparation and release on both sides. You can write notes, timed dynamics (SATB or one singer), and actual rests "
        "in backing parts or VP. Treat a long note as a chance to change level without another attack. Avoid exaggerated swells. "
        "Bars are complete replacements including existing figures you want to keep. All offsets and lengths are sixteenths; "
        "a dynamic may end at the full length of the last editable bar. 'intention' identifies the sung gesture and the acoustic evidence; "
        "'residual' identifies remaining uncertainty. " + harmonic_grammar(e)
    )
    current, mix = before, previous_mix
    passes = []
    restored = []
    drafted = {}
    draft_risks = set()
    groups = list(batches(windows))
    for reviewing in (False, True):
        stage = "passagereview" if reviewing else "passagewrite"
        receipts = []
        can_probe_this_pass = available_tokens(client, store) > 17500 * len(groups)
        for group_index, group in enumerate(groups):
            context = []
            for w in group:
                entry = w["entry"]
                a, z = max(1, w["first"] - 1), min(len(e["bars"]), w["last"] + 1)
                baseline = []
                for num, written in zip(
                    range(a, z + 1), written_bars(current, a, z), strict=True
                ):
                    reading = current["harmonic_reading"][num - 1]
                    measured = mix["measured"]
                    baseline.append(
                        dict(
                            bar=num,
                            cells=e["bars"][num - 1]["duration_ticks"] // GRID,
                            written=written["parts"],
                            chart=reading,
                            recording=balance_brief(e, num),
                            strongest_upper_pitches=upper_prominence(e, num),
                            rehearsal_dbfs={
                                p: measured[p][num - 1]["rms_db"]
                                for p in ("Full_Mix", "Lead", *BACKING)
                            },
                            rehearsal_attacks=measured["Full_Mix"][num - 1]["attacks"],
                        )
                    )
                context.append(
                    dict(
                        **w,
                        neighbours=baseline,
                        key_signatures=[
                            m
                            for m in e.get("rehearsal_marks", [])
                            if "fifths" in m and m["bar"] <= z
                        ][-2:],
                        original_texture=e["score_material"]["balance"][
                            "instrumental"
                        ].get(str(entry)),
                        **({"commission": decisions[entry]} if reviewing else {}),
                    )
                )
            extra = (
                " Independently audition the actually realized draft using the scored pitches, ties, rendered levels and attacks. "
                "Check the first sounding beat, late upper voices against the lead, the shape of a sustained note and the arrival. "
                "For an acceptable passage return no changed bars. Always return the complete final arcs and rests; each replaces the corresponding "
                "list in this window; an empty list clears it. Revise any material that failed to sound as intended."
                if reviewing
                else " Compose the passages now. The supplied notes and measurements belong to a first reading and may be improved."
            )
            label = f"{stage}-{group[0]['entry']:03}"
            remaining = (1 if reviewing else 2) * len(groups) - group_index
            probes = (
                tools if can_probe_this_pass and available_tokens(client, store) > 17500 * remaining else None
            )
            compact = probes is None
            checkpoint = "agent/composition/" + label + ".turns.json"
            if store.path(checkpoint).is_file():
                # A restart must preserve completed or pending musical decisions at their original budget.
                saved = json.loads(store.read(checkpoint)["messages"][1]["content"])
                probes = tools if "recording" in saved else None
                context_before = saved.get("brief", saved)["windows"][0]["neighbours"][
                    0
                ]
                compact = "strongest_upper_pitches" not in context_before
            reader = client
            if compact:
                # Preserve the sounding pitches, source dynamics and the committed gesture in a smaller readback.
                for span in context:
                    if "commission" in span:
                        span["commission"] = {k:v for k,v in span["commission"].items() if k != "bars"}
                    for bar in span["neighbours"]:
                        peaks = bar.pop("strongest_upper_pitches")
                        bar["chart"] = [f"{c['at']} {c['symbol']}" for c in bar["chart"]["chords"]]
                        source = bar["recording"]
                        bar["source_chords"] = ["/".join(dict.fromkeys(v.values())) for v in source["chord_readers"]]
                        bar["source_dbfs"] = dict(accompaniment=source["accompaniment_dbfs"], **source["leading_layers_dbfs"])
                        if bar["bar"] in span["editable"]:
                            bar["upper_pitch_by_beat"] = [p["pitches_and_db_below_peak"][0][0] for p in peaks]
                        else:
                            bar.pop("rehearsal_attacks")
                        bar.pop("recording")
                reader = copy(client)
                reader.cfg = dict(client.cfg, max_output_tokens=min(3200, client.cfg.get("max_output_tokens", 3200)))
            result = request(
                reader,
                store,
                label,
                brief + extra,
                dict(windows=context),
                fields,
                lambda x: check_commission(e, group, x["passages"], not reviewing),
                probes,
            )
            for decision in result["passages"]:
                entry = decision["entry"]
                if reviewing:
                    prior = decisions[entry]
                    rows = {b["bar"]: b for b in prior["bars"]}
                    rows.update({b["bar"]: b for b in decision["bars"]})
                    decisions[entry] = dict(
                        decision, bars=[rows[i] for i in sorted(rows)]
                    )
                else:
                    decisions[entry] = decision
                receipts.append(decision)
        passes.append(
            dict(
                stage=stage,
                heard_score=digest(current),
                measured_mix=mix["rehearsal_mix"],
                decisions=receipts,
            )
        )
        result_plan = realize_decisions(e, plan, windows, decisions)
        arr = cfg["arrangement"]
        current = realize_score(e, result_plan, arr["title"], arr["max_phrase_seconds"])
        if not reviewing:
            drafted = deepcopy(decisions)
            draft_risks = written_risks(current, windows)
            mix = render_reading(store, cfg, current, "phrase-passages")
            tools.recording.set_scores(
                **dict(tools.recording.scores, post_edit=current)
            )
    risks = written_risks(current, windows)
    for w in windows:
        area = range(max(1, min(w["editable"]) - 1), max(w["editable"]) + 2)
        introduced = {issue for issue in risks - draft_risks if issue[0] in area}
        entry = w["entry"]
        if introduced and decisions[entry] != drafted[entry]:
            proposal = dict(decisions)
            proposal[entry] = drafted[entry]
            next_plan = realize_decisions(e, plan, windows, proposal)
            take = realize_score(e, next_plan, arr["title"], arr["max_phrase_seconds"])
            after = written_risks(take, windows)
            if after < risks:
                restored.append(dict(entry=entry, removed=sorted(risks - after)))
                decisions, result_plan, current, risks = (
                    proposal,
                    next_plan,
                    take,
                    after,
                )
    receipt = dict(
        windows=windows,
        passes=passes,
        restored_draft=restored,
        written_risks=sorted(risks),
        result=digest(current),
    )
    store.write("agent/phrase-score/passage-writing.json", receipt)
    return result_plan, current, digest(receipt)
