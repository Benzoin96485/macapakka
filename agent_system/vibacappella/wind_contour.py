"""Read a wind line that different separators place on opposite sides of the vocal stem."""

import numpy as np
from scipy.ndimage import median_filter

from .melody_features import HOP, RATE, normalized, spectral_peaks, waveform
from .music import GRID, seconds_to_tick


def wind_ridge(energy, confidence, pitches):
    """Trace on audio frames before choosing a notated division. Silence has its own state."""
    levels = np.max(energy, axis=1)
    scale = max(1e-6, np.quantile(levels, 0.82))
    local = np.maximum(0.07 * scale, median_filter(levels, size=71, mode="nearest"))
    gate = np.clip(levels / (0.16 * scale), 0, 1) * np.clip(
        levels / (0.46 * local), 0, 1
    )
    gate *= np.clip(confidence / 0.16, 0, 1)
    strength = normalized(energy)
    emission = np.column_stack(
        [1.25 * (1 - gate), (1.6 * strength - 0.65) * gate[:, None]]
    )
    distance = abs(pitches[:, None] - pitches[None, :])
    cost = np.full((len(pitches) + 1, len(pitches) + 1), 1.15)
    cost[1:, 1:] = 1.45 + 0.12 * np.minimum(distance, 14)
    np.fill_diagonal(cost, 0.0)
    prev = emission[0]
    links = []
    ix = np.arange(len(prev))
    for frame in emission[1:]:
        v = prev[:, None] - cost
        best = v.argmax(axis=0)
        links.append(best)
        prev = frame + v[best, ix]
    path = [int(prev.argmax())]
    for link in reversed(links):
        path.append(link[path[-1]])
    return np.r_[-1, pitches][path[::-1]]


def paired_wind(paths, region, timing, bars):
    """A timbre-labelled region is required independently of this pitch measurement.

    Partial energy must occur in an instrumental mix and in the alternate separator's
    vocal output, but be suppressed in the main vocal stem. Weak leakage is ineligible.
    """
    if not all(key in paths for key in ("vocals_alt", "vocals", "accompaniment")):
        return None
    lo, hi, identity = region
    start = max(0.0, lo - 0.16)
    pitches = np.arange(59, 101)

    def partials(name):
        wave = waveform(paths[name], start, hi + 0.16)
        return spectral_peaks(wave.mean(axis=1), pitches)

    second, voice, accompaniment = map(
        partials, ("vocals_alt", "vocals", "accompaniment")
    )
    n = min(map(len, (second, voice, accompaniment)))
    second, voice, accompaniment = second[:n], voice[:n], accompaniment[:n]
    floor = max(1e-6, 0.012 * np.quantile(accompaniment[:, 0].max(axis=1), 0.85))
    shared = (
        np.sqrt(second * accompaniment)
        * np.clip((second - 0.9 * voice) / (second + floor), 0, 1) ** 1.5
    )
    fundamental = shared[:, 0]
    partial_support = np.minimum(fundamental, shared[:, 1] + 0.55 * shared[:, 2])
    subharmonic = np.maximum(shared[:, 4], shared[:, 5])
    energy = (fundamental + 0.30 * partial_support) * np.clip(
        (fundamental + floor) / (0.8 * subharmonic + floor), 0.24, 1
    )
    dominance = energy.max(axis=1) / (accompaniment[:, 0].max(axis=1) + floor)
    coverage = float(np.mean(dominance > 0.18))
    if coverage < 0.30 or np.quantile(dominance, 0.75) < 0.26:
        return None
    return timed_wind(
        energy,
        dominance,
        pitches,
        region,
        start,
        timing,
        bars,
        coverage,
        ["vocals_alt", "accompaniment", "vocals"],
        "paired wind ridge",
    )


def separated_wind(mix, estimate, region, timing, bars):
    """Measure a flute-specific estimate and require support in the unseparated recording."""
    lo, hi, _ = region
    start = max(0.0, lo - 0.16)
    pitches = np.arange(59, 101)

    def partials(path):
        return spectral_peaks(waveform(path, start, hi + 0.16).mean(axis=1), pitches)

    flute = partials(estimate)
    original = partials(mix)
    n = min(len(flute), len(original))
    flute, original = flute[:n], original[:n]
    floor = max(1e-5, 0.012 * np.quantile(original[:, 0].max(axis=1), 0.85))
    fund = np.minimum(flute[:, 0], 1.35 * original[:, 0])
    harmonics = np.minimum(fund, flute[:, 1] + 0.4 * flute[:, 2])
    lower = np.maximum(flute[:, 4], flute[:, 5])
    energy = (fund + 0.22 * harmonics) * np.clip(
        (fund + floor) / (0.70 * lower + floor), 0.15, 1
    )
    dominance = energy.max(axis=1) / (original[:, 0].max(axis=1) + floor)
    coverage = float(np.mean(dominance > 0.055))
    if coverage < 0.04:
        return [], dict(coverage=round(coverage, 3), notes=0)
    # A quiet but isolated flute can be a small part of the full mix.
    return timed_wind(
        energy,
        2.5 * dominance,
        pitches,
        region,
        start,
        timing,
        bars,
        coverage,
        ["flute_estimate", "mix"],
        "flute-specific separation",
    )


