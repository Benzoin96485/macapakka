"""Transcribe identified melodic sources on the local recording clock."""

import numpy as np
from scipy.ndimage import gaussian_filter1d

from .melody_features import HOP, RATE, flute_features, normalized, voice_features
from .music import GRID, TPQ


def cells(timing, bars, lo, hi):
    """Return grid edges in source seconds and metrical position relative to each bar."""
    tick = np.concatenate(
        [np.arange(b["start_tick"], b["start_tick"] + b["duration_ticks"], GRID) for b in bars]
    )
    ends = np.r_[tick[1:], bars[-1]["start_tick"] + bars[-1]["duration_ticks"]]
    points = timing["anchors"]
    knots = [p["tick"] for p in points]
    times = [p["seconds"] for p in points]
    a, b = np.interp(tick, knots, times), np.interp(ends, knots, times)
    first = np.array([bar["start_tick"] for bar in bars])
    bar_ix = np.searchsorted(first, tick, side="right") - 1
    # A pickup occupies the end of a full bar. Count weak subdivisions from its notated downbeat.
    lengths = np.array([round(TPQ * 4 * bar["numerator"] / bar["denominator"]) for bar in bars])
    duration = np.array([bar["duration_ticks"] for bar in bars])
    phase = (tick - first[bar_ix] + np.maximum(0, lengths - duration)[bar_ix]) // GRID
    sel = (a >= lo - 0.5 * (b - a)) & (a < hi)
    return tick[sel], ends[sel], a[sel], b[sel], phase[sel]


def path(scores, gate, phase, attack, pitches, vocal):
    """A metrical transition prior competes with the likelihood of a real short note."""
    quiet = (1.0 - gate) * 3.4
    obs = np.column_stack([quiet, 3.9 * scores + 2.4 * gate[:, None] - 2.65])
    states = np.r_[-1, pitches]
    distance = abs(states[:, None] - states[None, :])
    cost = 0.46 + 0.075 * np.minimum(14, distance)
    cost[:, 0] = 0.47
    cost[0, :] = 0.45
    prev = obs[0]
    routes = []
    columns = np.arange(len(states))
    for i in range(1, len(obs)):
        fee = cost.copy()
        weak = phase[i] % 2 == 1
        fee[:, 1:] += (0.74 + (1.58 if vocal else 0.65) * weak) * (1.0 - 0.55 * attack[i])
        if vocal and not weak and attack[i].any():
            fee[:, 1:] *= 0.43
        np.fill_diagonal(fee, 0.0)
        links = prev[:, None] - fee
        best = links.argmax(axis=0)
        routes.append(best)
        prev = obs[i] + links[best, columns]
    line = [int(prev.argmax())]
    for best in reversed(routes):
        line.append(best[line[-1]])
    return states[line[::-1]]


def recurring_evidence(mass, gate, pitches, ticks, phase, bars_in_phrase=2):
    """Vote across transposed, rhythmically similar bar-length contexts on this recording."""
    n = len(ticks)
    out = np.zeros_like(mass)
    weights = np.zeros(n)
    center = pitches[mass.argmax(axis=1)]
    starts = np.flatnonzero(phase == 0)
    for k, a in enumerate(starts[:-bars_in_phrase]):
        span = starts[k + bars_in_phrase] - a
        # Work in eighths for matching. Apply evidence at the original subdivisions.
        offsets = np.arange(0, span, 2)
        if len(offsets) < 6 or len(offsets) > 96:
            continue
        ia = a + offsets
        va = gate[ia] > 0.45
        if va.sum() < 0.55 * len(va) or np.unique(center[ia][va]).size < 3:
            continue
        bb = starts[(starts >= a + span) & (starts + span <= n)]
        if not len(bb):
            continue
        ib = bb[:, None] + offsets
        vb = gate[ib] > 0.45
        valid = va & vb
        denom = valid.sum(axis=1)
        viable = (denom >= 0.55 * len(va)) & (np.mean(va != vb, axis=1) < 0.22)
        for b, ii, mask in zip(bb[viable], ib[viable], valid[viable]):
            diff = center[ii[mask]] - center[ia[mask]]
            shift = int(np.rint(np.median(diff)))
            fit = np.mean(abs(diff - shift) <= 1)
            if abs(shift) > 12 or fit < 0.77 or np.mean(diff == shift) < 0.48:
                continue
            for u, v, tr in [(a, b, -shift), (b, a, shift)]:
                cp = np.roll(mass[v : v + span], tr, axis=1)
                if tr > 0:
                    cp[:, :tr] = 0
                elif tr < 0:
                    cp[:, tr:] = 0
                out[u : u + span] += fit * cp
                weights[u : u + span] += fit
    return np.where(weights[:, None] > 0, out / np.maximum(weights[:, None], 1.0e-9), mass)


