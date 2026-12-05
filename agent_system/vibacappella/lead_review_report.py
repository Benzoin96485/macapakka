"""Bind the transcription review to the frozen Lead staff and make its evidence playable."""

from collections import Counter
from html import escape
import json
import os
import re
from urllib.parse import quote

from .analysis import recording_paths
from .lead_review import REPORT, scored_lead
from .music import playback_seconds, playback_timing, tick_to_seconds
from .storage import digest, sha256, write_json

KINDS = dict(pitch="音高", onset="起音时间", missing="可能漏写", extra="可能多写", spot_check="抽查")
LABELS = dict(likely_error="疑似错误", uncertain="证据不足", likely_as_written="倾向原谱")


def frozen_review(store, generation, evidence, score):
    if "lead_review_digest" not in generation:
        return None
    report = store.read(REPORT)
    written = scored_lead(score)
    if (
        digest(report) != generation["lead_review_digest"]
        or report["audio_sha256"] != evidence["audio_sha256"]
        or report["evidence_digest"] != digest(evidence)
        or report["written_digest"] != digest(written)
    ):
        raise ValueError("Lead review, written Lead, recording and frozen generation must agree")
    return report


def summary(report):
    counts = Counter(r["verdict"] for r in report["findings"])
    if report["status"] == "unavailable":
        return "本次未取得可用录音测量或工具调用额度，主唱未完成自检。"
    coverage = report["coverage"]
    return (
        f"扫描 {coverage['written_attacks']} 个主唱起音和音符间的空隙。模型复核 {len(report['findings'])} 处，"
        f"其中 {counts['likely_error']} 处疑似错误，{counts['uncertain']} 处证据不足，"
        f"{counts['likely_as_written']} 处倾向原谱。"
    )


def note_name(p):
    if p is None:
        return "—"
    names = ("C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B")
    return f"{names[p % 12]}{p // 12 - 1}"


def note_name_checks(reason):
    spelled = r"([A-Ga-g])([#♯b♭]?)(-?\d)"
    number = r"(\d{1,3})"
    opening, closing = r"\s*[（(]\s*", r"\s*[）)]"
    pairs = re.findall(r"(?<![A-Za-z])" + spelled + opening + r"(?:MIDI\s*)?" + number + closing, reason)
    for midi, step, accidental, octave in re.findall(
        r"(?<!\d)" + number + opening + spelled + closing, reason
    ):
        pairs.append((step, accidental, octave, midi))
    notices = []
    for step, accidental, octave, midi in pairs:
        pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[step.upper()]
        shift = {"#": 1, "♯": 1, "b": -1, "♭": -1}.get(accidental, 0)
        if 0 <= int(midi) <= 127 and 12 * (int(octave) + 1) + pc + shift != int(midi):
            notices.append(
                f"MIDI {midi} 的音名为 {note_name(int(midi))}，模型理由中写作 {step}{accidental}{octave}。"
            )
    return list(dict.fromkeys(notices))


def reading_details(case):
    lines = []
    parts = {"lead": "主唱分轨", "vocals": "人声分轨", "vocals_alt": "第二路人声分轨", "mix": "原始混音"}
    for source, view in case["views"].items():
        values = []
        if "usable_frames" in view:
            values.append(f"可用音高帧 {view['usable_frames']}/{view['interior_frames']}")
            if "median_cents" in view:
                values.append(f"与谱上音高相差 {view['median_cents']:+.0f} 音分")
            if view.get("finding") == "stable_offset":
                pitch = case["written_pitch"] + view["semitones_from_reference"]
                values.append(f"稳定音高 {note_name(pitch)}（MIDI {pitch}）")
            entry = view.get("independent_entry")
            if entry and entry.get("attack") is not None:
                values.append(f"测得起音 {entry['attack']:.2f} 秒")
        else:
            segments = [view] if "pitch" in view else view.get("nearby_stable_segments", [])
            values.extend(f"{s['start']:.2f}–{s['end']:.2f} 秒 {note_name(s['pitch'])}" for s in segments)
            if not values:
                values.append("此处未测到稳定音高段")
        lines.append(parts.get(source, source) + " · " + "，".join(values))
    pair = case.get("paired_detectors")
    if pair:
        p = pair["pitch"]
        lines.append(
            f"初稿的两个识别器 · {note_name(p)}（MIDI {p}），起音 {pair['starts'][0]:.2f} / {pair['starts'][1]:.2f} 秒"
        )
    return (
        "<details><summary>查看测量</summary><ul>"
        + "".join(f"<li>{escape(s)}</li>" for s in lines)
        + "</ul></details>"
    )


