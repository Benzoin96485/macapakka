"""Have the director rank sounding alternatives, then select a continuous whole-song performance."""

from itertools import pairwise

from .composition import INTEGER, STRING, array, choice, record
from .ensemble_score import CHOIR
from .music import PARTS
from .reduction import FORMAT, TAKES, Reduction, fingerprint, runs
from .storage import digest
from .tool_dialogue import request


def measure(cells, times):
    parts = {}
    sounding = {}
    for part in PARTS:
        row = list(runs(cells[part]))
        sounding[part] = [(a, b, n["pitch"], n["velocity"]) for a, b, n in row]
        parts[part] = {
            "attacks": len(row),
            "sounding_seconds": round(sum(times[b] - times[a] for a, b, _ in row), 2),
            "first": [row[0][2]["pitch"], round(times[row[0][0]] - times[0], 3)] if row else None,
            "last": [row[-1][2]["pitch"], round(times[-1] - times[row[-1][1]], 3)] if row else None,
            "opening": [[a, b - a, n["pitch"]] for a, b, n in row[:4]],
            "leaps_over_seventh": sum(abs(x[2]["pitch"] - y[2]["pitch"]) > 10 for x, y in pairwise(row)),
        }
    duration = times[-1] - times[0]
    unison, close, mass = 0.0, 0.0, 0.0
    for i, (start, end) in enumerate(pairwise(times)):
        front = [cells[p][i]["pitch"] for p in ("Lead", "Whistle") if cells[p][i]]
        support = [cells[p][i]["pitch"] for p in CHOIR if cells[p][i]]
        intervals = [abs(a - b) for a in front for b in support]
        unison += (end - start) * (0 in intervals)
        close += (end - start) * any(n in (1, 13) for n in intervals)
        mass += (end - start) * len(support)
    return dict(
        parts=parts,
        seconds=round(duration, 3),
        mean_satb=round(mass / duration, 2),
        solo_unison_s=round(unison, 3),
        solo_close_s=round(close, 3),
        performance_digest=fingerprint(cells),
        sounding_digest=digest(sounding),
    )


def transition_cost(left, right):
    cost = 0.0
    for part in CHOIR:
        release, entry = left["parts"][part]["last"], right["parts"][part]["first"]
        if release and entry and release[1] + entry[1] < 0.6:
            cost += max(0, abs(entry[0] - release[0]) - 7) * 0.32
    return cost


def sequence(rows, directions):
    """Rank preferences in the context of measured foreground collisions and adjacent entries."""
    costs, links = {}, []
    for i, (row, decision) in enumerate(zip(rows, directions, strict=True)):
        updated, parents = {}, {}
        for rank, take in enumerate(decision["order"]):
            variant = row["takes"][take]
            local = (
                1.5 * rank
                + (3 * variant["solo_unison_s"] + 2 * variant["solo_close_s"]) / variant["seconds"]
            )
            if i:
                prev, change = min(
                    ((t, c + transition_cost(rows[i - 1]["takes"][t], variant)) for t, c in costs.items()),
                    key=lambda item: item[1],
                )
                local += change
                parents[take] = prev
            updated[take] = local
        costs = updated
        links.append(parents)
    result = [min(costs, key=costs.get)]
    for parent in reversed(links[1:]):
        result.append(parent[result[-1]])
    return result[::-1]


