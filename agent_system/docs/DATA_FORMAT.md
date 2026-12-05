# Data contract and extension interfaces

## Timing and provenance

All score pitches use sounding MIDI note numbers; the Tenor octave clef is a display convention. There are 480 ticks per quarter note, with a current editing grid of 120 ticks (sixteenth notes). Timing anchors must increase strictly.

`evidence.json` is the fixed analysis input for a run and includes the original audio SHA-256. The default reduction measures its own timing, harmony and instrument attribution. Legacy engines can replay imported evidence through `--evidence`. A new arrangement has its own run directory.

```json
{
  "schema_version": 1,
  "audio_sha256": "actual-sha256-of-the-recording",
  "duration_seconds": 2.0,
  "timing": {"anchors": [
    {"tick": 0, "seconds": 0.0},
    {"tick": 480, "seconds": 0.5},
    {"tick": 960, "seconds": 1.0},
    {"tick": 1440, "seconds": 1.5},
    {"tick": 1920, "seconds": 2.0}
  ]},
  "bars": [{"number": 1, "start_tick": 0, "duration_ticks": 1920,
            "numerator": 4, "denominator": 4, "section": "A"}],
  "notes": [{"id": "piano:0", "source": "piano", "instrument": "piano",
             "role": "candidate", "start": 0.0, "end": 0.5,
             "pitch": 64, "confidence": 0.7}],
  "drums": [{"id": "drums:0", "time": 0.0, "kind": "K", "strength": 0.8}],
  "harmonies": [{"id": "h:0", "start_tick": 0, "end_tick": 1920,
    "locked": true, "confidence": "reviewed_reference",
    "candidates": [{"symbol": "Cadd9", "pcs": [0,2,4,7],
                    "required_pcs": [2,4], "bass_pc": 0, "score": 1.0}]}],
  "alerts": ["Note confidence values are not calibrated probabilities."],
  "provenance": {"human_review": false}
}
```

This illustrates fields rather than a complete melody. Generate a working sample with `demo.fixture()` or the demo command; historical run files are not included in the repository.

| Field | Meaning |
|---|---|
| `timing.anchors` | Piecewise-linear mapping between ticks and source-audio seconds; supports rubato without forcing one BPM across the song |
| `bars` | Per-bar meter; shorter first/final bars can represent pickups or endings and require review |
| `notes[].source` | Actual analysis source, such as piano, guitar, bass, vocals, lead, backing, flute, or other |
| `role` | Evidence role before arrangement: candidate, lead, backing, backing_candidate, or flute |
| `instrument_confidence` | Flute attribution confidence used by the threshold; a high melody alone does not justify 1.0 |
| `notation_tick`, `notation_end` | Subdivision chosen on the recording clock for a decoded melody |
| `observed_start`, `onset_basis` | Measured attack in source seconds and supporting detector or pitch envelope. A missing measurement is recorded as null |
| `alternative_pitch`, `pitch_margin`, `uncertainties` | Competing MIDI pitch, difference between the two acoustic/context scores, and reasons to review a note |
| `syllable` | Optional aligned lyric syllable, not a full lyric-ASR input interface |
| `harmonies[].locked` | Prevents the LLM from replacing reference harmony with another candidate; corrections require new evidence |
| `required_pcs` | Defining pitch classes required in the sounding parts, including thirds and relevant sevenths, ninths, or suspensions |
| `bass_pc` | Root or slash-chord bass pitch class |
| `score` / `confidence` | Transcription/retrieval diagnostics, not claimed accuracy rates |

## Event score

`score.json` contains the same bars and timing, selected harmony, per-bar events for seven parts, and decision records.

Optional `source_roles` records the LLM's interpretation of vocal candidates as lead, backing_candidate, or ignore, with reasons. It may reference only existing vocals/lead/backing candidates and cannot alter their pitch, timing, or instrument identity. Original evidence remains unchanged.

A typical note event contains:

```json
{
  "pitch": 64,
  "offset": 240,
  "duration": 480,
  "role": "piano",
  "source_ids": ["piano:0"],
  "velocity": 64,
  "confidence": 0.7,
  "syllable": "du"
}
```

`pitch: null` denotes a rest. Offsets are relative to the current bar, and events must cover the whole bar; tools fill gaps with rests. Individual events do not cross bar boundaries. Cross-bar sustained notes use matching pitches with `tie_start`/`tie_stop`; MIDI and audio merge ties without retriggering.

Source notes may be octave-displaced, but their pitch classes cannot change while retaining the original source ID. Lead and Whistle require provenance. `harmonic_support`, `editorial`, and `vp_editorial` explicitly mark newly arranged material. `vp_source` references drum-onset IDs.

VP syllables map to GM MIDI notes: K=36, pf=38, ka=37, t=42, ts=46, ksh=49, dm=45. Every vocal and VP part is monophonic; overlapping events are invalid.

## Phrase choices

The optional `phrase` argument to `arrange_bars` describes a musical phrase. A call can cover several bars.

