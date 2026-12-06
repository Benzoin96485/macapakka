"""Find exposed instrumental lines, vocal layers and recurring drum accents in a new recording."""

from bisect import bisect_right
from itertools import groupby

import numpy as np
from scipy.ndimage import median_filter

from .acoustic_attacks import probe
from .melody_features import RATE, waveform
from .music import GRID, TPQ, seconds_to_tick, tick_to_seconds
from .recording_harmony import tonal_regions


def levels_by_bar(path, spans):
    import soundfile as sf

    with sf.SoundFile(path) as f:
        values = []
        for a, b in spans:
            f.seek(min(len(f), round(a * f.samplerate)))
            y = f.read(max(1, round((b - a) * f.samplerate)), always_2d=True, dtype="float32")
            values.append(float(np.sqrt(np.mean(y * y))) if len(y) else 0.0)
    return np.asarray(values)


def drum_patterns(e, levels, mix):
    bars = e["bars"]
    positions = [b["start_tick"] for b in bars]
    raw = [{} for _ in bars]
    for hit in e.get("drums", []):
        tick = seconds_to_tick(e, hit["time"])
        i = bisect_right(positions, tick) - 1
        if i < 0 or i >= len(bars):
            continue
        offset = tick - positions[i]
        step = round(offset / (2 * GRID))
        if 0 <= step * 2 * GRID < bars[i]["duration_ticks"] and abs(offset - step * 2 * GRID) < GRID * 0.88:
            key = (step, hit["kind"])
            raw[i][key] = max(raw[i].get(key, 0.0), hit["strength"])
    loud = (levels > max(1e-5, np.percentile(levels, 90) * 0.095)) & (levels > 0.043 * mix)
    loud &= np.convolve(loud.astype(int), np.ones(3, dtype=int), "full")[1 : len(loud) + 1] >= 2

    def best(keys, votes):
        return max(keys, key=lambda k: votes.get(k, 0.0) + 0.08 * (k == (0, "K")), default=None)

    grooves = {}
    for i, bar in enumerate(bars):
        row = []
        slots = bar["duration_ticks"] // (2 * GRID)
        if loud[i] and slots >= 2:
            neighbors = [
                j
                for j in range(max(0, i - 3), min(len(bars), i + 4))
                if loud[j] and bars[j]["duration_ticks"] == bar["duration_ticks"]
            ]
            votes = {}
            for j in neighbors:
                for key, value in raw[j].items():
                    votes[key] = votes.get(key, 0.0) + value / len(neighbors)

            foundation = best([(slot, "K") for slot in range(0, slots, 2)], votes)
            reply = best([(slot, "pf") for slot in range(1, slots) if slot != foundation[0]], votes)
            accents = [k for k in (foundation, reply) if k and votes.get(k, 0.0) >= 0.22]
            if not accents and raw[i]:
                k = best([k for k in raw[i] if k[1] != "t"], votes)
                if k and votes.get(k, 0.0) >= 0.17:
                    accents.append(k)
            for slot, kind in sorted(accents):
                row.append(
                    dict(
                        offset=slot * 2 * GRID,
                        duration=2 * GRID,
                        kind=kind,
                        ornament=False,
                        velocity=int(54 + 30 * min(1, votes[(slot, kind)])),
                    )
                )
        grooves[str(i + 1)] = dict(
            hits=row, audible=bool(row), basis="recurring accents of the separated drum signal"
        )
    return grooves


