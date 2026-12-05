"""Run a bounded recording measurement in the configured audio interpreter."""

import sys
import tempfile
from math import gcd
from pathlib import Path

from .storage import command, read_json, sha256, write_json

RATE = 22050
HOP = 441


def pitch_track(pcm, sr, origin, bass=False, *, min_probability=.70, return_probability=False):
    import librosa
    import numpy as np
    from scipy.signal import resample_poly

    factor = gcd(sr, RATE)
    y = resample_poly(pcm.mean(axis=1), RATE // factor, sr // factor)
    hz, voiced, probability = librosa.pyin(
        y,
        sr=RATE,
        fmin=32 if bass else 65,
        fmax=660 if bass else 1320,
        frame_length=2048,
        hop_length=HOP,
        resolution=0.1,
    )
    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=HOP)[0][: len(hz)]
    valid = (
        voiced
        & np.isfinite(hz)
        & (probability >= min_probability)
        & (rms > max(0.003, np.quantile(rms, 0.9) * 0.05))
    )
    track = (origin + np.arange(len(hz)) * HOP / RATE, librosa.hz_to_midi(hz), valid)
    return (*track, probability) if return_probability else track


def measure_note(times, pitches, good, note):
    import numpy as np

    a, b = note["start"], note["end"]
    edge = min(0.065, 0.20 * (b - a))
    interior = (times >= a + edge) & (times < b - edge)
    mask = interior & good
    count, total = int(mask.sum()), int(interior.sum())
    result = {
        "usable_frames": count,
        "interior_frames": total,
        "coverage": round(count / max(1, total), 3),
        "finding": "insufficient_voicing",
    }
    if not count:
        return result
    cents = 100 * (pitches[mask] - note["pitch"])
    median = float(np.median(cents))
    p10, p90 = np.percentile(cents, [10, 90])
    thirds = []
    cuts = np.linspace(a + edge, b - edge, 4)
    for left, right in zip(cuts, cuts[1:]):
        samples = cents[(times[mask] >= left) & (times[mask] < right)]
        thirds.append(round(float(np.median(samples)), 1) if len(samples) else None)
    result.update(
        median_cents=round(median, 1),
        p10_p90_cents=[round(float(p10), 1), round(float(p90), 1)],
        thirds_cents=thirds,
    )
    if count < 5 or count / max(1, total) < 0.60:
        return result
    semitones = round(median / 100)
    supported = float(np.mean(np.abs(cents - 100 * semitones) <= 40))
    result["near_nearest_semitone_fraction"] = round(supported, 3)
    if p90 - p10 > 85 or (
        thirds[0] is not None and thirds[-1] is not None and abs(thirds[-1] - thirds[0]) > 60
    ):
        result["finding"] = "moving_or_mixed_pitch"
    elif abs(median - 100 * semitones) > 35 or supported < 0.70:
        result["finding"] = "ambiguous_pitch"
    else:
        result["finding"] = "stable_offset"
        result["semitones_from_reference"] = semitones
    return result


def read_clip(source, a, b, temp, ffmpeg):
    import soundfile as sf

    try:
        stream = sf.SoundFile(source)
    except sf.LibsndfileError:
        # The original may use a codec supported by FFmpeg but not by libsndfile.
        path = temp / "decoded.wav"
        command(
            [
                ffmpeg,
                "-v",
                "error",
                "-y",
                "-i",
                source,
                "-ss",
                str(a),
                "-t",
                str(b - a),
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "pcm_f32le",
                path,
            ],
            temp / "decode.log",
            60,
        )
        pcm, rate = sf.read(path, always_2d=True, dtype="float32")
        return pcm, rate, a
    with stream:
        first = min(len(stream), max(0, round(a * stream.samplerate)))
        last = min(len(stream), round(b * stream.samplerate))
        if last <= first:
            raise ValueError("Requested passage is outside the source audio")
        stream.seek(first)
        return (
            stream.read(last - first, always_2d=True, dtype="float32"),
            stream.samplerate,
            first / stream.samplerate,
        )


def separate_clip(wav, backend, settings, directory):
    if backend == "demucs":
        from demucs.separate import main as demucs

        model = settings["demucs_model"]
        dest = directory / "demucs"
        demucs(
            [
                "--float32",
                "--shifts",
                "0",
                "-d",
                settings["device"],
                "-n",
                model,
                "-o",
                str(dest),
                str(wav),
            ]
        )
        return dest / model / wav.stem
    if backend == "roformer":
        from .separation_views import separate

        dest = directory / "roformer"
        implementation = Path(settings["roformer_implementation"]).expanduser()
        runtime = implementation / "runtime"
        if runtime.is_dir():
            sys.path.insert(0, str(runtime))
        separate(
            wav,
            dest,
            implementation,
            Path(settings["roformer_config"]).expanduser(),
            Path(settings["roformer_checkpoint"]).expanduser(),
            settings["device"],
        )
        return dest
    raise ValueError("Unknown separation backend")


