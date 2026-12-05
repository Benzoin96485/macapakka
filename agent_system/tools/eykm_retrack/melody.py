"""Use the standard audio worker's foreground decoder on the archived acoustic observations."""

from features import PARENT, RECORDING, STEMS
from vibacappella.foreground import transcribe_foreground
from vibacappella.storage import read_json


def foreground(timing, bars, harmonies, raw):
    inputs = dict(raw, timing=timing, bars=bars, harmonies=harmonies, provenance={})
    stems = {p.stem: p for p in STEMS.glob("*.wav")}
    tags = read_json(PARENT / "work/instrument-frames.json")
    frames = [(f["center"], f["scores"]["Flute"]) for f in tags["frames"]]
    notes = transcribe_foreground(inputs, stems, RECORDING, {}, frames)
    audit = inputs["provenance"]["foreground"]
    return {
        "lead": [n for n in notes if n["role"] == "lead"],
        "flute": [n for n in notes if n["role"] == "flute"],
        "lead_audit": {"vocal_views": audit["vocal_views"]},
        "flute_audit": {"source": audit["flute_identity"], "regions": audit["flute_regions"]},
    }
