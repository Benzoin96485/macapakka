"""Read-only tools for consulting the current recording and the score currently being composed."""

from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
import os
import tempfile

from .agent import check_args, schema
from .analysis import recording_paths
from .music import PARTS, TPQ, playback_seconds, seconds_to_tick, sound_events, tick_to_seconds
from .storage import command, digest, read_json, sha256, worker_env, write_json

INT = {"type": "integer"}
STR = {"type": "string"}
WINDOW = {"start_bar": INT, "end_bar": INT}
PAGE = 24
VIEWS_DESCRIPTION = "Mix and stem names are supplied in the recording context. A slash requests fresh separation of this excerpt."
GUIDANCE = """You may consult recording tools when a musical decision needs more evidence. You choose whether to call them.
If the supplied context is sufficient, submit the requested final tool immediately. Inspect a short passage for source note IDs,
check a suspected wrong pitch on aligned stems, or try another view or transcription method if an onset is ambiguous.
Read measurements before submitting. A stable pitch on a mixed track has uncertain attribution. Creative vocal lines can be
compared in the score; acoustic pitch evidence applies to recorded notes. Different separations of one recording can share bleed and estimator errors. Recording seconds and rehearsal seconds may differ."""
INSPECT = "inspect_recording"
PITCH = "check_note_pitch"
TRANSCRIBE = "transcribe_passage"
SCORE = "inspect_score"


def enum(values):
    return {"type": "string", "enum": list(values)}


def page(rows, offset):
    if offset < 0:
        raise ValueError("offset must be non-negative")
    return {
        "total": len(rows),
        "rows": rows[offset : offset + PAGE],
        "next_offset": offset + PAGE if offset + PAGE < len(rows) else None,
    }


@lru_cache(maxsize=128)
def file_hash(path, size, mtime, ctime):
    return sha256(path)


def stamp(path):
    stat = path.stat()
    return path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def contents(path):
    return file_hash(*stamp(path))


def installed_roformer(settings):
    fields = ("roformer_implementation", "roformer_config", "roformer_checkpoint")
    if any(settings[k] for k in fields):
        return
    cache_dirs = (
        Path.home() / "Library/Caches",
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")),
    )
    for cache in cache_dirs:
        root = cache / "vibacappella/bs-roformer-viperx"
        model = "model_bs_roformer_ep_317_sdr_12.9755"
        config = root / "configs/viperx" / (model + ".yaml")
        checkpoint = root / (model + ".ckpt")
        if (
            config.is_file()
            and checkpoint.is_file()
            and (root / "models/bs_roformer/bs_roformer.py").is_file()
        ):
            settings.update(zip(fields, map(str, (root, config, checkpoint))))
            return


def against_reference(reading, delta):
    """Change the integer comparison pitch without re-estimating the recording."""
    if not delta or "median_cents" not in reading:
        return reading
    shifted = dict(reading, median_cents=round(reading["median_cents"] + 100 * delta, 1))
    for key in ("thirds_cents", "p10_p90_cents"):
        shifted[key] = [round(x + 100 * delta, 1) if x is not None else None for x in reading[key]]
    if "semitones_from_reference" in reading:
        shifted["semitones_from_reference"] = reading["semitones_from_reference"] + delta
    return shifted


