"""Render synchronized, equal-gain alternatives for the local rehearsal page."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .export import midi, musicxml
from .music import PARTS, playback_seconds
from .reduction import TAKES, Reduction
from .storage import command, digest, write_json


def render_auditions(store, root, cfg):
    import numpy as np
    import soundfile as sf

    from .render import MIX_GAINS, sample_stem

    evidence = store.read("evidence.json")
    spec = store.read("agent/reduction/spec.json")
    auditions = store.read("agent/reduction/auditions.json")
    generation = store.read("generation.json")
    if spec != generation["section_plan"] or digest(auditions) != generation["auditions_digest"]:
        raise ValueError("Rehearsal choices differ from the frozen performances")
    reduction = Reduction(
        evidence,
        cfg["arrangement"]["max_phrase_seconds"],
        spec["whistle_min_confidence"],
        spec.get("attack_policy", "move"),
    )
    rc = cfg["render"]
    sr = rc["sample_rate"]
    dest = root / "auditions"
    dest.mkdir()
    bank = None
    if rc["audio_backend"] == "samples":
        from .samples import SampleBank

        bank = SampleBank(Path(rc["soundfont"]))
    files = {}
    peak = 0.0
    with TemporaryDirectory(dir=dest) as temp:
        for take in TAKES:
            choices = []
            for row, chosen in zip(auditions["phrases"], spec["phrases"], strict=True):
                name = row["equivalent"].get(take, take)
                identity = row.get("performances", {}).get(take, row["takes"][name]["performance_digest"])
                choices.append(dict(chosen, take=take, performance_digest=identity))
            score = reduction.score(dict(spec, phrases=choices), cfg["arrangement"]["title"])
            raw = Path(temp) / (take + ".wav")
            if bank is not None:
                frames = round((score["playback_timing"]["anchors"][-1]["seconds"] + 2.5) * sr)
                mix = np.zeros((frames, 2), np.float32)
                for p in PARTS:
                    mix += sample_stem(score, p, bank, 0, frames, sr) * MIX_GAINS[p]
                sf.write(raw, mix, sr, subtype="FLOAT")
                peak = max(peak, float(np.max(np.abs(mix))))
                del mix
            else:
                if rc["audio_backend"] == "fluidsynth":
                    source = Path(temp) / (take + ".mid")
                    midi(score, source)
                    args = [rc["fluidsynth"], "-ni", "-r", str(sr), "-F", raw, rc["soundfont"], source]
                else:
                    source = Path(temp) / (take + ".musicxml")
                    musicxml(score, source)
                    args = [rc["musescore"], "-o", raw, source]
                command(args, root / "logs" / (take + "-audition.log"), rc["timeout_seconds"])
                with sf.SoundFile(raw) as audio:
                    peak = max(
                        peak, max((float(np.max(np.abs(x))) for x in audio.blocks(65536)), default=0.0)
                    )
        gain = 0.9 / peak if peak else 1.0
        for take in TAKES:
            target = dest / (take + (".mp3" if rc["mp3"] else ".wav"))
            command(
                [
                    rc["ffmpeg"],
                    "-v",
                    "error",
                    "-nostdin",
                    "-i",
                    Path(temp) / (take + ".wav"),
                    "-af",
                    f"volume={gain:.9g}",
                    "-c:a",
                    "libmp3lame" if rc["mp3"] else "pcm_s24le",
                    *(["-b:a", "192k"] if rc["mp3"] else []),
                    target,
                ],
                root / "logs" / (take + "-encode.log"),
                rc["timeout_seconds"],
            )
            files[take] = target.name
    markers = []
    for choice in spec["phrases"]:
        first, last = choice["bars"]
        bar = score["bars"][last - 1]
        markers.append(
            dict(
                bars=[first, last],
                selected=choice["take"],
                start=playback_seconds(score, score["bars"][first - 1]["start_tick"]),
                end=playback_seconds(score, bar["start_tick"] + bar["duration_ticks"]),
            )
        )
    write_json(
        dest / "listening.json",
        dict(
            files=files,
            phrases=markers,
            common_gain=gain,
            soundfont_sha256=bank.hash if bank else None,
            spec_digest=digest(spec),
            human_listening_review=False,
        ),
    )


def controls(store, root, origin, questions=()):
    import json
    import os
    from html import escape
    from urllib.parse import quote

    receipt = root / "auditions" / "listening.json"
    if not receipt.is_file():
        return ""
    data = json.loads(receipt.read_text())
    labels = {"outline": "疏编", "chorale": "持续和声", "answer": "应答"}
    options = "".join(
        f'<option value="{n}" data-start="{r["start"]:.6f}" data-end="{r["end"]:.6f}" '
        f'data-choice="{r["selected"]}">第 {r["bars"][0]}–{r["bars"][1]} 小节 · 选用{labels[r["selected"]]}</option>'
        for n, r in enumerate(data["phrases"])
    )
    takes = "".join(
        f'<option value="{escape(take)}" data-file="auditions/{escape(name)}">{labels[take]}</option>'
        for take, name in data["files"].items()
    )
    source = store.path(store.read("state.json")["input"])
    if source.is_file():
        url = escape(quote(os.path.relpath(source, root)))
        takes += f'<option value="recording" data-offset="{origin}" data-file="{url}">原始录音（本机）</option>'
    issues = "".join(
        f'<option value="{row["observed_seconds"]:.6f}">{escape(row["part"])} · '
        f'{row["observed_seconds"]:.2f} 秒</option>' for row in questions
    )
    issue_picker = (
        f'<label>待核起音 <select id="attack-question"><option value="">选择原录音位置</option>{issues}</select></label>'
        if issues else ""
    )
    return f"""<section><h2>逐句对听</h2>
