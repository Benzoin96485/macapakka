"""Publish independently decodable comparison cuts and the same performance as notation."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import numpy as np
import soundfile as sf

from features import RUN, WORK, PARENT, OUTPUT, RECORDING, STEMS
from timing import seconds
from audit import compare
from vibacappella.storage import read_json, write_json, Store, digest, sha256, command
from vibacappella.export import musicxml, midi, audit_notation
from vibacappella.samples import SampleBank, SR
from vibacappella.music import PARTS, sound_events
from vibacappella.render import sample_stem


def encode(array, path, ffmpeg):
    assert np.isfinite(array).all() and np.max(np.abs(array)) > 1.0e-5
    with TemporaryDirectory(dir=path.parent) as staging:
        staged = Path(staging) / path.name
        pcm = np.ascontiguousarray(array, dtype="<f4")
        subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "f32le",
                "-ar",
                str(SR),
                "-ac",
                "2",
                "-i",
                "pipe:0",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "192k",
                str(staged),
            ],
            input=pcm.data,
            check=True,
        )
        with sf.SoundFile(staged) as f:
            if not (f.samplerate == SR and f.channels == 2 and len(f) == len(array)):
                raise ValueError("Decoded audio length mismatch " + path.name)
            peak = max(float(np.max(abs(y))) for y in f.blocks(blocksize=SR, dtype="float32"))
            if not 0.001 < peak < 1.003:
                raise ValueError((path.name, "decoded peak", peak))
        staged.replace(path)
    return dict(frames=len(array), seconds=len(array) / SR, sha256=sha256(path), decoded_peak=round(peak, 5))


def read_clip(path, a, n, file_origin=0.0):
    i = round((a - file_origin) * SR)
    out = np.zeros((n, 2), "float32")
    with sf.SoundFile(path) as f:
        if f.samplerate != SR:
            raise ValueError(f"{path} has a different sampling rate")
        f.seek(max(0, i))
        offset = max(0, -i)
        data = f.read(n - offset, dtype="float32", always_2d=True)
        out[offset : offset + len(data)] = data
    return out


def cut(name, a, b, sources, ffmpeg):
    n = round((b - a) * SR)
    clips = []
    for source in sources:
        y = source(a, n).copy()
        ramp = np.linspace(0, 1, round(0.023 * SR), dtype="float32")[:, None]
        y[: len(ramp)] *= ramp
        y[-len(ramp) :] *= ramp[::-1]
        rms = float(np.sqrt(np.mean(y * y, dtype=np.float64)))
        if rms < 1.0e-6:
            raise ValueError("Silent segment in " + name)
        clips.append(y / rms)
    gap = round(0.8 * SR)
    zeros = np.zeros((gap, 2), "float32")
    signal = np.concatenate([x for i, c in enumerate(clips) for x in ((zeros, c) if i else (c,))])
    signal *= 0.86 / np.max(np.abs(signal))
    return {
        **encode(signal, OUTPUT / name, ffmpeg),
        "source_seconds": [round(a, 5), round(b, 5)],
        "switches_seconds": [round(i * (n + gap) / SR, 5) for i in range(1, len(clips))],
    }


def make_pdf(rc):
    with TemporaryDirectory(dir=OUTPUT) as tmp:
        target = Path(tmp) / "Full_Score.pdf"
        command(
            [
                rc["musescore"],
                "-t",
                "--sound-profile",
                "MuseScore Basic",
                "-o",
                target,
                OUTPUT / "Full_Score.musicxml",
            ],
            RUN / "logs/musescore-pdf.log",
            300,
        )
        if not target.is_file() or target.stat().st_size < 10000:
            raise ValueError("MuseScore did not produce the score")
        target.replace(OUTPUT / target.name)


def sample_tuning(bank):
    import librosa

    samples = []
    for program, pitch in [(0, 55), (0, 60), (0, 63), (0, 69), (73, 65), (73, 77), (73, 80)]:
        y = bank.tone(0, program, pitch, 77, 1.4).mean(axis=1)[round(0.19 * SR) : round(0.97 * SR)]
        expected = 440 * 2 ** ((pitch - 69) / 12)
        f0 = librosa.yin(y, fmin=70., fmax=1500., sr=SR, frame_length=4096, hop_length=512)
        peak = float(np.median(f0[5:-5]))
        samples.append(
            dict(
                program=program,
                midi=pitch,
                observed_hz=round(peak, 3),
                cents=round(1200 * np.log2(peak / expected), 2),
            )
        )
    return samples


def publish():
    s = read_json(RUN / "score.json")
    e = read_json(RUN / "evidence.json")
    v = read_json(RUN / "validation.json")
    frozen = read_json(RUN / "frozen.json")
    assert digest(s) == v["score_digest"] == frozen["score_digest"] and not v["errors"]
    cfg = read_json(RUN / "config.json")
    rc = cfg["render"]
    OUTPUT.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=OUTPUT) as tmp:
        xml = Path(tmp) / "Full_Score.musicxml"
        mid = Path(tmp) / "Full_Score.mid"
        musicxml(s, xml)
        midi(s, mid)
        issues = audit_notation(s, xml, mid)
        if issues:
            raise ValueError(issues)
        for path in (xml, mid):
            path.replace(OUTPUT / path.name)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pdf = pool.submit(make_pdf, rc)
        bank = SampleBank(Path(rc["soundfont"]))
        length = round((s["timing"]["anchors"][-1]["seconds"] + 2.3) * SR)
        mix = np.zeros((length, 2), dtype="float32")
        rhythm = np.zeros_like(mix)
        gains = dict(Lead=1.0, Soprano=0.63, Alto=0.66, Tenor=0.65, Bass=0.88, Whistle=0.98, VP=0.71)
        lead_excerpt = flute_excerpt = None
        for p in PARTS:
            buf = sample_stem(s, p, bank, 0, length, SR)
            if not np.isfinite(buf).all() or np.max(abs(buf)) < 1.0e-6:
                raise ValueError("Invalid stem " + p)
            buf *= gains[p]
            # Give an exposed singer the foreground level of the soloist.
            if p in ("Soprano", "Alto", "Tenor"):
                for sec in read_json(RUN / "form.json"):
                    if sec["name"] not in (
                        "Opening",
                        "Piano pickup",
                        "Piano coda",
                        "Instrumental transition",
                        "Vocalise",
                        "Layered vocalise",
                    ):
                        continue
                    bar1 = s["bars"][sec["first"] - 1]
                    bar2 = s["bars"][sec["last"] - 1]
                    a = bar1["start_tick"]
                    b = bar2["start_tick"] + bar2["duration_ticks"]
                    if any(
                        q["role"] in ("piano", "vocal_backing") and a <= q["start"] < b
                        for q in sound_events(s, p)
                    ):
                        x, y = seconds(s["timing"], [a, b])
                        buf[round(x * SR) : round(y * SR)] *= 1.35
            mix += buf
            if p in ("Bass", "VP"):
                rhythm += buf
            if p == "Lead":
                lead_excerpt = buf[round(18.65 * SR) : round(18.65 * SR) + round(13 * SR)].copy()
            if p == "Whistle":
                flute_excerpt = buf[round(66.8 * SR) : round(66.8 * SR) + round(23.5 * SR)].copy()
            print("rendered", p, len(sound_events(s, p)), flush=True)
            del buf
        mix *= 0.88 / np.max(np.abs(mix))
        audios = {"Full_Mix.mp3": encode(mix, OUTPUT / "Full_Mix.mp3", rc["ffmpeg"])}
        original = lambda a, n: read_clip(RECORDING, a, n)
        full = lambda a, n: mix[round(a * SR) : round(a * SR) + n]
        previous = PARENT.parents[2] / "outputs/EYKM_Prime_GLM54_From_Audio/Full_Mix.mp3"
        old_origin = read_json(PARENT / "score.json")["timing"]["anchors"][0]["seconds"]
        old = lambda a, n: read_clip(previous, a, n, old_origin)
        stems = lambda a, n: read_clip(STEMS / "bass.wav", a, n) + read_clip(STEMS / "drums.wav", a, n)
        vocal = lambda a, n: read_clip(STEMS / "vocals.wav", a, n)
        jobs = [
            ("01_Intro_Original_Old_New.mp3", 0.0, 19.3, [original, old, full]),
            ("02_Verse_OriginalVocal_NewLead.mp3", 18.65, 31.65, [vocal, lambda a, n: lead_excerpt]),
            ("03_Flute_Original_NewWhistle.mp3", 66.8, 90.3, [original, lambda a, n: flute_excerpt]),
            (
                "04_Groove_Original_NewBassVP.mp3",
                113.27,
                124.70,
                [stems, lambda a, n: rhythm[round(a * SR) : round(a * SR) + n]],
            ),
        ]
        for name, a, b, sources in jobs:
            audios[name] = cut(name, a, b, sources, rc["ffmpeg"])
        tuning = sample_tuning(bank)
        pdf.result()
    measured = compare()
    receipts = [json.loads(a) for a in (RUN / "events.jsonl").read_text().splitlines() if a.strip()]
    llm = [n for n in receipts if n["event"] == "llm_response"]
    report = dict(
        title=s["title"],
        source_sha256=e["audio_sha256"],
        frozen_score=digest(s),
        human_score_used_as_transcription_input=False,
        previous_audio_derived_chord_roots_used_as_weak_prior=True,
        compare=measured,
        validated_range=v["scope"],
        score_bars_including_pickup=len(s["bars"]),
        structure_errors=v["errors"],
        notation_discrepancies=issues,
        source_register_whistle_shift_semitones=-12,
        sonority=v["sonority"],
        warning_counts=dict(Counter(n["code"] for n in v["warnings"])),
        samples_tuning=tuning,
        audio_original_in_full_mix=False,
        full_audio_clock_origin=0,
        voices="MS Basic piano, flute and GM percussion samples",
        audio=audios,
        prior_glm_score="eykm-prime-glm54-from-audio-01",
        this_revision_provider="Prime",
        this_revision_model="z-ai/glm-5.4",
        this_revision_api_cost_usd=round(sum(n.get("cost_usd") or 0 for n in llm), 8),
        human_review_completed=False,
    )
    write_json(OUTPUT / "Recording_Checks.json", report)
    who = Store(RUN)
    cfg["analysis"]["timing_file"] = str(WORK / "recording-tempo.json")
    who.write("config.json", cfg)
    inp = RUN / "input/source.flac"
    inp.parent.mkdir(exist_ok=True)
    if not inp.exists():
        os.link(RECORDING, inp)
    who.write(
        "state.json",
        dict(
            version="0.1.0",
            status="exported_draft_needs_review",
            input="input/source.flac",
            input_sha256=e["audio_sha256"],
            config_hash=digest(cfg),
            score_digest=digest(s),
            evidence_hash=digest(e),
            human_listening_review=False,
            export="exports/recording-revision",
            listening_copy=str(OUTPUT),
        ),
    )
    who.write(
        "exports/recording-revision/manifest.json",
        dict(
            score_revision=s["revision"],
            score_digest=digest(s),
            files={p.name: sha256(p) for p in OUTPUT.iterdir() if p.is_file()},
        ),
    )
    print(OUTPUT, flush=True)


if __name__ == "__main__":
    publish()
