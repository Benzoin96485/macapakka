"""Read independent stem transcriptions on the recording clock; keep attribution provisional."""

import json
import shutil
import subprocess
import tempfile
from bisect import bisect_right
from collections import Counter, defaultdict
from functools import lru_cache
from html import escape
from importlib.metadata import version
from pathlib import Path

from . import audio_worker
from .fidelity import inspect_fidelity, section_ranges
from .music import empty_score, playback_seconds, playback_timing, seconds_to_tick, tick_to_seconds
from .storage import digest, read_json, sha256, write_json

# Both stem families derive from the same mixture. Agreement is acoustic support,
# never independent ground truth or proof that the instrument is correctly identified.
VIEW_NAMES = {
    "mix": "原曲",
    "score": "上一版编曲",
    "demucs/piano": "Demucs 钢琴",
    "demucs/vocals": "Demucs 人声",
    "demucs/other": "Demucs 其他（含长笛候选）",
    "demucs/bass": "Demucs 低音",
    "demucs/guitar": "Demucs 吉他",
    "bs/vocals": "BS-RoFormer 人声",
    "bs/accompaniment": "BS-RoFormer 伴奏",
}
DEM_CLASS = {
    "lead": "vocals",
    "backing": "vocals",
    "flute": "other",
    "vocals": "vocals",
    "piano": "piano",
    "guitar": "guitar",
    "bass": "bass",
    "other": "other",
    "mix": "other",
}
ATTACK_TOLERANCE = 0.12


def transcribed_view(path, view, cache):
    signature = {
        "stem_sha256": sha256(path),
        "backend": "basic_pitch",
        "package_version": version("basic-pitch"),
        "adapter_sha256": sha256(audio_worker.__file__),
        "layer": view.rsplit("/", 1)[-1],
    }
    cache_path = cache / (digest(signature) + ".json")
    if cache_path.exists():
        cached = read_json(cache_path)
        if cached["signature"] != signature:
            raise ValueError("Transcription cache identity mismatch")
        return cached["notes"], signature
    print("Transcribing " + view, flush=True)
    notes = audio_worker.transcribe(path, signature["layer"], "basic_pitch")
    write_json(cache_path, {"signature": signature, "notes": notes})
    return notes, signature


def match_note(note, candidates, starts):
    """Keep sustained pitch, absolute-pitch attacks and octave alternatives distinct."""
    pitch = note.get("source_pitch", note["pitch"])
    a, b = note["start"], note["end"]
    # The caller indexes by pitch; long notes can start anywhere before the target.
    end_index = bisect_right(starts, a + ATTACK_TOLERANCE)
    matches = []
    for n in candidates[:end_index]:
        overlap = max(0, min(b, n["end"]) - max(a, n["start"]))
        if overlap < min(0.05, 0.4 * (b - a), 0.4 * (n["end"] - n["start"])):
            continue
        delta = n["pitch"] - pitch
        if abs(delta) not in (0, 12):
            continue
        error = n["start"] - a
        status = (
            ("attack" if abs(error) <= ATTACK_TOLERANCE else "sustain_only")
            if delta == 0
            else "octave_candidate"
        )
        matches.append(
            (
                {"attack": 0, "sustain_only": 1, "octave_candidate": 2}[status],
                abs(error),
                -overlap,
                {
                    "status": status,
                    "id": n["id"],
                    "pitch": n["pitch"],
                    "start": n["start"],
                    "end": n["end"],
                    "confidence": n["confidence"],
                    "onset_error_s": round(error, 3),
                },
            )
        )
    return min(matches, key=lambda m: m[:3])[-1] if matches else {"status": "no_match"}


