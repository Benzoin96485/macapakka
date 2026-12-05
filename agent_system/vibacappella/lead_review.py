"""A read-only LLM inspection of the transcribed lead, against the current recording."""

from bisect import bisect_left, bisect_right
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from .agent import check_args, schema
from .composition import STRING, array, choice, record
from .ensemble_score import source_lines
from .llm import OutputTruncated, provider_receipt
from .music import GRID, sound_events, tick_to_seconds
from .recording_tools import INSPECT, PITCH, TRANSCRIBE, RecordingTools, contents
from .reduction import runs
from .storage import command, digest, read_json, sha256, worker_env, write_json
from .tool_dialogue import request

REPORT = "agent/lead-review/report.json"
INSPECT_CASES = "inspect_lead_cases"
VERDICTS = ("likely_error", "uncertain", "likely_as_written")
BATCH = 8


def align_entries(left, right, tolerance, same_pitch):
    """One detector attack may account for at most one other attack."""
    proposals = sorted(
        (abs(a["start"] - b["start"]), i, j)
        for i, a in enumerate(left)
        for j, b in enumerate(right)
        if abs(a["start"] - b["start"]) <= tolerance and (not same_pitch or a["pitch"] == b["pitch"])
    )
    pairs, used_left, used_right = [], set(), set()
    for _, i, j in proposals:
        if i not in used_left and j not in used_right:
            pairs.append((left[i], right[j]))
            used_left.add(i)
            used_right.add(j)
    return (
        pairs,
        [a for i, a in enumerate(left) if i not in used_left],
        [b for j, b in enumerate(right) if j not in used_right],
    )


def detector_consensus(e):
    game = [
        n
        for n in e["notes"]
        if n["id"].startswith("game:") and n.get("detector_attribution", {}).get("role") == "lead"
    ]
    other = [
        n
        for n in e["notes"]
        if n["source"] == "vocals"
        and not n["id"].startswith("game:")
        and n.get("estimator") != "recording_melody"
        and n.get("role") != "backing"
        and n["confidence"] >= 0.35
        and n["end"] - n["start"] >= 0.085
    ]
    pairs, _, _ = align_entries(game, other, 0.065, True)
    return [
        dict(
            start=round((a["start"] + b["start"]) / 2, 4),
            end=round(min(a["end"], b["end"]), 4),
            pitch=a["pitch"],
            ids=[a["id"], b["id"]],
            starts=[round(a["start"], 4), round(b["start"], 4)],
        )
        for a, b in pairs
    ]


def written_lead(e):
    length = e["timing"]["anchors"][-1]["tick"] // GRID
    cells = {p: [None] * length for p in ("Lead", "Whistle")}
    source_lines(e, cells)
    return [
        dict(
            id=n["source_ids"][0],
            tick=a * GRID,
            pitch=n["pitch"],
            start=tick_to_seconds(e, a * GRID),
            end=tick_to_seconds(e, b * GRID),
        )
        for a, b, n in runs(cells["Lead"])
    ]


def scored_lead(score):
    return [
        dict(
            id=(n.get("source_ids") or [f"score-lead-{n['start']}"])[0],
            tick=n["start"],
            pitch=n["pitch"],
            start=tick_to_seconds(score, n["start"]),
            end=tick_to_seconds(score, n["end"]),
        )
        for n in sound_events(score, "Lead")
    ]