def exposed_keyboard(e, mix, regions):
    """Separate the accented upper note of a spread chord from deliberate melodic pickups."""
    result = []
    for a, b in regions:
        if b - a < 0.15:
            continue
        # Include attack context across the boundary of a vocal or flute phrase.
        origin = max(0.0, a - 0.12)
        samples = waveform(mix, origin, b + 0.12)
        hits = [
            r
            for r in probe(samples, RATE, (43, 96))
            if r["candidates"] and a - 0.04 <= origin + r["seconds"] < b - 0.035
        ]
        attacks = []
        peak = max((q["flux"] for q in hits), default=0.0)
        for r in hits:
            t = origin + r["seconds"]
            local = [q["flux"] for q in hits if abs(q["seconds"] - r["seconds"]) < 2.5]
            power = r["flux"]
            if power < max(0.009, 0.22 * max(local), 0.065 * peak):
                continue
            # The strongest newly energetic pitch is more reliable than the highest partial.
            main = r["candidates"][0]
            if main["sounding_fraction"] < 0.17 or main["attack_fraction"] < 0.10:
                continue
            tick = max(0, round(seconds_to_tick(e, t) / GRID) * GRID)
            attacks.append(dict(t=t, pitch=main["pitch"], tick=tick, power=power))
        bar_starts = [bar["start_tick"] for bar in e["bars"]]
        grouped = []
        cluster = []
        for hit in attacks:
            tick = hit["tick"]
            ix = max(0, bisect_right(bar_starts, tick) - 1)
            bar = e["bars"][ix]
            period = tick_to_seconds(e, tick + TPQ) - tick_to_seconds(e, tick)
            pickup = (
                e["bars"][0]["duration_ticks"]
                < e["bars"][0]["numerator"] * 4 * TPQ / e["bars"][0]["denominator"]
            )
            before_downbeat = pickup and cluster and cluster[0]["tick"] < e["bars"][0]["duration_ticks"]
            rolling = (
                cluster
                and not before_downbeat
                and hit["pitch"] > cluster[-1]["pitch"]
                and hit["t"] - cluster[-1]["t"] < 0.36 * period
                and hit["t"] - cluster[0]["t"] < 0.63 * period
            )
            if not rolling and cluster:
                grouped.append(cluster[-1])
                cluster = []
            cluster.append(hit)
            if rolling:
                pulse = bar["start_tick"] + round((tick - bar["start_tick"]) / TPQ) * TPQ
                if abs(pulse - tick) <= GRID:
                    hit["tick"] = pulse
        if cluster:
            grouped.append(cluster[-1])
        grouped = [
            max(notes, key=lambda n: n["power"]) for _, notes in groupby(grouped, key=lambda n: n["tick"])
        ]
        end = min(e["timing"]["anchors"][-1]["tick"], round(seconds_to_tick(e, b) / GRID) * GRID)
        for j, hit in enumerate(grouped):
            k = hit["tick"]
            next_tick = grouped[j + 1]["tick"] if j + 1 < len(grouped) else end
            if next_tick <= k:
                continue
            # A quiet reappearance in the decaying spectrum is not a new consonant.
            if j and hit["pitch"] == grouped[j - 1]["pitch"] and hit["power"] < 0.3 * grouped[j - 1]["power"]:
                continue
            result.append(
                dict(
                    id=f"instrumental-motif:{k}",
                    source="accompaniment",
                    instrument="pitched accompaniment",
                    role="candidate",
                    phrase_feature="piano_theme",
                    estimator="mixture_transients",
                    pitch=hit["pitch"],
                    start=tick_to_seconds(e, k),
                    end=tick_to_seconds(e, next_tick),
                    notation_tick=k,
                    notation_end=next_tick,
                    observed_start=round(hit["t"], 4),
                    confidence=0.76,
                    attribution="pitched attack in an exposed accompaniment passage",
                )
            )
    return result


def keyboard_pickup(e, recording, first, sung, piano):
    """Recover an instrumental pickup that starts under the last syllable of a sung section."""
    previous, incoming = e["bars"][first - 1 : first + 1]
    tick = incoming["start_tick"]
    a, arrival, b = (
        tick_to_seconds(e, t) for t in (previous["start_tick"], tick, tick + incoming["duration_ticks"])
    )
    if sum(a <= n["start"] < arrival for n in sung) > 2:
        return []
    observed = exposed_keyboard(e, recording, [(a, b)])
    corroborated = []
    for n in observed:
        matches = [
            p for p in piano if p["pitch"] == n["pitch"] and abs(p["start"] - n["observed_start"]) <= 0.10
        ]
        if matches:
            match = min(matches, key=lambda p: abs(p["start"] - n["observed_start"]))
            corroborated.append(dict(n, piano_observation=match["id"]))
    before = [n for n in corroborated if n["notation_tick"] < tick]
    after = [n for n in corroborated if tick <= n["notation_tick"] < tick + TPQ * 2]
    if (
        len({n["pitch"] for n in before}) < 2
        or not after
        or tick - before[-1]["notation_tick"] > TPQ
        or after[0]["notation_tick"] - tick > TPQ
    ):
        return []
    for n in corroborated:
        n.update(
            pickup_into=first + 1,
            attribution="instrumental attack corroborated by the piano stem across the end of a sung phrase",
        )
    return [n for n in corroborated if n["notation_tick"] <= tick]