class RecordingTools:
    def __init__(self, source, session, cfg, evidence):
        self.source, self.session, self.cfg, self.e = source, session, cfg, evidence
        self.ac = cfg["analysis"]
        self.notes = {n["id"]: n for n in evidence["notes"]}
        self.bars = evidence["bars"]
        self.starts = [b["start_tick"] for b in self.bars]
        self.sources = {}
        self.expected = {}
        self.recent = []
        self.stage_calls = {}
        self.scores = {}
        self.score_ids = {}
        self.source_id = digest(evidence)
        self.settings = {
            k: self.ac.get(k, "")
            for k in (
                "device",
                "game_model_dir",
                "game_language",
                "roformer_implementation",
                "roformer_config",
                "roformer_checkpoint",
            )
        }
        installed_roformer(self.settings)
        demucs = self.ac.get("probe_demucs_model", "auto")
        self.settings["demucs_model"] = (
            self.ac.get("demucs_model", "htdemucs_6s") if demucs == "auto" else demucs
        )
        state = source.read("state.json") if source.path("state.json").is_file() else {}
        if state.get("input_sha256") and state["input_sha256"] != evidence["audio_sha256"]:
            raise ValueError("The recording evidence belongs to another input")
        if state.get("input") and source.path(state["input"]).is_file():
            self.sources["mix"] = source.path(state["input"])
            self.expected["mix"] = evidence["audio_sha256"]
        aligned = self.e.get("provenance", {}).get("stems", {})
        for name, path in recording_paths(source, self.ac).items():
            if name != "mix" and path.is_file() and aligned.get(name, {}).get("sha256"):
                self.sources[name] = path.resolve()
                self.expected[name] = aligned[name]["sha256"]
        self.runtime = (
            self.available_runtime() if self.sources and cfg["llm"].get("max_probes_per_stage", 8) else {}
        )
        self.views = (
            list(self.sources)
            if all(self.runtime.get(k) for k in ("soundfile", "scipy", "librosa", "numpy"))
            else []
        )
        if "mix" in self.views and self.runtime.get("demucs") and self.settings["demucs_model"]:
            model = self.settings["demucs_model"]
            names = ["vocals", "bass", "drums", "other"] + (
                ["piano", "guitar"] if model == "htdemucs_6s" else []
            )
            self.views.extend("demucs/" + p for p in names)
        roformer = [
            self.settings[k]
            for k in ("roformer_implementation", "roformer_config", "roformer_checkpoint")
        ]
        if (
            "mix" in self.views
            and self.runtime.get("torch")
            and all(roformer)
            and (Path(roformer[0]).expanduser() / "models/bs_roformer/bs_roformer.py").is_file()
            and all(Path(p).expanduser().is_file() for p in roformer[1:])
        ):
            self.views.extend(("roformer/vocals", "roformer/accompaniment"))
        self.methods = ["pyin_notes", "attacks", "beats"]
        if self.runtime.get("madmom"):
            self.methods.extend(("chords_cnn", "chords_chroma"))
        if (
            self.runtime.get("basic-pitch")
            and self.runtime.get("onnxruntime")
            and self.runtime.get("basic_pitch_weights")
        ):
            self.methods.insert(0, "basic_pitch")
        game = self.settings["game_model_dir"]
        if (
            game
            and self.runtime.get("onnxruntime")
            and all(
                (Path(game).expanduser() / n).is_file()
                for n in (
                    "config.json",
                    "encoder.onnx",
                    "dur2bd.onnx",
                    "segmenter.onnx",
                    "bd2dur.onnx",
                    "estimator.onnx",
                )
            )
        ):
            self.methods.append("game")
        self.code = {
            m: contents(Path(__file__).with_name(m + ".py"))
            for m in (
                "recording_tools",
                "tool_dialogue",
                "probe_worker",
                "audio_worker",
                "acoustic_attacks",
                "ensemble_harmony",
                "game",
                "separation_views",
                "sonority",
                "texture",
            )
        }
        assets = []
        if "game" in self.methods:
            folder = Path(game).expanduser()
            assets.extend([folder / "config.json", *sorted(folder.glob("*.onnx"))])
        if "roformer/vocals" in self.views:
            folder = Path(roformer[0]).expanduser() / "models/bs_roformer"
            assets.extend([*(Path(s).expanduser() for s in roformer[1:]), *sorted(folder.glob("*.py"))])
        self.asset_files = assets

    def available_runtime(self):
        root = self.session.path("work/recording-probes")
        root.mkdir(parents=True, exist_ok=True)
        try:
            with tempfile.TemporaryDirectory(dir=root) as directory:
                envfile = Path(directory) / "runtime.json"
                command(
                    [self.ac["python"], "-m", "vibacappella.probe_worker", "--versions", envfile],
                    root / "runtime.log",
                    30,
                    worker_env(),
                    [self.cfg["llm"]["api_key_env"]],
                )
                return read_json(envfile)
        except (OSError, RuntimeError):
            return {}

    def set_scores(self, **scores):
        self.scores = scores
        self.score_ids = {k: digest(v) for k, v in scores.items()}

    def context(self):
        return {
            "bars": len(self.bars),
            "clock": "seconds in the original recording; 480 ticks per quarter",
            "aligned_views": [v for v in self.views if "/" not in v],
            "fresh_separation_views": [v for v in self.views if "/" in v],
            "passage_methods": self.methods if self.views else [],
            "compiled_takes": list(self.scores),
            "recent_observations": self.recent[-4:],
        }

    def signature(self):
        files = {name: [str(p), *stamp(p)[1:]] for name, p in self.sources.items() if p.is_file()}
        return digest(
            [
                self.source_id,
                self.score_ids,
                self.code,
                self.ac.get("python"),
                self.runtime,
                self.settings,
                {str(p): stamp(p)[1:] for p in self.asset_files if p.is_file()},
                files,
            ]
        )

    def schemas(self):
        tools = [
            schema(
                INSPECT,
                "Look up acoustic note IDs, transcription uncertainties, chord recognizers or drum/beat evidence in up to four bars. Recording seconds use the source clock.",
                {
                    **WINDOW,
                    "layer": enum(
                        [
                            "lead",
                            "flute",
                            "backing",
                            "piano",
                            "guitar",
                            "bass",
                            "other",
                            "harmony",
                            "rhythm",
                        ]
                    ),
                    "offset": INT,
                },
                [*WINDOW, "layer"],
            )
        ]
        if self.views:
            tools.extend(
                [
                    schema(
                        PITCH,
                        "Measure pitch using pYIN. Supply 1–8 nearby source note_ids, or recording_seconds=[start,end] in the original recording with views and reference_midi to check a candidate, including a missing note. For one ID you can also test a different reference_midi. Positive cents mean the recording is higher. "
                        + VIEWS_DESCRIPTION,
                        {
                            "note_ids": {"type": "array", "items": STR},
                            "recording_seconds": {"type": "array", "items": {"type": "number"}},
                            "views": {"type": "array", "items": enum(self.views)},
                            "reference_midi": {"type": "integer", "minimum": 0, "maximum": 127},
                        },
                        [],
                    ),
                    schema(
                        TRANSCRIBE,
                        "Run a local method on a short recording excerpt. basic_pitch returns polyphonic notes; soft or distinct changes its detection thresholds. pyin_notes is monophonic; attacks gives independent transients and pitch candidates; game separates vocal-note boundaries. beats estimates a local pulse; chords_cnn/chords_chroma estimate chord spans when installed. Short clips may have ambiguous meter or harmony. "
                        + VIEWS_DESCRIPTION,
                        {
                            **WINDOW,
                            "view": enum(self.views),
                            "method": enum(self.methods),
                            "sensitivity": enum(["balanced", "soft", "distinct"]),
                            "offset": INT,
                        },
                        [*WINDOW, "view", "method"],
                    ),
                ]
            )
        if self.scores:
            tools.append(
                schema(
                    SCORE,
                    "Read a compiled take in up to four bars. Inspect paired pitches and clashes, texture/doublings or one part's tied sounding notes with both clocks.",
                    {
                        **WINDOW,
                        "take": enum(self.scores),
                        "focus": enum(["notes", "sonority", "texture"]),
                        "part": enum(PARTS),
                        "offset": INT,
                    },
                    [*WINDOW, "take", "focus"],
                )
            )
        return tools

    def ticks(self, start_bar, end_bar):
        if not 1 <= start_bar <= end_bar <= len(self.bars) or end_bar - start_bar >= 4:
            raise ValueError("Choose 1 to 4 consecutive existing bars")
        last = self.bars[end_bar - 1]
        return self.starts[start_bar - 1], last["start_tick"] + last["duration_ticks"]

    def position(self, t):
        i = max(0, min(len(self.starts) - 1, bisect_right(self.starts, t) - 1))
        return {"bar": i + 1, "offset_quarters": round((t - self.starts[i]) / TPQ, 3)}

    def inspect_recording(self, start_bar, end_bar, layer, offset=0):
        lo, hi = self.ticks(start_bar, end_bar)
        a, b = tick_to_seconds(self.e, lo), tick_to_seconds(self.e, hi)
        if layer == "harmony":
            rows = [
                {
                    "id": h["id"],
                    **self.position(h["start_tick"]),
                    "candidates": [c["symbol"] for c in h["candidates"]],
                    "confidence": h.get("confidence"),
                    "bass_pc": h["candidates"][0]["bass_pc"],
                    "guide_agreement": h.get("guide_agreement_coverage"),
                }
                for h in self.e["harmonies"]
                if h["start_tick"] < hi and h["end_tick"] > lo
            ]
            guides = {
                k: [
                    [round(max(a, x), 3), round(min(b, y), 3), chord]
                    for x, y, chord in events
                    if x < b and y > a
                ]
                for k, events in self.e.get("provenance", {}).get("chord_guides", {}).items()
                if isinstance(events, list)
            }
            return {**page(rows, offset), "recognizers": guides}
        if layer == "rhythm":
            rows = [
                {
                    "bar": bar["number"],
                    "meter": [bar["numerator"], bar["denominator"]],
                    "meter_unit_seconds": [
                        round(tick_to_seconds(self.e, t), 3)
                        for t in range(
                            bar["start_tick"],
                            bar["start_tick"] + bar["duration_ticks"],
                            4 * TPQ // bar["denominator"],
                        )
                    ],
                    "clock_anchors_seconds": [
                        round(x["seconds"], 3)
                        for x in self.e["timing"]["anchors"]
                        if bar["start_tick"] <= x["tick"] < bar["start_tick"] + bar["duration_ticks"]
                    ],
                    "groove": self.e.get("groove_bars", {}).get(str(bar["number"]), {}),
                }
                for bar in self.bars[start_bar - 1 : end_bar]
            ]
            return page(rows, offset)
        rows = []
        for n in sorted(self.notes.values(), key=lambda n: n["start"]):
            if n["start"] >= b:
                break
            if n["end"] <= a:
                continue
            belongs = (
                n["role"] == "lead"
                if layer == "lead"
                else n["instrument"] == "flute" and n.get("instrument_confidence", 0) >= 0.8
                if layer == "flute"
                else n["role"] in ("backing", "backing_candidate")
                if layer == "backing"
                else n["source"] == layer
            )
            if belongs:
                tick = n.get("notation_tick")
                if tick is None:
                    tick = seconds_to_tick(self.e, n["start"])
                rows.append(
                    {
                        "id": n["id"],
                        **self.position(tick),
                        "seconds": [round(n["start"], 4), round(n["end"], 4)],
                        "midi": n["pitch"],
                        "source": n["source"],
                        "instrument": n["instrument"],
                        "observed_onset_seconds": n.get("observed_start"),
                        "confidence": n["confidence"],
                        "risks": n.get("uncertainties", []),
                        "alternative_midi": n.get("alternative_pitch"),
                    }
                )
        return page(rows, offset)

    def inspect_score(self, start_bar, end_bar, take, focus, part=None, offset=0):
        lo, hi = self.ticks(start_bar, end_bar)
        score = self.scores[take]
        if offset < 0:
            raise ValueError("offset must be non-negative")
        if focus == "sonority":
            from .sonority import inspect_sonority

            return inspect_sonority(score, self.e, start_bar, end_bar, offset, PAGE)
        if focus == "texture":
            from .texture import inspect_texture

            return inspect_texture(score, start_bar, end_bar, offset, PAGE)
        if not part:
            raise ValueError("Choose a part for sounding notes")
        return page(
            [
                {
                    "pitch": n["pitch"],
                    **self.position(n["start"]),
                    "duration_quarters": (n["end"] - n["start"]) / TPQ,
                    "origin": n["role"],
                    "source_ids": n["source_ids"][:8],
                    "recording_seconds": round(tick_to_seconds(self.e, n["start"]), 4),
                    "rehearsal_seconds": round(playback_seconds(score, n["start"]), 4),
                }
                for n in sound_events(score, part)
                if n["start"] < hi and n["end"] > lo
            ],
            offset,
        )

    def acoustic(self, method, view, a, b, **options):
        if not 0 <= a < b <= self.e["duration_seconds"] + 0.1 or b - a > 24:
            raise ValueError("Choose a recording interval of at most 24 seconds")
        path = self.sources["mix" if "/" in view else view]
        try:
            actual = contents(path)
        except OSError:
            raise ValueError(f"The local {view} audio is unavailable") from None
        if actual != self.expected["mix" if "/" in view else view]:
            raise ValueError(f"The audio for {view} has changed since analysis")
        root = self.session.path("work/recording-probes")
        root.mkdir(parents=True, exist_ok=True)
        weights = {}
        split_weights = {}
        if method == "game":
            d = Path(self.settings["game_model_dir"]).expanduser()
            weights = {p.name: contents(p) for p in [d / "config.json", *sorted(d.glob("*.onnx"))]}
        if view.startswith("roformer/"):
            impl = Path(self.settings["roformer_implementation"]).expanduser() / "models/bs_roformer"
            assets = [
                Path(self.settings[n]).expanduser() for n in ("roformer_config", "roformer_checkpoint")
            ]
            split_weights = {str(p): contents(p) for p in [*assets, *sorted(impl.glob("*.py"))]}
            weights.update(split_weights)
        job = {
            "path": str(path),
            "duration": self.e["duration_seconds"],
            "seconds": [a, b],
            "settings": self.settings,
            "ffmpeg": self.cfg["render"]["ffmpeg"],
            "view": view,
            "method": method,
            **options,
        }
        if "/" in view:
            backend = view.split("/")[0]
            # All stems, threshold variants and transcription methods on the same padded excerpt share one split.
            job["separation_key"] = digest(
                [
                    actual,
                    a,
                    b,
                    backend,
                    self.settings,
                    self.code["probe_worker"],
                    self.code["separation_views"],
                    self.runtime,
                    split_weights,
                ]
            )
            job["separation_cache"] = str(root / "separations")
        key = digest([self.source_id, actual, self.code, self.runtime, weights, job])
        target = root / (key + ".json")
        if target.is_file():
            saved = read_json(target)
            if "result" in saved and saved.get("result_digest") == digest(saved["result"]):
                return saved["result"], key, True
        with tempfile.TemporaryDirectory(dir=root) as directory:
            request, result = Path(directory) / "request.json", Path(directory) / "result.json"
            write_json(request, job)
            try:
                command(
                    [self.ac["python"], "-m", "vibacappella.probe_worker", request, result],
                    root / (key + ".log"),
                    min(600, self.ac.get("timeout_seconds", 600)),
                    worker_env(),
                    [self.cfg["llm"]["api_key_env"]],
                )
                measured = read_json(result)
            except (OSError, RuntimeError):
                raise ValueError(
                    f"Local {method} on {view} failed or timed out; try another view or use source evidence. Log {key[:12]}"
                ) from None
            if "unavailable" in measured:
                raise ValueError(
                    f"Local {method} on {view} unavailable ({measured['unavailable']}); try another view or method. Log {key[:12]}"
                )
            write_json(
                target,
                {
                    "result_digest": digest(measured),
                    "source_sha256": actual,
                    "runtime": self.runtime,
                    "seconds": [a, b],
                    "method": method,
                    "view": view,
                    "result": measured,
                },
            )
        return measured, key, False

    def transcribe_passage(self, start_bar, end_bar, view, method, sensitivity="balanced", offset=0):
        lo, hi = self.ticks(start_bar, end_bar)
        if offset < 0 or (sensitivity != "balanced" and method != "basic_pitch"):
            raise ValueError(
                "Use non-negative offset; soft/distinct thresholds apply only to Basic Pitch"
            )
        if method == "game" and view.split("/")[-1] not in ("vocals", "vocals_alt", "lead", "backing"):
            raise ValueError("Choose a vocal stem for GAME")
        a, b = tick_to_seconds(self.e, lo), tick_to_seconds(self.e, hi)
        result, key, hit = self.acoustic(method, view, a, b, sensitivity=sensitivity)
        rows = [{**n, **self.position(seconds_to_tick(self.e, n["seconds"]))} for n in result["events"]]
        return {
            "method": method,
            "view": view,
            "sensitivity": sensitivity,
            "source_seconds": [round(a, 4), round(b, 4)],
            "measurement": key,
            "cached": hit,
            **({"estimated_bpm": result["estimated_bpm"]} if "estimated_bpm" in result else {}),
            **page(rows, offset),
        }

    def check_note_pitch(self, note_ids=None, views=None, reference_midi=None, recording_seconds=None):
        if (note_ids is None) == (recording_seconds is None):
            raise ValueError("Choose either source note_ids or a recording_seconds interval")
        ref = []
        if recording_seconds is not None:
            if (
                len(recording_seconds) != 2
                or not views
                or reference_midi is None
                or not 0 <= recording_seconds[0] < recording_seconds[1] <= self.e["duration_seconds"]
            ):
                raise ValueError(
                    "Supply start and end in original recording seconds, views and reference_midi"
                )
            # Use the same tuning origin for all hypotheses about an untranscribed sound.
            ref.append({"start": recording_seconds[0], "end": recording_seconds[1], "pitch": 69})
            notes = [{"id": None, "pitch": None}]
        else:
            if not 1 <= len(note_ids) <= 8 or len(set(note_ids)) != len(note_ids):
                raise ValueError("Choose one to eight distinct note IDs from inspect_recording")
            if any(k not in self.notes for k in note_ids):
                raise ValueError("Unknown note ID; inspect_recording lists the source IDs")
            if reference_midi is not None and len(note_ids) != 1:
                raise ValueError("A reference_midi hypothesis is for a single note")
            notes = [self.notes[k] for k in note_ids]
            for n in notes:
                if "notation_tick" in n and "notation_end" in n:
                    a, b = (tick_to_seconds(self.e, n[k]) for k in ("notation_tick", "notation_end"))
                else:
                    a, b = n["start"], n["end"]
                ref.append({"start": a, "end": b, "pitch": n["pitch"]})
        if views is None:
            vocal = all(n["role"] in ("lead", "backing", "backing_candidate") for n in notes)
            choices = (
                (("lead" if "lead" in self.views else "vocals"), "vocals_alt")
                if vocal
                else (notes[0]["source"],)
            )
            views = [k for k in choices if k in self.views][:2]
            if not views and "mix" in self.views:
                views = ["mix"]
        if not 1 <= len(views) <= 2 or len(set(views)) != len(views):
            raise ValueError("Choose one or two distinct available views")
        lo, hi = min(n["start"] for n in ref), max(n["end"] for n in ref)
        measurements = {}
        rows = [
            {
                "id": n["id"],
                "source_midi": n["pitch"],
                "reference_midi": r["pitch"] if reference_midi is None else reference_midi,
                "recording_seconds": [round(r["start"], 4), round(r["end"], 4)],
                "views": {},
            }
            for n, r in zip(notes, ref)
        ]
        successes = 0
        for view in views:
            try:
                result, key, hit = self.acoustic("pitch", view, lo, hi, notes=ref)
            except ValueError as exc:
                measurements[view] = {"error": str(exc)}
                continue
            successes += 1
            measurements[view] = {"measurement": key, "cached": hit}
            for row, reading, basis in zip(rows, result["notes"], ref, strict=True):
                row["views"][view] = against_reference(reading, basis["pitch"] - row["reference_midi"])
        if not successes:
            raise ValueError(" / ".join(str(v["error"]) for v in measurements.values()))
        for row in rows:
            findings = list(row["views"].values())
            stable = [x["semitones_from_reference"] for x in findings if x["finding"] == "stable_offset"]
            distinct_audio = len({self.expected.get(view, view) for view in row["views"]})
            row["agreement"] = (
                "same_audio_in_two_views"
                if len(findings) > 1 and distinct_audio == 1
                else "stable_in_both_views"
                if len(stable) == 2 and stable[0] == stable[1]
                else "single_view_support"
                if len(findings) == 1 and stable
                else "inconclusive_or_disagreeing"
            )
        return {
            "method": "pYIN",
            "sign": "observed minus reference in cents",
            "hop_ms": 20,
            "measurements": measurements,
            "notes": rows,
        }

    def dispatch(self, name, args):
        definitions = {s["function"]["name"]: s["function"]["parameters"] for s in self.schemas()}
        if name not in definitions:
            raise ValueError(f"{name} is unavailable in this stage")
        check_args(args, definitions[name])
        return {
            INSPECT: self.inspect_recording,
            PITCH: self.check_note_pitch,
            TRANSCRIBE: self.transcribe_passage,
            SCORE: self.inspect_score,
        }[name](**args)