def scan_recording(probes, written):
    if not probes.views:
        return {}, {}
    if "mix" in probes.sources and contents(probes.sources["mix"]) != probes.e["audio_sha256"]:
        raise ValueError("The original recording changed since transcription")
    names = [v for v in ("lead", "vocals", "vocals_alt") if v in probes.sources] or ["mix"]
    views = {}
    for name in names:
        if name not in probes.sources:
            continue
        actual = contents(probes.sources[name])
        if actual != probes.expected[name]:
            raise ValueError(f"The {name} audio changed since transcription")
        if actual not in (v["sha256"] for v in views.values()):
            views[name] = dict(path=str(probes.sources[name]), sha256=actual)
    if not views:
        return {}, {}
    ids = {n: v["sha256"] for n, v in views.items()}
    key = digest(
        [
            probes.source_id,
            written,
            ids,
            probes.runtime,
            [
                sha256(Path(__file__).with_name(name + ".py"))
                for name in ("lead_audio", "probe_worker", "acoustic_attacks")
            ],
        ]
    )
    dest = probes.session.path("work/lead-scan/" + key + ".json")
    if dest.is_file():
        saved = read_json(dest)
        if saved.get("key") == key and digest(saved["data"]) == saved.get("digest"):
            return ids, saved["data"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        job, out = Path(tmp) / "job.json", Path(tmp) / "result.json"
        write_json(job, dict(notes=written, views=views, ffmpeg=probes.cfg["render"]["ffmpeg"]))
        command(
            [probes.ac["python"], "-m", "vibacappella.lead_audio", job, out],
            dest.with_suffix(".log"),
            probes.ac["timeout_seconds"],
            worker_env(),
            [probes.cfg["llm"]["api_key_env"]],
        )
        data = read_json(out)
    if any(
        abs(row["duration"] - probes.e["duration_seconds"]) > 0.12 or len(row["notes"]) != len(written)
        for row in data.values()
    ):
        raise ValueError("Lead review audio and transcription do not cover the same recording")
    write_json(dest, dict(key=key, digest=digest(data), data=data))
    return ids, data


def make_cases(e, written, data):
    starts = [n["start"] for n in written]
    ends = [n["end"] for n in written]
    bars = [tick_to_seconds(e, b["start_tick"]) for b in e["bars"]]
    score_end = e["timing"]["anchors"][-1]["seconds"]
    raw = [n for n in e["notes"] if n.get("detector_attribution", {}).get("role") == "lead"]
    sections = e.get("performance_sections", [])
    cases, controls = [], {}
    usable = 0

    def add(kind, time, note, readings, candidate_pitch=None):
        bar = bisect_right(bars, time) if bars[0] <= time < score_end else None
        section = next((s for s in sections if bar and s["bars"][0] <= bar <= s["bars"][1]), {})
        near = bisect_left(starts, time)
        context = [[round(n["start"], 3), n["pitch"]] for n in written[max(0, near - 2) : near + 3]]
        detector = [
            [round(n["start"], 3), n["pitch"]] for n in raw if time - 0.16 <= n["start"] <= time + 0.16
        ]
        return dict(
            kind=kind,
            time=round(time, 4),
            bar=bar,
            section=section.get("role"),
            written_id=note["id"] if note else None,
            written_tick=note["tick"] if note else None,
            written_pitch=note["pitch"] if note else None,
            written_end=round(note["end"], 4) if note else None,
            candidate_pitch=candidate_pitch,
            nearby_written=context,
            original_detector=detector,
            views=readings,
        )

    for i, note in enumerate(written):
        readings = {name: view["notes"][i] for name, view in data.items()}
        verified = [r for r in readings.values() if r["finding"] == "stable_offset"]
        usable += bool(verified)
        alternatives = [
            note["pitch"] + r["semitones_from_reference"] for r in verified if r["semitones_from_reference"]
        ]
        if alternatives:
            target = Counter(alternatives).most_common(1)[0][0]
            cases.append(add("pitch", note["start"], note, readings, target))
        entries = [r["independent_entry"]["attack"] for r in readings.values() if r["independent_entry"]]
        if any(abs(t - note["start"]) > 0.075 for t in entries):
            cases.append(add("onset", note["start"], note, readings))
        quiet = all(
            r["level_db"] is not None and r["level_db"] < -33 and r["usable_frames"] == 0
            for r in readings.values()
        )
        repeated = (
            i and written[i - 1]["pitch"] == note["pitch"] and note["start"] - written[i - 1]["end"] < 0.09
        )
        continuous = repeated and all(
            r["sustained_across_attack"]
            and (
                r["nearest_pitched_transient"] is None
                or abs(r["nearest_pitched_transient"] - note["start"]) > 0.11
            )
            for r in readings.values()
        )
        if quiet or continuous:
            cases.append(add("extra", note["start"], note, readings))
        elif not alternatives and not any(abs(t - note["start"]) > 0.075 for t in entries):
            # Sample the remaining line across the song, including low-coverage stretches.
            block = int(note["start"] // 20)
            if block not in controls or (not verified and controls[block][0]):
                controls[block] = (bool(verified), add("spot_check", note["start"], note, readings))

    missing = []
    for name, view in data.items():
        for seg in view["segments"]:
            a, b, p = seg["start"], seg["end"], seg["pitch"]
            if b - a < 0.15:
                continue
            t = seg["attack"] if seg["attack"] is not None else a
            near = written[bisect_left(ends, a - 0.12) : bisect_right(starts, b + 0.09)]
            if any(n["pitch"] == p and n["start"] < b + 0.06 and n["end"] > a - 0.10 for n in near):
                continue
            occupied = sum(max(0, min(b, n["end"]) - max(a, n["start"])) for n in near)
            internal = seg["attack"] is not None and any(
                n["start"] + 0.17 < t and n["end"] >= b - 0.04 for n in near
            )
            if occupied > 0.35 * (b - a) and not internal:
                continue
            missing.append((t, p, name, seg))
    merged = []
    for t, p, name, seg in sorted(missing, key=lambda x: x[0]):
        previous = next(
            (
                r
                for r in reversed(merged)
                if t - r["time"] <= 0.10 and r["candidate_pitch"] == p and name not in r["views"]
            ),
            None,
        )
        if previous:
            previous["views"][name] = seg
        else:
            merged.append(add("missing", t, None, {name: seg}, p))
    cases.extend(merged)
    # These detector events contributed to the original transcription. Use their
    # disagreement to find short notes for inspection, alongside the new waveform pass.
    consensus = detector_consensus(e)
    _, remaining, unmatched = align_entries(consensus, written, 0.085, True)
    by_note = {n["tick"]: i for i, n in enumerate(written)}
    for kind, radius, same_pitch in (("pitch", 0.085, False), ("onset", 0.22, True)):
        pairs, remaining, unmatched = align_entries(remaining, unmatched, radius, same_pitch)
        for event, note in pairs:
            present = next(
                (r for r in cases if r["kind"] == kind and r["written_tick"] == note["tick"]), None
            )
            if present is None:
                readings = {k: v["notes"][by_note[note["tick"]]] for k, v in data.items()}
                present = add(
                    kind, note["start"], note, readings, event["pitch"] if kind == "pitch" else None
                )
                cases.append(present)
            present["paired_detectors"] = event
    for event in remaining:
        t, p = event["start"], event["pitch"]
        present = next(
            (
                r
                for r in cases
                if r["kind"] == "missing" and r["candidate_pitch"] == p and abs(r["time"] - t) < 0.11
            ),
            None,
        )
        if present is None:
            local = {
                k: {
                    "nearby_stable_segments": [
                        s for s in v["segments"] if s["start"] < t + 0.12 and s["end"] > t - 0.08
                    ][:4]
                }
                for k, v in data.items()
            }
            present = add("missing", t, None, local, p)
            cases.append(present)
        present["paired_detectors"] = event
    for note in unmatched:
        carry = next(
            (
                r
                for r in consensus
                if r["pitch"] == note["pitch"] and r["start"] + 0.12 < note["start"] < r["end"] - 0.085
            ),
            None,
        )
        if carry:
            i = by_note[note["tick"]]
            readings = {k: v["notes"][i] for k, v in data.items()}
            if any(
                r["nearest_pitched_transient"] is not None
                and abs(r["nearest_pitched_transient"] - note["start"]) < 0.08
                for r in readings.values()
            ):
                continue
            present = next(
                (r for r in cases if r["kind"] == "extra" and r["written_tick"] == note["tick"]), None
            )
            if present is None:
                present = add("extra", note["start"], note, readings)
                cases.append(present)
            present["paired_detectors"] = carry
    challenged = {row["written_tick"] for row in cases}
    cases.extend(row for _, row in controls.values() if row["written_tick"] not in challenged)
    cases.sort(key=lambda r: (r["time"], r["kind"]))
    for i, row in enumerate(cases, 1):
        row["id"] = f"L{i:03}"
    return cases, dict(
        written_attacks=len(written),
        stable_pitch_readings=usable,
        detector_consensus_attacks=len(consensus),
        seconds=e["duration_seconds"],
        views={
            k: dict(usable_seconds=v["usable_seconds"], measured_seconds=v["duration"])
            for k, v in data.items()
        },
        candidates=dict(Counter(r["kind"] for r in cases)),
    )


class LeadTools:
    max_probes = 3
    guidance = (
        "Read the named cases with inspect_lead_cases before submitting. "
        "The case reader already covers all available vocal stems. When it suffices, submit. "
        "At most two optional follow-up calls are available. For pitch checks use one or two views and notes within 24 seconds."
    )

    def __init__(self, recording, cases):
        self.recording = recording
        self.cases = {c["id"]: c for c in cases}
        self.recent, self.stage_calls = [], {}
        self.views = [
            v
            for v in recording.views
            if v in ("lead", "vocals", "vocals_alt", "mix", "roformer/vocals", "demucs/vocals")
        ]
        self.methods = [
            m for m in recording.methods if m in ("pyin_notes", "basic_pitch", "game", "attacks")
        ]

    def context(self):
        return dict(
            views=self.views,
            methods=self.methods,
            bars=len(self.recording.bars),
            clock="original recording seconds",
        )

    def signature(self):
        return digest([self.recording.signature(), self.cases])

    def schemas(self):
        result = [
            schema(
                INSPECT_CASES,
                "Read all cases in this batch with one call. Omit ids for the entire batch.",
                {"ids": array(STRING)},
                [],
            )
        ]
        for item in self.recording.schemas():
            fn = item["function"]
            props = fn["parameters"]["properties"]
            if fn["name"] == PITCH:
                props["views"]["items"] = choice(*self.views)
            elif fn["name"] == TRANSCRIBE:
                props.update(view=choice(*self.views), method=choice(*self.methods))
            elif fn["name"] == INSPECT:
                props["layer"] = choice("lead", "backing")
            else:
                continue
            result.append(item)
        return result

    def dispatch(self, name, args):
        definitions = {s["function"]["name"]: s["function"]["parameters"] for s in self.schemas()}
        if name not in definitions:
            raise ValueError("Choose an available lead review tool")
        check_args(args, definitions[name])
        if name != INSPECT_CASES:
            return self.recording.dispatch(name, args)
        ids = args.get("ids", list(self.cases))
        if (
            not isinstance(ids, list)
            or not ids
            or not all(isinstance(k, str) and k in self.cases for k in ids)
        ):
            raise ValueError("Choose case IDs in this batch")
        ids = list(dict.fromkeys(ids))
        return dict(case_ids=ids, cases=[self.cases[k] for k in ids])


def audit_lead(source, session, cfg, e, client, *, score=None):
    probes = RecordingTools(source, session, cfg, e)
    written = written_lead(e) if score is None else scored_lead(score)
    limit = client.cfg.get("max_probes_per_stage", 8)
    ids, scans = (
        scan_recording(probes, written)
        if limit and client.cfg.get("max_turns_per_window", 12) >= 2
        else ({}, {})
    )
    cases, coverage = make_cases(e, written, scans) if scans else ([], dict(written_attacks=len(written)))
    decisions, receipts = [], []

    def judge(batch):
        expected = [r["id"] for r in batch]
        tools = LeadTools(probes, batch)

        def verify(answer):
            if [r["id"] for r in answer["findings"]] != expected:
                raise ValueError("Submit one finding per supplied ID, in order.")
            if not all(r["reason"].strip() for r in answer["findings"]):
                raise ValueError("Give a short concrete reason for each verdict.")
            if set(ids) == {"mix"} and any(r["verdict"] == "likely_error" for r in answer["findings"]):
                raise ValueError(
                    "Mixture-only pitch cannot identify the solo singer. Use uncertain for conflicts."
                )

        def observed(answer, observations):
            checked = set()
            for observation in observations:
                if observation["tool"] != INSPECT_CASES:
                    continue
                receipt = observation["observed"]
                rows = [tools.cases[k] for k in receipt["case_ids"]]
                if digest(rows) != receipt["measurement_digest"]:
                    raise ValueError("Read the current acoustic measurements again")
                checked.update(receipt["case_ids"])
            if checked != set(expected):
                raise ValueError("Read every case with inspect_lead_cases before filing findings.")

        label = f"reviewlead-{expected[0]}-{expected[-1]}"
        answer = request(
            client,
            session,
            label,
            "You review a lead vocal transcription against local acoustic measurements. Call inspect_lead_cases with all batch IDs. "
            "Compare written pitches/onsets, independent pYIN contour and spectral transients, and the original detector. "
            "MIDI numbers are concert pitch, seconds use the original recording. median_cents is observed minus written, "
            "level_db is relative to the active stem. usable_frames require voicing probability 0.35, high_voicing_frames 0.70. "
            "paired_detectors means two initial recognizers agree; they also informed the draft, so weigh fresh waveform evidence. "
            "Use short answers. Avoid unnecessary follow-ups. Separate pitch, onset, added or missing attacks. "
            "Vocal bleed, consonants, vibrato, scoops and backings can mislead both separations. Missing means a new lead attack, "
            "not any sounding voice. For extra attacks, a weak tracker or single sustained F0 alone is insufficient. "
            "For pitch, a steady disagreement can be informative on one vocal view but a moving contour is weak. "
            "Assess only the stated kind, including spot_check controls. Give one short, concrete musical reason in Chinese "
            "per verdict. Likely_error means credible evidence of that specific error, uncertain means unresolved, "
            "likely_as_written supports leaving the draft. This is a source-only audit before arranging.",
            {"cases": [{k: r[k] for k in ("id", "kind", "time", "bar")} for r in batch]},
            {"findings": array(record(id=STRING, verdict=choice(*VERDICTS), reason=STRING))},
            verify,
            tools,
            verify_observations=observed,
        )
        decisions.extend(answer["findings"])
        receipt = session.read("agent/composition/" + label + ".json")
        receipts.append(
            dict(
                stage=label,
                turns=receipt["turns"],
                probe_calls=receipt["probe_calls"],
                observations=receipt["observations"],
            )
        )

    def review_batch(batch):
        identity = digest(
            [client.model, client.cfg.get("max_output_tokens"), client.cfg.get("reasoning_effort"), batch]
        )
        marker = "agent/lead-review/splits/" + identity + ".json"
        if not session.path(marker).is_file():
            try:
                judge(batch)
                return
            except OutputTruncated:
                if len(batch) == 1:
                    raise
                session.write(
                    marker, dict(first=batch[0]["id"], last=batch[-1]["id"], reason="completion_length")
                )
        middle = len(batch) // 2
        review_batch(batch[:middle])
        review_batch(batch[middle:])

    for i in range(0, len(cases), BATCH):
        review_batch(cases[i : i + BATCH])
    coverage["llm_cases"] = len(decisions)
    report = dict(
        format="lead-review/1",
        status="reviewed" if scans else "unavailable",
        audio_sha256=e["audio_sha256"],
        evidence_digest=digest(e),
        written_digest=digest(written),
        model=client.model,
        source_hashes=ids,
        coverage=coverage,
        stages=receipts,
        findings=[
            dict(row, **{k: v for k, v in decision.items() if k != "id"})
            for row, decision in zip(cases, decisions, strict=True)
        ],
    )
    if not scans:
        report["limitation"] = "No verified acoustic view or no recording-tool turns were available."
    if not cases and scans:
        report["status"] = "scanned_no_candidates"
    session.write("agent/lead-review/usage.json", provider_receipt(session, stage_prefix="reviewlead-"))
    session.write(REPORT, report)
    return report