<label>乐句 <select id="phrase">{options}</select></label>
<label>配法 <select id="take">{takes}</select></label>
{issue_picker}
<button id="replay" type="button">从句首听</button> <audio controls preload="none" id="audition"></audio>
<p><a href="arrangement-spec.json">编曲选择与理由</a> · <a href="phrase-auditions.json">实谱测量</a></p></section>
<script>
(() => {{
  const phrase = document.getElementById("phrase"), take = document.getElementById("take");
  const player = document.getElementById("audition");
  const question = document.getElementById("attack-question");
  const marker = () => phrase.selectedOptions[0].dataset;
  let offset = 0;
  function cue(time, play) {{
    const source = take.selectedOptions[0].dataset, file = source.file;
    offset = Number(source.offset || 0);
    const seek = () => {{ player.currentTime = time + offset; if (play) player.play().catch(() => {{}}); }};
    player.onloadedmetadata = null;
    if (player.getAttribute("src") === file && player.readyState >= 1) seek();
    else {{ player.onloadedmetadata = seek; player.preload = "auto"; player.src = file; player.load(); }}
  }}
  phrase.onchange = () => {{
    if (question) question.value = "";
    take.value = marker().choice;
    cue(+marker().start, true);
  }};
  if (question) question.onchange = () => {{
    if (!question.value) return;
    const time = Number(question.value) - {float(origin)};
    const index = Array.from(phrase.options).findIndex(o => +o.dataset.start <= time && time < +o.dataset.end);
    if (index < 0) return;
    phrase.selectedIndex = index;
    take.value = take.querySelector('option[value="recording"]') ? "recording" : marker().choice;
    cue(Math.max(+marker().start, time - 0.7), true);
  }};
  take.onchange = () => {{
    const t = player.currentTime - offset;
    cue(t >= +marker().start && t < +marker().end ? t : +marker().start, true);
  }};
  document.getElementById("replay").onclick = () => cue(+marker().start, true);
  player.ontimeupdate = () => {{ if (player.currentTime - offset >= +marker().end) player.pause(); }};
  take.value = marker().choice;
  player.src = take.selectedOptions[0].dataset.file;
}})();
</script>"""


def pitch_review_controls(score, issues):
    """Cue each doubtful sonority with the pitch spellings used on the score."""
    from bisect import bisect_right
    from html import escape
    from .export import written_pitch

    if not issues:
        return ""
    names = dict(Lead="主唱", Whistle="口哨", Soprano="女高", Alto="女中", Tenor="男高", Bass="男低")
    stops = [h["end_tick"] for h in score["harmonies"]]
    keys = [k for k in score.get("rehearsal_marks", []) if "fifths" in k]
    rows = []
    for issue in issues:
        number = issue["bar"]
        h = score["harmonies"][bisect_right(stops, issue["tick"])]
        chord = h["candidates"][h["selected"]]
        key = next((k for k in reversed(keys) if k["bar"] <= number), {})

        def label(pitch):
            step, alter, octave = written_pitch(pitch, key.get("fifths"), chord, key.get("mode"))
            return step + {-1: "♭", 0: "", 1: "♯"}[alter] + str(octave)

        if issue["kind"] == "unconfirmed_chromatic_note":
            description = (f'{names[issue["part"]]} {label(issue["pitch"])}，'
                           f'两路录音在同一音区更支持 {label(issue["measured_neighbour"])}')
        else:
            pair = " 与 ".join(names[part] + " " + label(pitch)
                               for part, pitch in zip(issue["parts"], issue["pitches"], strict=True))
            description = pair + " 持续构成半音关系"
        rows.append(f'<li><button type="button" data-pitch-bar="{number}">第 {number} 小节</button> '
                    f'{escape(description)}（{escape(chord["symbol"])}）</li>')
    return "<details><summary>需听审的音高（" + str(len(rows)) + " 处）</summary><ul>" + "".join(rows) + "</ul></details>"


def phrase_controls(store, root, score, extension, pitch_conflicts=()):
    """Match the same musical position in the original and the reviewed rehearsal takes."""
    import json
    import os
    from html import escape
    from urllib.parse import quote

    from .music import tick_to_seconds

    take_files = [
        ("score", "本版排练音", root / "audio" / ("Full_Mix." + extension)),
        ("recording", "原录音", store.path(store.read("state.json")["input"])),
        ("draft", "首稿排练音", store.path("work/phrase-readback/audio/Full_Mix.wav")),
    ]
    gesture_link = ""
    if (root / "gesture-review.json").is_file():
        take_files.append(("alternative", "另一份配唱", store.path("work/phrase-alternative/audio/Full_Mix.wav")))
        gesture_link = ' · <a href="gesture-review.json">最终谱面与排练音核查</a>'
    options = "".join(
        f'<option value="{key}" data-file="{escape(quote(os.path.relpath(path, root)))}">{label}</option>'
        for key, label, path in take_files if path.is_file()
    )
    ticks = [b["start_tick"] for b in score["bars"]] + [score["timing"]["anchors"][-1]["tick"]]
    markers = {
        name: [round(mapping(score, tick), 6) for tick in ticks]
        for name, mapping in (("source", tick_to_seconds), ("rehearsal", playback_seconds))
    }
    return f"""<section><h2>按小节对听</h2>
