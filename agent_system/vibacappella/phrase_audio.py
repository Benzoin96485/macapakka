"""Render the first reading and measure its audible attacks on its own rehearsal clock."""

from hashlib import sha256 as pcm_hash
from pathlib import Path
import sys

import numpy as np
import soundfile as sf

from .analysis import recording_paths
from .export import midi, musicxml
from .music import GRID, PARTS, playback_seconds, tick_to_seconds
from .render import MIX_GAINS, render_audio, sample_stem
from .storage import Store, digest, read_json, sha256, write_json


def envelope(path):
    """10-ms RMS and positive band changes. Retain relative event strength within each bar."""
    from scipy.signal import resample_poly
    from math import gcd

    pcm, rate = sf.read(path, always_2d=True, dtype="float32")
    mono = pcm.mean(axis=1)
    divisor = gcd(rate, 8000)
    mono = resample_poly(mono, 8000 // divisor, rate // divisor)
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(mono, (128, 128)), 256)[::80]
    mag = np.abs(np.fft.rfft(windows * np.hanning(256), axis=1))
    bands = np.log1p(10 * mag)
    flux = np.maximum(0, np.diff(bands, axis=0, prepend=bands[:1])).mean(axis=1)
    rms = np.sqrt(np.mean(windows**2, axis=1))
    return flux, rms


def measure_bars(path, score, clock):
    flux, rms = envelope(path)
    values = []
    for bar in score["bars"]:
        ticks = range(bar["start_tick"], bar["start_tick"] + bar["duration_ticks"] + 1, GRID)
        times = [min(len(flux) - 1, max(0, round(clock(score, t) * 100))) for t in ticks]
        strengths = []
        for a, b in zip(times, times[1:]):
            strengths.append(float(np.max(flux[max(0, a - 2) : max(a + 1, b - 2)])))
        peak = max(strengths, default=0)
        levels = rms[times[0] : max(times[0] + 1, times[-1])]
        values.append(
            dict(
                attacks=[round(9 * v / max(0.002, peak)) for v in strengths],
                rms_db=round(float(20 * np.log10(max(1e-6, np.sqrt(np.mean(levels**2))))), 1),
            )
        )
    with sf.SoundFile(path) as stream:
        for bar, row in zip(score["bars"], values, strict=True):
            a, b = [max(0, min(len(stream), round(clock(score, t) * stream.samplerate)))
                    for t in (bar["start_tick"], bar["start_tick"] + bar["duration_ticks"])]
            stream.seek(a)
            samples = stream.read(b-a, always_2d=True, dtype="float32")
            row["pcm_digest"] = pcm_hash(samples.tobytes()).hexdigest()
    return values


def main(root_name, reading="phrase-readback"):
    store = Store(root_name)
    if reading not in ("phrase-readback", "phrase-alternative", "phrase-review", "phrase-final", "phrase-selected", "phrase-passages"):
        raise ValueError("Unknown rehearsal reading")
    dest = store.path("work/" + reading)
    score = read_json(dest / "score.json")
    cfg = store.read("config.json")
    rc = cfg["render"]
    for name in ("audio", "scores", "midi", "logs"):
        (dest / name).mkdir(exist_ok=True)
    views = recording_paths(store, cfg["analysis"])
    original = store.path("work/input.wav")
    reference = {"original": original}
    for layer in ("piano", "vocals", "bass", "drums"):
        if layer in views:
            reference[layer] = views[layer]
    source_ids = {name: sha256(path) for name, path in reference.items()}
    signature = digest(
        [
            score,
            rc["audio_backend"],
            rc["sample_rate"],
            sha256(rc["soundfont"]) if rc["soundfont"] else None,
            source_ids,
            sha256(__file__),
            sha256(Path(__file__).with_name("render.py")),
            *([sha256(Path(__file__).with_name("ensemble_expression.py"))] if score.get("expression") else []),
            sha256(Path(__file__).with_name("samples.py")),
        ]
    )
    cache = dest / "measured.json"
    if cache.is_file() and (dest / "audio/Full_Mix.wav").is_file():
        previous = read_json(cache)
        if previous.get("signature") == signature and previous["rehearsal_mix"] == sha256(
            dest / "audio/Full_Mix.wav"
        ):
            return
    if rc["audio_backend"] == "samples":
        from .samples import SampleBank, SR

        bank = SampleBank(Path(rc["soundfont"]))
        frames = round((score["playback_timing"]["anchors"][-1]["seconds"] + 2.5) * SR)
        mix = np.zeros((frames, 2), np.float32)
        for part in PARTS:
            track = sample_stem(score, part, bank, 0, frames, SR)
            mix += track * MIX_GAINS[part]
            sf.write(dest / "audio" / (part + ".wav"), track, SR, subtype="FLOAT")
        mix *= 0.91 / max(0.00001, float(np.max(abs(mix))))
        sf.write(dest / "audio/Full_Mix.wav", mix, SR, subtype="PCM_16")
    else:
        for name, parts in [("Full_Score", PARTS), *((p, [p]) for p in PARTS)]:
            musicxml(score, dest / "scores" / (name + ".musicxml"), parts)
            midi(score, dest / "midi" / (name + ".mid"), parts)
        render_audio(score, dest, dict(cfg, render=dict(rc, mp3=False)))
    readings = {name: measure_bars(path, score, tick_to_seconds) for name, path in reference.items()}
    for name in ("Full_Mix", *PARTS):
        readings[name] = measure_bars(dest / "audio" / (name + ".wav"), score, playback_seconds)
    write_json(
        cache,
        dict(
            signature=signature,
            score=digest(score),
            sources=source_ids,
            rehearsal_mix=sha256(dest / "audio/Full_Mix.wav"),
            staff_renders={p: sha256(dest / "audio" / (p + ".wav")) for p in PARTS},
            measured=readings,
        ),
    )


if __name__ == "__main__":
    main(*sys.argv[1:])