def tonal_context(mass, gate, pitches, chart, ticks):
    classes = np.stack([mass[:, pitches % 12 == p].max(axis=1) for p in range(12)], axis=1)
    local = gaussian_filter1d(classes * gate[:, None] ** 2, 22, axis=0)
    chord = np.zeros_like(local)
    if chart:
        ends = [c["end_tick"] for c in chart]
        for i, h in enumerate(np.minimum(len(chart) - 1, np.searchsorted(ends, ticks, side="right"))):
            row = chart[h]
            chord[i, row["candidates"][row.get("selected", 0)]["pcs"]] = 1.0
    context = gaussian_filter1d(0.7 * normalized(local) + 0.3 * chord, 24, axis=0)
    # Estimate a local major/minor collection, allowing chromatic pitches to win on acoustic evidence.
    scales = np.stack(
        [
            np.isin(np.arange(12), (np.array(pattern) + root) % 12)
            for pattern in [(0, 2, 4, 5, 7, 9, 11), (0, 2, 3, 5, 7, 8, 10)]
            for root in range(12)
        ]
    )
    key = scales[np.argmax(context @ scales.T, axis=1)]
    return (0.16 * normalized(local) + 0.14 * chord + 0.20 * key)[:, pitches % 12]


def neighbouring_phrases(mass, gate, phase):
    """Recover a doubtful scale degree from similar surroundings, excluding the note itself."""
    eighths = np.flatnonzero(phase % 2 == 0)
    contour = mass[eighths].argmax(axis=1)
    present = gate[eighths] > 0.47
    result = mass.copy()
    for i in np.flatnonzero(present):
        peers = np.flatnonzero(
            present & (phase[eighths] == phase[eighths[i]]) & (abs(np.arange(len(contour)) - i) >= 8)
        )
        if not len(peers):
            continue
        # A verse may share a beginning or cadence while its other half develops differently.
        best = np.zeros(len(peers))
        shifts = np.zeros(len(peers), dtype=int)
        for offsets in (np.r_[-7:-1, 2:8], np.arange(2, 14), np.arange(-13, -1)):
            sa = i + offsets
            sb = peers[:, None] + offsets
            in_bounds = (sa >= 0) & (sa < len(contour))
            inside = in_bounds & (sb >= 0) & (sb < len(contour))
            sa = sa.clip(0, len(contour) - 1)
            sb = sb.clip(0, len(contour) - 1)
            paired = inside & present[sa] & present[sb]
            count = paired.sum(axis=1)
            eligible = (count >= 7) & (np.sum(inside & (present[sa] != present[sb]), axis=1) <= 2)
            if np.unique(contour[sa][present[sa] & in_bounds]).size < 3 or not eligible.any():
                continue
            ix = np.flatnonzero(eligible)
            d = contour[sb[ix]] - contour[sa]
            shift = np.rint(np.nanmedian(np.where(paired[ix], d, np.nan), axis=1)).astype(int)
            distance = abs(d - shift[:, None])
            fit = (
                (np.exp(-0.55 * distance**2) * paired[ix]).sum(axis=1) / count[ix]
                - 0.012 * (12 - count[ix])
                - 0.025 * (shift != 0)
            )
            improved = (fit > best[ix]) & (abs(shift) <= 12)
            best[ix[improved]] = fit[improved]
            shifts[ix[improved]] = shift[improved]
        matches = np.flatnonzero((best >= 0.78) & (best >= best.max() - 0.11))
        if not len(matches):
            continue
        matches = matches[np.argsort(best[matches])[-4:]]
        votes = np.zeros(mass.shape[1])
        for k in matches:
            peer = mass[eighths[peers[k]]]
            votes += (
                np.interp(np.arange(len(peer)) + shifts[k], np.arange(len(peer)), peer, left=0.0, right=0.0)
                * (best[k] - 0.66) ** 2
            )
        indices = [eighths[i]]
        if indices[0] + 1 < len(phase) and phase[indices[0] + 1] == phase[indices[0]] + 1:
            indices.append(indices[0] + 1)
        blend = min(0.58, 0.24 + 0.55 * (best.max() - 0.78) + 0.065 * len(matches))
        result[indices] = (1 - blend) * mass[indices] + blend * normalized(votes)
    return result