def compare_sources(reference, alternate, voices, region):
    """Compare concurrent pitches and independently measured vocal activity on the same clock."""
    lo, hi, _ = region
    grid = np.arange(lo, hi, 0.025)

    def track(notes):
        out = np.full(len(grid), -1)
        for note in notes:
            if note["end"] > lo and note["start"] < hi:
                out[(grid >= note["start"]) & (grid < note["end"])] = note["pitch"]
        return out

    left, right = track(reference), track(alternate)
    both = (left >= 0) & (right >= 0)
    return dict(
        voiced_overlap=round(float(both.sum() / max(1, (right >= 0).sum())), 3),
        pitch_agreement=round(float(np.mean(left[both] == right[both])), 3)
        if both.any()
        else 0.0,
        vocal_occupancy=round(float(np.mean(track(voices) >= 0)), 3)
        if len(grid)
        else 0.0,
    )


def corroborates_wind(residual, paired):
    """A second vocal separator can copy piano or another singer even in a flute passage."""
    if not residual or not paired:
        return False
    lo = min(residual[0]["start"], paired[0]["start"])
    hi = max(residual[-1]["end"], paired[-1]["end"])
    grid = np.arange(lo, hi, 0.025)

    def pitch_track(notes):
        values = np.full(len(grid), -1)
        for note in notes:
            values[(grid >= note["start"]) & (grid < note["end"])] = note["pitch"]
        return values

    left, right = map(pitch_track, (residual, paired))
    both = (left >= 0) & (right >= 0)
    return (
        len(paired) <= 1.5 * len(residual)
        and both.sum() >= 0.35 * (left >= 0).sum()
        and both.any()
        and np.mean(left[both] % 12 == right[both] % 12) >= 0.6
    )


def timed_wind(
    energy, dominance, pitches, region, start, timing, bars, coverage, views, basis
):
    lo, hi, identity = region
    n = len(energy)
    line = wind_ridge(energy, dominance, pitches)
    edges = np.r_[0, np.flatnonzero(np.diff(line)) + 1, n]
    notes = []
    clock = {"timing": timing, "bars": bars}
    for a, b in zip(edges, edges[1:]):
        pitch = int(line[a])
        t, z = start + a * HOP / RATE, start + b * HOP / RATE
        if pitch < 0 or z <= lo or t >= hi or b - a < 5:
            continue
        t, z = max(t, lo), min(z, hi)
        if z - t < 0.045:
            continue
        scores = normalized(energy[a:b]).mean(axis=0)
        col = pitch - pitches[0]
        own = scores[col]
        scores[col] = -1
        rival = int(scores.argmax())
        margin = float(own - scores[rival])
        tick = round(seconds_to_tick(clock, t) / GRID) * GRID
        end = max(tick + GRID, round(seconds_to_tick(clock, z) / GRID) * GRID)
        notes.append(
            dict(
                id=f"wind-contour:{round(t * 1000)}:{pitch}",
                source="flute",
                role="flute",
                instrument="flute",
                estimator="recording_melody",
                pitch=pitch,
                start=t,
                end=z,
                confidence=round(float(np.clip(0.58 + 0.40 * margin, 0.25, 0.96)), 3),
                instrument_confidence=identity,
                notation_tick=tick,
                notation_end=end,
                pitch_margin=round(margin, 3),
                alternative_pitch=int(pitches[rival]),
                observed_start=round(t, 4),
                onset_basis=basis,
                acoustic_views=views,
                uncertainties=["competing_pitch"] if margin < 0.12 else [],
            )
        )
    return notes, dict(
        coverage=round(coverage, 3),
        notes=len(notes),
        mean_margin=round(float(np.mean([n["pitch_margin"] for n in notes])), 3)
        if notes
        else None,
    )