def comparison_clock(evidence, score):
    playback = playback_timing(score)
    # The rendered full-length part begins at tick zero, even for historical
    # scores whose first playback anchor includes a recording offset.
    origin = playback["anchors"][0]["seconds"]
    ticks = sorted({a["tick"] for clock in (evidence["timing"], playback) for a in clock["anchors"]})
    return [
        [round(tick_to_seconds(evidence, t), 6), round(playback_seconds(score, t) - origin, 6)]
        for t in ticks
    ]


def write_page(source, root, report, evidence, cfg, piano=None, score=None):
    root.mkdir(exist_ok=True, parents=True)
    write_json(root / "lead-review.json", report)
    anchors = comparison_clock(evidence, score) if score is not None and piano is not None else []
    tracks = []

    def track(label, file, clock="recording"):
        if file.is_file():
            url = escape(quote(os.path.relpath(file, root)), quote=True)
            tracks.append(f'<option value="{url}" data-clock="{clock}">{escape(label)}</option>')

    source_path = source.path(source.read("state.json")["input"])
    track("原始录音", source_path)
    for name, path in recording_paths(source, cfg["analysis"]).items():
        if name in ("lead", "vocals", "vocals_alt") and name in report["source_hashes"]:
            track("第二路人声分轨" if name == "vocals_alt" else "人声分轨", path)
    if piano:
        track("照谱钢琴 · 主唱", piano, "score")
    rows = []
    for r in report["findings"]:
        bar = str(r["bar"]) if r["bar"] is not None else "谱面之外"
        pitch = note_name(r["written_pitch"])
        if r["candidate_pitch"] is not None:
            pitch += " → " + note_name(r["candidate_pitch"])
        if r["kind"] == "onset":
            entries = [
                v["independent_entry"]["attack"] for v in r["views"].values() if v.get("independent_entry")
            ]
            if r.get("paired_detectors"):
                entries.append(r["paired_detectors"]["start"])
            alternatives = sorted({f"{t:.2f}" for t in entries if abs(t - r["time"]) > 0.05})
            if alternatives:
                pitch += " · " + " / ".join(alternatives) + " 秒"
        naming = "".join(f"<strong>{escape(s)}</strong> " for s in note_name_checks(r["reason"]))
        rows.append(
            f'<tr id="{escape(r["id"], quote=True)}" data-verdict="{r["verdict"]}" data-kind="{r["kind"]}"><td><button class="cue" '
            f'data-time="{r["time"]}">{r["time"]:.2f} 秒</button></td><td>{bar}</td><td>{KINDS[r["kind"]]}</td>'
            f"<td>{pitch}</td><td>{LABELS[r['verdict']]}</td><td>{naming}{escape(r['reason'])}{reading_details(r)}</td></tr>"
        )

    def options(items):
        return '<option value="">全部</option>' + "".join(
            f'<option value="{k}">{v}</option>' for k, v in items.items()
        )

    title = escape(cfg["arrangement"]["title"])
    page = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · 主唱自检</title><style>body{{font:16px/1.5 system-ui,sans-serif;color:#193334;max-width:1060px;margin:36px auto;padding:0 16px}}
header{{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #adc2bd}}button,select{{font:inherit}}label,audio{{display:inline-block;margin:4px 10px 4px 0;vertical-align:middle}}
table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;border-bottom:1px solid #dce5df;padding:8px}}td:first-child,td:nth-child(5){{white-space:nowrap}}.scroll{{overflow:auto}} tr[aria-current="true"]{{background:#e1f0e9}}</style></head><body>
<h1>{title} · 主唱自检</h1><p>{summary(report)}</p><p>选择时间可听前后约三秒。切换音源可在同一位置对听。</p>
<header><label>音源 <select id="source">{"".join(tracks)}</select></label><audio id="player" controls preload="none"></audio><br>
<label>判断 <select id="verdict">{options(LABELS)}</select></label><label>问题 <select id="kind">{options(KINDS)}</select></label>
<a href="lead-review.json">逐项测量与模型调用记录</a></header>
<div class="scroll"><table><thead><tr><th>原录音位置</th><th>小节</th><th>检查项</th><th>谱面 → 声学候选</th><th>判断</th><th>模型判断与实测依据</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div><script>
const source=document.getElementById("source"),player=document.getElementById("player");
const rows=[...document.querySelectorAll("tbody tr")];let lo=0,hi=0,scored=false,active=null;
const clock={json.dumps(anchors, separators=(",", ":"))};
function convert(t,from){{if(!scored || clock.length<2)return t;
let i=1;while(i<clock.length-1 && clock[i][from]<t)i++;
const a=clock[i-1],b=clock[i];return a[1-from]+(t-a[from])*(b[1-from]-a[1-from])/(b[from]-a[from]);}}
function play(t){{const option=source.selectedOptions[0]; if(!option)return;
scored=option.dataset.clock==="score";const seek=()=>{{player.currentTime=Math.max(0,convert(t,0));player.play().catch(()=>{{}});}};
player.onloadedmetadata=null;if(player.getAttribute("src")===option.value && player.readyState>=1)seek();
else {{player.onloadedmetadata=seek;player.preload="auto";player.src=option.value;player.load();}}}}
for(const r of rows)r.querySelector("button").onclick=()=>{{if(active)active.removeAttribute("aria-current");active=r;r.setAttribute("aria-current","true");
const at=Number(r.querySelector("button").dataset.time);lo=Math.max(0,at-.8);hi=at+2;play(lo);}};
source.onchange=()=>{{if(active){{const now=convert(player.currentTime,1);play(now>=lo&&now<hi?now:lo);}}}};
player.ontimeupdate=()=>{{if(active && convert(player.currentTime,1)>=hi)player.pause();}};
const verdict=document.getElementById("verdict"),kind=document.getElementById("kind");
function filter(){{for(const r of rows)r.hidden=Boolean((verdict.value && r.dataset.verdict!==verdict.value)||(kind.value && r.dataset.kind!==kind.value));}}
verdict.onchange=kind.onchange=filter;</script></body></html>"""
    (root / "lead-review.html").write_text(page, encoding="utf-8")
    return root / "lead-review.html"


def review_saved_run(source):
    from .assessment import frozen_run
    from .lead_review import audit_lead
    from .llm import Client
    from .storage import Store

    with source.lock():
        e, state, cfg = source.read("evidence.json"), source.read("state.json"), source.read("config.json")
        if state.get("evidence_hash") != digest(e) or state["input_sha256"] != e["audio_sha256"]:
            raise ValueError("Use a completed, matching recording analysis")
        original = source.path(state["input"])
        if original.is_file() and sha256(original) != e["audio_sha256"]:
            raise ValueError("The original recording changed since transcription")
        session = source
        piano = None
        score = None
        if source.path("generation.json").is_file():
            _, score, _, generation, _ = frozen_run(source.root)
            report = frozen_review(source, generation, e, score)
            if state.get("export"):
                root = source.path(state["export"])
                piano = root / "audio" / ("Lead.mp3" if (root / "audio/Lead.mp3").is_file() else "Lead.wav")
                if report is not None and (root / "lead-review.html").is_file():
                    return root / "lead-review.html"
            session = Store(source.path("reviews/lead-" + digest([digest(e), scored_lead(score)])[:16]))
            if report is not None:
                return write_page(source, session.root, report, e, cfg, piano, score)
        report = audit_lead(source, session, cfg, e, Client(cfg, session), score=score)
        return write_page(source, session.path("agent/lead-review"), report, e, cfg, piano, score)