def frame_slice(t, lo, hi):
    start = min(len(t) - 1, np.searchsorted(t, lo))
    return slice(start, max(start + 1, np.searchsorted(t, hi)))


def observed_attacks(notes, times, energy, pitches, candidates):
    """Keep time-domain attack evidence separate from notation and source identity."""
    times_in = np.array([n["start"] for n in candidates])
    pitches_in = np.array([n["pitch"] for n in candidates])
    smooth = gaussian_filter1d(energy, 1.4, axis=0)
    differences = smooth - np.vstack([np.repeat(smooth[:1], 4, axis=0), smooth])[: len(smooth)]
    for index, n in enumerate(notes):
        x, p = n["start"], n["pitch"]
        left = min(0.15, (x - notes[index - 1]["start"]) * 0.46) if index else 0.15
        right = min(0.15, (n["end"] - x) * 0.57)
        region = frame_slice(times, x - left, x + right)
        col = p - pitches[0]
        j = region.start + int(differences[region, col].argmax())
        strength = differences[j, col] / max(1.0e-7, np.max(smooth[region, col]))
        raw = times_in[(abs(pitches_in - p) <= 1) & (times_in >= x - left) & (times_in <= x + right)]
        spectral = max(0.0, times[j] - 0.020)
        if len(raw):
            observed = float(raw[np.argmin(abs(raw - spectral))])
            basis = (
                "detector and envelope" if strength >= 0.16 and abs(observed - spectral) < 0.05 else "detector"
            )
        elif strength >= 0.22:
            observed, basis = float(spectral), "pitch envelope"
        else:
            observed, basis = None, "unresolved"
        n["observed_start"] = None if observed is None else round(observed, 4)
        n["onset_basis"] = basis
        risks = []
        if n["pitch_margin"] < 0.12:
            risks.append("competing_pitch")
        if observed is None:
            risks.append("weak_attack")
        elif abs(observed - x) > min(0.075, 0.30 * (n["end"] - x)):
            risks.append("timing_disagreement")
        n["uncertainties"] = risks
    return notes


