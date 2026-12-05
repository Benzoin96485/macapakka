"""Build the aligned eight-bar rehearsal comparison from the saved, reviewed EYKM run."""
import argparse
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

SYSTEM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYSTEM))
from vibacappella.arrange import arrange_bars, replace_events
from vibacappella.export import export_bundle
from vibacappella.music import GRID, PARTS, TPQ, check_evidence, empty_score, tick_to_seconds
from vibacappella.phrasing import CHOIR
from vibacappella.storage import Store, read_json, sha256, write_json
from vibacappella.validate import validate

FIRST, LAST = 89, 96
CAST = [
    (89, 91, ("support", "line", "support"), 240,
     "Let Lead and Bass take the downbeat while the upper voices breathe. Give the contour to Alto and release after D/C."),
    (92, 94, ("line", "support", "support"), 360,
     "Move the contour to Soprano. Leave the lower voices space for the sustained backing under the lead."),
    (95, 96, ("rest", "line", "support"), 240,
     "Leave the high register to the lead. Return the lower instrumental line to Alto over the sustained G bass."),
]
REVISED_CAST = [
    (89, 91, ("rest", "answer", "support"), 240,
     "Let Tenor resolve the G suspension to F sharp under song. Give Alto the space after woe."),
    (92, 93, ("line", "support", "rest"), 240,
     "Bring Soprano in for the G to B flat and F to D figure. Let Tenor breathe before the cadence."),
    (94, 96, ("rest", "support", "support"), 240,
     "Give love to Lead over a single G pedal. Carry the inner C to B and then A as the suspension resolves."),
]


def corrected_lead(evidence, reference_path):
    """Use only the aligned solo staff for this pilot. Human mm. 90-97 align to agent mm. 89-96."""
    document = ET.parse(reference_path)
    solo = next(p.get("id") for p in document.findall("./part-list/score-part")
                if "独唱" in p.findtext("part-name", ""))
    staff = document.find(f"./part[@id='{solo}']")
    notes, divisions, tied = [], 0, None
    source_hash = sha256(reference_path)
    for measure in staff.findall("measure"):
        divisions = int(measure.findtext("attributes/divisions", divisions))
        number = int(measure.get("number"))
        if not FIRST + 1 <= number <= LAST + 1:
            continue
        bar = evidence["bars"][number-2]
        pos = bar["start_tick"]
        for index, n in enumerate(measure.findall("note")):
            ticks, remainder = divmod(int(n.findtext("duration")) * TPQ, divisions)
            if remainder or ticks % GRID or n.find("chord") is not None:
                raise ValueError("The pilot needs a monophonic, grid-aligned solo staff")
            start, pos = pos, pos + ticks
            if n.find("rest") is not None:
                if tied:
                    raise ValueError("Rest interrupts a reference tie")
                continue
            q = n.find("pitch")
            pc = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[q.findtext("step")]
            pitch = (int(q.findtext("octave"))+1)*12 + pc + int(q.findtext("alter", "0"))
            kinds = {t.get("type") for t in n.findall("tie")}
            syllable = n.findtext("lyric/text", "")
            if syllable and n.findtext("lyric/syllabic") in ("begin", "middle"):
                syllable += "-"
            begin = tick_to_seconds(evidence, start)
            finish = tick_to_seconds(evidence, pos)
            if "stop" in kinds:
                if not tied or tied["pitch"] != pitch or tied["end"] != begin or syllable:
                    raise ValueError("Inconsistent reference tie or lyric")
                event = tied
                event["end"] = finish
                event["reference_measures"].append(number)
            else:
                if tied:
                    raise ValueError("Reference tie is missing its continuation")
                event = dict(id=f"solo-ref:{number}:{index}", source="lead", instrument="lead", role="lead",
                             pitch=pitch, start=begin, end=finish, syllable=syllable, confidence=.85,
                             attribution="aligned_user_solo_score", reference_measures=[number])
                if number == 92 and syllable.lower() == "woe":
                    # The vocal stem decays into a breath on beat three of agent bar 91.
                    event["end"] = tick_to_seconds(evidence, bar["start_tick"] + 2 * TPQ)
                    event["release_basis"] = "Local vocal-stem decay before the next lyric entrance"
                notes.append(event)
            tied = event if "start" in kinds else None
        if pos != bar["start_tick"] + bar["duration_ticks"]:
            raise ValueError(f"Meter mismatch at reference measure {number}")
    if not notes or {m for n in notes for m in n["reference_measures"]} != set(range(FIRST+1, LAST+2)):
        raise ValueError("Missing reference measures for the pilot")
    lo = tick_to_seconds(evidence, evidence["bars"][FIRST-1]["start_tick"])
    hi = tick_to_seconds(evidence, evidence["bars"][LAST]["start_tick"])
    kept = [n for n in evidence["notes"] if not (n["role"] == "lead" and lo <= n["start"] < hi)]
    overlay = dict(reference=reference_path.name, reference_sha256=source_hash, staff=solo,
                   reference_bars=[FIRST+1, LAST+1], arrangement_bars=[FIRST, LAST], notes=notes)
    return check_evidence(dict(evidence, notes=kept + notes)), overlay


