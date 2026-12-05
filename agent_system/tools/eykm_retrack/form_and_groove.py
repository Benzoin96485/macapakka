"""A shared three-beat clock for the bass and for one performing beatboxer."""

import numpy as np
from features import WORK
from timing import BODY, TPQ, seconds

# Boundaries are source phrases at measured downbeats. Negative values denote the pickup and rubato passage.
FORM = [
    ("Opening", None, "Exposed piano, with a rolled pickup and a held final chord."),
    ("Piano pickup", 0, "Three rising quarter notes before the singer."),
    ("First verse", 3, "Solo singer against light accompaniment."),
    ("First refrain", 51, "Rising lead, low voices can sustain."),
    ("Band entrance", 96, "First clear drum and bass accents."),
    ("Flute interlude", 105, "Exposed flute carries the melody."),
    ("Second verse", 153, "The lyric returns over a quieter active pulse."),
    ("Full refrain", 201, "The rhythm section and singer rise together."),
    ("Vocalise", 267, "The foreground is a sung ensemble vowel."),
    ("Layered vocalise", 315, "A second timbre overlaps the continuous voices."),
    ("Bridge", 363, "The rhythm section recedes under the solo."),
    ("Instrumental transition", 387, "Sparse transition and breath before the key change."),
    ("Returning verse", 411, "The lead returns in the raised key."),
    ("Final refrain", 459, "Build with the bass and backbeat."),
    ("Vocal tag", 519, "Release voices around the final sung phrase."),
    ("Piano coda", 531, "Let the piano motif and final ritardando close the piece."),
]


def sections(bars, timing):
    starts = [0 if q is None else BODY + q * TPQ for _, q, _ in FORM]
    result = []
    for i, (name, q, why) in enumerate(FORM):
        start = starts[i]
        end = starts[i + 1] if i + 1 < len(starts) else bars[-1]["start_tick"] + bars[-1]["duration_ticks"]
        barlist = [b for b in bars if start <= b["start_tick"] < end]
        for b in barlist:
            b["section"] = name
        result.append(
            dict(
                name=name,
                first=barlist[0]["number"],
                last=barlist[-1]["number"],
                time=round(float(seconds(timing, start)), 3),
                basis=why,
            )
        )
    return result


def groove_evidence(bars, timing, sections):
    z = np.load(WORK / "drum-features.npz")
    t = z["t"]
    bands = z["bands"]
    data = []
    for bar in bars:
        st = bar["start_tick"]
        d = bar["duration_ticks"]
        points = seconds(timing, st + np.arange(6) * d / 6)
        samples = []
        for x in points:
            mask = abs(t - x) < 0.067
            samples.append(np.max(bands[:, mask], axis=1) if mask.any() else np.zeros(4))
        data.append(np.array(samples))
    data = np.array(data)
    strength = np.sort(np.max(data[:, :, :3], axis=2), axis=1)[:, -2]
    gate = strength > 0.29
    gate = np.array([flag and gate[max(0, i - 1) : i + 2].sum() >= 2 for i, flag in enumerate(gate)])
    out = {}
    summary = []
    for s in sections:
        aa, bb = s["first"] - 1, s["last"]
        active = np.where(gate[aa:bb])[0] + aa
        if len(active):
            measured = np.median(data[active], axis=0)
            # A triple metre may group in two dotted quarters or carry its answering accent on beat three.
            # Compare the snare/handclap-band transients at both positions over the whole section.
            snare = np.average(measured, axis=1, weights=[0.12, 0.32, 0.4, 0.16])
            back = int(max([3, 4], key=lambda i: snare[i]))
            lows = np.round(measured[:, 0], 2).tolist()
            mids = np.round(snare, 2).tolist()
        else:
            back = 3
            lows = [0.0] * 6
            mids = lows
        summary.append(
            dict(
                name=s["name"],
                active=len(active),
                bars=bb - aa,
                answer_eighth=back,
                low_flux=lows,
                accent_flux=mids,
            )
        )
        # Evaluate the same weak subdivision across alternate bars before permitting a response.
        for i in range(aa, bb):
            phase = active[(active - aa) % 2 == (i - aa) % 2]
            extra = None
            if len(phase) >= 3:
                group = data[phase]
                activity = 0.40 * group[:, :, 1] + 0.38 * group[:, :, 2] + 0.22 * group[:, :, 3]
                slots = [n for n in (4, 5) if n != back]
                median = np.median(activity, axis=0)
                slot = max(slots, key=lambda n: median[n])
                local = np.flatnonzero(phase == i)
                if (
                    len(local)
                    and median[slot] >= 0.38 * median[back]
                    and (activity[:, slot] > 0.34).mean() >= 0.54
                    and activity[local[0], slot] > 0.29
                ):
                    extra = int(slot)
            out[str(i + 1)] = {
                "audible": bool(gate[i]),
                "answer_eighth": back,
                "recurring_reply": extra,
                "hits": [],
            }
    return out, summary


def apply_grooves(evidence, sections, plan):
    for sec in sections:
        decision = plan[sec["name"]]
        for number in range(sec["first"], sec["last"] + 1):
            item = evidence["groove_bars"][str(number)]
            hits = item["hits"]
            if not item["audible"] or decision["groove"] == "silent":
                continue
            idx = number - sec["first"]
            back = item["answer_eighth"]

            def hit(eighth, kind, velocity, ornament=False):
                hits.append(
                    dict(
                        offset=eighth * TPQ // 2,
                        duration=TPQ // 2,
                        kind=kind,
                        velocity=velocity,
                        ornament=ornament,
                    )
                )

            hit(0, "K", 79 if idx % 2 == 0 else 75)
            if decision["groove"] != "downbeat":
                hit(back, "pf", 63 if decision["groove"] == "light" else 72)
            if decision["groove"] == "paired" and idx % 4 == 1 and item["recurring_reply"] is not None:
                hit(item["recurring_reply"], "t", 52, True)
            if decision["groove"] == "lift" and sec["name"] != "Flute interlude":
                if idx % 4 in (1, 3) and number + 1 < sec["last"]:
                    hit(5, "t", 48)
                elif idx % 4 == 2:
                    hit(2, "t", 46)
            hits.sort(key=lambda h: h["offset"])
            # Short drum sounds can be read as two dotted-quarter pulses, with a rest for the breath.
            for j, h in enumerate(hits):
                next_onset = hits[j + 1]["offset"] if j + 1 < len(hits) else 3 * TPQ
                breath = TPQ // 2 if j == len(hits) - 1 and idx % 4 == 3 else 0
                h["duration"] = min(3 * TPQ // 2, max(TPQ // 2, next_onset - h["offset"] - breath))
