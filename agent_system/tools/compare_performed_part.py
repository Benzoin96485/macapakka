"""Compare frozen arrangements with one performed MIDI staff on a recording-time alignment."""

import argparse
from bisect import bisect_right
import json
from pathlib import Path

import numpy as np

from vibacappella.assessment import frozen_run
from vibacappella.export import read_midi
from vibacappella.melody_evaluation import match_attacks
from vibacappella.music import PARTS, RANGES, sound_events, tick_to_seconds
from vibacappella.storage import sha256


def performed_tracks(path):
    tracks, changes = read_midi(path)
    with path.open("rb") as f:
        division = int.from_bytes(f.read(14)[12:14], "big")
    if not 0 < division < 0x8000:
        raise ValueError("Expected a metrical MIDI file")
    rates = {0: 500000, **dict(changes)}
    ticks = sorted(rates)
    times = [0.0]
    for a, b in zip(ticks, ticks[1:]):
        times.append(times[-1] + (b - a) * rates[a] / (division * 1e6))

    def seconds(t):
        i = bisect_right(ticks, t) - 1
        return times[i] + (t - ticks[i]) * rates[ticks[i]] / (division * 1e6)

    return [
        [dict(time=seconds(a), end=seconds(b), pitch=p) for a, b, p in track["notes"]]
        for track in tracks
        if track["notes"]
    ]


def in_recording_time(notes, clock):
    source, artist = clock["source"], clock["artist"]
    if (
        len(source) != len(artist)
        or len(source) < 2
        or not (np.all(np.diff(source) > 0) and np.all(np.diff(artist) > 0))
    ):
        raise ValueError("Expected a strictly increasing performance alignment")
    return [
        dict(
            time=float(np.interp(n["time"], artist, source)),
            end=float(np.interp(n["end"], artist, source)),
            pitch=n["pitch"],
        )
        for n in notes
        if artist[0] <= n["time"] < artist[-1]
    ]


def compare_notes(reference, predicted, start, end, tolerance):
    def sliced(notes):
        return [n for n in notes if start <= n["time"] < end]

    ref, played = sliced(reference), sliced(predicted)
    by_onset = match_attacks(ref, played, tolerance, False)
    joint = match_attacks(ref, played, tolerance, True)

    def pitch_classes(notes):
        return [dict(n, pitch=n["pitch"] % 12) for n in notes]

    class_hits = match_attacks(
        pitch_classes(ref), pitch_classes(played), tolerance, True
    )
    exact_count = len(joint)
    # Frame coverage also credits the core of a held note if one score has a grace or reattack.
    grid = np.arange(start, end, 0.02)

    def contour(notes):
        values = np.full(len(grid), -1, dtype=int)
        for n in notes:
            values[(grid >= n["time"]) & (grid < n["end"])] = n["pitch"]
        return values

    truth, performance = contour(reference), contour(predicted)
    voiced = truth >= 0
    matched_octave = (performance >= 0) & (truth % 12 == performance % 12)
    return dict(
        reference=len(ref),
        played=len(played),
        onsets=len(by_onset),
        pitch_and_onset=exact_count,
        pitch_class_and_onset=len(class_hits),
        missed=len(ref) - exact_count,
        extra=len(played) - exact_count,
        sounding_pitch_agreement=round(
            float(np.mean(performance[voiced] == truth[voiced])), 3
        )
        if any(voiced)
        else None,
        sounding_pitch_class_agreement=round(float(np.mean(matched_octave[voiced])), 3)
        if any(voiced)
        else None,
        matched_pairs=[
            dict(reference=ref[i], played=played[j]) for i, j in joint.items()
        ],
    )