def ask_recording(source, question, output=None, config_file=None):
    """Consult a frozen run independently; the consultation has its own receipts and LLM budget."""
    import json
    import tomllib
    from .config import load_config
    from .llm import Client
    from .storage import Store
    from .tool_dialogue import request

    if not question.strip():
        raise ValueError("Supply a musical question")
    e = source.read("evidence.json")
    state = source.read("state.json")
    if state.get("evidence_hash") and digest(e) != state["evidence_hash"]:
        raise ValueError("The saved evidence differs from the analyzed recording")
    cfg = source.read("config.json")
    cfg["llm"] = load_config(config_file)["llm"]
    if config_file:
        with open(config_file, "rb") as stream:
            overrides = tomllib.load(stream).get("analysis", {})
        for k in (
            "python",
            "device",
            "game_model_dir",
            "probe_demucs_model",
            "roformer_implementation",
            "roformer_config",
            "roformer_checkpoint",
        ):
            if k in overrides:
                cfg["analysis"][k] = overrides[k]
    session = Store(
        output or source.path("agent/questions/" + digest([question, e["audio_sha256"]])[:20])
    )
    if session.root == source.root or session.path("generation.json").exists():
        raise ValueError("Use a separate consultation output directory")
    with session.lock():
        identity = {"question": question, "evidence": digest(e)}
        if session.path("question.json").exists():
            reusable = session.read("question.json") == identity
        else:
            reusable = all(p.name == "run.lock" for p in session.root.iterdir())
        if not reusable:
            raise ValueError(
                "Use an empty directory or the matching consultation for this question and evidence"
            )
        session.write("question.json", identity)
        probes = RecordingTools(source, session, cfg, e)
        if source.path("score.json").is_file():
            score = source.read("score.json")
            if score["source_sha256"] != e["audio_sha256"]:
                raise ValueError("The score belongs to another recording")
            if source.path("generation.json").is_file():
                receipt = source.read("generation.json")
                if (
                    receipt["score_digest"] != digest(score)
                    or receipt["evidence_digest"] != identity["evidence"]
                ):
                    raise ValueError("The frozen score differs from its generation receipt")
            probes.set_scores(draft=score)
        client = Client(cfg, session)
        answer = request(
            client,
            session,
            "answer",
            "Answer the musician's question in their language. Distinguish measured recording evidence, what is written, and inference. "
            "When citing measured pitch, report sign, usable frames and whether the contour is steady. If evidence is ambiguous, say so.",
            {
                "question": question,
                "title": cfg["arrangement"]["title"],
                "total_measures": len(e["bars"]),
                "sections": [
                    {"bars": s["bars"], "role": s["role"]} for s in e.get("performance_sections", [])
                ],
            },
            {"answer": STR, "limitations": {"type": "array", "items": STR}},
            lambda ans: None,
            probes,
        )
        receipt = session.read("agent/composition/answer.json")
        events = (
            [json.loads(line) for line in session.path("events.jsonl").read_text().splitlines()]
            if session.path("events.jsonl").exists()
            else []
        )
        costs = [item["cost_usd"] for item in events if isinstance(item.get("cost_usd"), (int, float))]
        report = {
            "question": question,
            **answer,
            "model": client.model,
            "successful_observations": receipt["observations"],
            "probe_calls": receipt["probe_calls"],
            "budget": session.read("budget.json"),
            "provider_reported_usd": round(sum(costs), 8) if costs else None,
            "recording_sha256": e["audio_sha256"],
            "score_digests": probes.score_ids,
        }
        session.write("answer.json", report)
        return session.path("answer.json")
