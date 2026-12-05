"""Rehearse Everytime You Kissed Me from its recording, the solo reference and section casts."""
import argparse
from bisect import bisect_right
from collections import defaultdict
from copy import deepcopy
from html import escape
from itertools import groupby
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import wave

import numpy as np

SYSTEM = Path(__file__).resolve().parents[1]
ROOT = SYSTEM.parent
sys.path.insert(0, str(SYSTEM))
from vibacappella.config import endpoint_config, load_config
from vibacappella.llm import Client
from vibacappella.arrange import arrange_bars, join_barline, replace_events, source_spans
from vibacappella.export import export_bundle
from vibacappella.music import DRUMS, GRID, PARTS, TPQ, contour_octave, empty_score, fill_rests, note, seconds_to_tick, sound_events, tick_to_seconds
from vibacappella.figures import exposed_figures
from vibacappella.phrasing import CHOIR, UPPER
from vibacappella.storage import Store, read_json, sha256, write_json
from vibacappella.validate import validate
from eykm_phrase_review import review
from eykm_phrase_sources import prepare

REFERENCE = SYSTEM / "runs/eykm-sonnet55-01"
RUN = SYSTEM / "runs/eykm-prime-full-phrases-01"
OUTPUT = ROOT / "outputs/EYKM_Full_Phrase_Arrangement"
PILOT = ROOT / "outputs/EYKM_Phrase_Pilot_v2/after"
CACHE = ROOT.parent / "vibacappella-claude/_work"


def sections(evidence):
    result = []
    for title, rows in groupby(evidence["bars"], key=lambda b: b["section"]):
        bars = list(rows)
        lo, hi = bars[0]["start_tick"], bars[-1]["start_tick"] + bars[-1]["duration_ticks"]
        a, b = tick_to_seconds(evidence, lo), tick_to_seconds(evidence, hi)
        notes = [n for n in evidence["notes"] if a <= n["start"] < b]
        chords = [h["candidates"][0]["symbol"] for h in evidence["harmonies"] if lo <= h["start_tick"] < hi]
        result.append(dict(section=title, start=bars[0]["number"], end=bars[-1]["number"],
                           seconds=round(a-evidence["timing"]["anchors"][0]["seconds"], 3),
                           opening_chords=chords[:4], cadence=chords[-3:],
                           piano_onsets=sum(n["source"] == "piano" for n in notes),
                           provisional_backing=sum(n["role"] == "backing_candidate" for n in notes)))
    return result


