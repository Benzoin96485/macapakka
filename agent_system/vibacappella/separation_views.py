"""Produce sample-aligned vocal or instrumental estimates with a trained BS-RoFormer."""

import argparse
import sys
import tempfile
from math import gcd
from pathlib import Path

from .storage import read_json, sha256, write_json


def recording_views(source, output, settings, target="vocals"):
    """Reuse stems only when the recording, target, weights and output files match."""
    keys = ("roformer_implementation", "roformer_config", "roformer_checkpoint")
    if not all(settings.get(k) for k in keys):
        raise ValueError("Paired separation needs the BS-RoFormer implementation, config and checkpoint")
    implementation, config, checkpoint = (Path(settings[k]).expanduser() for k in keys)
    if output.exists():
        receipt = read_json(output / "views.json")
        files = {"vocals", "accompaniment"} if target == "vocals" else {target}
        if receipt.get("target") != target:
            raise ValueError("Cached separation has a different target instrument")
        if (receipt["source_sha256"] == sha256(source)
                and receipt["config_sha256"] == sha256(config)
                and receipt["checkpoint_sha256"] == sha256(checkpoint)
                and receipt["implementation_sha256"] == sha256(implementation / "models/bs_roformer/bs_roformer.py")
                and set(receipt["files"]) == files
                and all(receipt["files"][k] == sha256(output / (k + ".wav")) for k in files)):
            return
        raise ValueError("Saved separation no longer matches the recording or models. Start a fresh run.")
    separate(source, output, implementation, config, checkpoint, settings["device"], target)


def separate(source, output, implementation, config_file, checkpoint, device, target="vocals"):
    import numpy as np
    import soundfile as sf
    import torch
    import yaml
    from scipy.signal import resample_poly

    if output.exists():
        raise FileExistsError(f"Choose a new separation directory: {output}")
    model_source = implementation / "models/bs_roformer/bs_roformer.py"
    if not model_source.is_file():
        raise ValueError("Supply the Music-Source-Separation-Training implementation directory")

    # The upstream configuration contains numeric !!python/tuple sequences.
    class ModelConfig(yaml.SafeLoader):
        pass

    ModelConfig.add_constructor(
        "tag:yaml.org,2002:python/tuple", lambda loader, node: tuple(loader.construct_sequence(node))
    )
    cfg = yaml.load(config_file.read_text(), Loader=ModelConfig)
    if target not in {"vocals", "flute"} or cfg["training"]["target_instrument"] != target or cfg["model"]["num_stems"] != 1:
        raise ValueError(f"Expected a single {target}-target BS-RoFormer checkpoint")
    runtime = implementation / "runtime"
    if runtime.is_dir():
        sys.path.insert(0, str(runtime))
    sys.path.insert(0, str(implementation.resolve()))
    from models.bs_roformer.bs_roformer import BSRoformer

    model = BSRoformer(**cfg["model"])
    weights = torch.load(checkpoint, map_location="cpu", weights_only=True)
    model.load_state_dict(weights.get("state_dict", weights), strict=True)
    del weights
    model.to(device).eval()
    with sf.SoundFile(source) as stream:
        sr = stream.samplerate
        mix = stream.read(stream.frames, dtype="float32", always_2d=True)
    target_sr = cfg["audio"]["sample_rate"]
    if sr != target_sr:
        f = gcd(sr, target_sr)
        mix = resample_poly(mix, target_sr // f, sr // f, axis=0).astype(np.float32)
    if mix.shape[1] == 1:
        mix = np.repeat(mix, 2, axis=1)
    if mix.shape[1] != 2 or not len(mix):
        raise ValueError("Expected a mono or stereo recording")
    size = cfg["audio"]["chunk_size"]
    hop = size // cfg["inference"]["num_overlap"]
    if not 0 < hop < size:
        raise ValueError("Expected overlapping inference windows")
    weights = np.maximum(np.hanning(size), 0.001).astype(np.float32)
    separated = np.zeros_like(mix)
    denominator = np.zeros(len(mix), np.float32)
    with torch.inference_mode():
        for i, start in enumerate(range(hop - size, len(mix), hop)):
            a, b = max(0, start), min(len(mix), start + size)
            chunk = np.zeros((size, 2), np.float32)
            window = slice(a - start, b - start)
            chunk[window] = mix[a:b]
            estimate = model(torch.from_numpy(chunk.T.copy())[None].to(device))[0]
            if estimate.ndim == 3 and estimate.shape[0] == 1:
                estimate = estimate[0]
            if tuple(estimate.shape) != (2, size):
                raise ValueError(f"Unexpected separation target shape {estimate.shape}")
            pred = estimate.cpu().numpy().T
            separated[a:b] += pred[window] * weights[window, None]
            denominator[a:b] += weights[window]
            if i % 10 == 0:
                print(f"Separated through {b / target_sr:.1f}s", flush=True)
    separated /= denominator[:, None]
    if not np.isfinite(separated).all():
        raise ValueError("Non-finite separation output")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        dest = Path(temp) / "views"
        dest.mkdir()
        waves = {target: separated}
        if target == "vocals":
            waves["accompaniment"] = mix - separated
        for name, pcm in waves.items():
            sf.write(dest / (name + ".wav"), pcm, target_sr, subtype="FLOAT")
        write_json(
            dest / "views.json",
            {
                "method": "BS-RoFormer",
                "target": target,
                "source_sha256": sha256(source),
                "checkpoint_sha256": sha256(checkpoint),
                "config_sha256": sha256(config_file),
                "implementation_sha256": sha256(model_source),
                "sample_rate": target_sr,
                "frames": len(mix),
                "origin_seconds": 0,
                "files": {p.stem: sha256(p) for p in dest.glob("*.wav")},
            },
        )
        dest.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "output", "implementation", "config", "checkpoint"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--device", default="cpu", choices=("cpu", "mps", "cuda"))
    parser.add_argument("--target", default="vocals", choices=("vocals", "flute"))
    args = parser.parse_args()
    separate(args.source, args.output, args.implementation, args.config, args.checkpoint, args.device, args.target)