```json
{
  "roles": {"Soprano": "support", "Alto": "line", "Tenor": "rest"},
  "articulation": "connected",
  "bass": "anchor",
  "entry_ticks": 240,
  "release_ticks": 240,
  "reason": "Let Alto carry the piano contour beneath the lead, then release before the next line."
}
```

Choose at most one owner for the instrumental material. A `line` sings across the phrase. An `answer` enters on a source onset in a lead rest and ends when the lead returns. Supporting singers can take a backing-vocal candidate or hold defining chord tones for a harmonic span. A singer marked `rest` stays silent. An infeasible cast can produce a missing-colour validation error.

`connected` reduces competing onsets and can combine adjacent untexted detections of one pitch, retaining their source IDs. Source duration and the next chosen onset determine the release. `rhythmic` retains separate attacks at successive source onsets, including quick repeated pitches. Density influences connected-line selection, source bass motion and VP. The bass can sustain the selected inversion with `anchor` or add source-led movement with `source`. A positive `entry_ticks` delays the upper three singers at the beginning of the phrase. A positive `release_ticks` sets aside the end of the phrase for a SATB rest.

The score stores the effective settings by bar number in `phrase_plans`. Re-arranging a bar reuses its plan. A new bar in the same section inherits the preceding cast. Entry and release offsets apply only at the specified phrase boundaries. At a new section the default gives Soprano the line and Alto and Tenor support. `inspect_bars` exposes the previous bar's plan as well as the current plans. Older scores can be inspected and validated without this field.

`validate` returns `workload` for Lead and SATB. Attacks and note durations are measured after ties, using timing anchors. Each part has an attack count, a count of notes under 200 ms, a peak bar rate, a count of rest gaps of at least 120 ms, and the central 80% of its sounding register by time. Bar warnings identify fast patterns, close repeats, quick leaps and concurrent movement. These are rehearsal prompts, and the agent can record its reason for keeping a figure.

`texture.unison_seconds` measures elapsed time when at least two pitched voices sing the same MIDI pitch, including Lead and Whistle. Multiple simultaneous pairs count once. `unisons_by_pair_seconds` lists each pair separately. `octave_seconds_except_bass` measures octave doublings among the upper parts, letting a bass pedal be evaluated separately. A `voice_unison` warning locates each uninterrupted pair and pitch. `attacks` and `same_pitch_reattacks` include VP. A repeated attack follows the same pitch or percussion sound after at most half a second of rest. A continuing tie contributes no new attack. Sparse VP places at most one source hit per selected metrical pulse, including dotted beats in compound eighth-note meters.

## Adding tools and models

1. Add a local analysis-worker adapter that outputs notes, drums, and timing mappings as above. Do not let model output directly write final MusicXML.
2. Declare new arrangement-tool schemas in `agent.py` under `SCHEMAS` and bind methods in `MusicTools`. Save versions through `save()`. Do not expose arbitrary shell access, network URLs, or file paths to the LLM.
3. Implement providers as `complete(messages, schemas) -> assistant_message`, retaining normalized `tool_calls`, persistent budgets, credential handling, and bounded retries.
4. New audio engines must read the same `sound_events()`, handle ties and timing anchors, and inspect actual exported files. Do not silently replace a failed engine with an oscillator while retaining the original engine label.
5. Extend the canonical schema, validator, and MusicXML/MIDI round-trip comparisons before adding PDF support for new notation features.

## Run files

- `input/`: original-file snapshot; `work/`: normalized WAV, stems, and transcription caches.
- `evidence.json`: fixed candidate evidence; `score.json`: current event score.
- `revisions/`: score snapshots; `agent/`: per-window message checkpoints for both roles.
- `events.jsonl`: tool inputs, results, and stage events; `budget.json`: API budget accumulated across resumes.
- `validation.json`: musical structure checks; `exports/revision-N/`: scores, audio, review page, review notes, and manifest.
- `state.json`: created, analyzing, analyzed, arranging, exporting, then exported_draft_needs_review. Exceptions set failed while preserving earlier artifacts.

## Reduction spec and external melody references

`agent/reduction/spec.json` binds the audio evidence digest to an ordered list of phrases and the fingerprint of each selected performance. `agent/reduction/auditions.json` stores measured onset counts, entries, releases and note excerpts. It uses a separate sounding digest to identify alternatives whose pitches, timings and velocities coincide. The review page reads the cue positions in `auditions/listening.json` after export.

The optional reference passed to `assess` has an `audio_sha256` and a `parts` object keyed by staff name. Each staff supplies `notes` with absolute concert MIDI pitch and onset `time` in original recording seconds, and disjoint `windows` with `start`, `end` and `split` (for example `held_out`). `onset_tolerance_seconds` defaults to 0.095. When supplied, `human_score_sha256` binds the aligned notes to the artist MusicXML. The comparison reports separate one-to-one matches for onset alone and for pitch plus onset.