def plan(store, evidence):
    if store.path("section_plan.json").exists():
        return store.read("section_plan.json")
    cfg = load_config(SYSTEM / "examples/local-macos.toml")
    url, model, _ = endpoint_config(cfg)
    if urlsplit(url).hostname != "api.pinference.ai" or cfg["llm"]["api_key_env"] != "PRIME_API_KEY":
        raise ValueError("This arrangement requires the configured Prime Inference connection.")
    cfg["llm"]["max_output_tokens"] = min(14000, cfg["llm"]["max_output_tokens"])
    form = sections(evidence)
    enum = lambda choices: {"type": "string", "enum": list(choices)}
    fields = {"section": enum(s["section"] for s in form), "singer": enum(UPPER), "reply_singer": enum(UPPER),
              "gesture": enum(("line", "answer")), "reply_gesture": enum(("line", "answer")),
              "bass": enum(("pedal", "phrase_lift", "lilt")), "vp": enum(("silent", "brush", "waltz", "lift")),
              "density": {"type": "number", "minimum": .35, "maximum": .85}, "reason": {"type": "string"}}
    schema = {"type": "function", "function": {"name": "set_section_casts",
        "description": "Choose the cast and pulse for each section of the complete arrangement.",
        "parameters": {"type": "object", "properties": {"sections": {"type": "array", "items": {
            "type": "object", "properties": fields, "required": list(fields)}}}, "required": ["sections"]}}}
    messages = [{"role": "system", "content": (
        "You are arranging a real recording in 3/4 for one lead, SATB one singer per part, VP and occasional whistle. "
        "Call set_section_casts once for just the sections in the current batch. Make concise decisions. "
        "The singer and reply_singer own alternating phrases. "
        "A line carries a source gesture; an answer enters in a lead rest. Other singers voice the defining harmony. "
        "Pedal sustains the inversion; phrase_lift releases a bass figure near the phrase end; lilt adds movement in selected bars. "
        "VP brush is a light isolated accent, waltz is a bass/snare pulse with air, lift can add a soft third articulation. "
        "Prefer slightly more presence than the pilot while keeping one moving upper line, released ends, and independent pitches. "
        "Choose stronger choruses, and quieter verses and tag. Preserve the exposed piano theme on one singer per phrase in "
        "the introduction and epilogue. Only the flute interlude uses whistle. In the layered vocalise, voices take over the "
        "foreground; in the bridge let layers enter without multiplying the same melody. The eight-bar pilot at 89-96 uses "
        "a tenor suspension under song, an alto answer, a brief soprano figure, then a G pedal with C-B-A inside. "
        "Its contour and harmony will be kept. Give a short practical musical reason for each choice. Do not quote lyrics.")},
        {"role": "user", "content": json.dumps(form)}]
    store.write("planning_request.json", dict(model=model, form=form, messages=messages, schema=schema))
    store.log("prime_plan_request", model=model, host=urlsplit(url).hostname)
    client = Client(cfg, store)
    rows = []
    for index in range(0, len(form), 4):
        checkpoint = f"planning_batch_{index//4+1}.json"
        batch = form[index:index+4]
        if store.path(checkpoint).exists():
            rows.extend(store.read(checkpoint))
            continue
        messages[-1]["content"] = json.dumps(batch)
        message = client.complete(messages, [schema])
        calls = message.get("tool_calls") or []
        if len(calls) != 1 or calls[0]["function"]["name"] != "set_section_casts":
            raise ValueError("Prime did not return one section plan")
        items = json.loads(calls[0]["function"]["arguments"])["sections"]
        if [r["section"] for r in items] != [s["section"] for s in batch]:
            raise ValueError("Prime section order or coverage differs from the assigned batch")
        store.write(checkpoint, items)
        rows.extend(items)
    if len(rows) != len(form) or {s["section"] for s in rows} != {s["section"] for s in form}:
        raise ValueError("The plan must cover every section exactly once")
    for row in rows:
        if any(row[k] not in v["enum"] for k, v in fields.items() if "enum" in v):
            raise ValueError("Unsupported musical role in the Prime plan")
        if not .35 <= row["density"] <= .85 or not row["reason"].strip():
            raise ValueError("Invalid section density or reason")
    logged = [json.loads(line) for line in store.path("events.jsonl").read_text().splitlines()]
    usage = [r["usage"] for r in logged if r["event"] == "llm_response"]
    result = dict(provider="Prime Inference", model=model, sections=rows, response_usage=usage)
    store.write("section_plan.json", result)
    return result


def phrase_windows(section, features):
    lo, hi = section["start"], section["end"]
    cut = [lo]
    while cut[-1] <= hi:
        a = cut[-1]
        if a == 89:
            b = 97
        else:
            b = min(a+4, hi+1)
            if a < 89 <= b:
                b = 89
            # A new owner enters on a new gesture, after any continuing vowel.
            while b <= hi and any(n["tick"] < (b-1)*3*TPQ < n["stop"] for n in features):
                b += 1
        cut.append(b)
    return list(zip(cut[:-1], (b-1 for b in cut[1:])))


def register_feature(notes, singer):
    shift = contour_octave([n["pitch"] for n in notes], singer)
    for n in notes:
        n.setdefault("phrase_octaves", {})[singer] = shift


def rhythmic_sources(evidence, drums_path):
    bars = evidence["bars"]
    starts = [b["start_tick"] for b in bars]
    drums, bass = defaultdict(list), defaultdict(list)
    for d in evidence["drums"]:
        tick = round(seconds_to_tick(evidence, d["time"])/GRID)*GRID
        bar = bisect_right(starts, tick)
        if bar and tick < starts[-1]+bars[-1]["duration_ticks"]:
            drums[bar].append((tick-starts[bar-1], d))
    for a, b, n in source_spans(evidence):
        if n["source"] != "bass":
            continue
        i = bisect_right(starts, a)
        if i:
            bass[i].append((a-starts[i-1], b-starts[i-1], n))
    levels = {}
    with wave.open(str(drums_path), "rb") as recording:
        sr = recording.getframerate()
        if recording.getsampwidth() != 2:
            raise ValueError("The local drum-stem measurement expects PCM16")
        for b in bars:
            a = round(tick_to_seconds(evidence, b["start_tick"])*sr)
            end = round(tick_to_seconds(evidence, b["start_tick"]+b["duration_ticks"])*sr)
            recording.setpos(a)
            samples = np.frombuffer(recording.readframes(end-a), dtype="<i2").astype(float)/32768
            levels[b["number"]] = float(np.sqrt(np.mean(samples*samples)))
    return drums, bass, levels