def lead_observations(stem, timing, bars, notes, chart, other_attacks=(), alternate=None):
    pitches = np.arange(40, 89)
    end = timing["anchors"][-1]["seconds"]
    ticks, ends, a, b, phase = cells(timing, bars, 0.0, end)
    if not len(ticks):
        return []
    votes, levels, _ = voice_features(stem, 0.0, end, pitches)
    if alternate:
        second, rms2, _ = voice_features(alternate, 0.0, end, pitches)
        size = min(len(votes), len(second))
        reliability = np.clip(rms2[:size] / max(1.0e-6, np.quantile(rms2, 0.90) * 0.13), 0.0, 1.0)
        blend = 0.46 * reliability[:, None]
        votes[:size] = votes[:size] * (1 - blend) + second[:size] * blend
    t = np.arange(len(votes)) * HOP / RATE
    pitches_in = np.array([n["pitch"] for n in notes], dtype=int)
    starts = np.array([n["start"] for n in notes])
    stops = np.array([n["end"] for n in notes])
    # Candidate slices determine voicing, but their rounded semitones are often scoops.
    mass, gates, attacks, repeats, short = [], [], [], [], []
    scale = max(0.00015, float(np.percentile(levels, 91)))
    for x, y in zip(a, b):
        span = y - x
        delay = min(0.065, span * 0.40)
        local = frame_slice(t, x + delay, y + delay)
        w = np.sqrt(np.maximum(levels[local], 0.001 * scale))
        acoustic = np.average(votes[local], weights=w, axis=0)
        overlap = np.maximum(0.0, np.minimum(stops, y + delay) - np.maximum(starts, x + delay))
        inside = (overlap > 0) & (pitches_in >= pitches[0]) & (pitches_in <= pitches[-1])
        detector = np.bincount(pitches_in[inside] - pitches[0], weights=overlap[inside], minlength=len(pitches))
        frac = min(1.0, overlap[inside].sum() / span)
        energy = float(np.percentile(levels[local], 70)) / scale
        gate = 0.68 * frac + 0.32 * np.clip((energy - 0.018) / 0.17, 0, 1)
        if not len(notes):
            gate = np.clip((energy - 0.025) / 0.19, 0, 1) * float(np.max(acoustic))
        if energy < 0.012:
            gate = 0.0
        mass.append(0.76 * normalized(acoustic) + 0.24 * normalized(detector))
        gates.append(gate)
        near = (abs(starts - x - delay * 0.52) < min(0.068, span * 0.48)) & (stops - starts > span * 0.62)
        supported = set(pitches_in[near])
        attack = np.isin(pitches, list(supported)).astype(float)
        early = levels[frame_slice(t, x - min(0.07, span * 0.55), x + delay)]
        dip = early.min() / max(0.00001, np.median(levels[local]))
        attacks.append(attack)
        repeats.append(attack * (dip < 0.62))
        short.append(bool(np.any(near & (stops - starts < span * 1.60))))
    mass, gate, attacks = np.array(mass), np.array(gates), np.array(attacks)
    repeats = np.array(repeats)
    # On a sustained syllable, a glide often reaches the target in the second half
    # of the eighth. Subdivide when a separate, acoustically corroborated short note exists.
    for i in np.flatnonzero(phase % 2 == 1):
        if i == 0 or ticks[i] != ends[i - 1]:
            continue
        u, v = mass[i - 1].argmax(), mass[i].argmax()
        distinct = (
            (short[i - 1] or short[i])
            and attacks[i, v]
            and (abs(v - u) >= 2 or repeats[i, v] and repeats[i - 1, u])
        )
        if distinct:
            continue
        pair = 0.44 * mass[i - 1] + 0.56 * mass[i]
        mass[i - 1 : i + 1] = pair
        gate[i - 1 : i + 1] = gate[i - 1 : i + 1].mean()
        repeats[i] = 0
    rep = recurring_evidence(mass, gate, pitches, ticks, phase)
    tonal = tonal_context(mass, gate, pitches, chart, ticks)
    context = neighbouring_phrases(mass, gate, phase)
    score = 0.76 * context + 0.24 * rep + tonal - 0.25
    line = path(score, gate, phase, attacks, pitches, vocal=True)
    # A singer can enter a syllable on the preceding degree and slide into a stable
    # target. Compare the settled half-beat with its entry and the energy between them.
    for i in np.flatnonzero((phase % 4 == 0) & (gate > 0.62)):
        if i == 0 or i + 3 >= len(line) or not np.all(gate[i : i + 4] > 0.50):
            continue
        u = line[i]
        late = score[i + 2 : i + 4].mean(axis=0)
        target = int(np.argmax(late))
        v = pitches[target]
        if u < 0 or not 2 <= abs(u - v) <= 5 or line[i - 1] != u:
            continue
        first = score[i : i + 2].mean(axis=0)
        initial = (abs(starts - a[i]) < 0.105) & (abs(pitches_in - u) <= 2)
        if (
            not initial.any()
            or first[target] < first.max() - 0.25
            or late[target] < late[u - pitches[0]] + 0.10
        ):
            continue
        mid = a[i + 2]
        gap = levels[frame_slice(t, mid - 0.055, mid + 0.055)]
        around = levels[frame_slice(t, a[i], b[i + 3])]
        if np.min(gap) < 0.27 * np.percentile(around, 65):
            continue
        line[i : i + 4] = v
        repeats[i + 1 : i + 4, target] = 0
    aux = np.array([n["start"] for n in other_attacks])
    aux_pitch = np.array([n["pitch"] for n in other_attacks])
    # GAME and polyphonic note detectors can hear a consonant before a vowel settles.
    # Assign each observed onset once. A pitched syllable can rearticulate a tied-looking
    # contour even without a large dip in broadband energy.
    for on, off, raw_pitch in zip(starts, stops, pitches_in):
        near = np.flatnonzero(abs(a - on) <= np.minimum(0.108, (b - a) * 0.90))
        if not len(near):
            continue
        penalty = (phase[near] % 2) * 0.055
        i = near[np.argmin(abs(a[near] - on) + penalty)]
        pitch = line[i]
        if i == 0 or pitch < 0 or line[i - 1] != pitch or abs(pitch - raw_pitch) > 1:
            continue
        duration = off - on
        pitch_distance = abs((aux_pitch - raw_pitch + 6) % 12 - 6)
        corroborated = np.any((abs(aux - on) < 0.065) & (pitch_distance <= 1))
        # A segmentation boundary within one held vowel needs an acoustic articulation.
        # A different singer or a coincident overtone should not split the lead.
        before = levels[frame_slice(t, on-.11, on-.045)]
        edge = levels[frame_slice(t, on-.055, on+.035)]
        after = levels[frame_slice(t, on+.025, on+.12)]
        dip = float(np.min(edge)) / max(1e-7, min(np.median(before),np.median(after)))
        if duration >= 0.80 * (b[i] - a[i]) and (
            corroborated or (phase[i] % 2 == 0 and dip < .72 and duration >= 1.35 * (b[i] - a[i]))
        ):
            repeats[i, pitch - pitches[0]] = 1.0
    result = emit(line, pitches, ticks, ends, a, b, score, gate, repeats, "lead", None)
    return observed_attacks(result, t, votes * levels[:, None], pitches, notes)


