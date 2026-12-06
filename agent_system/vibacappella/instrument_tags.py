"""Identify instrumental timbre independently of simultaneous singing."""

from pathlib import Path

import numpy as np
from scipy.special import expit


def timbre_frames(path, model_dir):
    import json
    import librosa
    import onnxruntime as ort
    import torch
    import torchaudio

    root = Path(model_dir).expanduser()
    model = next(
        (
            p
            for p in (
                root / "model_quantized.onnx",
                root / "onnx/model_quantized.onnx",
                root / "model.onnx",
            )
            if p.is_file()
        ),
        None,
    )
    if model is None:
        raise ValueError("instrument_model_dir needs the AudioSet AST ONNX model and its two JSON configs")
    labels = json.loads((root / "config.json").read_text())["id2label"]
    flute = next(int(k) for k, label in labels.items() if label.casefold() == "flute")
    voice = [
        int(k)
        for k, label in labels.items()
        if label.casefold()
        in {
            "singing",
            "female singing",
            "male singing",
            "choir",
            "humming",
            "chant",
            "vocal music",
        }
    ]
    config = json.loads((root / "preprocessor_config.json").read_text())
    sr = config["sampling_rate"]
    audio, _ = librosa.load(path, sr=sr, mono=True)
    if not len(audio):
        return []
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(model), sess_options=opts, providers=["CPUExecutionProvider"])
    frames = []
    for center in np.arange(min(3.0, len(audio) / sr / 2), len(audio) / sr, 3.0):
        start = max(0, round((center - 5) * sr))
        y = audio[start : start + 10 * sr]
        y = np.pad(y, (0, 10 * sr - len(y)))
        x = torch.from_numpy(y[None] * min(8.0, 0.65 / max(0.001, np.max(np.abs(y)))))
        mel = torchaudio.compliance.kaldi.fbank(
            x,
            sample_frequency=sr,
            window_type="hanning",
            num_mel_bins=config["num_mel_bins"],
        )
        mel = torch.nn.functional.pad(mel, (0, 0, 0, config["max_length"] - len(mel)))
        value = (mel.numpy() - config["mean"]) / (2 * config["std"])
        logits = session.run(None, {session.get_inputs()[0].name: value[None]})[0]
        probability = expit(logits[0])
        frames.append(
            (
                float(center),
                float(probability[flute]),
                max((float(probability[k]) for k in voice), default=0.0),
            )
        )
    return frames


def flute_frames(path, model_dir):
    return [(t, flute) for t, flute, _ in timbre_frames(path, model_dir)]


def concurrent_flute_regions(frames, lead, duration):
    """Use a clean exposed phrase's boundaries when available, and admit independent wind in a duet."""
    full = exposed_flute_regions(frames, [], duration)
    exposed = exposed_flute_regions(frames, lead, duration)
    result = []
    for a, b, confidence in full:
        clean = [r for r in exposed if a <= r[0] < r[1] <= b]
        if sum(y - x for x, y, _ in clean) >= 0.75 * (b - a):
            result.extend(clean)
        else:
            result.append((a, b, confidence))
    return result


def exposed_flute_regions(frames, lead, duration, threshold=0.80):
    """Intersect sustained instrument identity with breathing room in the sung lead.

    Classification windows identify the instrument, not individual note boundaries.
    Flanking weak windows may extend a region to cover an anacrusis.
    """
    if not frames:
        return []
    gaps, end = [], 0.0
    for n in sorted(lead, key=lambda v: v["start"]):
        if n["start"] > end + 1.0:
            gaps.append((end, n["start"]))
        end = max(end, n["end"])
    if end < duration - 1.0:
        gaps.append((end, duration))
    step = float(np.median(np.diff([t for t, _ in frames]))) if len(frames) > 1 else duration
    blocks = []
    for t, score in frames:
        if score < threshold * 0.70:
            continue
        if not blocks or t - blocks[-1][-1][0] > step * 1.5:
            blocks.append([])
        blocks[-1].append((t, score))
    regions = []
    for a, b in gaps:
        for block in blocks:
            confidence = max((v for t, v in block if a <= t <= b), default=0)
            if confidence < threshold:
                continue
            lo, hi = max(a, block[0][0] - step), min(b, block[-1][0] + step)
            if hi - lo > 1.0:
                regions.append((lo, hi, confidence))
    return regions
