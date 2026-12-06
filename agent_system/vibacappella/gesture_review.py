"""Compare actual rehearsal takes and check the accepted arrangement at the printed attack level."""

from bisect import bisect_right
from copy import deepcopy

from .export import sixteenth_symbols
from .music import GRID, PARTS, sound_events
from .storage import command, digest, read_json, sha256, worker_env

CHOIR = ("Soprano", "Alto", "Tenor", "Bass")


def alternative_reading(plan, e):
    """A second performable take: sing the chord together and give the upper singer a connected phrase."""
    take = deepcopy(plan)
    for section, scene in zip(e["performance_sections"], take["scenes"], strict=True):
        scene["texture"] = "held"
        if section["role"] == "instrumental":
            scene["keyboard"] = "outline" if scene.get("keyboard") == "block" else "block"
        elif "Soprano" not in scene["support"]:
            scene["support"].append("Soprano")
        first, last = section["bars"]
        for row in take["bars"][first - 1 : last]:
            # Keep the longest note of an authored reply; measured foregrounds and pedal lines stay intact.
            for fig in row["figures"]:
                if len(fig["notes"]) > 1:
                    fig["notes"] = [max(fig["notes"], key=lambda n: n["length"])]
    return take


def choose_take(plan, alt, sections, first):
    i = next(j for j, sect in enumerate(sections) if sect["bars"][0] == first)
    a, z = sections[i]["bars"]
    plan["scenes"][i] = deepcopy(alt["scenes"][i])
    plan["bars"][a - 1 : z] = deepcopy(alt["bars"][a - 1 : z])


def render_reading(store, cfg, score, folder):
    store.write("work/" + folder + "/score.json", score)
    command(
        [
            cfg["render"]["python"],
            "-m",
            "vibacappella.phrase_audio",
            str(store.root),
            folder,
        ],
        store.path("logs/" + folder + "-audio.log"),
        cfg["render"]["timeout_seconds"],
        worker_env(),
        [cfg["llm"]["api_key_env"]],
    )
    result = store.read("work/" + folder + "/measured.json")
    if result["score"] != digest(score) or result["rehearsal_mix"] != sha256(
        store.path("work/" + folder + "/audio/Full_Mix.wav")
    ):
        raise ValueError("The rehearsal recording belongs to a different score")
    return result


def by_bar(score):
    starts = [b["start_tick"] for b in score["bars"]]
    rows = [dict(short=[], offbeat=[], leaps=[], empty=[], attacks=0) for _ in starts]
    for part in CHOIR:
        previous = None
        for n in sound_events(score, part):
            i = bisect_right(starts, n["start"]) - 1
            at = (n["start"] - starts[i]) // GRID
            rows[i]["attacks"] += 1
            if n["end"] - n["start"] == GRID:
                rows[i]["short"].append([part, at, n["pitch"]])
            if at % 2:
                rows[i]["offbeat"].append([part, at])
            if (
                previous
                and abs(previous["pitch"] - n["pitch"]) > 7
                and n["start"] - previous["end"] <= 2 * GRID
            ):
                rows[i]["leaps"].append([part, previous["pitch"], n["pitch"]])
            previous = n
        for i, bar in enumerate(score["score"][part]):
            if not any(n["pitch"] is not None for n in bar):
                rows[i]["empty"].append(part)
            printed = sixteenth_symbols(bar)
            if printed:
                rows[i].setdefault("printed_sixteenths", {})[part] = dict(printed)
    return rows


def compare_bar(score_a, score_b, rows_a, rows_b, mix_a, mix_b, i):
    changes = [p for p in PARTS if score_a["score"][p][i] != score_b["score"][p][i]]
    return dict(
        bar=i + 1,
        written_changes=changes,
        before=rows_a[i],
        after=rows_b[i],
        changed_waveforms=[p for p in PARTS if mix_a["measured"][p][i] != mix_b["measured"][p][i]],
    )


def verify_review(store, score, readback):
    """Bind the receipt to score, per-part measurements, and the actual compared PCM files."""
    review = store.read("agent/phrase-score/gesture-review.json")
    if (
        digest(review) != readback["gesture_review"]
        or review["final_score"] != digest(score)
        or review["takes"]["final"]["score"] != review["final_score"]
    ):
        raise ValueError("Final rehearsal verification does not match the score")
    checked = set()
    for name, take in review["takes"].items():
        folder = store.path("work/" + take["folder"])

        measured = read_json(folder / "measured.json")
        if (
            digest(measured) != take["measurements"]
            or measured["score"] != take["score"]
            or digest(read_json(folder / "score.json")) != take["score"]
            or sha256(folder / "audio/Full_Mix.wav") != take["mix"]
            or measured["rehearsal_mix"] != take["mix"]
        ):
            raise ValueError(f"The {name} rehearsal audio has changed")
        if folder not in checked:
            for part, checksum in measured.get("staff_renders", {}).items():
                if part not in PARTS or sha256(folder / "audio" / (part + ".wav")) != checksum:
                    raise ValueError(f"The reviewed {part} audio has changed")
            checked.add(folder)
    return review


def decision_outcomes(store, score, readback):
    """Distinguish an accepted edit from a changed printed rhythm or a changed sounding performance."""
    first = store.read("work/phrase-readback/score.json")
    review = store.read("agent/phrase-score/gesture-review.json")
    final = store.read("work/" + review["takes"]["final"]["folder"] + "/measured.json")["measured"]
    initial = store.read("work/phrase-readback/measured.json")["measured"]

    def notation(s, part, i):
        return [
            (v["offset"], v["duration"], v["pitch"], bool(v.get("tie_start")), bool(v.get("tie_stop")))
            for v in s["score"][part][i]
        ]

    outcomes = []
    for group in readback["reviews"]:
        a, z = group["bars"]
        for i in range(a - 1, z):
            n = i + 1
            written = [p for p in PARTS if notation(first, p, i) != notation(score, p, i)]
            sounded = [p for p in PARTS if initial[p][i].get("pcm_digest") != final[p][i].get("pcm_digest")]
            bar_edit = any(b["bar"] == n for b in group["replace_bars"])
            recast = any(
                s["first"] <= n <= score["section_directions"][str(s["first"])]["bars"][1]
                for s in group["replace_scenes"]
            )
            selected = set(group.get("use_alternate", [])) | set(
                review["verification"].get("use_alternate", [])
            )
            retake = any(k <= n <= score["section_directions"][str(k)]["bars"][1] for k in selected)
            if bar_edit or recast or retake:
                outcomes.append(
                    dict(
                        bar=n,
                        bar_edit=bar_edit,
                        recast=recast,
                        alternate=retake,
                        changed_notation=written,
                        changed_rendered_parts=sounded,
                    )
                )
    return outcomes