def excerpt(score, evidence, title):
    bars = score["bars"][FIRST-1:LAST]
    lo, hi = bars[0]["start_tick"], bars[-1]["start_tick"] + bars[-1]["duration_ticks"]
    a, b = tick_to_seconds(score, lo), tick_to_seconds(score, hi)

    def harmonies(source):
        return [dict(h, start_tick=max(lo, h["start_tick"])-lo, end_tick=min(hi, h["end_tick"])-lo)
                for h in source if h["start_tick"] < hi and h["end_tick"] > lo]

    parts = {p: deepcopy(score["score"][p][FIRST-1:LAST]) for p in PARTS}
    for part in parts.values():
        part[0][0].pop("tie_stop", None)
        part[-1][-1].pop("tie_start", None)
    ids = {s for part in parts.values() for bar in part for ev in bar for s in ev["source_ids"]}
    anchors = [dict(tick=0, seconds=a)]
    anchors.extend(dict(tick=q["tick"]-lo, seconds=q["seconds"]) for q in score["timing"]["anchors"]
                   if lo < q["tick"] < hi)
    anchors.append(dict(tick=hi-lo, seconds=b))
    reference = dict(evidence, timing={"anchors": anchors},
                     bars=[dict(m, number=i, display_number=m["number"], start_tick=m["start_tick"]-lo)
                           for i, m in enumerate(bars, 1)],
                     harmonies=harmonies(evidence["harmonies"]),
                     notes=[n for n in evidence["notes"] if n["id"] in ids or (n["start"] < b and n["end"] > a)],
                     drums=[d for d in evidence["drums"] if d["id"] in ids or a <= d["time"] < b])
    result = empty_score(check_evidence(reference), title)
    result.update(score=parts, harmonies=harmonies(score["harmonies"]), arranged_bars=list(range(1, len(bars)+1)),
                  source_roles=score.get("source_roles", {}),
                  phrase_plans={str(i-FIRST+1): plan for k, plan in score.get("phrase_plans", {}).items()
                                if FIRST <= (i := int(k)) <= LAST})
    return result, reference


def export_take(root, label, score, evidence, config, version):
    title = "Everytime You Kissed Me | mm. 89-96 | " + version
    clip, reference = excerpt(score, evidence, title)
    report = validate(clip, reference)
    if not report["passed"]:
        raise ValueError(report["errors"])
    files = root / label
    files.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(tmp)
        for name, value in [("score", clip), ("evidence", reference), ("validation", report), ("config", config)]:
            store.write(name + ".json", value)
        exported = store.path(export_bundle(store, config))
        for part in ("Full_Mix", "Lead", "VP", *CHOIR):
            shutil.copyfile(exported / "audio" / (part + ".mp3"), files / (part + ".mp3"))
        # Use the same aligned vocal stems and balance as the full mix.
        from vibacappella.render import MIX_GAINS
        inputs = [item for part in CHOIR for item in ("-i", str(exported/"audio"/(part+".wav")))]
        weights = " ".join(str(MIX_GAINS[p]) for p in CHOIR)
        subprocess.run([config["render"]["ffmpeg"], "-nostdin", "-v", "error", *inputs,
                        "-filter_complex", f"amix=inputs=4:weights='{weights}':normalize=0",
                        "-c:a", "libmp3lame", "-b:a", "192k", str(files/"SATB.mp3")], check=True)
        shutil.copyfile(exported / "scores/Full_Score.musicxml", files / "score.musicxml")
        shutil.copyfile(exported / "midi/Full_Score.mid", files / "score.mid")
        if label == "after":
            shutil.copyfile(exported / "scores/Full_Score.pdf", files / "score.pdf")
        shutil.copyfile(exported / "score.json", files / "score.json")


