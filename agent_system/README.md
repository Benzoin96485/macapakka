# Vibacappella Agent

Generate **Lead + SATB + VP + Whistle** full scores, individual parts, and rehearsal tracks from recordings using local music-analysis tools and an API LLM. The reusable source is independent of EYKM's form, key, and 3/4 meter; historical fixed chord tables are not used as a general arranger.

New recordings use the [recording arranger](docs/RECORDING_REDUCTION.md). The director assigns each exposed keyboard line, writes the harmonies and vocal figures, and reviews the rendered ensemble phrase by phrase. Singers can switch between the original, the first reading, the alternative version, and the released mix at the same bar. The lead and SATB parts use acoustic grand piano, the whistle part uses flute, and VP uses percussion. [EYKM: item-by-item review of flute sounds and phrase handoffs](docs/STABILITY_REVIEW.md) · [Previous draft: seven-part full score and side-by-side listening comparison of four passages](docs/SCORE_FIRST_EVALUATION.md) · [Listening review of the previous version](docs/VOCAL_GESTURE_EVALUATION.md) · [Earlier versions and How Far I’ll Go](docs/PHRASE_SCORE_EVALUATION.md)

The current recording arranger writes a joint SATB voicing path across phrases. It distinguishes measured melodic runs from rolled chords, can write triplets when the observed attacks support that division, and uses one conducting beat for the ensemble in exposed rubato. In the MuseScore export, open `scores/Full_Score.mscz` to edit the arrangement or play `audio/MuseScore.mp3` to hear that file. The native MIDI check verifies each singer's pitches and entries, the instruments, and the conductor's tempo map.

For an earlier session, `arrangement.engine = "composer"` selects the [authored phrase score](docs/PHRASE_SCORE.md) and `"ensemble"` selects the [ensemble arranger](docs/ENSEMBLE_ARRANGER.md). The `ask-recording` command can probe the recording behind a saved score.

The lead vocal review uses vocal stems and independent measurements of pitch and attack. After completing the local analysis, run `python -m vibacappella review-lead runs/new` to generate a separate report with listening excerpts. [Lead vocal self-checks, procedures, and verification methods](docs/LEAD_REVIEW.md)

This is a runnable **0.1 engineering release** with an end-to-end offline example and automated tests. Musical decisions from a live LLM require provider-specific verification and human review. Delivery status is `exported_draft_needs_review`; passing structural checks does not establish human listening approval.

Compare source attacks, singing register, tied rhythms and key changes against the recording. Use the same review before arranging to inspect Demucs and BS-RoFormer transcription candidates. [Workflow, commands and listening criteria](docs/SOURCE_REVIEW.md)

Plan across section boundaries, set listening questions before arranging, and audition a single upper voice against the same ensemble. `form` builds the phrase map, `probe-attacks` measures independent mixture transients, and `audition-line` exports synchronized comparisons with editable score excerpts. [Research on five music workflows, the EYKM comparison and command examples](docs/MUSIC_SKILLS_RESEARCH.md)

## Lessons from v1-v3

| Earlier problem | Current workflow constraint |
|---|---|
| Fixed chord templates changed the original harmony | Preserve half-bar candidates, extensions, suspensions, and inversions. Reference harmony can be locked; check defining tones and bass in the sounding parts. |
| Piano themes became Whistle material | Whistle notes must cite flute evidence meeting the confidence threshold. Piano and `other` are not automatically flute. |
| Piano gestures were split among singers, creating dense repeated attacks | Give the instrumental phrase to one S/A/T singer. The other singers can sustain a voicing, enter from backing-vocal evidence, or rest. Preserve a rhythmic motif's separate attacks when requested. |
| Backing vocals disappeared | Track `vocal_backing` separately from `harmonic_support`, warn about omissions, and distinguish candidates from confirmed original singing. |
| VP was absent or copied simultaneous drum hits | Use drum-onset evidence and section strategies, with one articulation per grid position and release/breathing gaps. |
| Notation and audio diverged | Export from one event score, compare eight MusicXML/MIDI pairs, and record the actual audio engine, library hash, and duration. |
| Reruns were expensive or overwrote previous work | Use separate run directories, cached analysis, conversation checkpoints, event logs, score revisions, and export manifests. |