def flute_observations(mix, paths, regions, timing, bars, candidates=()):
    output = []
    isolated = "flute" in paths
    pitches = np.arange(59, 100)
    for lo, hi, identity in regions:
        ticks, stops, a, b, phase = cells(timing, bars, lo, hi)
        if not len(ticks):
            continue
        start = max(0.0, min(lo, a[0]) - 0.18)
        end = max(hi, b[-1]) + 0.16
        salience, fundamentals = flute_features(mix, paths, start, end, pitches, isolated)
        times = start + np.arange(len(salience)) * HOP / RATE
        peak = salience.max(axis=1)
        active = peak[peak > max(1.0e-6, 0.012 * peak.max())]
        scale = max(0.0001, np.percentile(active, 88)) if len(active) else 0.0001
        rows = [
            n
            for n in candidates
            if n["start"] < hi and n["end"] > lo and pitches[0] <= n["pitch"] <= pitches[-1]
        ]
        ps = np.array([n["pitch"] for n in rows], dtype=int) - pitches[0]
        starts = np.array([n["start"] for n in rows])
        releases = np.array([n["end"] for n in rows])
        strengths = np.array([n["confidence"] for n in rows])
        mass, gate, attacks, repeats, energy_ratio = [], [], [], [], []
        for x, y in zip(a, b):
            span = y - x
            lag = min(0.033, span * 0.20)
            mid = frame_slice(times, x + lag, y + lag)
            post = frame_slice(times, x + lag, x + min(span, 0.12))
            pre = frame_slice(times, x - min(0.075, span / 2), x)
            sustained = np.quantile(salience[mid], 0.55, axis=0)
            rise = np.maximum(0.0, salience[post].max(axis=0) - np.median(salience[pre], axis=0))
            energy = np.max(sustained) / scale
            energy_ratio.append(energy)
            # Use a local level as well as absolute strength for phrases far below the section peak.
            local = frame_slice(times, x - 1.0, y + 1.0)
            level = max(0.04 * scale, np.percentile(salience[local].max(axis=1), 80))
            voice = np.clip((energy - 0.026) / 0.13, 0, 1)
            voice *= np.clip(np.max(sustained) / (0.32 * level), 0, 1)
            strength = 0.84 * normalized(sustained**0.78) + 0.16 * normalized(
                np.maximum(0.0, rise - 0.035 * level) ** 0.8
            )
            if rows:
                overlap = np.maximum(0.0, np.minimum(y + lag, releases) - np.maximum(x + lag, starts)) / span
                detector = np.zeros(len(pitches))
                np.maximum.at(detector, ps, np.sqrt(strengths) * overlap)
                strength = strength + 0.21 * detector
            attacks.append(np.clip(rise / (0.23 * level), 0, 1))
            prior = fundamentals[pre].min(axis=0)
            peak = fundamentals[post].max(axis=0)
            # A restrike requires a fresh envelope following a real dip.
            recent = frame_slice(times, x - min(0.13, span), x - min(0.055, span * 0.4))
            peak_before = np.percentile(fundamentals[recent], 75, axis=0)
            repeats.append((rise > 0.27 * level) & (prior < 0.18 * np.minimum(peak_before, peak)))
            mass.append(strength)
            gate.append(voice)
        mass, gate, attacks = np.array(mass), np.array(gate), np.array(attacks)
        # Sustained notes establish the soloist's register; a ringing accompaniment peak
        # several octaves away needs stronger evidence than a continuing melodic line.
        energy_ratio = np.array(energy_ratio)
        register = np.bincount(
            np.argmax(mass, axis=1), weights=gate * np.minimum(1.0, energy_ratio) ** 2, minlength=len(pitches)
        )
        prior = normalized(gaussian_filter1d(register, 2.5))
        if not isolated:
            # The octave partial can carry the attack while the fundamental is masked.
            # Allocate that evidence only if the passage supports the lower register.
            octave = np.zeros_like(mass)
            octave[:, :-12] = mass[:, 12:] * prior[:-12]
            mass = np.maximum(mass, 0.72 * octave + 0.28 * mass)
            likely = prior[mass.argmax(axis=1)]
            gate[(likely < 0.10) & (energy_ratio < 0.33)] *= 0.25
        recurring = recurring_evidence(mass, gate, pitches, ticks, phase, bars_in_phrase=1)
        score = 0.78 * mass + 0.22 * recurring + 0.26 * prior - 0.13
        if not isolated:
            score += 0.60 * tonal_context(mass, gate, pitches, [], ticks) - 0.13
        line = path(score, gate, phase, attacks, pitches, vocal=False)
        # A semitone excursion inside the same sustained envelope is commonly vibrato.
        # Keep a re-tongued neighbour and a genuine short turn with its own energy rise.
        i = 1
        while i < len(line) - 1:
            j = i + 1
            while j < len(line) and line[j] == line[i]:
                j += 1
            if (
                j < len(line)
                and line[i - 1] == line[j]
                and line[i] >= 0
                and abs(line[i] - line[j]) == 1
                and j - i <= 2
                and not repeats[i][line[i] - pitches[0]]
            ):
                line[i:j] = line[j]
            elif (
                j == i + 1
                and j < len(line)
                and min(line[i - 1 : j + 1]) >= 0
                and phase[i] % 2
                and abs(line[i] - line[i - 1]) == 1
                and (line[i] - line[i - 1]) * (line[j] - line[i]) > 0
                and not repeats[i][line[i] - pitches[0]]
                and not np.any((ps == line[i] - pitches[0]) & (abs(starts - a[i]) < 0.07))
            ):
                line[i] = line[i - 1]
            i = j
        notes = emit(line, pitches, ticks, stops, a, b, score, gate, np.array(repeats), "flute", identity)
        output.extend(observed_attacks(notes, times, salience, pitches, rows))
    return output