def listening_page(root, comparison, cues):
    tracks = [("全体", "Full_Mix"), ("女高音", "Soprano"), ("女低音", "Alto"),
              ("男高音", "Tenor"), ("男低音", "Bass"), ("四部伴唱", "SATB"), ("主唱", "Lead"), ("人声打击", "VP")]
    revised = "lead_reference" in comparison
    versions = ("上次乐句版", "本次修订版") if revised else ("Sonnet 5.5 审校版", "乐句编配")
    description = ("主唱按原唱分轨和人工谱对齐，伴唱重新分工，VP 随低音留出空拍。两版的和弦与速度相同。"
                   if revised else "两版使用相同主唱、VP、口哨、和声与速度。")
    old, new = (comparison[key]["texture"] for key in ("before", "after"))
    overlap = f'有音高声部同时唱同一实际音高的时间由 {old["unison_seconds"]:.2f} 秒变为 {new["unison_seconds"]:.2f} 秒。'
    options = "".join(f'<option value="{name}">{label}</option>' for label, name in tracks)
    def row(p):
        old, new = [comparison[key]["workload"][p] for key in ("before", "after")]
        return (f'<tr><th scope="row">{p}</th><td>{old["attacks"]}</td><td>{new["attacks"]}</td>'
                f'<td>{old["short_notes"]}</td><td>{new["short_notes"]}</td></tr>')
    rows = "".join(row(p) for p in CHOIR)
    html = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Everytime You Kissed Me · 第 89–96 小节</title>
