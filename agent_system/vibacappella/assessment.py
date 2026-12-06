"""Compare frozen runs on recording time. Reference scores enter only at this entry point."""

from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from .export import sixteenth_symbols
from .llm import provider_receipt
from .melody_evaluation import compare_melodies
from .music import GRID, PARTS, playback_seconds, seconds_to_tick, sound_events
from .reduction import audit_foreground
from .storage import Store, digest, read_json, sha256


def frozen_run(folder):
    if not Path(folder).is_dir():
        raise ValueError("Choose an existing run directory")
    store = Store(folder)
    score = store.read("score.json")
    evidence = store.read("evidence.json")
    generation = store.read("generation.json")
    validation = store.read("validation.json")
    fingerprint = digest(score)
    if (
        fingerprint != generation["score_digest"]
        or fingerprint != validation["score_digest"]
        or not validation["passed"]
        or validation["scope"] != [1, len(score["bars"])]
        or digest(evidence) != generation["evidence_digest"]
        or evidence["audio_sha256"] != score["source_sha256"]
        or generation["audio_sha256"] != evidence["audio_sha256"]
    ):
        raise ValueError(f"Score, evidence and whole-score validation must match in {folder}")
    if "lead_review_digest" in generation:
        from .lead_review_report import frozen_review
        frozen_review(store, generation, evidence, score)
    if "phrase_review_digest" in generation:
        review = store.read("agent/phrase-score/readback.json")
        if digest(review) != generation["phrase_review_digest"]:
            raise ValueError("The phrase readback has diverged from the frozen arrangement")
        if "gesture_review" in review:
            from .gesture_review import verify_review
            verify_review(store, score, review)
        if "harmony_review" in review and digest(store.read("agent/phrase-score/harmony-review.json")) != review["harmony_review"]:
            raise ValueError("The harmonic review has diverged from the frozen arrangement")
    return store, score, evidence, generation, validation


def in_order_agreement(reference, predicted):
    # Longest common subsequence, with each sounding attack used at most once.
    previous = [0] * (len(predicted) + 1)
    for pitch in reference:
        row = [0]
        for j, other in enumerate(predicted):
            row.append(previous[j] + 1 if pitch == other else max(previous[j + 1], row[-1]))
        previous = row
    hits = previous[-1]
    return dict(
        reference=len(reference),
        played=len(predicted),
        matched_in_order=hits,
        reference_only=len(reference) - hits,
        score_only=len(predicted) - hits,
    )


def solo_attacks(part):
    pitches, voices = [], set()
    transpose = 0
    natural = dict(C=0, D=2, E=4, F=5, G=7, A=9, B=11)
    for measure in part.findall("measure"):
        for item in measure:
            if item.tag == "attributes" and item.find("transpose") is not None:
                transpose = int(item.findtext("transpose/chromatic", "0")) + 12 * int(
                    item.findtext("transpose/octave-change", "0")
                )
            if (
                item.tag != "note"
                or item.find("pitch") is None
                or item.find("grace") is not None
                or item.find("cue") is not None
            ):
                continue
            voices.add(item.findtext("voice", "1"))
            if item.find("chord") is not None or len(voices) > 1:
                raise ValueError("Choose a monophonic artist solo for pitch-order comparison")
            if any(
                t.get("type") in ("stop", "continue")
                for t in (*item.findall("tie"), *item.findall("notations/tied"))
            ):
                continue
            base = 12 * (1 + int(item.findtext("pitch/octave"))) + natural[item.findtext("pitch/step")]
            pitches.append(base + float(item.findtext("pitch/alter", "0")) + transpose)
    return pitches


def artist_inventory(path, solo, scores):
    document = ElementTree.parse(path).getroot()
    for elem in document.iter():
        elem.tag = elem.tag.rsplit("}", 1)[-1]
    if document.tag != "score-partwise":
        raise ValueError("The artist score must be an uncompressed partwise MusicXML document")
    names = {p.get("id"): p.findtext("part-name") for p in document.findall("part-list/score-part")}
    inventory = dict(
        sha256=sha256(path),
        title=document.findtext("work/work-title") or document.findtext("movement-title"),
        parts=[
            dict(
                name=names[part.get("id")],
                measures=len(part.findall("measure")),
                pitched_attacks=sum(
                    n.find("pitch") is not None
                    and not any(t.get("type") == "stop" for t in n.findall("tie"))
                    for n in part.findall("measure/note")
                ),
            )
            for part in document.findall("part")
        ],
    )
    if solo:
        options = [p for p in document.findall("part") if solo in (p.get("id"), names[p.get("id")])]
        if len(options) != 1:
            raise ValueError("Choose one artist part by exact name or ID. Available parts: " + str(names))
        reference = solo_attacks(options[0])
        inventory["written_solo_pitch_order"] = {
            "artist_part": solo,
            "basis": "Concert pitches in printed order, ties merged; timing and repeat playback excluded.",
            **{
                label: in_order_agreement(reference, [n["pitch"] for n in sound_events(score, "Lead")])
                for label, score in zip(("previous", "candidate"), scores, strict=True)
            },
        }
    return inventory