def plan_reduction(client, store, evidence, max_seconds, whistle_min_confidence=0.8, *, lead_review=None):
    reduction = Reduction(evidence, max_seconds, whistle_min_confidence)
    rows = []
    for i, section in enumerate(reduction.sections):
        lo, hi = reduction.bounds(i)
        takes = {t: measure(reduction.candidate(i, t), reduction.times[lo : hi + 1]) for t in TAKES}
        unique = {}
        equivalents = {}
        for take, reading in takes.items():
            same = next(
                (
                    name
                    for name, old in unique.items()
                    if old["sounding_digest"] == reading["sounding_digest"]
                ),
                None,
            )
            if same is None:
                unique[take] = reading
            else:
                equivalents[take] = same
        rows.append(
            dict(
                section=i + 1,
                bars=section["bars"],
                role=section["role"],
                source_level=section["relative_level"],
                related=section.get("related_phrase"),
                theme_singer=reduction.owners[i],
                takes=unique,
                equivalent=equivalents,
                performances={t: v["performance_digest"] for t,v in takes.items()},
            )
        )
    identity = digest(evidence)
    store.write("agent/reduction/auditions.json", dict(evidence_digest=identity, phrases=rows))
    form = [{k: v for k, v in row.items() if k not in ("takes", "performances")} for row in rows]
    directions = []
    for start in range(0, len(rows), 8):
        window = rows[start : start + 8]
        batch = [row for row in window if len(row["takes"]) > 1]

        def verify(answer):
            choices = answer["directions"]
            if [d["section"] for d in choices] != [r["section"] for r in batch]:
                raise ValueError("Rank each supplied phrase once, in order")
            for d, row in zip(choices, batch):
                if sorted(d["order"]) != sorted(row["takes"]) or not d["reason"].strip():
                    raise ValueError(
                        f"Rank exactly {list(row['takes'])} for phrase {row['section']} and give a reason"
                    )

        data = []
        for row in batch:
            options = {}
            for take, reading in row["takes"].items():
                options[take] = {k: reading[k] for k in ("mean_satb", "solo_unison_s", "solo_close_s")}
                options[take]["parts"] = {
                    p: [v["attacks"], v["sounding_seconds"], v["opening"]]
                    for p, v in reading["parts"].items()
                    if p not in ("Lead", "Whistle")
                }
            shared = row["takes"]["outline"]["parts"]
            flagged = [
                [f["bar"], f["kind"], f["written_pitch"], f["candidate_pitch"]]
                for f in (lead_review or {}).get("findings", [])
                if f["verdict"] == "likely_error" and f["bar"] is not None
                and row["bars"][0] <= f["bar"] <= row["bars"][1]
            ]
            data.append(
                dict(
                    section=row["section"],
                    options=options,
                    lead_attacks=shared["Lead"]["attacks"],
                    whistle_attacks=shared["Whistle"]["attacks"],
                    **({"lead_review_flags": flagged} if flagged else {}),
                )
            )
        answer = (
            request(
                client,
                store,
                f"rank-{start + 1:03d}",
                "You are directing a rehearsal for Lead, SATB, beatbox and optional whistle. "
                "Every option has already been scored from this recording. Study the form across the song: "
                "leave space around intimate solo entries, develop repeated phrases and save a contrast for the arrival. "
                "Outline keeps little accompaniment; chorale sustains inner harmony; answer can echo the solo in gaps "
                "and use the recorded bass and drum attacks. Take names describe possibilities; judge the realized notes. "
                "Each part reports [attacks, sounding seconds, opening notes as offset/duration in sixteenths and MIDI pitch]. "
                "Rank each supplied option exactly once for every requested phrase and give one short musical reason. "
                "Lead review flags are [bar, suspected issue, written pitch, alternative pitch]. Avoid needlessly reinforcing disputed solo notes. "
                "The data are score measurements. Human listening follows export.",
                dict(form=form, prior_preferences=directions[-2:], phrases=data),
                dict(directions=array(record(section=INTEGER, order=array(choice(*TAKES)), reason=STRING))),
                verify,
            )
            if batch
            else {"directions": []}
        )
        ranked = {d["section"]: d for d in answer["directions"]}
        for row in window:
            directions.append(
                ranked.get(
                    row["section"],
                    dict(
                        section=row["section"],
                        order=list(row["takes"]),
                        reason="All accompaniment choices produce the same sounding events here.",
                    ),
                )
            )
    selected = sequence(rows, directions)
    phrases = []
    for row, direction, take in zip(rows, directions, selected, strict=True):
        preferred = direction["order"][0]
        reason = (
            direction["reason"]
            if take == preferred
            else (
                f"Selected {take} for foreground clearance and continuity across phrase boundaries. "
                f"Director preferred {preferred}: {direction['reason']}"
            )
        )
        phrases.append(
            dict(
                section=row["section"],
                bars=row["bars"],
                take=take,
                preference=direction["order"],
                reason=reason,
                performance_digest=row["takes"][take]["performance_digest"],
            )
        )
    plan = dict(
        format=FORMAT,
        attack_policy="review",
        evidence_digest=identity,
        whistle_min_confidence=whistle_min_confidence,
        phrases=phrases,
    )
    store.write("agent/reduction/spec.json", plan)
    return plan
