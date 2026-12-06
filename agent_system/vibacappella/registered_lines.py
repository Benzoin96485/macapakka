"""Follow an inner instrumental voice in its original octave across bars of sustained bass."""

from itertools import groupby
from statistics import median

from .harmonic_reading import parse
from .music import GRID, NAMES, tick_to_seconds
from .storage import sha256

FIRST_PITCH = 41
LAST_PITCH = 86
DEGREE_QUALITY = {2: "sus2", 3: "m", 4: "", 5: "sus4"}


def measure_registers(e, paths, mix):
    """Measure absolute fundamentals before octave folding in independent instrumental views."""
    import numpy as np
    from .melody_features import RATE, waveform

    views = {s: paths[s] for s in ("other", "guitar", "piano", "accompaniment") if s in paths}
    if "accompaniment" not in views:
        views["mix"] = mix
    result = [{} for _ in e["bars"]]
    pitches = np.arange(FIRST_PITCH, LAST_PITCH + 1)
    hz = 440 * 2 ** ((pitches - 69) / 12)
    bins = np.fft.rfftfreq(16384, 1 / RATE)
    shape = np.hanning(2048)[:, None]
    unique_waveforms = set()
    for name, path in views.items():
        signature = sha256(path)
        if signature in unique_waveforms:
            continue
        unique_waveforms.add(signature)
        for i in range(0, len(result), 12):
            bars = e["bars"][i : i + 12]
            a = tick_to_seconds(e, bars[0]["start_tick"])
            z = tick_to_seconds(e, bars[-1]["start_tick"] + bars[-1]["duration_ticks"])
            pcm = waveform(path, a, z + 0.16)
            for j, bar in enumerate(bars, i):
                frames = []
                for t in range(bar["start_tick"], bar["start_tick"] + bar["duration_ticks"], GRID):
                    pos = max(0, round((tick_to_seconds(e, t) - a + 0.01) * RATE))
                    y = pcm[pos : pos + len(shape)]
                    if len(y) < len(shape):
                        y = np.pad(y, ((0, len(shape) - len(y)), (0, 0)))
                    mag = np.abs(np.fft.rfft(y * shape, n=16384, axis=0)).mean(axis=1)
                    amp = np.interp(hz, bins, mag)
                    fund = amp.copy()
                    for off, w in ((12, 0.55), (19, 0.3), (24, 0.18)):
                        fund[off:] -= w * amp[:-off]
                    frames.append(np.maximum(0.05 * amp, fund))
                # Keep bar and beat medians in absolute units, including silence in weak separations.
                beat = max(1, round(16 / bar["denominator"]))
                result[j][name] = [
                    np.round(np.median(f, axis=0), 3).tolist()
                    for f in [frames, *[frames[k : k + beat] for k in range(0, len(frames), beat)]]
                ]
    return result


def observed_degree(bands, name, pitches):
    """Find a distinctive pitch in this register sustained and supported in two source views."""
    levels = bands[name][0]
    ranking = sorted(pitches, key=lambda n: levels[n - FIRST_PITCH], reverse=True)
    p, runner = ranking[:2]
    amp = levels[p - FIRST_PITCH]
    contrast = 1 - levels[runner - FIRST_PITCH] / max(0.001, amp)
    support = max(
        (
            x[0][p - FIRST_PITCH] / max(0.36, max(x[0][n - FIRST_PITCH] for n in pitches))
            for k, x in bands.items()
            if k != name
        ),
        default=0,
    )

    def holds(beats):
        return sum(
            f[p - FIRST_PITCH] >= 0.82 * max(0.24, max(f[n - FIRST_PITCH] for n in pitches)) for f in beats
        ) * 2 >= len(beats)

    if amp >= 0.16 and contrast >= 0.18 and support >= 0.48 and any(holds(x[1:]) for x in bands.values()):
        return p, contrast, support, amp / max(0.36, max(levels))
    return None