def percussion(score, number, rhythm, bar_in_phrase, end, hits, level, section):
    if rhythm == "silent" or section == "Piano epilogue" or (level < .002 and rhythm == "brush"):
        return
    # Meter is 3/4. K establishes beat one. The light beat changes across the phrase.
    if rhythm == "brush":
        targets = [(TPQ if bar_in_phrase % 2 else 2*TPQ, "t")]
        if level > .05 and bar_in_phrase % 2 == 0:
            targets.insert(0, (0, "K"))
    else:
        targets = [(0, "K"), ((1 if bar_in_phrase % 2 else 2)*TPQ, "pf")]
        if rhythm == "lift" and bar_in_phrase % 2 == 0:
            targets = [(0, "K"), (TPQ, "t"), (2*TPQ, "pf")]
    if number == end and len(targets) > 1:
        targets = [t for t in targets if t[0] < 2*TPQ]
    events = []
    for pos, kind in targets:
        candidates = [(abs(off-pos), -d["strength"], off, d) for off, d in hits
                      if d["kind"] == kind and abs(off-pos) <= GRID and (not events or off > events[-1]["offset"])]
        if candidates:
            _, _, off, d = min(candidates, key=lambda c:c[:3])
            events.append(note(DRUMS[kind], off, GRID, "vp_source", [d["id"]],
                               57 if kind == "t" else 64 + round(10*d["strength"]), kind))
        elif (level > .012 or (rhythm == "lift" and section == "Chorus 3")):
            events.append(note(DRUMS[kind], pos, GRID, "vp_editorial", velocity=46 if kind == "t" else 58, syllable=kind))
    if events:
        replace_events(score, "VP", number, events, f"{rhythm} pulse in three; release the end of the phrase.")


def bass_lift(score, number, sources):
    if number >= len(score["bars"]):
        return
    events = score["score"]["Bass"][number-1]
    last = next((e for e in reversed(events) if e["pitch"] is not None), None)
    if not last:
        return
    next_tick = score["bars"][number]["start_tick"]
    base = score["bars"][number-1]["start_tick"]
    last_chord = max(h["start_tick"] for h in score["harmonies"] if h["start_tick"] < next_tick) - base
    target = next(h for h in score["harmonies"] if h["start_tick"] <= next_tick < h["end_tick"])["candidates"][0]["bass_pc"]
    start, end = last["offset"], last["offset"]+last["duration"]
    choices = []
    for a, b, n in sources:
        if not max(3*GRID+start, last_chord+2*GRID, 6*GRID) <= a <= end-2*GRID or b-a < 2*GRID or n["confidence"] < .40:
            continue
        pc = n["pitch"] % 12
        if pc in (last["pitch"] % 12, target):
            continue
        approach = min((pc-target)%12, (target-pc)%12)
        for pitch in range(38, 56):
            if pitch % 12 == pc and abs(last["pitch"]-pitch) <= 5 and approach <= 3:
                length = min(b, end)-a
                if all(t["pitch"] is None or t["pitch"] > pitch or t["offset"] >= a+length
                       or t["offset"]+t["duration"] <= a for p in UPPER for t in score["score"][p][number-1]):
                    choices.append((approach, abs(last["pitch"]-pitch), -n["confidence"], a, length, pitch, n))
    if choices:
        _, _, _, a, duration, pitch, source = min(choices, key=lambda c:c[:4])
        prefix = [e for e in events if e["pitch"] is not None and e["offset"] < start]
        fixed = dict(last, duration=a-start)
        fixed.pop("tie_start", None)
        step = note(pitch, a, duration, "bass", [source["id"]], 62, "dm", source["confidence"])
        replace_events(score, "Bass", number, [*prefix, fixed, step], "One detected bass approach leads to the next inversion.")