Historical source is archived under [`../legacy/`](../legacy/README.md). Earlier musical deliverables and technical reports remain local and are not distributed with the repository.

## Workflow

For a new recording, `run` estimates the bar grid and pickup, lead, accompaniment, instrumental lines and drum accents. The director writes a phrase-level specification, inspects the sounding staves and compares local measurements of the first render to the recording. The full mix, MusicXML and MIDI share the frozen score. `generation.json` records the source, model, section plan, code fingerprints and score digest.

Install the `beats` extra in the analysis environment to use the beat and downbeat model. `analysis.beat_model` defaults to `auto`. A named checkpoint such as `final0` requests that model explicitly. The librosa fallback also estimates an anacrusis and follows local beat spacing. For sustained wordless singing, the optional `word-activity` extra and `analysis.word_activity_model` enable local recognition on the vocal stem. The arrangement uses temporal evidence for words and vowels to decide who carries a phrase. Lyrics require a separate verified source. [Beat This!](https://github.com/CPJKU/beat_this) · [faster-whisper](https://github.com/SYSTRAN/faster-whisper)

```mermaid
flowchart TD
    A["Recording and local analysis"] --> B["Timed evidence with provenance"]
    B --> C["Cast singers and transcribe each phrase"]
    C --> D["Render the score, compare with original and revise"]
    D --> E["Validate source, notation and exact score replay"]
    E --> F["Full score, parts and rehearsal audio"]
```

1. **Prepare:** snapshot and hash the input; normalize to WAV through FFmpeg; run six-stem Demucs or supply stems with matching start times and durations.
2. **Analyze:** collect Basic Pitch candidates, optional GAME lead transcription, timing/tempo mappings, half-bar harmony candidates, and band-based drum onsets. Preserve uncertainty.
3. **Arrange.** Assign the instrumental and supporting lines, write harmony and vocal figures, and resolve disputed transcriptions. Preserve the recording timestamps behind each accepted source note.
4. **Review.** Render the first score, inspect pitches and rhythm in each actual voice, and revise the musical decisions. Validate and replay the frozen result. Independent artist transcriptions and previous scores enter only during evaluation.
5. **Export:** MusicXML, MIDI, and PDF for the full score and seven parts; full mix, seven isolated tracks, seven part-emphasized practice mixes, no-lead accompaniment, and local `review.html`.
6. **Check:** notation/audio consistency, defining chord tones, inversions, ranges, provenance, ties, monophonic overlap, voice crossing, and breathing. The arranger and reviewer also see per-bar attack rates, short runs, quick repeats and leaps, and beats where several backing singers move together.

Harmony checks establish whether defining tones occur within a segment; they do not prove every instantaneous voicing or chord interpretation is correct. Range, duration, and provenance errors block successful delivery. Crossings, long phrases, and some unused candidates remain reviewable warnings.

A flute-specific BS-RoFormer can separate a difficult solo directly from the recording on the local machine. Set `analysis.flute_roformer_config` and `analysis.flute_roformer_checkpoint` to the matching single-target YAML and weights. Use `analysis.roformer_implementation` for the Music-Source-Separation-Training implementation when it is outside the detected cache. The analyser checks the source and model hashes and writes the time-aligned flute estimate to `work/flute-roformer/flute.wav`. The score records the evidence behind each accepted pitch. [Public flute-target weights](https://huggingface.co/noblebarkrr/BS-Roformer-MVSep-Mega-53-stems)

When an independent instrumental mix is available, set `analysis.accompaniment_stem` to its WAV file or include `accompaniment.wav` with the provided stems. Harmony estimation uses it alongside the instrument stems to recover chord tones separation can suppress. The original mix provides an alternative view with reduced influence during sung passages.

At a transition out of a held vocal phrase, matching attacks in the piano stem and accompaniment can establish an instrumental pickup before the section boundary. The singer carrying the incoming motif can enter while the lead holds the last syllable. A motif wider than a single singer's comfortable range can pass to another upper voice while preserving its intervals.

## Installation

Python **3.11** or **3.12** is recommended. Orchestration, HTTP, validation, basic MusicXML, and MIDI use the standard library. Audio dependencies run in a separate interpreter so model stacks need not share one environment.

```sh
cd agent_system
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[audio,samples,pdf]'
```

Also install FFmpeg, a local SF2/SF3 SoundFont, and either MuseScore for formal PDFs or a FreeSerif font with music symbols for proof PDFs. First model use may download weights. Models, fonts, and sound libraries are not bundled. Demucs and Basic Pitch compatibility depends on their dependency constraints; separate `analysis.python` and `render.python` environments if necessary. Optional GAME support requires `.[game]` and its own ONNX model directory.

Commands can also run directly from this directory without package installation: `python3 -m vibacappella ...`.

[examples/local-macos.toml](examples/local-macos.toml) records dependencies on the original development machine. Adjust those paths for other machines. The reusable package does not hardcode the earlier project's song data or dependency paths.

## Prime Inference (default)

The default endpoint is `https://api.pinference.ai/api/v1/chat/completions`. The default and example model is `z-ai/glm-5.4` with low reasoning effort. A frontier-model experiment can use a per-run `PRIME_MODEL` override. Use an exact ID from the current shared model catalog when setting `PRIME_MODEL`. [Prime Inference guide](https://docs.primeintellect.ai/inference/overview)

Set the key in `agent_system/secrets/prime.env`. Edit an existing file rather than overwriting it:

```dotenv
PRIME_API_KEY=your-api-key
# Optional: PRIME_MODEL=exact-model-id-from-catalog
# Optional: PRIME_TEAM_ID=your-team-id
```

The key needs Inference permission. See `secrets/prime.env.example`. Supported syntax includes `NAME=value`, quoted values, and `export NAME=value`. Values are read literally; shell code is not executed. Environment variables take precedence. Relative secret paths are anchored to `agent_system`, independently of the working directory. Keys are read at runtime, excluded from persisted configuration and logs, and not exported to subprocesses. Actual secret files are ignored by Git.

Requests bill the key owner's personal account by default. `PRIME_TEAM_ID` adds `X-Prime-Team-ID` to each request for team billing. Requests include `usage.include`; response token counts update the persistent budget.

From the `agent_system` directory:

```sh
python3 -m vibacappella doctor --config examples/local-macos.toml
python3 -m vibacappella check-prime --config examples/prime.toml
python3 -m vibacappella check-prime --run-dir runs/eykm-skill-workshop --catalog-only
python3 -m vibacappella run path/to/song.wav --config examples/local-macos.toml --run-dir runs/prime-01
```

`examples/local-macos.toml` uses Prime. The portable provider example is `examples/prime.toml`. Existing runs retain their saved configuration; migrate through `resume --config` with compatible analysis and arrangement settings. Parley-specific examples remain available.

`check-prime` first reads the effective model ID using the run's own credential settings. With `--catalog-only` it lists availability without making an inference request. A normal check calls a local tool and asks the model to return its unique receipt in a second call. The report includes completed steps, usage and any provider error codes. To override a historical Flash model for one resume, prefix the command with `PRIME_MODEL=z-ai/glm-5.4`. Model choice, key and endpoint are resolved again on each process start.

On 2026-12-02, the saved workshop model `z-ai/glm-5.3-flash` returned HTTP 404 with `model_not_found`. Direct requests for the listed `z-ai/glm-5.3` both completed a two-turn score review and intermittently returned HTTP 503 with `upstream_error`. The transport honors `Retry-After` within the configured retry budget. An HTTP-successful `finish_reason=length` reports the output limit and available reasoning-token count separately. GLM-5.3 defaults to maximum reasoning effort. For short tool tasks, `llm.reasoning_effort = "low"` is available. [GLM-5.3 model settings](https://docs.primeintellect.ai/inference/models/glm-5-3)

## Parley and transport configuration

The authenticated [MIT Parley documentation](https://parley-docs.mit.edu/chat-completions) was checked on 2026-11-13 for `https://parley.api.mit.edu/v1/chat/completions`, Bearer authentication, and OpenAI-format tool calls. Live two-turn tool calls were subsequently verified with Sonnet 4.6 and 5.5.

[examples/parley.toml](examples/parley.toml) supplies the Parley base URL and defaults to `claude-sonnet-5-5`. Enter the key through the terminal; for macOS zsh:

```sh
export PARLEY_MODEL='claude-sonnet-5-5' # Verified with two live tool-call turns
read -s 'PARLEY_API_KEY?Parley API Key: '; echo
export PARLEY_API_KEY
```

`PARLEY_BASE_URL` can override the configured address. The two-turn checks used 1,358 tokens for Sonnet 4.6 and 945 for Sonnet 5.5. The full-song EYKM configuration is `examples/eykm-sonnet55.toml`. Sonnet 5.5 always enables reasoning, so that example uses a 32,000-token output limit and a 600-second timeout. The client does not preserve `thinking` or `thinking_signature`; successful Parley tool round trips do not establish compatibility with every provider's reasoning protocol.

Parley examples read `PARLEY_API_KEY` from the environment. `api_key_env` contains a variable name, never a credential. Keys are excluded from run configuration, request logs, and subprocess environments. Credential-bearing HTTP redirects are not followed.

- `base_url` and `endpoint` form the request URL; the default relative route is `chat/completions`.
- Authentication defaults to `Authorization: Bearer ...`. Adjust `auth_header` and `auth_prefix` only for a documented protocol.
- `tool_mode = "native"` uses native function calling. `"json"` uses a text JSON action protocol for models without native tools that can reliably produce JSON.
- `max_tokens_field` accepts `max_tokens` or `max_completion_tokens`. Model IDs, quotas, context windows, and tool capabilities depend on the account and provider.
- Native Anthropic Messages and OpenAI Responses transports are not implemented. Services exposing only those protocols need an adapter in `llm.py`.
- Only structured notes, harmony, rhythm, text, and tool results are sent to the LLM. Original recordings are not uploaded. The LLM does not directly listen to audio.
- Calls, estimated/actual tokens, and turns per window are bounded. Failed attempts consume budget. No cost estimate is promised for unknown pricing.

## Running the system

Adjust configuration paths for the current machine, then check and run:

```sh
python3 -m vibacappella doctor --config examples/local-macos.toml
python3 -m vibacappella run path/to/song.wav \
  --config examples/local-macos.toml --run-dir runs/song-01
```

Use a new, empty run directory for each song or fresh analysis. Use `resume` to continue existing work.

```sh
# Local analysis only: no API key or LLM charges
python3 -m vibacappella analyze path/to/song.wav --config my.toml --run-dir runs/song-analysis

# Continue LLM work or export in the same run
python3 -m vibacappella resume runs/song-analysis

# Replay a historical workflow with imported evidence and its explicit legacy engine
python3 -m vibacappella run path/to/song.wav --config legacy-engine.toml \
  --evidence corrected-evidence.json --run-dir runs/song-corrected

# Validate, export, or inspect without calling the LLM
python3 -m vibacappella validate runs/song-analysis
python3 -m vibacappella export runs/song-analysis
python3 -m vibacappella status runs/song-analysis
```

`resume --config ...` can change LLM connection/budget and export settings. Changes to analysis, arrangement, or evidence require a new run to avoid mixing cached work with new parameters. Failures preserve status and checkpoints. Missing PDF/audio tools prevent a partial MusicXML-only result from being marked complete.

API/tool logs and score revisions are stored inside the run. Do not manually edit an active `score.json` or conversation checkpoint; use tool interfaces for normal revisions.

## Complete offline example and tests

```sh
python3 -m unittest discover -s tests -v
python3 -m vibacappella demo --config examples/local-macos.toml --run-dir runs/my-demo
```

`demo` explicitly uses original synthetic test audio, known evidence, and a scripted provider. It exercises tool dispatch, both roles, event scores, note comparisons, sampled audio, and PDF export. It does not establish live LLM arrangement quality or transcription accuracy. Normal `run` and `resume` never silently switch to this substitute.

Generate the review page, PDFs, and mixes locally with the demo command. Run results are excluded from the source repository. See [validation scope](docs/VALIDATION.md).

### EYKM phrase comparison

With the saved reviewed Sonnet run available locally, run `python3 tools/eykm_phrase_pilot.py` from this directory. Open `../outputs/EYKM_Phrase_Pilot/index.html` to switch between the original recording excerpt, the reviewed arrangement and the new phrase realization at bars 89–96. Each arrangement includes isolated SATB tracks. The comparison uses the same lead, whistle, VP, harmony and timing. The pilot supplies the phrase choices locally. Use `--output` to generate another copy.

To compare that saved pilot with the revised arrangement, run `python3 tools/eykm_phrase_pilot.py --previous-pilot ../outputs/EYKM_Phrase_Pilot`. Open `../outputs/EYKM_Phrase_Pilot_v2/index.html` for synchronized full-mix, SATB, lead and VP comparisons. The second pilot uses the solo staff in `../EYKM_human.musicxml` to align the lyrics and melody. Source measures 90–97 match arrangement measures 89–96. The existing pilot supplies the exact comparison score. Both takes use the same recording, locked chords and tempo map.

The complete 198-bar version is in `../outputs/EYKM_Full_Phrase_Arrangement/index.html`. Its 13 section casts are saved in `runs/eykm-prime-full-phrases-01/section_plan.json`. With the original recording, transcriptions, solo MusicXML and stem caches available, `python3 tools/eykm_full_phrases.py arrange` rebuilds the score locally from those casts. `python3 tools/eykm_full_phrases.py export --output PATH` engraves a new rehearsal folder. The separate `plan` stage calls the configured Prime connection only when a plan is missing. This recording used `PRIME_MODEL=z-ai/glm-5.3-flash`. The accompaniment draws on the piano, bass, drums and layered vocal transcriptions. The human score supplies the solo line.

### Listening to an inner-voice edit

The next full arrangement is in `../outputs/EYKM_Phrase_Arrangement_v2/index.html`. Select bar 166 and switch between either complete mix or the two four-part backing mixes. The standalone comparison plays bars 166–177 at the same gain, previous version first. The score retains the original section casts from Prime. The new inner lines were written locally as editorial notes. Two new bass pickups each combine several adjacent detections of the same pitch into a single attack.

From this directory, these commands inspect a clip and rebuild this revision using its local parent run.

```bash
python3 -m vibacappella texture ../outputs/EYKM_Phrase_Arrangement_v2/score.json --start 166 --end 169
python3 tools/eykm_inner_lines.py arrange
python3 tools/eykm_inner_lines.py export --output /path/to/new/rehearsal-folder
```

`inspect_texture` also runs inside the arranging agent. It returns notated positions, concert pitches, the singers involved and real-time durations for sparse passages and overlapping pitches. It treats tied fragments as a single attack. Each of the four time totals corresponds to zero, one, two or three active S/A/T parts. The octave totals distinguish doublings involving the bass and doublings among the other pitched parts. Each total counts simultaneous pairs once. `add_inner_line` lets the agent place an editorial line in an existing rest, carry a vowel over a barline and read back the revised clip. It considers the whole interval, including chord changes and foreground entries. The existing `replace_events` tool supports intentional doublings and freer counterpoint.

The clip operations follow the read/edit/audition pattern in Ableton MCP, which exposes clip-note readback, edits and playback. The local score tools use the project's MusicXML, MIDI and sample renderer. [Ableton MCP source](https://github.com/ahujasid/ableton-mcp/blob/9dddc7bd5b95412510fdeb745949e3bf23f3fd8a/MCP_Server/server.py)

For a separate open-source DAW, Ardour 9.5 introduced an optional experimental MCP control surface. Its piano roll can display notes from another track for comparison. [Ardour release notes](https://ardour.org/news/9.5.html)

## Musical limitations

- A supplied `flute.wav` identifies the solo directly. Set `analysis.instrument_model_dir` to a local AudioSet AST ONNX directory (model, `config.json`, `preprocessor_config.json`) to discover flute in vocal gaps with Demucs. The decoder follows its pitch across the original, guitar and other stems. Without instrument evidence the whistle rests.
- Each new analysis estimates the sung targets and their attacks from the vocal stem, raw note candidates, local harmony and recurring phrases. A second aligned separation can be supplied through `analysis.alternate_vocal_stem`. The decoder uses the recording clock for notation, including supported sixteenths, and records the independently observed attack time. `inspect_fidelity` exposes competing pitches, ambiguous attacks and disagreements with the grid.
- Evaluate a change on frozen score output with held-out phrases and independent material. Report matched, missed and extra attacks against an identified reference. Recording-specific tempo maps remain explicit inputs.

Use `vibacappella compare-melody previous/score.json candidate/score.json reference.json comparison.json`
in the audio environment. The reference is a separate document with the recording's `audio_sha256`
and a `parts` object. Each part contains `notes` with `time` in recording seconds and `pitch` in
written concert MIDI, plus `windows` with `start`, `end` and a `split` label. The report matches
each attack at most once and records both score digests. Set `onset_tolerance_seconds` on the
reference to change the default 95 ms tolerance.

For a benchmark with a `held_out` split, the report selects a candidate part when at least one
error count falls and none rise. It checks missed attacks, unmatched written attacks, and
pitch errors of at least four semitones at matched onsets. A reference can specify another
split name with `selection_split`. This comparison runs after inference.
- GAME has a separate adapter. Default Basic Pitch lead/backing separation produces candidates; polyphonic leakage, harmonics, and vibrato can cause errors. Genuine polyphonic backing transcription needs review.
- The automatic clock infers the prevailing meter from downbeat spacing. Specify a compound meter when its notated denominator matters. Local rubato, rests under fermatas and meter changes remain sources of uncertainty.
- For legacy engines replaying a reviewed rubato performance, set `analysis.timing_file` to the recording-bound JSON map with `audio_sha256`, `timing.anchors` and `bars`. Anchors can fall inside a beat. A short first measure represents a pickup, and the last anchor marks the musical release.
- The historical EYKM recording-aligned experiment used the first GLM-5.4 run and recording-specific timing and notes. Its listening copies are under `../outputs/EYKM_Prime_GLM54_Retracked/`. For new releases use the ordinary `run` command on the original audio and reserve previous scores for evaluation.
- The recording arranger starts with a sixteenth-note grid and can replace a beat with three written notes when independent attacks support a triplet. Fine swing, complex slurs, and full lyric alignment still need a musician's review. Supplied syllables are retained.
- Distributing piano texture among three singers requires selection. Tools provide an editable draft; melodic contour, breathing, timbre, and section development need rehearsal checks.
- `proof` is a project PDF renderer supporting basic notes, rests, accidentals, ties, and syllables. Refine exported MusicXML in MuseScore for formal engraving. `samples` renders local recorded samples rather than exporting through the MuseScore engine.

## Source map

| Files | Responsibility |
|---|---|
| `cli.py`, `storage.py`, `config.py` | Commands, state, locks, checkpoints, configuration, and controlled subprocesses |
| `analysis.py`, `audio_worker.py`, `game.py` | Separation, transcription, timing, harmony, and rhythm evidence |
| `llm.py`, `agent.py` | API transport, budgets, tool schemas, arrangement and review loops |
| `reduction.py`, `conductor.py` | Source-led phrase compilation, measured takes and whole-song selection |
| `rehearsal_auditions.py`, `assessment.py` | Synchronized listening and post-freeze comparisons |
| `music.py`, `arrange.py`, `phrasing.py` | Event model, phrase roles, instrumental contour selection, and vocal voicing |
| `validate.py`, `workload.py` | Musical constraints and rehearsal diagnostics measured at the source tempo |
| `export.py`, `render.py`, `samples.py`, `proof.py` | MusicXML/MIDI/PDF, sampled and external audio engines, event comparisons |
| `report.py`, `demo.py`, `tests/` | Listening review page, explicit offline example, regression tests |

See the [data contract](docs/DATA_FORMAT.md), [workflow review](docs/WORKFLOW_REVIEW.md), and [sources and inherited code](docs/PROVENANCE.md).
