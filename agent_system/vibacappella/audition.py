"""Scoped score variations, engraved excerpts and level-matched rehearsal audio."""

import json
import os
import sys
import tempfile
from copy import deepcopy
from html import escape
from pathlib import Path
from urllib.parse import quote

from .export import audit_notation, midi, musicxml, playback_inventory
from .form import context_for, form_for_run
from .music import PARTS, playback_seconds, playback_timing, tick_to_seconds
from .storage import Store, command, digest, read_json, worker_env, write_json
from .takes import STYLES, musical_identity, preview_take, take_metrics

LABELS = {"original": "现有编曲", "register": "调整音区", "pulse": "调整音区与起音"}
PART_NAMES = {"Soprano": "女高", "Alto": "女低", "Tenor": "男高"}


def score_excerpt(score, start, end):
    """Make a stand-alone score, inheriting the sounding key and splitting only edge ties."""
    bars = score["bars"][start - 1 : end]
    lo, hi = bars[0]["start_tick"], bars[-1]["start_tick"] + bars[-1]["duration_ticks"]
    def clipped(timing):
        clock = {"timing": timing}
        origin = tick_to_seconds(clock, lo)
        anchors = [{"tick": 0, "seconds": 0.0}]
        anchors.extend({"tick": q["tick"]-lo, "seconds": q["seconds"]-origin}
                       for q in timing["anchors"] if lo < q["tick"] < hi)
        anchors.append({"tick": hi-lo, "seconds": tick_to_seconds(clock,hi)-origin})
        return {"anchors": anchors}
    parts = {p: deepcopy(rows[start - 1 : end]) for p, rows in score["score"].items()}
    for rows in parts.values():
        if rows[0]:
            rows[0][0].pop("tie_stop", None)
        if rows[-1]:
            rows[-1][-1].pop("tie_start", None)
    marks = {
        m["bar"] - start + 1: dict(m, bar=m["bar"] - start + 1)
        for m in score.get("rehearsal_marks", [])
        if start <= m["bar"] <= end
    }
    prior = max(
        (m for m in score.get("rehearsal_marks", []) if m["bar"] <= start and "fifths" in m),
        key=lambda m: m["bar"],
        default=None,
    )
    if prior:
        marks.setdefault(1, {"bar": 1}).update(fifths=prior["fifths"], mode=prior.get("mode", "major"))
    return dict(
        title=score["title"],
        bars=[
            dict(
                m,
                number=i,
                display_number=m.get("display_number", m["number"]),
                start_tick=m["start_tick"] - lo,
            )
            for i, m in enumerate(bars, 1)
        ],
        timing=clipped(score["timing"]),
        **({"playback_timing": clipped(playback_timing(score))} if "playback_timing" in score else {}),
        score=parts,
        rehearsal_marks=list(marks.values()),
        printed_tempos=[n - start + 1 for n in score.get("printed_tempos", []) if start <= n <= end],
        harmonies=[
            dict(h, start_tick=max(lo, h["start_tick"]) - lo, end_tick=min(hi, h["end_tick"]) - lo)
            for h in score["harmonies"]
            if h["start_tick"] < hi and h["end_tick"] > lo
        ],
    )


def write_excerpt(root, style, score, start, end):
    clip = score_excerpt(score, start, end)
    xml, mid = root / (style + ".musicxml"), root / (style + ".mid")
    musicxml(clip, xml)
    midi(clip, mid)
    errors = audit_notation(clip, xml, mid)
    if errors:
        raise ValueError("Excerpt export failed: " + ", ".join(errors))
    return playback_inventory(mid)


def render_options(store, root):
    import subprocess

    import numpy as np

    from .render import MIX_GAINS, sample_stem
    from .samples import SR, SampleBank

    report = read_json(root / "comparison.json")
    score = store.read("score.json")
    if digest(score) != report["score_digest"]:
        raise ValueError("The parent score changed during rendering")
    start, end = report["bars"]
    part = report["part"]
    cfg = store.read("config.json")["render"]
    bank = SampleBank(Path(cfg["soundfont"]))
    origin = playback_seconds(score, score["bars"][start - 1]["start_tick"])
    last = score["bars"][end - 1]
    length = round(SR * (playback_seconds(score, last["start_tick"] + last["duration_ticks"]) - origin))
    backing = sum(
        sample_stem(score, p, bank, origin, length, SR) * MIX_GAINS[p] for p in PARTS if p != part
    )
    audio = {}
    for style, take in report["takes"].items():
        if style != "original":
            score["score"][part][start - 1 : end] = store.read("takes/" + take["id"] + ".json")["patch"][
                "rows"
            ]
        solo = sample_stem(score, part, bank, origin, length, SR) * MIX_GAINS[part]
        audio[style] = {"ensemble": backing + solo, "solo": solo}
    fade = np.linspace(1, 0, min(256, length))[:, None]
    for tracks in audio.values():
        for data in tracks.values():
            data[-len(fade) :] *= fade
    peak = max(float(np.abs(a).max()) for tracks in audio.values() for a in tracks.values())
    if not np.isfinite(peak):
        raise ValueError("The audio renderer produced a nonfinite peak")
    gain = 0.91 / peak if peak else 1.0

    def encode(filename, data):
        subprocess.run(
            [
                cfg["ffmpeg"],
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
                str(root / filename),
            ],
            input=(data * gain).astype("<f4", copy=False).tobytes(),
            check=True,
        )

    for style, tracks in audio.items():
        for name, data in tracks.items():
            encode(style + "-" + name + ".mp3", data)
    gap = 0.8
    encode(
        "original-then-pulse.mp3",
        np.concatenate(
            [
                audio["original"]["ensemble"],
                np.zeros((round(gap * SR), 2), np.float32),
                audio["pulse"]["ensemble"],
            ]
        ),
    )
    report["render"] = dict(
        origin_seconds=origin,
        duration_seconds=length / SR,
        gain=gain,
        ab_gap_seconds=gap,
        sample_rate=SR,
        soundfont_sha256=bank.hash,
        shared_ensemble_parts=[p for p in PARTS if p != part],
    )
    write_json(root / "comparison.json", report)