<label>从第 <input id="bar-start" type="number" min="1" max="{len(ticks)-1}" value="1"> 小节</label>
<label>到第 <input id="bar-end" type="number" min="1" max="{len(ticks)-1}" value="1"> 小节</label>
<label>试听 <select id="bar-take">{options}</select></label>
<button type="button" id="bar-play">从选段开头听</button>
<audio id="bar-audio" controls preload="none"></audio>
{pitch_review_controls(score, pitch_conflicts)}
<p><a href="arrangement-spec.json">编曲与和声决定</a> · <a href="phrase-readback.json">逐句复核记录</a>{gesture_link}</p></section>
<script>
(() => {{
  const times = {json.dumps(markers, separators=(",", ":"))};
  const first = document.getElementById('bar-start'), last = document.getElementById('bar-end');
  const select = document.getElementById('bar-take'), player = document.getElementById('bar-audio');
  const timeline = key => key === 'recording' ? times.source : times.rehearsal;
  const clamp = (n, low, high) => Math.max(low, Math.min(n, high));
  function span() {{
    const a = clamp(Math.round(Number(first.value)) || 1, 1, times.source.length-1);
    const b = clamp(Math.round(Number(last.value)) || a, a, times.source.length-1);
    first.value = a;
    last.value = b;
    return [a-1, b];
  }}
  let current = select.value;
  function seek(time, play) {{
    const file = select.selectedOptions[0].dataset.file;
    const jump = () => {{ player.currentTime = time; if (play) player.play().catch(() => {{}}); }};
    player.onloadedmetadata = null;
    if (file === player.getAttribute('src') && player.readyState >= 1) jump();
    else {{ player.onloadedmetadata = jump; player.src = file; player.load(); }}
  }}
  function restart() {{ seek(timeline(current)[span()[0]], true); }}
  document.querySelectorAll('[data-pitch-bar]').forEach(button => {{
    button.onclick = () => {{ first.value = last.value = button.dataset.pitchBar; restart(); }};
  }});
  select.onchange = () => {{
    const [a,b] = span(), before = timeline(current), t = player.currentTime;
    current = select.value;
    const after = timeline(current);
    let bar = a, beat = 0;
    if (t >= before[a] && t < before[b]) {{
      while (bar+1 < b && t >= before[bar+1]) bar++;
      beat = (t-before[bar]) / (before[bar+1]-before[bar]);
    }}
    seek(after[bar] + beat * (after[bar+1]-after[bar]), true);
  }};
  first.onchange = last.onchange = () => {{ const [a] = span(); seek(timeline(current)[a], false); }};
  document.getElementById('bar-play').onclick = restart;
  player.ontimeupdate = () => {{ if (!player.paused && player.currentTime >= timeline(current)[span()[1]]) player.pause(); }};
  player.src = select.selectedOptions[0].dataset.file;
}})();
</script>"""