def emit(line, pitches, ticks, ends, a, b, score, gate, repeats, role, identity):
    out = []
    i = 0
    while i < len(ticks):
        j = i + 1
        col = max(0, line[i] - pitches[0])
        while j < len(ticks) and line[j] == line[i] and not (line[i] >= 0 and repeats[j, col]):
            j += 1
        if line[i] >= 0:
            support = float(np.mean(score[i:j, col]))
            rival = score[i:j].mean(axis=0).copy()
            rival[col] = -np.inf
            margin = float(support - np.max(rival))
            confidence = np.clip(0.36 + 0.36 * np.mean(gate[i:j]) + 0.45 * margin, 0.05, 0.96)
            n = dict(
                id=f"melody:{role}:{ticks[i]}",
                source=role,
                role=role,
                estimator="recording_melody",
                instrument="vocals" if role == "lead" else role,
                pitch=int(line[i]),
                start=float(a[i]),
                end=float(b[j - 1]),
                notation_tick=int(ticks[i]),
                notation_end=int(ends[j - 1]),
                confidence=round(float(confidence), 3),
                pitch_margin=round(margin, 3),
                alternative_pitch=int(pitches[rival.argmax()]),
            )
            if identity is not None:
                n["instrument_confidence"] = float(identity)
            out.append(n)
        i = j
    return out