def compare(
    previous,
    candidate,
    artist_midi,
    alignment,
    track,
    part,
    first,
    last,
    tolerance=0.095,
):
    old, new = (frozen_run(p) for p in (previous, candidate))
    if old[1]["source_sha256"] != new[1]["source_sha256"]:
        raise ValueError("The two runs must identify the same recording")
    bars = old[1]["bars"]
    if not 1 <= first <= last <= len(bars):
        raise ValueError("Choose a range within the earlier score")
    a = tick_to_seconds(old[1], bars[first - 1]["start_tick"])
    z = tick_to_seconds(
        old[1], bars[last - 1]["start_tick"] + bars[last - 1]["duration_ticks"]
    )
    tracks = performed_tracks(artist_midi)
    if not 1 <= track <= len(tracks):
        raise ValueError("Choose a one-based sounding MIDI staff")
    ref = in_recording_time(tracks[track - 1], json.loads(alignment.read_text()))
    report = {}
    raw = {}
    aligned_register = {}
    source_octave_on_score_clock = {}
    for label, (_, score, evidence, *_) in zip(
        ("previous", "candidate"), (old, new), strict=True
    ):
        predicted = [
            dict(
                time=tick_to_seconds(score, n["start"]),
                end=tick_to_seconds(score, n["end"]),
                pitch=n["pitch"],
            )
            for n in sound_events(score, part)
        ]
        report[label] = compare_notes(ref, predicted, a, z, tolerance)
        if part in ("Lead", "Whistle"):
            role = "flute" if part == "Whistle" else "lead"
            observed = [
                dict(time=n["start"], end=n["end"], pitch=n["pitch"], source_id=n["id"])
                for n in evidence["notes"]
                if n["role"] == role
            ]
            raw[label] = compare_notes(ref, observed, a, z, tolerance)
            ids = {n["source_id"]: n["pitch"] for n in observed if a <= n["time"] < z}
            offsets = {}
            for n in sound_events(score, part):
                for key in n.get("source_ids", []):
                    if key in ids:
                        offsets.setdefault(key, set()).add(n["pitch"] - ids[key])
            all_ids = {n["source_id"]: n["pitch"] for n in observed}
            measured = []
            for n, written in zip(sound_events(score, part), predicted, strict=True):
                candidates = [
                    all_ids[k] for k in n.get("source_ids", []) if k in all_ids
                ]
                measured.append(
                    dict(written, pitch=candidates[0]) if candidates else written
                )
            source_octave_on_score_clock[label] = compare_notes(
                ref, measured, a, z, tolerance
            )
            aligned_register[label] = dict(
                observed=len(ids),
                represented=len(offsets),
                playable_changed_octave=sum(
                    RANGES[part][0] <= ids[k] <= RANGES[part][1]
                    and 0 not in shifts
                    and any(s % 12 == 0 for s in shifts)
                    for k, shifts in offsets.items()
                ),
                octave_changed=sum(
                    0 not in shifts and any(s % 12 == 0 for s in shifts)
                    for shifts in offsets.values()
                ),
            )
    return dict(
        source_sha256=old[1]["source_sha256"],
        midi_sha256=sha256(artist_midi),
        clock_sha256=sha256(alignment),
        score_digests=[v[3]["score_digest"] for v in (old, new)],
        source_window_seconds=[a, z],
        earlier_bars=[first, last],
        part=part,
        artist_sounding_track=track,
        tolerance_seconds=tolerance,
        basis="Performed attacks including graces, aligned to the recording; same window and one-to-one assignment in both takes.",
        results=report,
        pre_notation_results=raw,
        source_register=aligned_register,
        source_pitch_on_written_clock=source_octave_on_score_clock,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("previous", "candidate", "artist_midi", "alignment", "output"):
        cli.add_argument(name, type=Path)
    cli.add_argument("--track", type=int, required=True)
    cli.add_argument("--part", choices=PARTS, required=True)
    cli.add_argument("--bars", nargs=2, type=int, required=True)
    args = cli.parse_args()
    result = compare(
        args.previous,
        args.candidate,
        args.artist_midi,
        args.alignment,
        args.track,
        args.part,
        *args.bars,
    )
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False))