def arrange(store, f0_path, drums_path):
    raw = read_json(REFERENCE/"evidence.json")
    if sha256(REFERENCE/"input/source.flac") != raw["audio_sha256"]:
        raise ValueError("Wrong source recording")
    evidence, audit = prepare(ROOT, raw, f0_path)
    if sha256(drums_path) != raw["provenance"]["drums_sha256"]:
        raise ValueError("Wrong drum stem")
    plans = {r["section"]:r for r in store.read("section_plan.json")["sections"]}
    config = load_config(SYSTEM/"examples/local-macos.toml")
    config["llm"]["model"] = store.read("section_plan.json")["model"]
    config["arrangement"]["title"] = "Everytime You Kissed Me | Full vocal arrangement"
    config["render"]["pdf_backend"] = "musescore"
    score = empty_score(evidence, config["arrangement"]["title"])
    pilot = read_json(PILOT/"score.json")
    if pilot["source_sha256"] != evidence["audio_sha256"]:
        raise ValueError("Wrong pilot recording")
    features = [n for n in evidence["notes"] if n.get("phrase_feature")]
    drums, bass, levels = rhythmic_sources(evidence, drums_path)
    cue_sheet = []
    for section in sections(evidence):
        name = section["section"]
        choice = plans[name]
        cues = []
        for idx, (first, last) in enumerate(phrase_windows(section, features)):
            if first == 89:
                for p in PARTS:
                    score["score"][p][88:96] = deepcopy(pilot["score"][p])
                score["arranged_bars"].extend(range(89, 97))
                score["phrase_plans"].update({str(int(i)+88):v for i,v in pilot["phrase_plans"].items()})
                cues.append(dict(bars=[89,96], source="approved pilot", sha256=sha256(PILOT/"score.json")))
                continue
            featured = [n for n in features if n["tick"] < last*3*TPQ and n["stop"] > (first-1)*3*TPQ]
            singer = choice["reply_singer" if idx % 2 else "singer"]
            gesture = choice["reply_gesture" if idx % 2 else "gesture"]
            if first == 178:
                gesture = "answer"
            if first == 182:
                # Place the inner line above the tenor's lower F-sharp on "eyes".
                singer = "Alto"
            if featured:
                if name == "Piano prologue":
                    singer = choice["singer"]
                gesture = "line"
                register_feature(featured, singer)
            roles = dict.fromkeys(UPPER, "support")
            roles[singer] = gesture
            phrase = dict(roles=roles, bass="anchor", articulation="connected", reason=choice["reason"])
            if last < 192 and not featured:
                phrase["release_ticks"] = 2*GRID
            texture = "flow" if (choice["density"] >= .55 or featured) and first != 146 else "sustain"
            arrange_bars(score, evidence, first, last, texture=texture, vp_style="silent",
                         density=choice["density"], phrase=phrase)
            for number in range(first, last+1):
                pos = number-first
                percussion(score, number, "brush" if first == 178 else choice["vp"], pos, last, drums[number], levels[number], name)
                if (choice["bass"] == "lilt" and pos % 2 == 1 or
                        choice["bass"] == "phrase_lift" and number == last):
                    bass_lift(score, number, bass[number])
            cues.append(dict(bars=[first,last], singer=singer, gesture=gesture))
        cue_sheet.append(dict(**section, cast=choice, phrases=cues))
    onsets = {n["id"]:a for a, _, n in source_spans(evidence)}
    attacks = {n["id"] for seq in exposed_figures(evidence).values() for n in seq}
    attacks.update(n["id"] for n in features)
    for i in range(1, len(score["bars"])):
        if not 89 <= i <= 95:
            join_barline(score, i, score["phrase_plans"], onsets, attacks)
    edits = review(score, evidence, f0_path, cue_sheet)
    meta = read_json(ROOT/"outputs/EYKM_Acappella_v3/source/arrangement.json")["metadata"]
    key_signatures = {"Cm":-3,"Fm":-4,"Dm":-1,"Gm":-2,"Em":1,"C#m":4,"F#m":3,"F#":6}
    score["rehearsal_marks"] = []
    score["printed_tempos"] = [9,195]
    for section in cue_sheet:
        m = meta[section["start"]-1]
        if m["label"] != section["section"] or m["bar"] != section["start"]:
            raise ValueError("Different section map in the recording analysis")
        score["rehearsal_marks"].append(dict(bar=m["bar"],letter=m["section"],text=m["label"],
            fifths=key_signatures[m["key"]],mode="minor" if m["key"].endswith("m") else "major",dynamic=m["dynamic"]))
        for bar in range(section["start"],section["end"]+1):
            if 89 <= bar <= 96:
                continue
            adjustment = {"pp":-13,"p":-8,"mp":-3,"mf":2}[m["dynamic"]]
            for p in PARTS:
                for e in score["score"][p][bar-1]:
                    if e["pitch"] is not None:
                        e["velocity"] += adjustment - (max(0,bar-194)*2 if bar>=195 else 0)
    score["revision"] = 1
    score["review_notes"].append(dict(role="arranger", bars=[1,198],
        note="Prime provided the section casts. The solo staff, recording transcriptions and local phrase arranger supplied the sounding events."))
    store.write("config.json", config)
    store.write("evidence.json", evidence)
    store.write("source_alignment.json", audit)
    store.write("voicing_review.json", edits)
    store.write("sections.json", cue_sheet)
    store.write("score.json", score)
    report = validate(score, evidence)
    store.write("validation.json", report)
    print("Score written.", len(report["errors"]), "errors.", len(report["warnings"]), "review items.")