def write_listening_page(root, report):
    start, end = report["bars"]
    part = PART_NAMES[report["part"]]
    title = escape(report["title"])
    source_link = (
        ' · <a href="source-listening.html">按问题听原曲与分轨</a>'
        if report.get("source_listening")
        else ""
    )
    rows = []
    for style, take in report["takes"].items():
        m = take["metrics"]
        rows.append(
            f'<tr><th scope="row">{LABELS[style]}</th><td>{m["attacks"]}</td><td>{m["off_eighth_attacks"]}</td>'
            f"<td>{m['above_preferred_seconds']:.2f} s</td><td>{m['unison_seconds']:.2f} s</td>"
            f'<td><a href="{style}.musicxml">总谱</a> · <a href="{style}.mid">MIDI</a></td></tr>'
        )
    html = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{part}乐句对照 · {title}</title><style>
:root{{color-scheme:light;font:16px Inter,"PingFang SC",system-ui,sans-serif;color:#1d343b;background:#f5f3eb}}
body{{max-width:880px;margin:clamp(20px,7vw,78px) auto;padding:0 20px 42px}}h1{{font-size:clamp(27px,5vw,43px);line-height:1.16;margin:.3em 0}}
header p,small{{color:#455d5d}}section{{margin:26px 0;padding:21px;background:#fffefa;border:1px solid #cdd9d1;border-radius:12px}}
label,button{{display:inline-block;margin:3px 12px 8px 0}}select,button{{font:inherit;padding:7px 9px;background:#f0f5ee;color:#183c39;border:1px solid #9cb1a6;border-radius:5px}}
audio{{display:block;width:100%;margin:12px 0}}a{{color:#12665e}}.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;white-space:nowrap}}
th,td{{font-size:.9rem;text-align:left;padding:10px 7px;border-bottom:1px solid #d8e1db}}:focus-visible{{outline:3px solid #166c68;outline-offset:3px}}
</style><header><p>{title}</p><h1>{part}乐句对照</h1><p>第 {start}–{end} 小节 · 同一伴奏、音色与增益</p></header>
<section aria-label="试听"><label>版本 <select id="take"></select></label>
<label>声部 <select id="track"><option value="ensemble">全体合奏</option><option value="solo">{part}独听</option></select></label>
<button id="blind" type="button" aria-pressed="false">开始盲听</button>
<audio controls loop preload="metadata" id="player"></audio><small>切换版本或声部会保留播放位置。琴声代唱，口哨用长笛，VP 用鼓组。</small></section>
<section id="details"><h2>谱面上的差别</h2><div class="scroll"><table><thead><tr><th>版本</th><th>起音数</th><th>偏离八分网格</th><th>超出首选音区</th><th>与他部同音</th><th>小节谱例</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<p><small>延音线连接算一次起音。偏离网格也包括有意的切分。超出音区按发声秒数计。</small></p>
<a href="original-then-pulse.mp3">连续听现有版和节奏候选</a> · <a href="comparison.json">修改明细</a> · <a href="form.json">全曲段落与待听证据</a>{source_link}</section>
<script>
const labels={json.dumps(LABELS, ensure_ascii=False)}, names=Object.keys(labels), sel=document.querySelector('#take'), track=document.querySelector('#track'),
player=document.querySelector('#player'), blind=document.querySelector('#blind'), details=document.querySelector('#details');
let hidden=false,order=names.slice(), stamp=0, pending=null;
function options(value){{sel.replaceChildren(...order.map((s,i)=>new Option(hidden?'版本 '+String.fromCharCode(65+i):labels[s],s)));sel.value=value;}}
function switchTrack(reset=false){{const old=pending??{{at:player.currentTime||0,play:!player.paused}};
const target=reset?{{at:0,play:false}}:old, id=++stamp;pending=target;
player.onloadedmetadata=()=>{{if(id!==stamp)return;player.currentTime=Math.min(target.at,player.duration||0);pending=null;if(target.play)player.play().catch(()=>{{}});}};
player.src=sel.value+'-'+track.value+'.mp3';player.load();}}
blind.onclick=()=>{{hidden=!hidden;order=names.slice();let chosen=sel.value;
if(hidden){{for(let i=order.length-1;i>0;i--){{const j=Math.floor(Math.random()*(i+1));[order[i],order[j]]=[order[j],order[i]];}}chosen=order[0];}}
options(chosen);details.hidden=hidden;blind.textContent=hidden?'揭晓版本':'开始盲听';blind.setAttribute('aria-pressed',String(hidden));switchTrack(hidden);}};
sel.onchange=()=>switchTrack();track.onchange=()=>switchTrack();options('original');switchTrack(true);
</script></html>"""
    (root / "index.html").write_text(html, encoding="utf-8")


def attach_source_listening(root, output, folder, score, form, acoustic):
    from .source_review import listening_page

    folder = Path(folder).resolve()
    source = read_json(folder / "source-review.json")
    if (
        source["source_sha256"] != form["source_sha256"]
        or source["evidence_digest"] != form["evidence_digest"]
    ):
        raise ValueError("The source listening folder belongs to another recording or evidence revision")
    tracks = {}
    for view, name in source["preview"]["tracks"].items():
        path = (folder / name).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            raise ValueError("The source listening folder has a missing or invalid audio file")
        if view == "score" and source["score_digest"] != digest(score):
            continue
        tracks[view] = quote(os.path.relpath(path, output))
    listening_page(
        root,
        score,
        tracks,
        source["sections"],
        questions=[r for r in form["review_queue"] if r["questions"]],
        filename="source-listening.html",
        records_prefix=quote(os.path.relpath(folder, output)) + "/",
        attack_observations=(acoustic or {}).get("observations", []),
    )


def audition_line(store, output, part, start, end, source_listening=None):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("Choose a new listening folder")
    output.parent.mkdir(parents=True, exist_ok=True)
    with store.lock(), tempfile.TemporaryDirectory(dir=output.parent) as temp:
        root = Path(temp) / "workshop"
        root.mkdir()
        score, evidence, cfg = (
            store.read("score.json"),
            store.read("evidence.json"),
            store.read("config.json"),
        )
        # Preview all candidates from this one baseline. Rendering can use the configured audio interpreter.
        options = {}
        for style in STYLES:
            options[style] = preview_take(
                store, score, evidence, part, start, end, style, cfg["arrangement"]
            )
        form = form_for_run(store, evidence, cfg["arrangement"]["window_bars"])
        write_json(root / "form.json", form)
        from .acoustic_attacks import observations_for

        acoustic = observations_for(store, evidence)
        if acoustic:
            write_json(root / "mixture-attacks.json", acoustic)
        if source_listening:
            attach_source_listening(root, output, source_listening, score, form, acoustic)
        report = dict(
            title=score["title"],
            bars=[start, end],
            part=part,
            score_digest=digest(score),
            parent=musical_identity(score),
            source_sha256=score["source_sha256"],
            evidence_digest=digest(evidence),
            context=context_for(form, start, end),
            human_listening_review=False,
            source_listening="source-listening.html" if source_listening else None,
            takes={},
        )
        from .validate import validate

        settings = cfg["arrangement"]
        checked = validate(
            score, evidence, start, end, settings["max_phrase_seconds"], settings["whistle_min_confidence"]
        )
        report["takes"]["original"] = dict(
            metrics=take_metrics(score, part, start, end),
            edits=[],
            errors=checked["errors"],
            warnings=checked["warnings"],
            playback=write_excerpt(root, "original", score, start, end),
        )
        for style, (result, proposed) in options.items():
            patch = store.read("takes/" + result["id"] + ".json")["patch"]
            unchanged = all(proposed["score"][p] == score["score"][p] for p in PARTS if p != part)
            outside = (
                proposed["score"][part][: start - 1] == score["score"][part][: start - 1]
                and proposed["score"][part][end:] == score["score"][part][end:]
            )
            if not unchanged or not outside:
                raise ValueError("Candidate changed notes outside the chosen voice or bars")
            report["takes"][style] = dict(
                id=result["id"],
                metrics=result["after"],
                errors=result["errors"],
                warnings=result["warnings"],
                edits=patch["edits"],
                other_parts_identical=unchanged,
                outside_bars_identical=outside,
                playback=write_excerpt(root, style, proposed, start, end),
            )
        write_json(root / "comparison.json", report)
        command(
            [cfg["render"]["python"], "-m", "vibacappella.audition", str(store.root), str(root)],
            store.path("logs/audition.log"),
            cfg["render"]["timeout_seconds"],
            worker_env(),
        )
        write_listening_page(root, read_json(root / "comparison.json"))
        root.rename(output)
    return output / "index.html"


if __name__ == "__main__":
    render_options(Store(sys.argv[1]), Path(sys.argv[2]))
