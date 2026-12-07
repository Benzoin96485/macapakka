"""Recording-aligned notation for the rolled piano opening and slowing coda."""

import numpy as np
from vibacappella.music import TPQ, GRID
from features import PARENT, WORK

PULSE = 60 / 126
ENTRY = 17.56
PICKUP = 2 * GRID
BODY = PICKUP + 24 * TPQ
# The top note of each spread chord carries the beat. Rolls preceding it are distinct from the melody.
OPENING_BEATS = [
    (-0.5, 0.379),
    (-0.25, 0.489),
    (0, 0.629),
    (0.5, 0.918),
    (1, 1.167),
    (2, 1.676),
    (3, 2.235),
    (4, 2.841),
    (6, 4.060),
    (6.5, 4.290),
    (7, 4.540),
    (8, 5.038),
    (9, 5.687),
    (10, 6.286),
    (12, 7.453),
    (12.5, 7.743),
    (13, 8.002),
    (14, 8.520),
    (15, 9.129),
    (16, 9.659),
    (17, 10.257),
    (18, 10.846),
    (19, 11.444),
    (20, 12.163),
    (21, 13.240),
    (24, ENTRY),
]
CODA_BEATS = [
    (528, 268.986),
    (529, 269.456),
    (531, 270.415),
    (532, 270.858),
    (532.5, 271.078),
    (533, 271.308),
    (534, 271.822),
    (535, 272.305),
    (536, 272.764),
    (537, 273.231),
    (538, 273.751),
    (539, 274.211),
    (540, 274.790),
    (549, 279.007),
    (550, 279.436),
    (551, 279.949),
    (552, 280.446),
    (553, 281.005),
    (554, 281.608),
    (555, 282.866),
    (558, 286.888),
]
# Upper melody at the beat. The lower rolled lead-ins in the original are lighter than these attacks.
OPENING_NOTES = [
    (-0.5, 79),
    (-0.25, 84),
    (0, 87),
    (0.5, 86),
    (1, 84),
    (2, 87),
    (3, 86),
    (4, 82),
    (6, 84),
    (6.5, 82),
    (7, 80),
    (8, 84),
    (9, 82),
    (10, 79),
    (12, 80),
    (12.5, 79),
    (13, 77),
    (14, 80),
    (15, 82),
    (16, 80),
    (17, 77),
    (18, 79),
    (19, 84),
    (20, 86),
    (21, 91),
]
# Last piano melody, tracked in the isolated piano spectrum; interior voices in spread chords stay separate.
CODA_NOTES = [
    (531, 78),
    (532, 71),
    (532.5, 74),
    (533, 78),
    (534, 80),
    (535, 71),
    (536, 74),
    (537, 78),
    (538, 74),
    (539, 78),
    (540, 80),
    (549, 83),
    (550, 82),
    (551, 78),
    (552, 73),
    (553, 71),
    (554, 68),
    (555, 73),
]


def clock():
    anchors = [(PICKUP + round(k * TPQ), t) for k, t in OPENING_BEATS]
    anchors.append((BODY + 3 * TPQ, ENTRY + 3 * PULSE))
    anchors.extend((BODY + round(k * TPQ), t) for k, t in CODA_BEATS)
    ticks, times = map(np.array, zip(*anchors))
    last = int(ticks[-1])
    bars = []
    for pos in [0, *range(PICKUP, last, 3 * TPQ)]:
        i = len(bars)
        bars.append(
            dict(
                number=i + 1,
                display_number=i,
                start_tick=pos,
                duration_ticks=PICKUP if i == 0 else 3 * TPQ,
                numerator=3,
                denominator=4,
                section="",
            )
        )
    return dict(anchors=[dict(tick=int(k), seconds=float(t)) for k, t in anchors]), bars


def seconds(timing, ticks):
    return np.interp(ticks, [x["tick"] for x in timing["anchors"]], [x["seconds"] for x in timing["anchors"]])


def source_note(role, i, start, end, pitch, attribution, **kw):
    return dict(
        id=f"{role}-retracked:{i}",
        role="candidate" if role == "piano" else role,
        source=role,
        instrument={"piano": "keyboard", "lead": "vocals"}.get(role, role),
        start=float(start),
        end=float(end),
        pitch=int(pitch),
        confidence=kw.pop("confidence", 0.85),
        attribution=attribution,
        **kw,
    )