def check_alignment(source, views, family):
    """Check duration and waveform lag of recombined estimates at several places."""
    from math import gcd

    import numpy as np
    import soundfile as sf
    from scipy.signal import correlate, correlation_lags, resample_poly

    info = sf.info(source)
    for name, path in views.items():
        if abs(sf.info(path).duration - info.duration) > 0.06:
            raise ValueError(f"Different duration for {family}/{name}")
    sr = 11025

    def read(path, t):
        with sf.SoundFile(path) as f:
            f.seek(round(t * f.samplerate))
            m = f.read(round(1.5 * f.samplerate), dtype="float32", always_2d=True).mean(axis=1)
            d = gcd(sr, f.samplerate)
            return resample_poly(m, sr // d, f.samplerate // d)

    samples = []
    for frac in (0.12, 0.36, 0.59, 0.83):
        t = max(0, (info.duration - 1.5) * frac)
        orig = read(source, t)
        stems = [read(path, t) for path in views.values()]
        count = min(map(len, [orig, *stems]))
        original = orig[:count]
        combined = sum(s[:count] for s in stems)
        denom = float(np.linalg.norm(original) * np.linalg.norm(combined))
        if denom < 1e-8:
            continue
        correlation = correlate(original, combined, mode="full", method="fft") / denom
        lags = correlation_lags(count, count)
        within = abs(lags) <= int(sr * 0.25)
        k = int(np.argmax(correlation[within]))
        samples.append(
            {
                "at_s": round(t, 3),
                "lag_ms": round(float(lags[within][k]) * 1000 / sr, 2),
                "correlation": round(float(correlation[within][k]), 4),
            }
        )
    if len(samples) < 2 or any(abs(s["lag_ms"]) > 20 or s["correlation"] < 0.70 for s in samples):
        raise ValueError(f"{family} failed the recording alignment check: {samples}")
    return samples


def notation_comparison(score, evidence, views):
    bars = score["bars"]
    starts = [b["start_tick"] for b in bars]

    def bar_number(t):
        return bisect_right(starts, seconds_to_tick(evidence, t) + 1e-5)

    indices = {}
    for view, rows in views.items():
        pitches = defaultdict(list)
        for n in rows:
            pitches[n["pitch"]].append(n)
        indices[view] = pitches

    @lru_cache(None)
    def pool(view, pitch):
        pitches = indices[view]
        rows = sorted(
            (n for p in (pitch - 12, pitch, pitch + 12) for n in pitches[p]), key=lambda n: n["start"]
        )
        return rows, [n["start"] for n in rows]

    checked, matches, used = [], defaultdict(list), defaultdict(set)
    for n in sorted(evidence["notes"], key=lambda n: n["start"]):
        layer = DEM_CLASS.get(n["source"])
        bar = bar_number(n["start"])
        if not layer or not 1 <= bar <= len(bars):
            continue
        bs = "bs/vocals" if layer == "vocals" else "bs/accompaniment"
        checks = {}
        for view in ("demucs/" + layer, bs):
            if view not in indices:
                continue
            result = match_note(n, *pool(view, n.get("source_pitch", n["pitch"])))
            checks[view] = result
            if result["status"] == "attack":
                group = (view, n["source"], n.get("attribution", "transcriber_candidate"), result["id"])
                matches[group].append(result)
        checked.append(
            {
                "id": n["id"],
                "bar": bar,
                "start": n["start"],
                "end": n["end"],
                "source": n["source"],
                "basis": n.get("attribution", "transcriber_candidate"),
                "source_pitch": n.get("source_pitch", n["pitch"]),
                "adaptation_pitch": n["pitch"],
                "available_views": len(checks),
                "checks": checks,
            }
        )
    # Duplicate or closely spaced reference events may point to one detected attack.
    # Separate independent source tables, but credit a detection once within each table.
    for (view, _, _, detected), group in matches.items():
        ordered = sorted(group, key=lambda m: abs(m["onset_error_s"]))
        used[view].add(detected)
        for duplicate in ordered[1:]:
            duplicate["status"] = "shared_detection"
    for n in checked:
        n["view_attacks"] = sum(m["status"] == "attack" for m in n["checks"].values())
    additions = {}
    for view, rows in views.items():
        additions[view] = [
            {
                "bar": bar_number(n["start"]),
                "start": n["start"],
                "end": n["end"],
                "pitch": n["pitch"],
                "id": n["id"],
                "confidence": n["confidence"],
            }
            for n in rows
            if n["id"] not in used[view] and 1 <= bar_number(n["start"]) <= len(bars)
        ]
    sections = []
    for label, a, b in section_ranges(bars):
        rows = [n for n in checked if a <= n["bar"] <= b]
        layers = {}
        for layer in sorted({n["source"] for n in rows}):
            notes = [n for n in rows if n["source"] == layer]
            layers[layer] = {
                "total": len(notes),
                "two_view_attacks": sum(n["view_attacks"] == 2 for n in notes),
                "one_view_attacks": sum(n["view_attacks"] == 1 for n in notes),
                "no_matched_attack": sum(n["available_views"] > 0 and not n["view_attacks"] for n in notes),
                "unmeasured": sum(n["available_views"] == 0 for n in notes),
                "bases": dict(Counter(n["basis"] for n in notes)),
            }
        sections.append(
            {
                "section": label,
                "bars": [a, b],
                "layers": layers,
                "additional_candidates": {
                    v: sum(a <= n["bar"] <= b for n in ns) for v, ns in additions.items()
                },
            }
        )
    return {"notes": checked, "additional_candidates": additions, "sections": sections}


def preview_audio(source, target, origin, duration):
    """Crop PCM before encoding; all stems use the same clock and gain."""
    import soundfile as sf

    with sf.SoundFile(source) as f:
        first = round(origin * f.samplerate)
        frames = min(round(duration * f.samplerate), len(f) - first)
        if first < 0 or frames <= 0:
            raise ValueError("Score clock outside recording")
        f.seek(first)
        args = [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "f32le",
            "-ar",
            str(f.samplerate),
            "-ac",
            str(f.channels),
            "-i",
            "pipe:0",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
            str(target),
        ]
        with subprocess.Popen(args, stdin=subprocess.PIPE) as process:
            while frames > 0:
                data = f.read(min(frames, 65536), dtype="float32", always_2d=True)
                process.stdin.write(data.astype("<f4", copy=False).tobytes())
                frames -= len(data)
            process.stdin.close()
            if process.wait():
                raise RuntimeError("Could not encode listening preview")


def listening_page(root, score, tracks, sections, examples=(), *, questions=(), filename="index.html", records_prefix="", attack_observations=()):
    origin = tick_to_seconds(score, 0)
    times = [round(tick_to_seconds(score, b["start_tick"]) - origin, 6) for b in score["bars"]]
    times.append(
        round(
            tick_to_seconds(score, score["bars"][-1]["start_tick"] + score["bars"][-1]["duration_ticks"])
            - origin,
            6,
        )
    )
    score_origin=playback_seconds(score,0)
    boundaries=[b["start_tick"] for b in score["bars"]]+[score["timing"]["anchors"][-1]["tick"]]
    performed=[round(playback_seconds(score,t)-score_origin,6) for t in boundaries]
    points=sorted({q["tick"] for clock in (score["timing"],playback_timing(score)) for q in clock["anchors"]})
    clocks=[[round(tick_to_seconds(score,t)-origin,6),round(playback_seconds(score,t)-score_origin,6)] for t in points]
    options = "".join(
        f'<option value="{escape(path, quote=True)}">{escape(VIEW_NAMES[name])}</option>'
        for name, path in tracks.items()
    )
    choices = "".join(
        f'<option data-first="{s["bars"][0]}" data-last="{s["bars"][1]}">{escape(s["section"])} · {s["bars"][0]}–{s["bars"][1]}</option>'
        for s in sections
    )
    rows = []
    for s in sections:
        detail = " · ".join(
            f"{escape(layer)} {v['two_view_attacks']}/{v['total']}" for layer, v in s["layers"].items()
        )
        rows.append(
            f"<tr><td>{escape(s['section'])}</td><td>{s['bars'][0]}–{s['bars'][1]}</td><td>{detail or '无候选'}</td></tr>"
        )
    examples_html = ""
    if examples:
        links = " · ".join(
            f'<a href="{escape(path, quote=True)}">{escape(label)}</a>' for label, path in examples
        )
        examples_html = f"<p>{links}</p>"
    question_rows = []
    for q in questions:
        first,last=q["bars"]
        text=escape(" ".join(q["questions"]))
        question_rows.append(f'<tr><td><button class="listen-question" data-first="{first}" data-last="{last}">'
                             f'{first}–{last}</button></td><td>{text}</td><td>{q["unconfirmed_attacks"]} / {q["expected_attacks"]}</td></tr>')
    questions_html = ('<h2>按听辨问题播放</h2><table><tr><th>小节</th><th>听什么</th>'
                      '<th>缺少双分轨起音支持 / 现有候选</th></tr>'+''.join(question_rows)+'</table>') if questions else ""
    spectral_rows = [[n["bar"],n.get("adjacent_bar") or 0,n["seconds"],[v["pitch"] for v in n["candidates"]]] for n in attack_observations]
    spectral_html = ('<details id="spectrum"><summary>选段内原混音的瞬态与音高候选</summary>'
                     '<p>点时间可定位。音名按起音前后增加的能量排列，一个瞬态可能包含多件乐器。时间从原录音开头算起。离小节线 30 毫秒以内的瞬态在两侧都能查看。</p>'
                     '<div id="peaks"></div></details>') if spectral_rows else ""
    html = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>原曲与编曲逐段对听</title><style>
body{{font:17px/1.65 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1.25rem;color:#19342f}}h1{{font:2rem Georgia,serif}}label{{display:inline-block;margin:.3rem .8rem .3rem 0}}select,input,button{{font:inherit}}input[type=number]{{width:4rem}}audio{{width:100%;margin:1rem 0}}td,th{{padding:.4rem;text-align:left;border-bottom:1px solid #c4cfc7}}a{{color:#176455}}</style>
<h1>原曲与编曲逐段对听</h1><p>{escape(score["title"])} · {len(score["bars"])} 小节</p>
<label>声轨 <select id="track">{options}</select></label><label>乐段 <select id="section">{choices}</select></label><br>
<label>从第 <input id="first" type="number" value="1" min="1" max="{len(times) - 1}"> 小节</label>
<label>至第 <input id="last" type="number" value="{sections[0]["bars"][1]}" min="1" max="{len(times) - 1}"> 小节</label>
<button id="go">播放选段</button> <label><input type="checkbox" id="loop" checked> 循环</label>
<audio id="player" controls preload="metadata" src="{escape(next(iter(tracks.values())), quote=True)}"></audio>
<p>切换声轨会回到同一谱面位置。钢琴、吉他和“其他”分轨可能串音。两个人声分轨都包含主唱与伴唱。</p>
{questions_html}
{spectral_html}
<details><summary>逐段音高与起音比对</summary><p>每项显示两个分离版本都匹配的候选数 / 已检查候选数。比较采用录音中的绝对音高和 120 毫秒起音容差。同一识谱器分析两种分离结果，这个比例不能当作扒谱准确率。</p>
<table><tr><th>乐段</th><th>小节</th><th>按来源</th></tr>{"".join(rows)}</table></details>
{examples_html}<p><a href="{escape(records_prefix, quote=True)}score-review.json">谱面检查</a> · <a href="{escape(records_prefix, quote=True)}source-review.json">逐音记录及待核候选</a></p>
<script>
const times={json.dumps(times)}, player=document.querySelector("#player"), track=document.querySelector("#track"),
section=document.querySelector("#section"), first=document.querySelector("#first"), last=document.querySelector("#last"), loop=document.querySelector("#loop");
const performed={json.dumps(performed)}, clocks={json.dumps(clocks)}, scoreTrack={json.dumps(tracks.get("score"))};
let seek=null,resume=false,scorePlaying=track.value===scoreTrack;
function mapped(t,fromScore,toScore){{if(fromScore===toScore)return t;
const x=+fromScore,y=+toScore;
for(let i=1;i<clocks.length;i++){{const a=clocks[i-1],b=clocks[i];
if(t<=b[x])return a[y]+(b[y]-a[y])*Math.max(0,(t-a[x])/(b[x]-a[x]));}}
return clocks[clocks.length-1][y];}}
function range(){{const a=Math.max(1,Math.min(times.length-1,Number(first.value)||1));
const b=Math.max(a,Math.min(times.length-1,Number(last.value)||a));const grid=scorePlaying?performed:times;return [grid[a-1],grid[b]];}}
function position(t){{if(player.readyState)player.currentTime=t;else seek=t;}}
function play(){{player.play().catch(()=>{{}});}}
track.onchange=()=>{{const t=seek??player.currentTime;resume=!player.paused||resume;const next=track.value===scoreTrack;seek=mapped(t,scorePlaying,next);scorePlaying=next;player.src=track.value;player.load();}};
player.onloadedmetadata=()=>{{if(seek!==null){{player.currentTime=seek;seek=null;}}if(resume){{resume=false;play();}}}};
section.onchange=()=>{{const s=section.selectedOptions[0];first.value=s.dataset.first;last.value=s.dataset.last;position(range()[0]);}};
for(const btn of document.querySelectorAll('.listen-question'))btn.onclick=()=>{{
first.value=btn.dataset.first;last.value=btn.dataset.last;
section.selectedIndex=[...section.options].findIndex(o=>Number(o.dataset.first)<=Number(first.value)&&Number(o.dataset.last)>=Number(last.value));
position(range()[0]);play();}};
document.querySelector("#go").onclick=()=>{{position(range()[0]);play();}};
function repeat(){{const [a,b]=range();if(loop.checked&&player.currentTime>=b){{position(a);play();}}}}
player.ontimeupdate=repeat;player.onended=repeat;
const spectral={json.dumps(spectral_rows)},pitchNames=['C','D♭','D','E♭','E','F','F♯','G','A♭','A','B♭','B'];
function showPeaks(){{const panel=document.querySelector('#peaks');if(!panel)return;panel.replaceChildren();
for(const [bar,adj,t,pitches] of spectral){{if((bar<+first.value||bar>+last.value)&&(adj<+first.value||adj>+last.value))continue;
const row=document.createElement('p'),btn=document.createElement('button');btn.textContent=t.toFixed(3)+' s';
btn.onclick=()=>{{position(mapped(Math.max(0,t-{origin}-.12),false,scorePlaying));play();}};row.append(btn,document.createTextNode('  '+
(pitches.map(p=>pitchNames[p%12]+(Math.floor(p/12)-1)).join(' · ')||'音高线索弱或正在衰减')));panel.append(row);}}
if(!panel.childElementCount)panel.textContent='选段内没有检测到瞬态。';}}
if(spectral.length){{for(const el of [first,last,section])el.addEventListener('change',showPeaks);
for(const el of document.querySelectorAll('.listen-question'))el.addEventListener('click',showPeaks);showPeaks();}}
</script></html>'''
    (root / filename).write_text(html, encoding="utf-8")


def review_audio(store, source, output, demucs=None, bs_roformer=None, render_dir=None, cache=None):
    import soundfile as sf

    evidence = store.read("evidence.json")
    has_score = store.path("score.json").is_file()
    score = store.read("score.json") if has_score else empty_score(evidence, source.stem)
    source_hash = sha256(source)
    if source_hash != score["source_sha256"] or source_hash != evidence["audio_sha256"]:
        raise ValueError("Recording differs from score or transcription evidence")
    if not demucs and not bs_roformer:
        raise ValueError("Supply at least one full-length separation")
    if output.exists():
        raise ValueError("Choose a new directory for the listening review")
    paths, sync = {}, {}
    if demucs:
        files = {
            p.stem: p
            for p in demucs.glob("*.wav")
            if p.stem in ("other", "vocals", "piano", "drums", "guitar", "bass")
        }
        if not {"other", "bass", "vocals", "drums"}.issubset(files):
            raise ValueError("Supply one complete four- or six-stem Demucs split with its original gains")
        sync["demucs"] = check_alignment(source, files, "Demucs")
        paths.update({"demucs/" + name: p for name, p in files.items() if name != "drums"})
    model_manifest = None
    if bs_roformer:
        model_manifest = read_json(bs_roformer / "views.json")
        if model_manifest["source_sha256"] != source_hash:
            raise ValueError("BS-RoFormer views belong to another recording")
        files = {name: bs_roformer / (name + ".wav") for name in ("vocals", "accompaniment")}
        for name, p in files.items():
            if sha256(p) != model_manifest["files"][name]:
                raise ValueError("BS-RoFormer stem checksum mismatch")
        sync["bs"] = check_alignment(source, files, "BS-RoFormer")
        paths.update({"bs/" + name: p for name, p in files.items()})
    if render_dir:
        if digest(read_json(render_dir / "score.json")) != digest(score):
            raise ValueError("The audition render belongs to a different score")
        if not (render_dir / "audio/Full_Mix.mp3").is_file():
            raise ValueError("The audition render has no full mix")
    cache = cache or store.path("work/view-transcriptions")
    views, signatures = {}, {}
    for name, path in paths.items():
        views[name], signatures[name] = transcribed_view(path, name, cache)
    result = notation_comparison(score, evidence, views)
    result.update(
        source_sha256=source_hash,
        evidence_digest=digest(evidence),
        score_digest=digest(score) if has_score else None,
        bs_model=model_manifest,
        transcriptions=signatures,
        alignment_windows=sync,
        matching={
            "onset_tolerance_seconds": ATTACK_TOLERANCE,
            "pitch": "absolute MIDI",
            "octave_match_counts": False,
        },
        human_listening_verified=False,
    )
    structural = inspect_fidelity(score, evidence)
    origin = tick_to_seconds(score, 0)
    final = score["bars"][-1]
    duration = tick_to_seconds(score, final["start_tick"] + final["duration_ticks"]) - origin
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        folder = Path(temp) / "review"
        audio = folder / "audio"
        audio.mkdir(parents=True)
        tracks = {"mix": "audio/source.mp3"}
        preview_audio(source, folder / tracks["mix"], origin, duration)
        if render_dir:
            tracks["score"] = "audio/score.mp3"
            shutil.copyfile(render_dir / "audio/Full_Mix.mp3", folder / tracks["score"])
        for name in VIEW_NAMES:
            if name in paths:
                tracks[name] = "audio/" + name.replace("/", "-") + ".mp3"
                preview_audio(paths[name], folder / tracks[name], origin, duration)
        result["preview"] = {
            "recording_origin_seconds": origin,
            "duration_seconds": duration,
            "tracks": tracks,
            "recording_frames": sf.info(source).frames,
        }
        write_json(folder / "source-review.json", result)
        write_json(folder / "score-review.json", structural)
        from .form import build_form, targets_for
        from .acoustic_attacks import observations_for
        questions = []
        if store.path("work/review-targets.json").is_file() or evidence.get("review_targets"):
            form=build_form(evidence,store.read("config.json")["arrangement"]["window_bars"],result,targets_for(store,evidence))
            questions=[r for r in form["review_queue"] if r["questions"]]
        acoustic=observations_for(store,evidence)
        listening_page(folder,score,tracks,result["sections"],questions=questions,attack_observations=(acoustic or {}).get("observations",[]))
        folder.rename(output)
    store.write("work/source-review.json", result)
    return output / "index.html"