def word_activity(path, model_name, language):
    """Only classify voiced regions; recognized words are never used as a libretto."""
    import re

    import soundfile as sf
    from faster_whisper import WhisperModel

    model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=4)
    audio = waveform(path, 0.0, sf.info(path).duration).mean(axis=1)
    segments, _ = model.transcribe(
        audio,
        language=language or None,
        word_timestamps=True,
        beam_size=3,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    out = []
    for segment in segments:
        for word in segment.words or []:
            token = "".join(c for c in word.word.casefold() if c.isalpha())
            if not token or word.probability < 0.42 or word.end <= word.start:
                continue
            vowel = bool(re.fullmatch(r"(?:[aoeuh]+|m+|[lnbd][aoh]+)+", token))
            out.append(dict(start=round(word.start, 3), end=round(word.end, 3), vowel=vowel))
    return out


def vocalise_mask(spans, sung, winds, words):
    """A prolonged lexical gap is meaningful only when the recognizer found words elsewhere."""
    mask = np.zeros(len(spans), dtype=bool)
    lexical = [r for r in words if not r["vowel"]]
    if len(lexical) < 6:
        return mask
    for i, (a, b) in enumerate(spans):
        nearby = any(r["start"] - 0.7 < b and a < min(r["end"], r["start"] + 2.4) + 0.7 for r in lexical)
        mask[i] = not nearby and sung[i] > 0.27 and winds[i] < 0.12
    # A rest inside a wordless phrase can be bridged, but never a recognized lyric.
    for i in range(1, len(mask) - 1):
        a, b = spans[i]
        if (
            mask[i - 1]
            and mask[i + 1]
            and not any(r["start"] < b and a < r["end"] for r in lexical)
            and winds[i] < 0.12
        ):
            mask[i] = True
    for key, group in groupby(range(len(mask)), key=lambda i: bool(mask[i])):
        ids = list(group)
        a, b = spans[ids[0]][0], spans[ids[-1]][1]
        if key and (
            len(ids) < 3
            or b - a < 5.0
            or not any(r["vowel"] and r["start"] < b and a < r["end"] for r in words)
            and b - a < 10.0
        ):
            mask[ids] = False
    return mask


def analyze_sections(e, paths, mix, config=None, collect_keyboard=True):
    bars = e["bars"]
    spans = [
        (tick_to_seconds(e, b["start_tick"]), tick_to_seconds(e, b["start_tick"] + b["duration_ticks"]))
        for b in bars
    ]
    levels = {
        k: levels_by_bar(p, spans) for k, p in paths.items() if k in ("drums", "vocals", "backing", "bass")
    }
    mix_level = levels_by_bar(mix, spans)
    drum = levels.get("drums", np.zeros(len(bars)))
    e["groove_bars"] = drum_patterns(e, drum, mix_level)
    lead = [n for n in e["notes"] if n["role"] == "lead"]
    flute = [n for n in e["notes"] if n["role"] == "flute"]
    backing = [n for n in e["notes"] if n["role"] in ("backing", "backing_candidate")]

    def occupied(notes, a, b):
        return min(1.0, sum(max(0.0, min(b, n["end"]) - max(a, n["start"])) for n in notes) / (b - a))

    sung = np.array([occupied(lead, a, b) for a, b in spans])
    winds = np.array([occupied(flute, a, b) for a, b in spans])
    layers = np.array([occupied(backing, a, b) for a, b in spans])
    # Bridge breaths of one bar, while keeping extended instrumental answers free.
    v = median_filter(sung, size=3, mode="nearest")
    f = median_filter(winds, size=3, mode="nearest")
    pad = median_filter(layers, size=5, mode="nearest")
    active = np.array([bool(e["groove_bars"][str(i + 1)]["hits"]) for i in range(len(bars))])
    band = median_filter(active.astype(float), size=5, mode="nearest") > 0.5
    roles = np.where((v > 0.10) | (sung > 0.44), "voice", "instrumental")
    roles = np.array([str(r) for r in roles], dtype=object)
    roles[(f > 0.08) | (winds > 0.26)] = "flute"
    # Vocal occupation is required; a dense accompaniment transcriber alone cannot indicate a choir.
    roles[(roles == "voice") & (pad > 0.63) & (v > 0.47)] = "layered voices"
    config = config or {}
    if config.get("word_activity_model") and "vocals" in paths:
        words = word_activity(paths["vocals"], config["word_activity_model"], config.get("game_language", ""))
        vowels = vocalise_mask(spans, sung, winds, words)
        roles[vowels] = "vocalise"
        starts = [a for a, _ in spans]
        for n in lead:
            i = max(0, bisect_right(starts, (n["start"] + n["end"]) / 2) - 1)
            if vowels[i]:
                n.update(
                    role="backing",
                    source="vocals",
                    phrase_feature="vocalise",
                    role_basis="sustained singing across a prolonged gap in detected lexical activity",
                )
        e["provenance"]["word_activity"] = dict(
            model=config["word_activity_model"],
            intervals=words,
            interpretation="provisional vocalise casting; lexical text discarded",
        )
    # A breath or a held vowel between an exposed wind and instrumental answer does not
    # start two new casts. Preserve detected solo notes and any genuine lexical entrance.
    if e.get("provenance", {}).get("word_activity"):
        words = e["provenance"]["word_activity"]["intervals"]
        voiced = np.isin(roles, ["voice", "layered voices"])
        for singing, group in groupby(range(len(roles)), key=lambda i: bool(voiced[i])):
            indices = list(group)
            a, b = indices[0], indices[-1]
            if not singing or b-a > 1 or not a or b+1 >= len(roles):
                continue
            if {roles[a-1], roles[b+1]} != {"flute", "instrumental"} or any(band[a:b+1]):
                continue
            if not any(w["start"] < spans[b][1] and w["end"] > spans[a][0] and not w.get("vowel") for w in words):
                roles[a:b+1] = "voice"
    label = [(role, bool(band[i])) for i, role in enumerate(roles)]
    chunks = []
    for key, group in groupby(range(len(label)), key=label.__getitem__):
        group = list(group)
        chunks.append([group[0], group[-1] + 1, key])
    # Short changes in colour belong to their surrounding sung phrase.
    for i, (x, y, (role, grooving)) in enumerate(chunks):
        if (
            y - x <= 2
            and 0 < i < len(chunks) - 1
            and role in ("voice", "layered voices")
            and chunks[i - 1][2] == chunks[i + 1][2]
        ):
            label[x:y] = [chunks[i - 1][2]] * (y - x)
    sections = []
    instrumental = []
    keys = tonal_regions(e) if collect_keyboard else {}
    for (role, grooving), group in groupby(range(len(label)), key=label.__getitem__):
        group = list(group)
        first, last = group[0], group[-1]
        if role == "instrumental":
            a, b = spans[first][0], spans[last][1]
            # Include incomplete edge bars; never transcribe over an actual sung/flute pickup.
            front = sorted((n["start"], n["end"]) for n in lead + flute if n["start"] < b and n["end"] > a)
            cursor = a
            for start, stop in front + [(b, b)]:
                if start - cursor > 0.75:
                    instrumental.append((cursor, start))
                cursor = max(cursor, stop)
        name = f"{role.capitalize()} {len(sections) + 1}"
        for i in group:
            bars[i]["section"] = name
        sections.append(
            dict(
                name=name,
                bars=[first + 1, last + 1],
                role=role,
                drums=grooving,
                vocal_occupation=round(float(sung[group].mean()), 3),
                backing_occupation=round(float(layers[group].mean()), 3),
                relative_level=round(float(mix_level[group].mean() / max(1e-6, max(mix_level))), 3),
            )
        )
    motifs = {n["notation_tick"]: n for n in exposed_keyboard(e, mix, instrumental)} if collect_keyboard else {}
    piano = [n for n in e["notes"] if n["source"] == "piano"]
    if piano and collect_keyboard:
        for i in range(1, len(label)):
            if (
                label[i][0] == "instrumental"
                and label[i - 1][0] in ("voice", "layered voices")
                and not label[i - 1][1]
            ):
                for n in keyboard_pickup(e, paths.get("accompaniment", mix), i, lead, piano):
                    motifs.setdefault(n["notation_tick"], n)
    e["notes"].extend(motifs[tick] for tick in sorted(motifs))
    marks = {s["bars"][0]: dict(bar=s["bars"][0], text=s["name"]) for s in sections}
    for bar, key in keys.items():
        marks.setdefault(bar, dict(bar=bar, text="")).update(key)
    e["rehearsal_marks"] = [marks[k] for k in sorted(marks)]
    e["performance_sections"] = sections
    e["provenance"]["section_analysis"] = (
        "vocal, flute and backing occupation, recurring percussion, local tonal regions"
    )