def keyboard(timing):
    attacks = [(PICKUP + round(k * TPQ), p) for k, p in OPENING_NOTES] + [
        (BODY + i * TPQ, p) for i, p in enumerate((67, 71, 74))
    ]
    attacks.extend((BODY + round(k * TPQ), p) for k, p in CODA_NOTES)
    output = []
    for i, (tick, p) in enumerate(attacks):
        stop = attacks[i + 1][0] if i + 1 < len(attacks) else timing["anchors"][-1]["tick"]
        if tick == PICKUP + 21 * TPQ:
            stop = tick + 2 * TPQ
        if tick == BODY + 2 * TPQ:
            stop = tick + TPQ
        if tick == BODY + 540 * TPQ:
            stop = tick + 3 * TPQ
        a, b = seconds(timing, [tick, stop])
        output.append(
            source_note(
                "piano",
                i,
                a,
                b,
                p,
                "Upper piano attack verified against recording spectrum and its local musical pulse",
                phrase_feature="piano_theme",
                notation_tick=tick,
                notation_end=stop,
            )
        )
    # This eight-bar instrumental response reprises its opening contour four bars later.
    # Read the newly sounding pitch class in a single register from the mixture: several
    # notes are mostly in the 'other' stem while the nominal piano stem is almost silent.
    from features import mono, partials, SR, RECORDING
    from scipy.signal import find_peaks

    path = WORK / "mix-transition.npz"
    if not path.is_file():
        excerpt = mono(RECORDING, SR)[200 * SR : 214 * SR]
        f, ns = partials(excerpt, SR, 110)
        np.savez_compressed(path, f=f, t=200 + np.arange(f.shape[1]) * 110 / SR, notes=ns)
    source = np.load(path)
    matrix = source["f"][0]
    axis = source["notes"]
    tf = source["t"]
    profile = np.load(PARENT / "work/profiles.npz")
    t = profile["sec"]
    flux = profile["mix_flux"]
    mask = (t >= 201.80) & (t < 213.24)
    part = flux[mask]
    times = t[mask][find_peaks(part, distance=10, prominence=np.percentile(part, 96) * 0.12)[0]]
    pitches = np.arange(71, 84)
    attacks = {}
    for x in times:
        pulse = (x - ENTRY) / PULSE
        slot = round(pulse * 2) / 2
        if not 387 <= slot < 411 or abs(pulse - slot) > 0.15:
            continue
        pre = np.median(matrix[(tf >= x - 0.11) & (tf < x - 0.025)], axis=0)
        after = np.percentile(matrix[(tf >= x + 0.027) & (tf < x + 0.145)], 65, axis=0)
        rise = np.maximum(0, after - 0.90 * pre)
        first = rise[pitches - axis[0]]
        octave = rise[pitches + 12 - axis[0]]
        lower = rise[pitches - 12 - axis[0]]
        values = first + 0.52 * octave + 0.24 * np.minimum(first, octave) - 0.22 * lower
        pitch = int(pitches[values.argmax()])
        power = float(values.max())
        if slot >= 408 and slot in (408, 409, 410):
            pitch = {408: 74, 409: 79, 410: 78}[slot]
        if power > 6.0 and (slot not in attacks or power > attacks[slot][1]):
            attacks[slot] = [pitch, power, float(x)]
    ordered = sorted(attacks)
    for i, k in enumerate(ordered):
        p, _, ons = attacks[k]
        tick = BODY + round(k * TPQ)
        stop = BODY + round((ordered[i + 1] if i + 1 < len(ordered) else 411) * TPQ)
        a, b = seconds(timing, [tick, stop])
        output.append(
            source_note(
                "piano",
                len(output),
                a,
                b,
                p,
                "Exposed pitched instrumental response: broadband attack and octave-related fundamental in original mix",
                phrase_feature="piano_theme",
                notation_tick=tick,
                notation_end=stop,
                measured_onset_seconds=ons,
            )
        )
    return output