def listening_page(root, section_list, score, previous_label="上次的 Sonnet 全曲", extra_cues=(), section_audio=False):
    names = ["钢琴前奏","第一段主歌","第一次副歌","长笛间奏（口哨）","第二段主歌","第二次副歌",
             "无词叠唱","桥段","器乐过渡","最后一段主歌","最后一次副歌","尾句","钢琴尾奏"]
    cues = [(0,"从头播放")]
    cues.extend((s["seconds"],f'第 {s["start"]} 小节 · {name}') for s,name in zip(section_list,names) if s["start"]!=1)
    origin = tick_to_seconds(score,0)
    cues.append((tick_to_seconds(score,score["bars"][88]["start_tick"])-origin,"第 89 小节 · 上次试听片段"))
    cues.extend((tick_to_seconds(score, score["bars"][bar-1]["start_tick"])-origin, label) for bar, label in extra_cues)
    options = "".join(f'<option value="{t:.6f}">{escape(label)}</option>' for t,label in sorted(cues))
    old_choir = '<option value="comparison/previous_SATB.mp3">上一版四部伴唱</option>' if section_audio else ""
    example = '<p><a href="comparison/Bars_166-177_AB.mp3">第 166–177 小节，上一版 → 新版</a></p>' if section_audio else ""
    html = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Everytime You Kissed Me · 全曲试听</title><style>
