"""Time-resolved acoustic evidence for a single sung or woodwind line."""

from math import gcd

import numpy as np
from scipy.fft import rfft
from scipy.ndimage import median_filter
from scipy.signal import resample_poly
import soundfile as sf

RATE = 16000
HOP = 160
WINDOW = 1024
FFT = 4096


def waveform(path, start, end):
    with sf.SoundFile(path) as source:
        origin = max(0, min(len(source), round(start * source.samplerate)))
        source.seek(origin)
        y = source.read(max(0, round(end * source.samplerate) - origin), dtype="float32", always_2d=True)
        rate = source.samplerate
    if not len(y):
        return np.zeros((1, source.channels), dtype="float32")
    divisor = gcd(RATE, rate)
    return resample_poly(y, RATE // divisor, rate // divisor, axis=0).astype("float32")


def spectral_peaks(y, pitches):
    """Energy at pitch-centred peaks, with separate harmonics and a subsample detuning tolerance."""
    base = 440 * 2.0 ** ((pitches - 69.0) / 12)
    frequencies = np.vstack([base, 2 * base, 3 * base, 4 * base, base / 2, base / 3])
    bins = frequencies[:, :, None] * np.exp2(np.arange(-0.32, 0.33, 0.16) / 12) * (FFT / RATE)
    bins = np.clip(bins, 0, FFT // 2 - 1.01)
    index = bins.astype(int)
    frac = (bins - index).astype("float32")
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(y, (WINDOW // 2,) * 2), WINDOW)[::HOP]
    taper = np.hanning(WINDOW).astype("float32")
    out = np.empty((len(windows), *frequencies.shape), dtype="float32")
    for a in range(0, len(out), 240):
        batch = windows[a : a + 240]
        spec = np.abs(rfft(batch * taper, FFT))
        peaks = (spec[:, index] * (1 - frac) + spec[:, index + 1] * frac).max(axis=-1)
        out[a : a + len(batch)] = peaks * (frequencies < RATE / 2 - 30)
    return out


def normalized(values):
    return values / np.maximum(1.0e-7, values.max(axis=-1, keepdims=True))


def voice_features(stem, a, b, pitches):
    import librosa

    y = waveform(stem, a, b).mean(axis=1)
    partials = spectral_peaks(y, pitches)
    fundamental, octave, twelfth = partials[:, 0], partials[:, 1], partials[:, 2]
    spectrum = 0.43 * normalized(fundamental) + 0.36 * normalized(octave) + 0.21 * normalized(twelfth)
    # The f0 estimate and overtones have complementary failure modes under backing vocals.
    f0 = librosa.yin(
        y,
        sr=RATE,
        frame_length=WINDOW,
        hop_length=HOP,
        fmin=77.0,
        fmax=min(1400.0, 440 * 2 ** ((pitches[-1] + 0.5 - 69) / 12)),
    )
    f0 = 69 + 12 * np.log2(np.maximum(f0[: len(spectrum)], 1.0) / 440)
    rms = librosa.feature.rms(y=y, frame_length=WINDOW, hop_length=HOP)[0][: len(spectrum)]
    # A vibrato cycle shouldn't turn into two repeated attacks.
    stable = median_filter(f0, size=5, mode="nearest")
    yin = np.exp(-0.5 * ((stable[:, None] - pitches) / 0.65) ** 2)
    votes = 0.52 * yin + 0.48 * spectrum
    return votes, rms, stable


def flute_features(mix, paths, a, b, pitches, isolated):
    if isolated:
        target = waveform(paths["flute"], a, b).mean(axis=1)
        peaks = spectral_peaks(target, pitches)
        fund = peaks[:, 0]
        score = 0.82 * fund + 0.18 * np.minimum(2 * fund, peaks[:, 1] + peaks[:, 2])
        return score, fund

    original = waveform(mix, a, b)
    mid = spectral_peaks(original.mean(axis=1), pitches)
    source = waveform(paths["other"], a, b).mean(axis=1)
    if "guitar" in paths:
        second = waveform(paths["guitar"], a, b).mean(axis=1)
        source[: min(len(source), len(second))] += second[: len(source)]
    target = spectral_peaks(source, pitches)
    size = min(len(mid), len(target))
    mid, target = mid[:size], target[:size]
    fund = np.sqrt(np.maximum(0, mid[:, 0] * target[:, 0]))
    ref = max(1.0e-6, float(np.percentile(fund.max(axis=1), 85)))
    floor = 0.045 * ref
    # Estimate the proportion of each frequency that survived instrument separation.
    share = np.clip((target[:, 0] + floor) / (mid[:, 0] + floor), 0.12, 1.2)
    score = fund * np.sqrt(share)
    if original.shape[1] == 2:
        sides = spectral_peaks((original[:, 0] - original[:, 1]) / 2, pitches)[:size, 0]
        # Reverb tends to be wider than its source. Keep off-centre solos eligible.
        score *= np.clip((mid[:, 0] + floor) / (sides + floor), 0.65, 4.0) ** 0.35
    # A harmonic of the accompaniment can coincide with the flute. Its own fundamental
    # and the overtone series of the candidate supply evidence in opposite directions.
    lower = np.maximum(target[:, 4], target[:, 5])
    score *= np.clip((target[:, 0] + floor) / (0.70 * lower + floor), 0.20, 1.0) ** 0.75
    support = np.sqrt(np.maximum(0, target[:, 1] * mid[:, 1])) + 0.5 * target[:, 2]
    score *= 0.75 + 0.25 * np.clip(support / (fund + floor), 0.0, 1.0)
    return score, fund
