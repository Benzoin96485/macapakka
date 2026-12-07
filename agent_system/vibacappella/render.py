"""Render an actual seven-part rehearsal package; missing backends fail explicitly."""
from pathlib import Path
import json
import sys

from .export import musicxml, playback_assignment
from .music import PARTS, playback_seconds, playback_timing, sound_events
from .storage import Store, command, sha256, write_json


MIX_GAINS = {"Lead": 1., "Soprano": .75, "Alto": .7, "Tenor": .7, "Bass": .95, "VP": .6, "Whistle": .95}


def sample_stem(score, part, bank, origin, length, sr):
    """Render the same performance at the full-score or an excerpt's recording origin."""
    import numpy as np
    out = np.zeros((length,2),np.float32)
    _, program = playback_assignment(part)
    for ev in sound_events(score,part):
        a = playback_seconds(score,ev["start"])-origin
        b = playback_seconds(score,ev["end"])-origin
        if a >= length/sr:
            break
        if b < -2:
            continue
        tone = bank.tone(128 if part=="VP" else 0, program,
                         ev["pitch"],ev["velocity"],max(.04,b-a-.025))
        offset = round(a*sr)
        start, first = max(0,offset),max(0,-offset)
        count = min(len(tone)-first,length-start)
        if count>0:
            out[start:start+count] += tone[first:first+count]
    out *= .32 if part=="VP" else .8 if part=="Whistle" else 12.
    from .ensemble_expression import apply_gain
    apply_gain(out, score, part, origin, sr)
    return out


def compare_bars(original, revised, cfg, start, end, output, revised_output=None):
    if (not 1<=start<=end<=len(original["bars"]) or
            any(original[k]!=revised[k] for k in ("source_sha256","bars","timing"))):
        raise ValueError("Choose an excerpt from two scores on the same recording clock")
    windows = []
    for score in (original, revised):
        first, last = score["bars"][start-1], score["bars"][end-1]
        windows.append((playback_seconds(score, first["start_tick"]),
                        playback_seconds(score, last["start_tick"] + last["duration_ticks"])))
    return dict(bars=[start, end], **render_comparison((original, revised), cfg, windows, output, revised_output))


def render_comparison(scores, cfg, windows, output, revised_output=None):
    from contextlib import ExitStack
    import os
    import numpy as np
    import subprocess
    import tempfile
    from .samples import SampleBank, SR
    outputs = [output] if revised_output is None else [output, revised_output]
    if len({p.resolve() for p in outputs}) != len(outputs) or any(p.exists() for p in outputs):
        raise ValueError("Choose distinct, new excerpt output files")
    bank = SampleBank(Path(cfg["render"]["soundfont"]))
    pair = []
    for score, (a, b) in zip(scores, windows, strict=True):
        length = round((b-a)*SR)
        mix = sum(sample_stem(score,p,bank,a,length,SR)*MIX_GAINS[p] for p in PARTS)
        mix[-min(256,length):] *= np.linspace(1,0,min(256,length))[:,None]
        pair.append(mix)
    pcm=np.concatenate([pair[0],np.zeros((round(.8*SR),2),np.float32),pair[1]])
    peak=float(np.max(np.abs(pcm)))
    if not np.isfinite(peak) or peak<=0:
        raise ValueError("Silent or invalid A/B render")
    gain = .91 / peak
    with ExitStack() as staging:
        staged = []
        for target, audio in zip(outputs, (pcm, pair[1])):
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = staging.enter_context(tempfile.TemporaryDirectory(dir=target.parent))
            encoded = Path(temp)/"excerpt.mp3"
            run = subprocess.run([cfg["render"]["ffmpeg"], "-nostdin", "-loglevel", "error", "-f", "f32le",
                                  "-ar", str(SR), "-ac", "2", "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a",
                                  "192k", str(encoded)], input=(audio*gain).astype("<f4",copy=False).tobytes())
            if run.returncode:
                raise RuntimeError("The audio excerpt could not be encoded")
            staged.append((encoded, target))
        with ExitStack() as rollback:
            for encoded, target in staged:
                os.link(encoded, target)
                rollback.callback(target.unlink)
            rollback.pop_all()
    return dict(one_pass_seconds=len(pair[0])/SR, revised_pass_seconds=len(pair[1])/SR,gap_seconds=.8,gain=gain)