def describe(run):
    store, score, evidence, generation, validation = run
    warnings = validation["warnings"]
    if "phrase_reading" in validation:
        layers = validation["phrase_reading"]["keyboard"].values()
        themes = {"theme_attacks":sum(v["expected"] for v in layers),"theme_attacks_kept":sum(v["sounding"] for v in layers)}
    else:
        themes = audit_foreground(score, evidence) if "ensemble_phrasing" in evidence else {}
    ac = store.read("config.json")["analysis"]
    last = score["bars"][-1]
    duration = playback_seconds(score, last["start_tick"] + last["duration_ticks"]) - playback_seconds(
        score, 0
    )
    satb_seconds = sum(
        playback_seconds(score, n["end"]) - playback_seconds(score, n["start"])
        for p in ("Soprano", "Alto", "Tenor", "Bass")
        for n in sound_events(score, p)
    )
    info = dict(
        score_digest=generation["score_digest"],
        evidence_digest=generation["evidence_digest"],
        model=generation["model"],
        provider=provider_receipt(store),
        bars=len(score["bars"]),
        phrases=len(evidence.get("performance_sections", [])),
        takes_format=score.get("composition_format"),
        separation=ac.get("separation"),
        timing_input=generation.get("timing_input"),
        supplied_audio_views={
            k: ac[k] for k in ("stems_dir", "alternate_vocal_stem", "accompaniment_stem") if ac.get(k)
        },
        reference_score_inputs=generation.get("reference_score_inputs"),
        previous_score_inputs=generation.get("previous_score_inputs"),
        staff_attacks={p: len(sound_events(score, p)) for p in PARTS},
        sixteenth_attacks={p: sum(n["end"]-n["start"] == GRID for n in sound_events(score, p)) for p in PARTS},
        printed_sixteenths={
            p: dict(sum((sixteenth_symbols(bar) for bar in score["score"][p]), Counter())) for p in PARTS
        },
        full_bar_rests={p: sum(all(n["pitch"] is None for n in b) for b in score["score"][p]) for p in PARTS},
        warnings=dict(Counter(w["code"] for w in warnings)),
        long_phrases_by_part=dict(Counter(w["part"] for w in warnings if w["code"] == "long_phrase")),
        unison_seconds=validation.get("texture", {}).get("unison_seconds"),
        average_sounding_satb=round(satb_seconds / duration, 3),
        close_interval_seconds=(validation.get("sonority") or {}).get("close_interval_seconds"),
        theme_attacks=themes.get("theme_attacks"),
        scored_theme_attacks=themes.get("theme_attacks_kept"),
    )
    # The score audit can verify a held note covering a selected event. Its
    # denominator excludes candidates already merged or omitted by the reducer.
    keyboard = evidence.get("score_material", {}).get("keyboard")
    audited = validation.get("phrase_reading", {}).get("keyboard")
    if keyboard is not None and audited is not None:
        info["keyboard_events_by_stage"] = {
            lane: dict(
                before_reduction=sum(len(section.get(lane, ())) for section in keyboard.values()),
                selected=counts["expected"],
                covered_in_score=counts["sounding"],
            )
            for lane, counts in audited.items()
        }
    if "lead_review_digest" in generation:
        from .lead_review import REPORT
        review = store.read(REPORT)
        info["lead_review"] = dict(
            status=review["status"],
            coverage=review["coverage"],
            verdicts=dict(Counter(row["verdict"] for row in review["findings"])),
            provider=generation["lead_review_usage"],
        )
    return info


def assess(previous_dir, candidate_dir, aligned_reference=None, artist_score=None, solo=None):
    previous, candidate = frozen_run(previous_dir), frozen_run(candidate_dir)
    if previous[1]["source_sha256"] != candidate[1]["source_sha256"]:
        raise ValueError("Compare versions of the same recording")
    result = dict(
        audio_sha256=candidate[1]["source_sha256"],
        previous=describe(previous),
        candidate=describe(candidate),
    )
    if aligned_reference:
        ref = read_json(aligned_reference)
        if (
            artist_score
            and ref.get("human_score_sha256")
            and ref["human_score_sha256"] != sha256(artist_score)
        ):
            raise ValueError("The recording-aligned reference identifies a different artist's score")
        match = compare_melodies(previous[1], candidate[1], ref)
        result["melody"] = {k: v for k, v in match.items() if k != "part_selection"}
        result["melody"]["reference_file_sha256"] = sha256(aligned_reference)
        result["melody"]["source"] = ref.get("provenance", ref.get("source"))
        if "lead_review_digest" in candidate[3] and "Lead" in ref["parts"]:
            from .lead_review_evaluation import review_accuracy
            from .lead_review_report import frozen_review
            review = frozen_review(candidate[0], candidate[3], candidate[2], candidate[1])
            if review["status"] != "unavailable":
                result["lead_review"] = review_accuracy(candidate[1], review, ref["parts"]["Lead"],
                                                       ref.get("onset_tolerance_seconds", .095))
    if solo and not artist_score:
        raise ValueError("An artist part needs an artist score")
    if artist_score:
        result["artist_score"] = artist_inventory(artist_score, solo, [previous[1], candidate[1]])
    return result


def comparison_audio(previous_dir, candidate_dir, start, end, output):
    """Render two read-only performances on their own source maps, with one bank and common gain."""
    from .render import render_comparison

    previous, candidate = frozen_run(previous_dir), frozen_run(candidate_dir)
    if previous[1]["source_sha256"] != candidate[1]["source_sha256"]:
        raise ValueError("Listening excerpts must come from the same recording")
    if not 0 <= start < end <= min(r[2]["duration_seconds"] for r in (previous, candidate)):
        raise ValueError("Choose a window inside the recording")
    pair = [r[1] for r in (previous, candidate)]
    windows = [(playback_seconds(s, seconds_to_tick(s, start)), playback_seconds(s, seconds_to_tick(s, end))) for s in pair]
    cfg = candidate[0].read("config.json")
    return render_comparison(pair, cfg, windows, output)