def lines_over_pedals(e, rows):
    """Require steady bass, a distinctive moving register, and corroboration in another audio view."""
    if "registers" not in e["score_material"]:
        return []
    roots = []
    for row, frames in zip(rows, e["score_material"]["frames"], strict=True):
        chord_set = [parse(c["symbol"]) for c in row["chords"]]
        root = chord_set[0][0]
        plausible = all(r == root and b == r and q in DEGREE_QUALITY.values() for r, q, b in chord_set)
        low = sum(max(f[0][root] / max(1, max(f[0])), f[3][root] / max(1, max(f[3]))) >= 0.72 for f in frames)
        roots.append(root if plausible and low * 2 >= len(frames) else None)
    candidates = []
    views = e["score_material"]["registers"]
    for root, indices in groupby(range(len(rows)), key=roots.__getitem__):
        region = list(indices)
        if root is None or len(region) < 3:
            continue
        for base in range(48 + (root - 48) % 12, 80, 12):
            pitches = [base + degree for degree in DEGREE_QUALITY]
            for name in views[region[0]]:
                track = []

                def retain():
                    if len(track) < 3 or len({r[1] for r in track}) < 3:
                        return
                    margins = [r[2] for r in track]
                    if median(margins) < 0.45:
                        return
                    notes = [r[1] for r in track]
                    candidates.append(
                        dict(
                            first=track[0][0] + 1,
                            last=track[-1][0] + 1,
                            root=root,
                            register_source=name,
                            notes=notes,
                            qualities=[DEGREE_QUALITY[p - base] for p in notes],
                            minimum_margin=round(min(margins), 3),
                            minimum_corroboration=round(min(r[3] for r in track), 3),
                            relative_level=round(median(r[4] for r in track), 3),
                        )
                    )

                for i in region:
                    observation = observed_degree(views[i], name, pitches)
                    if observation:
                        track.append((i, *observation))
                    else:
                        retain()
                        track = []
                retain()
    accepted = []
    occupied = set()
    for line in sorted(
        candidates,
        key=lambda r: (
            r["last"] - r["first"],
            r["minimum_margin"] + 0.2 * r["minimum_corroboration"] + 0.4 * r["relative_level"],
        ),
        reverse=True,
    ):
        indices = range(line["first"], line["last"] + 1)
        if not occupied.intersection(indices):
            line.pop("relative_level")
            accepted.append(line)
            occupied.update(indices)
    return sorted(accepted, key=lambda r: r["first"])


def apply_pedals(rows, lines):
    """A stable recorded inner voice determines the simple quality for that span of the pedal."""
    for line in lines:
        for i, q in enumerate(line["qualities"], line["first"] - 1):
            rows[i]["chords"] = [dict(at=0, symbol=NAMES[line["root"]] + q)]


def audit_lines(score, e, first, last):
    """Check the detected fundamentals, printed chord and the duration actually sung on the assigned staff."""
    errors = []
    checked = 0
    views = e["score_material"].get("registers", [])
    sections = e["performance_sections"]
    for line in score.get("pedal_lines", []):
        left, right = line["first"], line["last"]
        if right < first or last < left:
            continue
        name, root = line["register_source"], line["root"]
        covering = [s for s in sections if s["bars"][0] <= right and left <= s["bars"][1]]
        singer = None
        if covering and all(s["role"] != "instrumental" for s in covering):
            singer = score["section_directions"][str(covering[0]["bars"][0])]["inner"]
        if not 1 <= left <= right <= len(views) or len(line["notes"]) != right - left + 1:
            errors.append(dict(code="invalid_register_source_span", bar=left))
            continue
        for i in range(max(left, first), min(right, last) + 1):
            pitch = line["notes"][i - left]
            degree = (pitch - root) % 12
            base = pitch - degree
            pitches = [base + d for d in DEGREE_QUALITY]
            bands = views[i - 1]
            obs = None
            if (
                name in bands
                and degree in DEGREE_QUALITY
                and min(pitches) >= FIRST_PITCH
                and max(pitches) <= LAST_PITCH
            ):
                obs = observed_degree(bands, name, pitches)
            if not obs or obs[0] != pitch:
                errors.append(dict(code="unconfirmed_register_line", bar=i, pitch=pitch))
                continue
            checked += 1
            bar = score["bars"][i - 1]
            a, z = bar["start_tick"], bar["start_tick"] + bar["duration_ticks"]
            symbols = {
                h["candidates"][h["selected"]]["symbol"]
                for h in score["harmonies"]
                if h["start_tick"] < z and a < h["end_tick"]
            }
            if {parse(s) for s in symbols} != {(root, DEGREE_QUALITY[degree], root)}:
                errors.append(dict(code="changed_pedal_harmony", bar=i))
            if singer:
                held = sum(
                    n["duration"]
                    for n in score["score"][singer][i - 1]
                    if n["pitch"] is not None and n["pitch"] % 12 == pitch % 12
                )
                if held * 2 < bar["duration_ticks"]:
                    errors.append(dict(code="missing_sung_register_line", bar=i, part=singer, pitch=pitch))
    return dict(confirmed_bars=checked, errors=errors)