def separated(wav, job, directory, origin):
    import fcntl
    import soundfile as sf

    backend, stem = job["view"].split("/")
    root = Path(job["separation_cache"])
    root.mkdir(exist_ok=True, parents=True)
    target = root / job["separation_key"]
    lockfile = target.with_suffix(".lock")
    with lockfile.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        manifest = target / "clip.json"
        if manifest.is_file():
            inventory = read_json(manifest)
            if stem not in inventory["files"]:
                raise ValueError("Separation model does not supply this stem")
            audio = target / (stem + ".wav")
            if audio.is_file() and sha256(audio) == inventory["files"][stem]:
                return audio
        folder = separate_clip(wav, backend, job["settings"], directory)
        files = sorted(folder.glob("*.wav"))
        original = sf.info(wav)
        if not (folder / (stem + ".wav")).is_file():
            raise ValueError("Separation model does not supply this stem")
        if any(abs(sf.info(p).duration - original.duration) > 0.003 for p in files):
            raise ValueError("Local separation changed the clip duration")
        write_json(
            folder / "clip.json",
            {
                "recording_origin_seconds": origin,
                "duration": original.duration,
                "files": {p.stem: sha256(p) for p in files},
            },
        )
        if target.exists():
            target.rename(directory / "obsolete-separation")
        folder.rename(target)
        return target / (stem + ".wav")


def perform(job, directory):
    import soundfile as sf

    a, b = job["seconds"]
    if not 0 <= a < b or b - a > 24.001:
        raise ValueError("An acoustic probe covers at most 24 seconds")
    origin = max(0, a - 0.70)
    limit = min(job["duration"], b + 0.70)
    pcm, sr, origin = read_clip(job["path"], origin, limit, directory, job["ffmpeg"])
    wav = directory / "clip.wav"
    method, view = job["method"], job["view"]
    if "/" in view or method in ("basic_pitch", "game", "pyin_notes", "chords_cnn", "chords_chroma"):
        sf.write(wav, pcm, sr, subtype="FLOAT")
    if "/" in view:
        wav = separated(wav, job, directory, origin)
        pcm, sr = sf.read(wav, always_2d=True, dtype="float32")
    stem = view.split("/")[-1]
    if method == "pitch":
        times, pitches, good = pitch_track(pcm, sr, origin, stem == "bass")
        return {
            "method": "pYIN",
            "hop_seconds": HOP / RATE,
            "notes": [measure_note(times, pitches, good, n) for n in job["notes"]],
        }
    if method == "attacks":
        from .acoustic_attacks import probe

        hits = probe(pcm, sr, (30, 78) if stem == "bass" else (45, 90))
        return {
            "events": [
                dict(row, seconds=round(origin + row["seconds"], 5))
                for row in hits
                if a <= origin + row["seconds"] < b
            ]
        }
    if method in ("chords_cnn", "chords_chroma"):
        from .ensemble_harmony import recognize_chords

        return {
            "events": [
                {
                    "seconds": round(max(a, origin + x), 4),
                    "end_seconds": round(min(b, origin + z), 4),
                    "label": chord,
                    "carried_in": origin + x < a,
                }
                for x, z, chord in recognize_chords(wav, method)
                if origin + x < b and origin + z > a
            ]
        }
    if method == "beats":
        import librosa
        import numpy as np
        from scipy.signal import resample_poly

        factor = gcd(sr, RATE)
        mono = resample_poly(pcm.mean(axis=1), RATE // factor, sr // factor)
        tempo, times = librosa.beat.beat_track(y=mono, sr=RATE, trim=False, units="time")
        return {
            "estimated_bpm": round(float(np.asarray(tempo).reshape(-1)[0]), 2)
            if len(times) >= 2
            else None,
            "events": [{"seconds": round(origin + float(t), 5)} for t in times if a <= origin + t < b],
        }
    if method == "game":
        from .game import transcribe_game

        notes = transcribe_game(
            wav, Path(job["settings"]["game_model_dir"]).expanduser(), job["settings"]["game_language"]
        )
    else:
        from .audio_worker import transcribe

        onset, frame, minimum = {
            "balanced": (0.50, 0.30, 90),
            "soft": (0.35, 0.22, 70),
            "distinct": (0.65, 0.40, 120),
        }[job["sensitivity"]]
        notes = transcribe(
            wav,
            stem,
            "pyin" if method == "pyin_notes" else "basic_pitch",
            onset_threshold=onset,
            frame_threshold=frame,
            minimum_note_ms=minimum,
        )
    events = []
    for n in notes:
        on, off = origin + n["start"], min(job["duration"], origin + n["end"])
        if on < b and off > a:
            events.append(
                {
                    "seconds": round(on, 5),
                    "end_seconds": round(off, 5),
                    "pitch": n["pitch"],
                    "confidence": round(n["confidence"], 3),
                    "carried_in": on < a,
                }
            )
    return {"events": events}


def main():
    if sys.argv[1] == "--versions":
        from importlib import metadata

        versions = {"python": sys.version}
        for name in (
            "librosa",
            "numpy",
            "scipy",
            "soundfile",
            "basic-pitch",
            "onnxruntime",
            "torch",
            "demucs",
            "madmom",
        ):
            try:
                dist = metadata.distribution(name)
                versions[name] = dist.version
                if name == "basic-pitch":
                    for file in dist.files or ():
                        if str(file).endswith("/nmp.onnx"):
                            versions["basic_pitch_weights"] = sha256(dist.locate_file(file))
                            break
            except metadata.PackageNotFoundError:
                versions[name] = None
        write_json(sys.argv[2], versions)
        return
    job = read_json(sys.argv[1])
    target = Path(sys.argv[2])
    with tempfile.TemporaryDirectory(dir=target.parent) as scratch:
        try:
            result = perform(job, Path(scratch))
        except (ImportError, FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
            # Only the category goes to the model; local logs retain dependency and codec diagnostics.
            print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
            result = {"unavailable": type(exc).__name__}
    write_json(target, result)


if __name__ == "__main__":
    main()