<style>body{{font:17px/1.55 system-ui,sans-serif;color:#242e32;max-width:46rem;margin:2.5rem auto;padding:0 1.2rem}}
h1{{line-height:1.15}}section{{margin:2rem 0}}label{{display:inline-block;margin:0 .8rem .7rem 0}}
select,button{{font:inherit}}audio{{display:block;width:100%;margin:.7rem 0}}table{{border-collapse:collapse}}
td,th{{padding:.35rem .65rem;border-bottom:1px solid #ccd6d5;text-align:right}}th:first-child{{text-align:left}}a{{color:#17685b}}</style>
<h1>Everytime You Kissed Me</h1><p>第二段副歌，第 89–96 小节。{description}五个人声用钢琴采样代奏。</p>
<section><label>版本 <select id="take"><option value="after">{versions[1]}</option><option value="before">{versions[0]}</option></select></label>
<label>声部 <select id="part">{options}</select></label>
<button data-time="{cues[90]:.6f}">第 90 小节 · song</button> <button id="focus" data-time="{cues[94]:.6f}">第 94 小节 · love</button>
<audio id="player" src="after/Full_Mix.mp3" preload="metadata" controls></audio>
<p>切换版本或声部会保留播放位置。可单听四部伴唱，或在第 94 小节比较主唱尾音。</p>
<a href="after/score.pdf">新版总谱 PDF</a> · <a href="after/score.musicxml">新版 MusicXML</a> · <a href="before/score.musicxml">旧版 MusicXML</a></section>
<section><h2>原曲同一段</h2><audio id="source" controls preload="none" src="original.mp3"></audio></section>
<section><h2>伴唱起音</h2><table><tr><th>声部</th><th>旧版</th><th>新版</th><th>旧版 &lt;200 ms</th><th>新版 &lt;200 ms</th></tr>{rows}</table>
<p>{overlap} 延音线两侧算一次起音。乐句分工和测量记录见<a href="comparison.json">对照数据</a>。</p></section>
<script>
const player=document.getElementById('player'), source=document.getElementById('source');
const take=document.getElementById('take'), part=document.getElementById('part');
let loading=false, cue=0, resume=false;
function switchTrack() {{
  if(!loading) {{cue=player.currentTime; resume=!player.paused;}}
  loading=true;
  player.pause();
  player.onloadedmetadata=()=>{{
    player.currentTime=Math.min(cue,player.duration); loading=false;
    if(resume) player.play().catch(error=>{{
      if(error.name!=='AbortError' && error.name!=='NotAllowedError') console.error(error);
    }});
  }};
  player.src=take.value+'/'+part.value+'.mp3';
}}
take.onchange=part.onchange=switchTrack;
document.querySelectorAll('button[data-time]').forEach(b=>b.onclick=()=>{{
  cue=Number(b.dataset.time); if(!loading) player.currentTime=cue;
}});
player.onplay=()=>source.pause(); source.onplay=()=>{{resume=false; player.pause();}};
</script></html>'''
    (root / "index.html").write_text(html, encoding="utf-8")


def build(run, output, previous_pilot=None, lead_reference=None):
    before = read_json(run / "score.json")
    evidence = read_json(run / "evidence.json")
    config = read_json(run / "config.json")
    audio = run / "input/source.flac"
    if sha256(audio) != before["source_sha256"] or before["source_sha256"] != evidence["audio_sha256"]:
        raise ValueError("The score, evidence and original recording must match")
    ref_after = evidence
    cast = CAST
    fixed = ("Lead", "VP", "Whistle")
    titles = ("Reviewed Sonnet 5.5", "Phrase pilot")
    source_path = run / "score.json"
    overlay = None
    if previous_pilot is not None:
        source_path = previous_pilot / "after/score.json"
        previous = read_json(source_path)
        basis, _ = excerpt(before, evidence, "")
        if any(previous[key] != basis[key] for key in ("source_sha256", "bars", "timing", "harmonies")):
            raise ValueError("Previous pilot must use the same recording, excerpt and locked harmony")
        for p in PARTS:
            before["score"][p][FIRST-1:LAST] = previous["score"][p]
        before.setdefault("phrase_plans", {}).update(
            {str(FIRST-1+int(i)): v for i, v in previous["phrase_plans"].items()})
        ref_after, overlay = corrected_lead(evidence, lead_reference)
        cast, fixed, titles = REVISED_CAST, ("Whistle",), ("Previous phrase pilot", "Revised vocal arrangement")
    after = deepcopy(before)
    for first, last, roles, release, reason in cast:
        density = (.6 if first < 94 else .34) if previous_pilot else .5
        arrange_bars(after, ref_after, first, last, texture="sustain", density=density,
                     vp_style="sparse" if previous_pilot else "source",
                     phrase=dict(roles=dict(zip(CHOIR[:3], roles)), bass="anchor", articulation="connected",
                                 entry_ticks=240 if first == FIRST else 0, release_ticks=release, reason=reason))
    if previous_pilot:
        entrance = [n for n in after["score"]["VP"][FIRST-1] if n["pitch"] is not None and n["offset"] > 0]
        replace_events(after, "VP", FIRST, entrance,
                       "Let Bass take the first downbeat and give the percussionist a breath after the previous roll.")
    for p in fixed:
        after["score"][p] = before["score"][p]
    bar_start = lambda n: tick_to_seconds(before, before["bars"][n-1]["start_tick"])
    a, b = bar_start(FIRST), bar_start(LAST+1)
    comparison = dict(bars=[FIRST, LAST], original_seconds=[a, b], baseline_score_sha256=sha256(source_path),
                      source_sha256=before["source_sha256"], fixed_parts=list(fixed),
                      after_method="Local arrange_bars with explicit phrase roles",
                      phrase_plans=after["phrase_plans"], new_model_calls=0, human_sung_trial=False)
    for label, score, reference, title in (("before", before, evidence, titles[0]), ("after", after, ref_after, titles[1])):
        report = validate(score, reference, FIRST, LAST)
        if not report["passed"]:
            raise ValueError(report["errors"])
        comparison[label] = report
        export_take(output, label, score, reference, config, title)
    if overlay:
        comparison["lead_reference"] = "after/lead_reference.json"
        write_json(output / comparison["lead_reference"], overlay)
    subprocess.run([config["render"]["ffmpeg"], "-nostdin", "-v", "error", "-i", str(audio),
                    "-ss", str(a), "-t", str(b-a), "-c:a", "libmp3lame", "-b:a", "192k",
                    str(output/"original.mp3")], check=True)
    write_json(output / "comparison.json", comparison)
    listening_page(output, comparison, {n: bar_start(n)-a for n in (90, 94)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=SYSTEM/"runs/eykm-sonnet55-01")
    parser.add_argument("--output", type=Path, help="New directory for the aligned audio, scores and comparison")
    parser.add_argument("--previous-pilot", type=Path, help="Compare the prior phrase pilot to the revised voicing, solo and VP")
    parser.add_argument("--lead-reference", type=Path, default=SYSTEM.parent/"EYKM_human.musicxml",
                        help="Solo staff used for lyric and phrase alignment with --previous-pilot")
    args = parser.parse_args()
    name = "EYKM_Phrase_Pilot_v2" if args.previous_pilot else "EYKM_Phrase_Pilot"
    dest = (args.output or SYSTEM.parent/"outputs"/name).resolve()
    if dest.exists():
        parser.error("Choose a new --output directory for this comparison")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp)/dest.name
        staged.mkdir()
        build(args.run.resolve(), staged, args.previous_pilot, args.lead_reference)
        staged.rename(dest)
    print(dest / "index.html")
