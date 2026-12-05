"""Locate transients in the original mixture and rank newly energetic pitches without MIDI input."""

import sys
from bisect import bisect_right
from math import gcd
from pathlib import Path

from .music import tick_to_seconds
from .storage import Store, command, digest, sha256, worker_env

VERSION = 2
RATE = 22050
HOP = 220
PITCH_RANGE = (45, 90)
VIEW = "mix/attacks"


def probe(samples, rate, pitch_range=PITCH_RANGE):
    import numpy as np
    from scipy.ndimage import median_filter
    from scipy.signal import find_peaks, resample_poly

    data = np.asarray(samples, dtype=np.float32)
    if data.ndim == 1:
        data = data[:, None]
    if rate != RATE:
        factor = gcd(rate, RATE)
        data = resample_poly(data, RATE // factor, rate // factor, axis=0)
    if len(data) < 1024:
        return []
    # Average channel magnitudes. Out-of-phase stereo notes survive this operation.
    padded = np.pad(data, ((512, 512), (0, 0)))
    frames = np.lib.stride_tricks.sliding_window_view(padded, 1024, axis=0)[::HOP]
    specs = np.abs(np.fft.rfft(frames * np.hanning(1024), axis=-1)).mean(axis=1)
    logged = np.log1p(10 * specs)
    flux = np.maximum(0, np.diff(logged, axis=0, prepend=logged[:1])).mean(axis=1)
    novelty = np.maximum(0, flux - median_filter(flux, size=17, mode="nearest"))
    peaks, _ = find_peaks(novelty, distance=6, prominence=max(0.007, float(np.median(flux)) * 0.5))
    pitches = np.arange(pitch_range[0], pitch_range[1] + 1)
    frequencies = 440 * 2 ** ((pitches - 69) / 12)
    frame_length = round(0.080 * RATE)
    win = np.hanning(frame_length)[:, None]
    fft_size = 8192
    bins = np.fft.rfftfreq(fft_size, 1 / RATE)

    def spectrum(at):
        first = round(at * RATE)
        block = np.zeros((frame_length, data.shape[1]), dtype=data.dtype)
        lo = max(0, first)
        hi = min(len(data), first + frame_length)
        if hi > lo:
            block[lo - first : hi - first] = data[lo:hi]
        return np.abs(np.fft.rfft(block * win, n=fft_size, axis=0)).mean(axis=1)

    results = []
    for i in peaks:
        at = i * HOP / RATE
        if at < 0.08 or at + 0.08 > len(data) / RATE:
            continue
        before, after = spectrum(at - 0.083), spectrum(at + 0.008)
        if np.linalg.norm(after) < 0.25 * np.linalg.norm(before):
            results.append(
                dict(
                    seconds=round(at, 5),
                    flux=round(float(novelty[i]), 5),
                    status="decaying_energy",
                    candidates=[],
                )
            )
            continue
        change = np.maximum(0, after - before)
        salience = sum(
            w * np.interp(frequencies * h, bins, change) for h, w in ((1, 0.78), (2, 0.16), (3, 0.06))
        )
        sounding = sum(w*np.interp(frequencies*h,bins,after) for h,w in ((1,.78),(2,.16),(3,.06)))
        # Local maxima avoid listing three adjacent bins of one broad spectral peak.
        maxima, _ = find_peaks(np.pad(salience, (1, 1), constant_values=-1))
        ranked = sorted(maxima - 1, key=lambda j: -salience[j])[:4]
        candidates = [
            {"pitch": int(pitches[j]), "relative_energy": round(float(salience[j] / salience.max()), 3),
             "sounding_fraction": round(float(sounding[j]/max(1e-7,sounding.max())),3),
             "attack_fraction": round(float(salience[j]/max(1e-7,sounding[j])),3)}
            for j in ranked
            if salience[j] > 0.01 and salience[j] >= 0.12 * salience.max()
        ]
        results.append(
            dict(
                seconds=round(at, 5),
                flux=round(float(novelty[i]), 5),
                status="pitch_alternatives" if candidates else "weak_pitch_evidence",
                candidates=candidates,
            )
        )
    return results


def bar_context(times, seconds):
    bar = bisect_right(times, seconds)
    # The 46 ms onset window straddles attacks very close to a barline.
    # Keep the raw recording time and make the observation discoverable on either side.
    adjacent = None
    if bar > 1 and seconds - times[bar - 1] <= 0.03:
        adjacent = bar - 1
    elif bar < len(times) - 1 and times[bar] - seconds <= 0.03:
        adjacent = bar + 1
    return dict(bar=bar, adjacent_bar=adjacent)


def analyze(store, recording):
    import soundfile as sf

    evidence = store.read("evidence.json")
    if sha256(recording) != evidence["audio_sha256"]:
        raise ValueError("The recording does not match the analyzed input")
    bars = evidence["bars"]
    times = [tick_to_seconds(evidence, b["start_tick"]) for b in bars]
    times.append(tick_to_seconds(evidence, bars[-1]["start_tick"] + bars[-1]["duration_ticks"]))
    rows = []
    with sf.SoundFile(recording) as audio:
        rate = audio.samplerate
        if times[-1] > len(audio) / rate + 0.1:
            raise ValueError("The score timeline extends beyond the recording")
        for i in range(0, len(bars), 4):
            a, b = times[i], times[min(i + 4, len(bars))]
            # Fixed global frame lattice and sufficient filtering context on both sides of each cut.
            tick = max(0, int((a - 0.55) * RATE / HOP))
            start = round(tick * HOP / RATE * rate)
            origin = start / rate
            audio.seek(start)
            block = audio.read(
                max(0, min(len(audio), round((b + 0.55) * rate)) - start), dtype="float32", always_2d=True
            )
            for observation in probe(block, rate):
                seconds = origin + observation["seconds"]
                if a <= seconds < b:
                    rows.append(dict(observation, seconds=round(seconds, 5), **bar_context(times, seconds)))
    result = dict(
        version=VERSION,
        source_sha256=evidence["audio_sha256"],
        evidence_digest=digest(evidence),
        method="mixture spectral flux and post-minus-pre attack energy across three harmonics",
        midi_pitch_range=list(PITCH_RANGE),
        barline_context_seconds=0.03,
        instrument_attribution=None,
        human_listening_verified=False,
        observations=rows,
    )
    store.write("work/mixture-attacks.json", result)


def prepare_attacks(store, recording):
    cfg = store.read("config.json")["analysis"]
    command(
        [
            cfg["python"],
            "-m",
            "vibacappella.acoustic_attacks",
            str(store.root),
            str(Path(recording).resolve()),
        ],
        store.path("logs/mixture-attacks.log"),
        cfg["timeout_seconds"],
        worker_env(),
    )
    return store.path("work/mixture-attacks.json")


def observations_for(store, evidence):
    if not store.path("work/mixture-attacks.json").is_file():
        return None
    result = store.read("work/mixture-attacks.json")
    if (
        result.get("source_sha256") != evidence["audio_sha256"]
        or result.get("evidence_digest") != digest(evidence)
        or result.get("version") != VERSION
    ):
        raise ValueError(
            "Mixture observations belong to another recording, evidence revision or analysis version"
        )
    return result


if __name__ == "__main__":
    analyze(Store(sys.argv[1]), Path(sys.argv[2]))
