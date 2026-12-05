"""Command line entry point. Every input starts a versioned, resumable run."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys

from . import __version__
from .agent import MusicTools, run_agents
from .analysis import prepare, doctor
from .config import load_config
from .export import export_bundle
from .form import build_form, form_for_run
from .phrasing import UPPER
from .llm import Client
from .storage import Store, sha256, digest, read_json, write_json
from .texture import inspect_texture
from .validate import validate


def create_run(audio, cfg, run_dir=None):
    audio = Path(audio).expanduser().resolve()
    if not audio.is_file():
        raise ValueError("Input audio does not exist")
    if run_dir is None:
        slug = re.sub(r"[^A-Za-z0-9_-]", "_", audio.stem)[:48]
        run_dir = Path("runs")/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")+"-"+slug)
    root = Path(run_dir).expanduser().resolve()
    if root.exists() and any(root.iterdir()):
        raise ValueError("Run directory is not empty; use resume or a new directory")
    store = Store(root)
    (root/"input").mkdir(exist_ok=True)
    (root/"work").mkdir(exist_ok=True)
    target = root/"input"/("source"+audio.suffix.lower())
    shutil.copy2(audio, target)
    store.write("config.json", cfg)
    store.write("state.json", {"version": __version__, "status": "created", "input": str(target.relative_to(root)),
                "input_sha256": sha256(target), "config_hash": digest(cfg), "human_listening_review": False})
    store.log("created", input_sha256=sha256(target))
    return store


def status(store, phase, **kwargs):
    state = store.read("state.json")
    if phase != "failed":
        state.pop("error", None)
    state.update(status=phase, **kwargs)
    store.write("state.json", state)
    store.log("status", status=phase, **kwargs)


def execute(store, cfg, evidence_file=None, analyze_only=False, client=None):
    with store.lock():
        try:
            store.write("config.json", cfg)
            # Fail before expensive local work when a full run lacks API configuration.
            if not analyze_only and client is None:
                client = Client(cfg, store)
            status(store, "analyzing")
            evidence = prepare(store, cfg, evidence_file)
            state = store.read("state.json")
            evidence_hash = digest(evidence)
            if state.get("evidence_hash") and state["evidence_hash"] != evidence_hash:
                raise ValueError("Evidence changed inside an existing run; create a new run for revised evidence")
            status(store, "analyzed", evidence_hash=evidence_hash)
            if analyze_only:
                store.write("form.json", form_for_run(store,evidence,cfg["arrangement"]["window_bars"]))
                return
            status(store, "arranging")
            run_agents(client, store, cfg, evidence)
            status(store, "exporting")
            exported = export_bundle(store, cfg)
            status(store, "exported_draft_needs_review", export=exported)
            print(store.path(exported+"/review.html"), flush=True)
        except Exception as exc:
            status(store, "failed", error=store.redact(str(exc)))
            raise


def resume_config(store, config_path):
    old = store.read("config.json")
    if not config_path:
        return old
    new = load_config(config_path)
    defaults = load_config()
    if any((defaults[section] | old[section]) != new[section] for section in ("analysis", "arrangement")):
        raise ValueError("Resume may change only LLM/render configuration. New analysis/arrangement settings require a new run.")
    return new


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vibacappella", description="Audio → evidence → arranging/review agents → score + rehearsal tracks")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("doctor", help="Check local capabilities without downloads or API calls")
    p.add_argument("--config")
    p = sub.add_parser("check-prime", help="Check the Prime model and return a local receipt through two tool calls")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--config")
    source.add_argument("--run-dir", help="Inspect a saved run's configuration")
    p.add_argument("--catalog-only", action="store_true", help="Only read the live model list")
    p = sub.add_parser("form", help="Build the recording's section, phrase and source-review map")
    p.add_argument("run_dir")
    p.add_argument("--targets",type=Path,help="Attach bar spans, source layers and listening questions to this evidence")
    p = sub.add_parser("audition-line", help="Hear and inspect alternative versions of one backing singer")
    p.add_argument("run_dir")
    p.add_argument("output", type=Path)
    p.add_argument("--source-listening",type=Path,help="Include synchronized original and stems from an existing review-audio folder")
    p.add_argument("--part", choices=UPPER, required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p = sub.add_parser("select-take", help="Adopt a previewed phrase on its matching score revision")
    p.add_argument("run_dir")
    p.add_argument("take_id")
    p.add_argument("--reason", required=True)
    p = sub.add_parser("texture", help="Locate space, doubling and repeated attacks in a score clip")
    p.add_argument("score", help="Canonical score.json")
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--limit", type=int, default=24)
    p = sub.add_parser("fidelity", help="Trace source attacks, sung rhythm, register and key boundaries")
    p.add_argument("run_dir")
    p.add_argument("--start", type=int, default=1)
    p.add_argument("--end", type=int)
    p = sub.add_parser("sonority",help="Locate accompaniment fills, nonchord tones and exposed voicings")
    p.add_argument("run_dir")
    p.add_argument("--start",type=int,required=True)
    p.add_argument("--end",type=int,required=True)
    p.add_argument("--offset",type=int,default=0)
    p = sub.add_parser("ask-recording", help="Ask the configured LLM a musical question with optional local recording and score tools")
    p.add_argument("run_dir")
    p.add_argument("question")
    p.add_argument("--output",type=Path,help="Separate consultation directory for transcripts and a cost receipt")
    p.add_argument("--config",help="Prime settings and optional local probe backends")
    p = sub.add_parser("review-lead", help="Audit a transcribed lead against the recording and print its local listening report path")
    p.add_argument("run_dir", type=Path)
    p = sub.add_parser("review-audio", help="Transcribe aligned separation views and build a local listening comparison")
    p.add_argument("run_dir")
    p.add_argument("recording", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--demucs", type=Path, help="Full-length unnormalised four- or six-stem split")
    p.add_argument("--bs-roformer", type=Path, help="Directory from vibacappella.separation_views")
    p.add_argument("--render-dir", type=Path, help="Export containing score.json and audio/Full_Mix.mp3")
    p.add_argument("--cache", type=Path, help="Content-addressed independent transcriptions")
    p = sub.add_parser("probe-attacks",help="Find transient and pitch candidates directly in the original mixture")
    p.add_argument("run_dir")
    p.add_argument("recording",type=Path)
    p = sub.add_parser("compare-scores", help="Render an old-then-new MP3 excerpt using one soundfont and gain")
    p.add_argument("run_dir")
    p.add_argument("revised_score", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--revised-output", type=Path, help="Also write the revised pass alone with the same gain")
    p.add_argument("--start",type=int,required=True)
    p.add_argument("--end",type=int,required=True)
    p = sub.add_parser("compare-melody", help="Compare two scored melodies against a separate recording-aligned note reference")
    p.add_argument("baseline", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("reference", type=Path)
    p.add_argument("output", type=Path)
    p = sub.add_parser("assess", help="Compare frozen runs, an aligned melody reference and the artist's score")
    p.add_argument("previous", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--reference", type=Path, help="Held-out phrases aligned to original recording seconds")
    p.add_argument("--artist", type=Path, help="Artist's partwise MusicXML for a separate notation inventory")
    p.add_argument("--artist-part", help="Monophonic part name or ID for full written solo pitch-order comparison")
    p.add_argument("--listen", nargs=2, type=float, metavar=("START", "END"),
                   help="Render previous then candidate on recording time to a sibling MP3")
    p = sub.add_parser("accept-source", help="Create revised evidence from audibly identified phrase candidates")
    p.add_argument("run_dir")
    p.add_argument("selections", type=Path)
    p.add_argument("output", type=Path)
    for name in ("run", "analyze"):
        p = sub.add_parser(name)
        p.add_argument("audio")
        p.add_argument("--config")
        p.add_argument("--run-dir")
        p.add_argument("--evidence", help="Corrected evidence JSON bound to this audio's SHA-256")
    for name in ("resume", "export", "validate", "status"):
        p = sub.add_parser(name)
        p.add_argument("run_dir")
        if name in ("resume", "export"):
            p.add_argument("--config")
    p = sub.add_parser("demo", help="Explicit offline scripted-provider integration demo; no API key needed")
    p.add_argument("--config", required=True)
    p.add_argument("--run-dir", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            print(json.dumps(doctor(load_config(args.config)), indent=2, ensure_ascii=False))
        elif args.command == "check-prime":
            from .prime_check import check_prime
            cfg = read_json(Path(args.run_dir) / "config.json") if args.run_dir else load_config(args.config)
            result = check_prime(cfg, args.catalog_only)
            print(json.dumps(result, indent=2))
            return 2 if result["inference_test"] == "failed" or (args.catalog_only and not result["listed"]) else 0
        elif args.command == "form":
            store = Store(args.run_dir)
            with store.lock():
                size=store.read("config.json")["arrangement"]["window_bars"]
                evidence=store.read("evidence.json")
                if args.targets:
                    targets=read_json(args.targets)
                    if not isinstance(targets,list):
                        raise ValueError("Listening questions must be a list")
                    audio=store.read("work/source-review.json") if store.path("work/source-review.json").is_file() else None
                    form=build_form(evidence,size,audio,targets)
                    store.write("work/review-targets.json",dict(source_sha256=evidence["audio_sha256"],
                                evidence_digest=digest(evidence),targets=targets))
                else:
                    form=form_for_run(store,evidence,size)
                store.write("form.json",form)
                print(store.path("form.json"))
        elif args.command == "assess":
            from .assessment import assess, comparison_audio
            if args.output.exists():
                raise ValueError("Choose a new evaluation output file")
            result = assess(args.previous, args.candidate, args.reference, args.artist, args.artist_part)
            if args.listen:
                mp3 = args.output.with_suffix(".mp3")
                if mp3 == args.output:
                    raise ValueError("Choose a JSON output for the evaluation")
                receipt = comparison_audio(args.previous,args.candidate,*args.listen,mp3)
                result["listening"] = dict(order=["previous","candidate"], recording_seconds=args.listen,
                                           file=mp3.name, **receipt)
            write_json(args.output, result)
            print(args.output)
        elif args.command == "compare-melody":
            from .melody_evaluation import compare_melodies
            result = compare_melodies(read_json(args.baseline), read_json(args.candidate), read_json(args.reference))
            write_json(args.output, result)
            print(args.output)
        elif args.command == "audition-line":
            from .audition import audition_line
            print(audition_line(Store(args.run_dir),args.output,args.part,args.start,args.end,args.source_listening))
        elif args.command == "select-take":
            store=Store(args.run_dir)
            with store.lock():
                evidence=store.read("evidence.json")
                tool=MusicTools(store,store.read("config.json"),evidence,1,len(evidence["bars"]),"reviewer")
                result=tool.select_phrase_take(args.take_id,args.reason)
                score=store.read("score.json")
                if result["changed"] or any(d.get("take_id")==args.take_id for d in score["decisions"]):
                    checked=store.read("validation.json") if store.path("validation.json").is_file() else {}
                    if checked.get("score_digest")!=digest(score) or checked.get("scope")!=[1,len(evidence["bars"])]:
                        store.write("validation.json",tool.validate())
                    if store.path("state.json").is_file():
                        state=store.read("state.json")
                        exported=state.get("export")
                        manifest=store.path(exported+"/manifest.json") if exported else None
                        current=manifest and manifest.is_file() and read_json(manifest).get("score_revision")==score["revision"]
                        if not current and (exported or state["status"]!="revised_draft_needs_review"):
                            state.pop("export",None)
                            state.update(status="revised_draft_needs_review", human_listening_review=False)
                            store.write("state.json",state)
                            store.log("status",status=state["status"],take_id=args.take_id)
                print(json.dumps(result))
        elif args.command == "texture":
            print(json.dumps(inspect_texture(read_json(args.score), args.start, args.end, args.offset, args.limit),
                             indent=2, ensure_ascii=False))
        elif args.command == "fidelity":
            from .fidelity import inspect_fidelity
            store = Store(args.run_dir)
            print(json.dumps(inspect_fidelity(store.read("score.json"),store.read("evidence.json"),args.start,args.end),
                             indent=2,ensure_ascii=False))
        elif args.command == "sonority":
            from .sonority import inspect_sonority
            store=Store(args.run_dir)
            print(json.dumps(inspect_sonority(store.read("score.json"),store.read("evidence.json"),
                             args.start,args.end,args.offset),indent=2,ensure_ascii=False))
        elif args.command == "review-lead":
            from .lead_review_report import review_saved_run
            if not args.run_dir.is_dir():
                raise ValueError("Choose an existing analyzed run")
            print(review_saved_run(Store(args.run_dir)))
        elif args.command == "ask-recording":
            from .recording_tools import ask_recording
            path=ask_recording(Store(args.run_dir),args.question,args.output,args.config)
            print(read_json(path)["answer"])
            print(path)
        elif args.command == "review-audio":
            from .source_review import review_audio
            print(review_audio(Store(args.run_dir),args.recording,args.output,args.demucs,args.bs_roformer,
                               args.render_dir,args.cache),flush=True)
        elif args.command == "probe-attacks":
            from .acoustic_attacks import prepare_attacks
            store=Store(args.run_dir)
            with store.lock():
                print(prepare_attacks(store,args.recording))
        elif args.command == "compare-scores":
            from .render import compare_bars
            store = Store(args.run_dir)
            print(json.dumps(compare_bars(store.read("score.json"),read_json(args.revised_score),
                                         store.read("config.json"),args.start,args.end,args.output,
                                         args.revised_output),indent=2))
        elif args.command == "accept-source":
            from .reviewed_sources import reviewed_evidence
            store = Store(args.run_dir)
            if args.output.exists():
                raise ValueError("Choose a new evidence file")
            revised = reviewed_evidence(store.read("evidence.json"),store.read("work/source-review.json"),
                                        read_json(args.selections))
            write_json(args.output,revised)
            print(args.output)
        elif args.command in ("run", "analyze"):
            cfg = load_config(args.config)
            store = create_run(args.audio, cfg, args.run_dir)
            print("Run:", store.root, flush=True)
            execute(store, cfg, args.evidence, args.command == "analyze")
        elif args.command == "demo":
            from .demo import demo
            demo(load_config(args.config), args.run_dir)
        else:
            store = Store(args.run_dir)
            cfg = resume_config(store, getattr(args, "config", None))
            if args.command == "status":
                print(json.dumps(store.read("state.json"), indent=2, ensure_ascii=False))
            elif args.command == "resume":
                execute(store, cfg)
            else:
                with store.lock():
                    store.write("config.json", cfg)
                    report = validate(store.read("score.json"), store.read("evidence.json"),
                        max_phrase_seconds=cfg["arrangement"]["max_phrase_seconds"],
                        whistle_min_confidence=cfg["arrangement"]["whistle_min_confidence"])
                    store.write("validation.json", report)
                    if args.command == "validate":
                        print(json.dumps(report, indent=2, ensure_ascii=False))
                        return 0 if report["passed"] else 2
                    status(store, "exporting")
                    try:
                        exported = export_bundle(store, cfg)
                    except Exception as exc:
                        status(store, "failed", error=store.redact(str(exc)))
                        raise
                    status(store, "exported_draft_needs_review", export=exported)
                    print(store.path(exported+"/review.html"))
        return 0
    except (ValueError, RuntimeError, FileNotFoundError, ImportError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
