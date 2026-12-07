"""Place pickup notes, beats, downbeats and the last sounding release on one clock."""

import numpy as np
from scipy.signal import find_peaks

from .music import GRID, TPQ


def amplitude_and_attacks(audio, rate):
    import librosa

    hop = max(1, round(rate * 0.01))
    mag = np.abs(librosa.stft(audio, n_fft=1024, hop_length=hop))
    t = np.arange(mag.shape[1]) * hop / rate
    level = np.sqrt(np.mean(mag**2, axis=0))
    change = np.maximum(0, np.diff(np.log1p(10 * mag), axis=1, prepend=np.log1p(10 * mag[:, :1]))).mean(
        axis=0
    )
    peaks = find_peaks(
        change,
        distance=max(1, round(0.055 * rate / hop)),
        prominence=max(0.003, np.percentile(change, 95) * 0.075),
    )[0]
    audible = np.flatnonzero(level > max(1e-6, 0.003 * np.percentile(level, 97)))
    if not len(audible):
        return np.empty(0), np.empty(0), 0.0, len(audio) / rate
    return t[peaks], change[peaks], float(t[audible[0]]), min(len(audio) / rate, float(t[audible[-1]] + 0.03))


def metrical_clock(beats, downbeats, attacks, strength, onset, release, meter):
    """Interpolate within each measured bar. An unpulsed fermata stretches that bar."""
    beats = np.asarray(beats)
    downbeats = np.asarray(downbeats)
    beats = beats[(beats >= onset - 0.04) & (beats < release - 0.03)]
    differences = np.diff(beats)
    regular = differences[(differences >= 0.18) & (differences < 1.65)]
    if len(regular) < 2:
        return None
    period = float(np.median(regular))
    if meter == "auto":
        lengths = np.diff(np.searchsorted(beats, downbeats))
        plausible = lengths[(lengths >= 2) & (lengths <= 7)]
        numerator = int(np.bincount(plausible).argmax()) if len(plausible) else 4
        denominator = 4
    else:
        numerator, denominator = map(int, meter.split("/"))
    if denominator not in (2, 4, 8, 16) or not 1 <= numerator <= 12:
        raise ValueError("Unsupported meter")
    # The detector's pulse represents a dotted quarter in compound metres.
    pulses = numerator // 3 if denominator == 8 and numerator >= 6 and numerator % 3 == 0 else numerator
    bar_ticks = numerator * 4 * TPQ // denominator
    beat_ticks = bar_ticks // pulses
    if beat_ticks % GRID:
        return None

    def align(t):
        near = np.flatnonzero(abs(attacks - t) <= period * 0.16)
        if not len(near):
            return float(t)
        merit = strength[near] / max(0.001, strength[near].max()) - 0.60 * abs(attacks[near] - t) / (
            period * 0.16
        )
        return float(attacks[near[merit.argmax()]])

    candidates = [align(t) for t in downbeats if onset - 0.04 <= t < release - 0.07]
    if not candidates:
        return None
    local_periods = differences[(differences >= period * 0.65) & (differences <= period * 1.6)]
    initial_period = float(np.median(local_periods[: pulses + 1]))
    bars_at = [candidates[0]]
    for point in candidates[1:]:
        span = point - bars_at[-1]
        if span < 0.54 * period * pulses:
            continue
        inside = beats[(beats > bars_at[-1] + period * 0.4) & (beats < point - period * 0.4)]
        count = max(1, round((len(inside) + 1) / pulses))
        if span > 1.55 * period * pulses and count > 1:
            for j in range(1, count):
                k = j * pulses - 1
                if k < len(inside) and bars_at[-1] + period * 0.55 < inside[k] < point - period * 0.55:
                    bars_at.append(align(inside[k]))
        bars_at.append(point)
    # If the model first finds a downbeat in the middle of a piece, retain the earlier bars too.
    while bars_at[0] - onset >= (pulses - 0.2) * initial_period:
        bars_at.insert(0, max(onset, bars_at[0] - pulses * initial_period))
    early = np.flatnonzero((attacks >= onset - 0.04) & (attacks < bars_at[0] - 0.20 * initial_period))
    if len(early):
        strong = early[strength[early] >= max(0.006, np.max(strength[early]) * 0.13)]
        early = strong if len(strong) else early
    first = min(onset, float(attacks[early[0]])) if len(early) else onset
    pickup = min(
        bar_ticks - GRID, max(0, round((bars_at[0] - first) / initial_period * beat_ticks / GRID) * GRID)
    )
    if pickup == 0:
        bars_at[0] = min(bars_at[0], max(0.0, onset)) if bars_at[0] - onset < 0.10 else bars_at[0]
    bars, anchors = [], []

    def add_bar(tick, length, points):
        bars.append(
            dict(
                number=len(bars) + 1,
                start_tick=tick,
                duration_ticks=length,
                numerator=numerator,
                denominator=denominator,
                section="auto",
            )
        )
        anchors.extend(dict(tick=int(k), seconds=float(v)) for k, v in points)

    pos = 0
    if pickup:
        start = max(0.0, min(float(attacks[early[0]]) if len(early) else first, bars_at[0] - 0.03))
        interior = {}
        for j in early:
            frac = (attacks[j] - start) / (bars_at[0] - start)
            k = round(frac * pickup / GRID) * GRID
            if 0 < k < pickup:
                interior[k] = float(attacks[j])
        add_bar(0, pickup, [(0, start), *sorted(interior.items())])
        pos = pickup
    for i, a in enumerate(bars_at):
        b = bars_at[i + 1] if i + 1 < len(bars_at) else release
        if b <= a:
            return None
        within = beats[(beats > a + 0.27 * period) & (beats < b - 0.22 * period)]
        pts = [(pos, a)]
        for j in range(1, pulses):
            ideal = a + (b - a) * j / pulses
            nearby = within[abs(within - ideal) < min(0.43 * period, 0.38 * (b - a) / pulses)]
            candidate = align(nearby[np.argmin(abs(nearby - ideal))]) if len(nearby) else ideal
            if not pts[-1][1] < candidate < b:
                candidate = ideal
            pts.append((pos + j * beat_ticks, candidate))
        add_bar(pos, bar_ticks, pts)
        pos += bar_ticks
    anchors.append(dict(tick=pos, seconds=float(release)))
    return {"anchors": anchors}, bars


def performance_clock(audio, rate, config):
    if config["tempo"] or config["first_downbeat_seconds"]:
        return None
    method = config.get("beat_model", "auto")
    if method == "librosa":
        return None
    try:
        import torch
        from beat_this.inference import Audio2Beats
    except ImportError:
        if method != "auto":
            raise
        return None
    torch.set_num_threads(min(4, torch.get_num_threads()))
    model = "final0" if method == "auto" else method
    try:
        tracker = Audio2Beats(checkpoint_path=model, device="cpu", dbn=False)
    except OSError:
        if method != "auto":
            raise
        return None
    beat, down = tracker(audio, rate)
    times, power, start, end = amplitude_and_attacks(audio, rate)
    clock = metrical_clock(beat, down, times, power, start, end, config["meter"])
    return (
        (
            *clock,
            [
                f"Recording beat/downbeat tracker: {model}; pickup, local tempo and release estimated from audio."
            ],
        )
        if clock
        else None
    )