body{{font:17px/1.6 system-ui,sans-serif;color:#203036;max-width:47rem;margin:3rem auto;padding:0 1.2rem}}
h1{{font:2.2rem/1.15 Georgia,serif}}label{{display:inline-block;margin:0 1rem .8rem 0}}select{{font:inherit}}
audio{{display:block;width:100%;margin:1rem 0}}a{{color:#166557}}</style>
<h1>Everytime You Kissed Me</h1><p>198 小节 · 主唱、四部伴唱、口哨与人声打击</p>
<label>声轨 <select id="track"><option value="audio/Full_Mix.mp3">新版全体</option><option value="audio/SATB.mp3">新版四部伴唱</option>
<option value="comparison/previous.mp3">{escape(previous_label)}</option>{old_choir}<option value="comparison/original.mp3">原曲录音</option></select></label>
<label>跳到 <select id="cue">{options}</select></label>
<audio id="audio" controls preload="metadata" src="audio/Full_Mix.mp3"></audio>
<p>切换声轨会保留播放位置。编曲试听使用钢琴代奏人声、长笛代奏口哨、鼓组代奏 VP。</p>
{example}
<p><a href="scores/Full_Score.pdf">总谱 PDF</a> · <a href="scores/Full_Score.musicxml">可编辑总谱</a> · <a href="review.html">分谱与各声部练习音轨</a></p>
<script>const a=document.getElementById('audio'),track=document.getElementById('track'),cue=document.getElementById('cue');
let position=0,loading=false,resume=false;
track.onchange=()=>{{if(!loading){{position=a.currentTime;resume=!a.paused}}loading=true;a.pause();
a.onloadedmetadata=()=>{{a.currentTime=Math.min(position,a.duration);loading=false;if(resume)a.play().catch(()=>{{}})}};a.src=track.value}};
cue.onchange=()=>{{position=Number(cue.value);if(!loading)a.currentTime=position}};</script></html>'''
    (root/"index.html").write_text(html,encoding="utf-8")


def reference_mp3(source, output, render, origin, duration):
    # Read the requested PCM frames with libsndfile; some source FLACs have
    # unrelated trailing bytes beyond the declared end of their audio stream.
    decoder = """
import sys
import soundfile as sf
source, output, origin, duration = sys.argv[1:]
with sf.SoundFile(source) as f:
    f.seek(round(float(origin)*f.samplerate))
    frames = round(float(duration)*f.samplerate)
    samples = f.read(frames,dtype="float32",always_2d=True)
    if len(samples) != frames:
        raise ValueError("Incomplete reference recording")
    sf.write(output,samples,f.samplerate,subtype="PCM_24")
"""
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp)/"aligned.wav"
        subprocess.run([render["python"],"-c",decoder,str(source),str(wav),str(origin),str(duration)],check=True)
        subprocess.run([render["ffmpeg"],"-nostdin","-v","error","-xerror","-i",str(wav),
                        "-c:a","libmp3lame","-b:a","192k",str(output)],check=True)


def export(store, output, previous=None, comparison=None):
    if output.exists():
        raise FileExistsError(f"Use a new output directory: {output}")
    config = store.read("config.json")
    score = store.read("score.json")
    verified = store.read("validation.json")
    if not verified["passed"]:
        raise ValueError(verified["errors"])
    exported = store.path(export_bundle(store,config))
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        dest = Path(tmp)/output.name
        dest.mkdir()
        for d in ("scores","midi"):
            shutil.copytree(exported/d,dest/d)
        for f in ("score.json","review.json","review.html","audio_render.json","render_validation.json"):
            shutil.copyfile(exported/f,dest/f)
        for f in ("source_alignment.json","voicing_review.json","section_plan.json","sections.json","validation.json"):
            shutil.copyfile(store.path(f),dest/f)
        (dest/"audio").mkdir()
        for f in (exported/"audio").glob("*.mp3"):
            shutil.copyfile(f,dest/"audio"/f.name)
        from vibacappella.render import MIX_GAINS
        ffmpeg = [config["render"]["ffmpeg"],"-nostdin","-v","error"]
        inputs = [item for p in CHOIR for item in ("-i",str(exported/"audio"/(p+".wav")))]
        weights = " ".join(str(MIX_GAINS[p]) for p in CHOIR)
        subprocess.run([*ffmpeg,*inputs,"-filter_complex",f"amix=inputs=4:weights='{weights}':normalize=0",
                        "-c:a","libmp3lame","-b:a","192k",str(dest/"audio/SATB.mp3")],check=True)
        (dest/"comparison").mkdir()
        previous = previous or ROOT/"outputs/EYKM_Sonnet55/reviewed"
        shutil.copyfile(previous/"audio/Full_Mix.mp3",dest/"comparison/previous.mp3")
        origin = tick_to_seconds(score,0)
        duration = score["timing"]["anchors"][-1]["seconds"] - origin + 2.5
        reference_mp3(REFERENCE/"input/source.flac",dest/"comparison/original.mp3",config["render"],origin,duration)
        if comparison:
            comparison(dest, exported, previous, score, config)
        else:
            listening_page(dest,store.read("sections.json"),score)
        manifest = dict(source_sha256=score["source_sha256"],score_digest=verified["score_digest"],
                        files={str(p.relative_to(dest)):sha256(p) for p in sorted(dest.rglob("*")) if p.is_file()})
        write_json(dest/"manifest.json",manifest)
        dest.rename(output)
    print(output/"audio/Full_Mix.mp3")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--f0", type=Path, default=CACHE/"data/crepe_vocals.npz")
    parser.add_argument("--drums", type=Path, default=CACHE/"sep/htdemucs_6s/eykm/drums.wav")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("stage", choices=("plan","arrange","export"))
    args = parser.parse_args()
    store = Store(args.run)
    if args.stage == "plan":
        plan(store, read_json(REFERENCE / "evidence.json"))
    elif args.stage == "arrange":
        arrange(store, args.f0, args.drums)
    else:
        export(store,args.output.resolve())
