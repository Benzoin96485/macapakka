"""Spectral observations for the EYKM transcription repair, in recording seconds."""

from math import gcd
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.fft import rfft
from scipy.signal import resample_poly

SYSTEM = Path(__file__).resolve().parents[2]
PARENT = SYSTEM / "runs/eykm-prime-glm54-from-audio-01"
RUN = SYSTEM / "runs/eykm-prime-glm54-retracked-02"
WORK = RUN / "work"
OUTPUT = SYSTEM.parent / "outputs/EYKM_Prime_GLM54_Retracked"
STEMS = PARENT / "work/stems"
RECORDING = PARENT / "input/source.flac"
SR = 22050


def mono(path, rate):
    y, sr = sf.read(path, dtype="float32", always_2d=True)
    divisor = gcd(sr, rate)
    return resample_poly(y.mean(axis=1), rate // divisor, sr // divisor).astype("float32")


def spectra(y, nfft, length, hop):
    framed = np.lib.stride_tricks.sliding_window_view(np.pad(y, (length // 2, length // 2)), length)[::hop]
    win = np.hanning(length)
    return np.concatenate(
        [
            np.abs(rfft(frame * win, nfft)).astype("float32")
            for frame in np.array_split(framed, max(1, len(framed) // 250))
        ]
    )


def partials(y, rate, hop):
    nfft = 8192
    spec = spectra(y, nfft, 1536, hop)
    pitches = np.arange(32, 101)
    hz = 440 * 2 ** ((pitches - 69) / 12)
    harmonics = []
    for number in (1, 2, 3, 4):
        peaks = []
        for center in hz * number:
            lo = max(0, round(center * 0.992 * nfft / rate) - 1)
            hi = min(spec.shape[1], round(center * 1.008 * nfft / rate) + 2)
            peaks.append(spec[:, lo:hi].max(axis=1) if center < rate / 2 - 3 else np.zeros(len(spec)))
        harmonics.append(np.stack(peaks, axis=1))
    return np.array(harmonics).astype("float32"), pitches


def prepare():
    import librosa

    WORK.mkdir(parents=True, exist_ok=True)
    drum = WORK / "drum-features.npz"
    if not drum.is_file():
        y = mono(STEMS / "drums.wav", 11025)
        fft = spectra(y, 1024, 768, 110)
        hz = np.fft.rfftfreq(1024, 1 / 11025)
        bands = []
        for a, b in [(30, 110), (110, 300), (550, 2400), (3200, 5400)]:
            spec = fft[:, (hz >= a) & (hz <= b)]
            bands.append(np.maximum(0, np.diff(np.log1p(spec * 20), axis=0, prepend=0)).mean(axis=1))
        np.savez_compressed(drum, t=np.arange(len(fft)) * 110 / 11025, bands=np.array(bands))
    extra = WORK / "chord-views.npz"
    if not extra.is_file():
        arrays = {}
        for stem in ("piano", "guitar", "other"):
            y = mono(STEMS / (stem + ".wav"), 11025)
            cqt = np.abs(librosa.cqt(y, sr=11025, fmin=librosa.midi_to_hz(24), n_bins=80, hop_length=256))
            arrays[stem] = cqt.astype("float32")
        np.savez_compressed(extra, **arrays)


if __name__ == "__main__":
    prepare()