def compare_review_audio(reference, released):
    """Compare the decoded complete mix across the 16- and 24-bit rehearsal encodings."""
    import numpy as np
    import soundfile as sf
    peak = 0.0
    with sf.SoundFile(reference) as reviewed, sf.SoundFile(released) as final:
        if (len(reviewed), reviewed.samplerate, reviewed.channels) != (len(final), final.samplerate, final.channels):
            raise ValueError("Released mix and reviewed take have different audio timelines")
        for block in reviewed.blocks(blocksize=65536, dtype="float32", always_2d=True):
            samples = final.read(len(block), dtype="float32", always_2d=True)
            peak = max(peak, float(np.max(np.abs(block-samples))))
        frames = len(final)
    if peak > 1.1 / 32768:
        raise ValueError("Released mix differs from the approved rehearsal beyond PCM rounding")
    return dict(frames=frames, max_sample_error=peak, reviewed_sha256=sha256(reference), released_sha256=sha256(released))


def render_audio(score, root, cfg):
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    rc = cfg["render"]
    sr = rc["sample_rate"]
    duration = playback_timing(score)["anchors"][-1]["seconds"]-playback_timing(score)["anchors"][0]["seconds"]+2.5
    length = round(duration*sr)
    stems, provenance = {}, {"backend": rc["audio_backend"], "sample_rate": sr,
        "seconds": duration, "original_audio_mixed_in": False, "voices": "Grand Piano",
        "whistle": "Flute", "VP": "GM drum channel 10", "human_listening_review": False}
    bank = None
    if rc["audio_backend"] == "samples":
        from .samples import SampleBank, SR
        if sr != SR:
            raise ValueError("The local sample backend requires sample_rate = 44100")
        if not rc["soundfont"] or not Path(rc["soundfont"]).is_file():
            raise ValueError("Configure render.soundfont with a local SF2/SF3 file")
        bank = SampleBank(Path(rc["soundfont"]))
        provenance.update(soundfont_sha256=bank.hash, engine_note="Local recorded-sample renderer, NOT the MuseScore engine; SF modulators are approximate")
    for p in PARTS:
        print("Rendering", p, flush=True)
        target = root/"audio"/(p+".wav")
        if bank is not None:
            origin = playback_timing(score)["anchors"][0]["seconds"]
            y = sample_stem(score,p,bank,origin,length,sr)
        else:
            temp = root/"audio"/(p+".render.wav")
            if rc["audio_backend"] == "musescore":
                if not rc["musescore"]:
                    raise ValueError("Configure render.musescore executable")
                argv = [rc["musescore"], "-o", temp, root/"scores"/(p+".musicxml")]
            else:
                if not Path(rc["soundfont"]).is_file():
                    raise ValueError("FluidSynth needs render.soundfont")
                argv = [rc["fluidsynth"], "-ni", "-r", str(sr), "-F", temp,
                        rc["soundfont"], root/"midi"/(p+".mid")]
            command(argv, root/"logs"/(p+"-audio.log"), rc["timeout_seconds"])
            z, rate = sf.read(temp, dtype="float32", always_2d=True)
            if rate != sr:
                from math import gcd
                divisor = gcd(sr, rate)
                z = resample_poly(z, sr//divisor, rate//divisor, axis=0)
            if z.shape[1] == 1:
                z = np.repeat(z, 2, axis=1)
            y = np.zeros((length, 2), np.float32)
            y[:min(length, len(z))] = z[:length, :2]
            temp.unlink()
        if not np.isfinite(y).all():
            raise ValueError("Non-finite samples in "+p)
        if sound_events(score, p) and np.max(np.abs(y)) < 1e-8:
            raise ValueError("Unexpected silent render in "+p)
        stems[p] = y
    gains = MIX_GAINS
    mixes = {"Full_Mix": sum(stems[p]*gains[p] for p in PARTS),
             "Without_Lead": sum(stems[p]*gains[p] for p in PARTS if p != "Lead")}
    mixes.update({p: y for p, y in stems.items()})
    for focus in PARTS:
        mixes["Focus_"+focus] = sum(stems[p]*gains[p]*(1.7 if p == focus else .3) for p in PARTS)
    metrics = {}
    # Use a common gain for all solo stems so they remain aligned and remixable.
    common = .91/max(1e-8, max(float(np.max(np.abs(y))) for y in mixes.values()))
    for name, y in mixes.items():
        scale = common if name in PARTS else .91/max(1e-8, float(np.max(np.abs(y))))
        y = y*scale
        target = root/"audio"/(name+".wav")
        sf.write(target, y, sr, subtype="PCM_24")
        metrics[name] = {"peak": float(np.max(np.abs(y))), "gain": scale, "frames": len(y),
                         "rms": float(np.sqrt(np.mean(y*y)))}
        if rc["mp3"]:
            command([rc["ffmpeg"], "-nostdin", "-v", "error", "-y", "-i", target,
                     "-c:a", "libmp3lame", "-b:a", "192k", target.with_suffix(".mp3")],
                    root/"logs"/(name+"-mp3.log"), rc["timeout_seconds"])
    provenance.update(metrics=metrics, sample_ids=bank.used if bank else None, stem_common_gain=common)
    write_json(root/"audio_render.json", provenance)
    # An in-place re-render of a historical export can still contain this retired mix.
    for suffix in (".wav", ".mp3"):
        (root / "audio" / ("Choir_Preview" + suffix)).unlink(missing_ok=True)
    return provenance


def main():
    store = Store(sys.argv[1])
    root = store.path(sys.argv[2])
    score, cfg = store.read("score.json"), store.read("config.json")
    render_audio(score, root, cfg)
    if score.get("composition_format") == "recording-reduction/1":
        from .rehearsal_auditions import render_auditions
        render_auditions(store, root, cfg)
    printed_parts = list(PARTS)
    if cfg["render"]["pdf_backend"] == "musescore":
        binary = cfg["render"]["musescore"]
        if not binary:
            raise ValueError("Configure render.musescore, or choose the explicit proof PDF backend")
        jobs = [{"in":str(root/"scores"/(label+".musicxml")), "out":str(root/"scores"/(label+".pdf"))}
                for label in ("Full_Score",*PARTS)]
        ensemble = any(d.get("tool") == "realize_ensemble" for d in score.get("decisions", []))
        if ensemble and not sound_events(score, "Whistle"):
            # Omit a tacet optional instrument from the printed conductor score.
            # Preserve the complete editable score, MIDI and all rehearsal parts.
            printed_parts.remove("Whistle")
            conductor_input = root / "logs" / "conductor.musicxml"
            musicxml(score, conductor_input, printed_parts)
            jobs[0]["in"] = str(conductor_input)
        job_file = root/"logs"/"pdf-job.json"
        write_json(job_file,jobs)
        command([binary,"-t","--sound-profile","MuseScore Basic","-j",job_file],
                root/"logs"/"pdf-job.log",cfg["render"]["timeout_seconds"])
        for job in jobs:
            output = Path(job["out"])
            if not output.is_file() or output.stat().st_size < 100:
                raise RuntimeError("MuseScore did not generate "+output.name)
    else:
        from .storage import worker_env
        command([cfg["render"]["pdf_python"] or sys.executable, "-m", "vibacappella.proof", str(store.root), str(root)],
                root/"logs/proof-pdf.log", cfg["render"]["timeout_seconds"], worker_env())
    # Inspect produced audio rather than assuming an encoder succeeded.
    import soundfile as sf
    expected = playback_timing(score)["anchors"][-1]["seconds"]-playback_timing(score)["anchors"][0]["seconds"]+2.5
    for p in (root/"audio").glob("*.wav"):
        if abs(sf.info(p).duration-expected) > .01:
            raise RuntimeError("Rendered audio duration mismatch: "+p.name)
    for p in (root/"audio").glob("*.mp3"):
        log = root/"logs"/(p.stem+"-probe.json")
        command([cfg["render"]["ffprobe"], "-v", "error", "-show_entries", "format=duration", "-of", "json", p], log, 30)
        if abs(float(json.loads(log.read_text())["format"]["duration"])-expected) > .12:
            raise RuntimeError("Encoded MP3 duration mismatch: "+p.name)
    reviewed_mix = {}
    if score.get("metrical_notation") and cfg["render"]["pdf_backend"] == "musescore":
        from .native_score import render_native
        reviewed_mix["native_score"] = render_native(score, root, cfg["render"])
    if (root/"gesture-review.json").is_file() and cfg["render"]["audio_backend"] == "samples":
        take = store.read("agent/phrase-score/gesture-review.json")["takes"]["final"]
        reviewed_mix["reviewed_mix"] = compare_review_audio(store.path("work/"+take["folder"]+"/audio/Full_Mix.wav"),
                                                            root/"audio/Full_Mix.wav")
    write_json(root/"render_validation.json", {**reviewed_mix, "passed": True, "conductor_pdf_parts": printed_parts, "wav_files": len(list((root/"audio").glob("*.wav"))),
        "pdf_files": len(list((root/"scores").glob("*.pdf"))), "pdf_backend": cfg["render"]["pdf_backend"],
        "mp3_files": len(list((root/"audio").glob("*.mp3"))),
        "audio_backend": cfg["render"]["audio_backend"], "human_listening_review": False})


if __name__ == "__main__":
    main()