def flute_phrase_reading(mix, paths, region, core, timing, bars, residual_candidates, lead):
    """Keep a corroborated exposed instrumental phrase; read an overlapping solo on the flute output."""
    from .wind_contour import compare_sources, separated_wind
    ridge, measures = separated_wind(mix, paths["flute_estimate"], region, timing, bars)
    residual = (flute_observations(mix, paths, core, timing, bars, residual_candidates)
                if "other" in paths else [])
    quality = compare_sources(residual, ridge, lead, region)
    if (quality["voiced_overlap"] >= .6 and quality["pitch_agreement"] >= .72
            and quality["vocal_occupancy"] <= .35):
        notes = residual
        method = "corroborated exposed instrumental line"
        for n in notes:
            n["acoustic_views"] = ["other", "mix", "flute_estimate"]
    elif ridge:
        # The ridge locates real releases and grace candidates. Phrase-level pitch and breath
        # decisions keep bends and leakage from turning into a staff of short syllables.
        row = {"flute": paths["flute_estimate"]}
        notes = flute_observations(mix, row, [region], timing, bars, ridge)
        for n in notes:
            n["acoustic_views"] = ["flute_estimate", "mix"]
            n["register_basis"] = "source duration"
        method = "metrically phrased flute-specific separation"
    else:
        notes = []
        method = "no confirmed flute on dedicated output"
    measured = [dict(seconds=round(n["start"],3), end=round(n["end"],3),
                     pitch=n["pitch"], margin=n["pitch_margin"]) for n in ridge]
    return notes, dict(method=method, **quality, coverage=measures["coverage"],
                       notes=len(notes), frame_candidates=measured)


