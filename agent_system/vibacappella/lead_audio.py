"""Independent whole-recording vocal measurements. Run inside the configured audio worker."""

from bisect import bisect_left
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter

from .acoustic_attacks import probe
from .probe_worker import HOP, RATE, measure_note, pitch_track
from .storage import command, read_json, sha256, write_json

STEP = HOP / RATE


def measure_view(audio):
    """Overlap the analysis windows, then stitch the frames on the original recording clock."""
    sr = audio.samplerate
    duration = audio.frames / sr
    size = max(1, int(np.ceil(duration / STEP)))
    f0, levels = np.full(size, np.nan), np.zeros(size)
    strong = np.zeros(size, dtype=bool)
    attacks = []
    for second in range(0, int(np.ceil(duration)), 16):
        start, stop = max(0, second - 0.6), min(duration, second + 16.6)
        first = round(start * sr)
        audio.seek(first)
        pcm = audio.read(max(0, round(stop * sr) - first), dtype="float32", always_2d=True)
        if len(pcm) < 2:
            continue
        time, pitch, valid, probability = pitch_track(
            pcm, sr, first / sr, min_probability=0.35, return_probability=True
        )
        ids = np.rint(time / STEP).astype(int)
        take = (ids >= round(second / STEP)) & (ids < round((second + 16) / STEP)) & (ids < size)
        f0[ids[take & valid]] = pitch[take & valid]
        strong[ids[take]] = valid[take] & (probability[take] >= 0.70)
        # RMS in a short window around every frame, including unvoiced frames.
        power = np.r_[0, np.cumsum(np.mean(pcm**2, axis=1), dtype=np.float64)]
        center = np.rint((time[take] - first / sr) * sr).astype(int)
        a, b = (
            np.clip(center - round(0.02 * sr), 0, len(pcm)),
            np.clip(center + round(0.02 * sr), 0, len(pcm)),
        )
        levels[ids[take]] = np.sqrt(np.maximum(0, power[b] - power[a]) / np.maximum(1, b - a))
        for hit in probe(pcm, sr, (42, 88)):
            t = first / sr + hit["seconds"]
            candidates = [
                p["pitch"]
                for p in hit["candidates"]
                if p["relative_energy"] >= 0.30 and p["sounding_fraction"] >= 0.18
            ]
            if second <= t < second + 16 and candidates:
                attacks.append((round(t, 4), candidates))
    scale = max(0.001, float(np.quantile(levels, 0.92)))
    db = 20 * np.log10(np.maximum(levels, 1e-8) / scale)
    return f0, strong, db, attacks


def stable_segments(f0, attacks):
    labels = np.where(np.isfinite(f0), np.rint(np.nan_to_num(f0)), -1).astype(int)
    labels = median_filter(labels, size=3, mode="nearest")
    times = [t for t, _ in attacks]
    segments = []
    start = 0
    for pitch, frames in groupby(labels):
        end = start + sum(1 for _ in frames)
        if pitch >= 0 and end - start >= 6:
            samples = f0[start:end]
            fraction = np.mean(np.abs(samples - pitch) <= 0.42)
            if fraction >= 0.70:
                begin = start * STEP
                near = [
                    t
                    for t, pitches in attacks[
                        bisect_left(times, begin - 0.12) : bisect_left(times, begin + 0.06)
                    ]
                    if pitch in pitches
                ]
                onset = min(near, key=lambda t: abs(begin - t)) if near else None
                segments.append(
                    dict(
                        start=round(begin, 4),
                        end=round(end * STEP, 4),
                        pitch=int(pitch),
                        attack=onset,
                        stable_fraction=round(float(fraction), 2),
                    )
                )
        start = end
    return segments


def measurements(path, written):
    with sf.SoundFile(path) as audio:
        duration = audio.frames / audio.samplerate
        f0, strong, db, attacks = measure_view(audio)
    segments = stable_segments(f0, attacks)
    times = np.arange(len(f0)) * STEP
    valid = np.isfinite(f0)
    attack_times = [t for t, _ in attacks]
    result = []
    for note in written:
        a, b, pitch = note["start"], note["end"], note["pitch"]
        lo, hi = max(0, int(a / STEP) - 1), min(len(f0), int(b / STEP) + 2)
        reading = measure_note(times[lo:hi], f0[lo:hi], valid[lo:hi], note)
        edge = min(0.065, 0.2 * (b - a))
        reading["high_voicing_frames"] = int(
            np.count_nonzero(strong[lo:hi] & (times[lo:hi] >= a + edge) & (times[lo:hi] < b - edge))
        )
        region = db[int(np.ceil(a / STEP)) : max(int(np.ceil(a / STEP)) + 1, int(np.ceil(b / STEP)))]
        reading["level_db"] = round(float(np.percentile(region, 80)), 1) if len(region) else None
        near = [
            t
            for t, pitches in attacks[
                bisect_left(attack_times, a - 0.22) : bisect_left(attack_times, a + 0.22)
            ]
            if pitch in pitches
        ]
        reading["nearest_pitched_transient"] = min(near, key=lambda t: abs(t - a)) if near else None
        within = [
            s
            for s in segments
            if s["pitch"] == pitch
            and s["attack"] is not None
            and abs(s["attack"] - a) <= 0.22
            and abs(s["start"] - a) <= 0.25
        ]
        reading["independent_entry"] = min(within, key=lambda s: abs(s["attack"] - a)) if within else None
        reading["sustained_across_attack"] = any(
            s["pitch"] == pitch and s["start"] <= a - 0.08 and s["end"] >= a + 0.08 for s in segments
        )
        result.append(reading)
    return dict(
        duration=round(duration, 5),
        usable_seconds=round(float(valid.sum()) * STEP, 3),
        high_voicing_seconds=round(float(strong.sum()) * STEP, 3),
        segments=segments,
        notes=result,
    )


def scan(job, out):
    data = {}
    with TemporaryDirectory(dir=Path(out).parent) as temp:
        for view, spec in job["views"].items():
            path = Path(spec["path"])
            if sha256(path) != spec["sha256"]:
                raise ValueError(f"Audio changed since transcription for {view}")
            try:
                sf.info(path)
            except sf.LibsndfileError:
                wav = Path(temp) / (view + ".wav")
                command(
                    [job["ffmpeg"], "-v", "error", "-i", path, "-ar", "44100", "-c:a", "pcm_f32le", wav],
                    Path(temp) / "decode.log",
                    240,
                )
                path = wav
            data[view] = measurements(path, job["notes"])
    write_json(out, data)


if __name__ == "__main__":
    import sys

    scan(read_json(sys.argv[1]), sys.argv[2])