def transcribe_foreground(e, paths, mix, config, tag_frames=None):
    from .instrument_tags import concurrent_flute_regions, flute_frames, timbre_frames

    inferred = []
    old = []
    for n in e["notes"]:
        if n.get("estimator") == "recording_melody":
            continue
        if "detector_attribution" in n:
            n = n.copy()
            n.update(n.pop("detector_attribution"))
        old.append(n)
    raw_lead = [n for n in old if n["role"] == "lead"]
    stem = paths.get("lead", paths.get("vocals"))
    if stem:
        auxiliary = [n for n in old if n["source"] == "vocals" and n["role"] != "lead"]
        inferred.extend(
            lead_observations(
                stem,
                e["timing"],
                e["bars"],
                raw_lead,
                e.get("harmonies", []),
                auxiliary,
                paths.get("vocals_alt"),
            )
        )
    duration = e["duration_seconds"]
    regions = []
    if "flute" in paths:
        regions = [(0.0, duration, 1.0)]
    elif ("other" in paths or "flute_estimate" in paths) and (tag_frames is not None or config.get("instrument_model_dir")):
        if tag_frames is None:
            tag_frames = flute_frames(paths.get("other") or paths["flute_estimate"], config["instrument_model_dir"])
        regions = concurrent_flute_regions(tag_frames, raw_lead, duration)
    elif "flute_estimate" in paths:
        regions = [(0.0, duration, 1.0)]
    classifier_regions = list(regions)
    if "flute_estimate" in paths and "flute" not in paths and tag_frames and regions:
        # Window-level tags locate the instrument. Let the separated waveform set note boundaries.
        cadence = float(np.median(np.diff([t for t, _ in tag_frames]))) if len(tag_frames) > 1 else 0.0
        expanded = []
        for a, z, confidence in regions:
            a, z = max(0., a-cadence), min(duration, z+cadence)
            if expanded and a <= expanded[-1][1]:
                start, end, prior = expanded.pop()
                a, z, confidence = start, max(z, end), max(prior, confidence)
            expanded.append((a,z,confidence))
        regions = expanded
    vocal_tags = []
    if regions and stem and "flute" not in paths and config.get("instrument_model_dir") and raw_lead:
        vocal_tags = timbre_frames(stem, config["instrument_model_dir"])
    if regions:
        flute_sources = {"flute"} if "flute" in paths else {"other", "guitar"}
        candidates = [n for n in old if n["source"] in flute_sources]
        from .wind_contour import corroborates_wind, paired_wind
        wind_readings = []
        for region in regions:
            if "flute_estimate" in paths and "flute" not in paths:
                core = [r for r in classifier_regions if r[0] < region[1] and region[0] < r[1]]
                notes, method = flute_phrase_reading(mix, paths, region, core, e["timing"], e["bars"],
                                                     candidates, raw_lead)
            else:
                notes = flute_observations(mix, paths, [region], e["timing"], e["bars"], candidates)
                method = dict(method="isolated flute" if "flute" in paths else "instrumental residual", notes=len(notes))
                independent = None if "flute" in paths else paired_wind(paths, region, e["timing"], e["bars"])
                if independent is not None:
                    second, measures = independent
                    if corroborates_wind(notes, second):
                        notes = second
                        method = dict(method="cross-separation wind ridge", **measures)
                    else:
                        method["disputed_second_reading"] = measures
                        method["disagreement"] = "A finer pitch ridge did not corroborate the instrumental phrase."
            inferred.extend(notes)
            wind_readings.append(dict(seconds=list(region[:2]), **method))
    # Retain the detector's evidence for harmony, attribution and later inspection, while
    # ensuring a single monophonic line is sent to the arranger for each identified part.
    raw = []
    for n in old:
        if (stem and n["role"] == "lead") or (regions and n["instrument"] == "flute"):
            detector = {k: n[k] for k in ("role", "instrument", "instrument_confidence") if k in n}
            n = dict(
                n,
                detector_attribution=detector,
                role="candidate",
                instrument="vocals" if n["role"] == "lead" else "raw_flute",
            )
            n.pop("instrument_confidence", None)
        raw.append(n)
    e["notes"] = raw + inferred
    e.setdefault("provenance", {})["foreground"] = dict(
        method="recording-clock melodic decoding",
        flute_regions=regions,
        classifier_regions=classifier_regions,
        wind_readings=wind_readings if regions else [],
        vocal_timbre=vocal_tags,
        vocal_views=[name for name in ("lead" if "lead" in paths else "vocals", "vocals_alt") if name in paths],
        flute_identity="provided stem"
        if "flute" in paths
        else "AST on separated residual"
        if regions
        else "unassigned",
        notes={role: sum(n["role"] == role for n in inferred) for role in ("lead", "flute")},
        uncertain_ids=[n["id"] for n in inferred if n["uncertainties"]],
    )
    return inferred
