# Rebuilding the recording arranger

The two-recording evaluation covers held-out attacks, the onset rule rejected in the first experiment, vocal workload and provider cost. [两首原录音的结果与试听](REBUILD_EVALUATION.md)

New full runs audit the written lead against the waveforms before ranking accompaniments. The same source-only review can be run on an analyzed recording with `review-lead`. [主唱自检与复听](LEAD_REVIEW.md)

## What broke in the previous design

The composer could spend an entire session scoring around a transcription error. It could inspect pitch and attack disagreements, but the protected foreground was compiled from the originally quantized notes. In the saved Astra run of *Everytime You Kissed Me*, form planning and every writing window submitted without a recording probe. All eight optional probes happened during development. The attack decoder already recorded when an onset detector and the acoustic envelope agreed on another time. The old score writer ignored this measurement. [Attack measurements](../vibacappella/foreground.py) · [Previous score writer](../vibacappella/phrase_score.py)

A required chord tone could override a deliberate rest. The old validator counted accompaniment pitches over a chord span, including chords labeled provisional. After scheduling breaths, the compiler filled missing tones into available cells. The Astra score passed validation with 24 such additions and 13 long-phrase warnings. A confirmed inversion and a tentative chord guess need different treatment. [Previous reinforcement pass](../vibacappella/phrase_score.py) · [Harmony checks](../vibacappella/validate.py)

The composer could propose alternatives for only one to three phrases. Its selection prompt showed a condensed symbolic reading. The saved Astra run compared three of 35 phrases, used 40 provider requests, and exported a structurally valid draft. This left most of the score outside the comparison even when the music remained difficult to sing. [Previous development and selection](../vibacappella/composition.py)

## What the five reference projects contributed

| Project | Design decision adopted here |
| --- | --- |
| [jtydhr88, music-composition-skills](https://github.com/jtydhr88/music-composition-skills#readme) | One arrangement specification can serve as a handoff, comparison and acceptance target. Our specification binds phrase boundaries, the chosen take and its sounding events to the recording evidence. |
| [kiri603, To-Sheet-Music-Skill](https://github.com/kiri603/To-Sheet-Music-Skill#readme) | Separate the compact score, deterministically compiled notation, playability checks and independent note-level evaluation. We compare frozen scores to recording-time references and keep unconfirmed harmony visible. |
| [Bitwize, check-take](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/main/skills/check-take/SKILL.md) | Compare the take to a stated musical intention and retain audible review. Here a listener can switch at the same position in any phrase. Model preferences and actual human listening have separate records. |
| [KaleLjl, music-skill](https://github.com/KaleLjl/music-skill/blob/main/SKILL.md) | Keep the MIDI, playback instrumentation and rendered audio together. We retained round-trip checking of the full score and each part, and bind the audition recordings to the same spec. |
| [AgriciDaniel, claude-music](https://github.com/AgriciDaniel/claude-music#quality-presets) | Generate alternatives in a bounded local engine for audition. Our alternatives are vocal reductions of the supplied recording, rendered with the same sample bank and gain. |

## From recording to rehearsal

1. Analyze the original audio and measure the local meter, harmony, foreground, backing and drum onsets. The optional `analysis.separation = "paired"` computes both six-stem Demucs (with the default model) and a BS-RoFormer vocal/accompaniment split from the decoded input. It uses the local BS-RoFormer installation or explicit implementation, configuration and checkpoint paths. Plain `demucs` is the default.
2. Cast each detected exposed instrumental or wordless theme to one singer. Lead and attributed flute keep their source identity. A disagreement between the decoded onset and a corroborated acoustic attack becomes a listening question with source seconds and both grid positions. The production policy preserves the decoded rhythmic line. The first experimental spec can still replay the one-sixteenth moves it auditioned.
3. Compile an outline, a sustained chorale and a responding accompaniment. The source theme survives all three. Voicing is optimized through each phrase, taking singer register, melodic motion, likely backing tones and collisions with the solo into account. An answer inherits the durations and contour of a recent sung call and enters a measured gap. Percussion requires an observed drum attack. Each version receives its breath releases before comparison.
4. Send the whole form and measurements of each distinct, realized option to the configured Prime director in groups of eight phrases. The model sees each supporting part’s opening notes, number of attacks and sounding duration, along with density and solo overlap. Resolve the ranked preferences across the song using actual entry and release pitches and foreground overlaps. Equivalent candidates are recorded once. The spec stores the preference, final selection and a fingerprint of each chosen performance.
5. Build all seven staves from the original evidence and spec. Locked harmony, source identity, range, exact theme attacks and notation consistency are checked. A missing tone in an uncertain automatic chord stays visible in the review. The system preserves the recording time map for playback, including tempo changes and pickups.
6. Recompile the frozen spec before exporting. The review page plays three synchronized arrangements with the same timbres and gain. Each span matches its stored candidate fingerprint. Switch to the original recording at the same point or jump to a flagged attack to hear the surrounding phrase. Listening uses local files.

The three treatments limit the vocabulary of this arranger. A missing source theme, a wrong prevailing meter or a misidentified flute can still affect every take. A/B playback and independent reference comparisons are necessary to judge these cases. The score uses a sixteenth-note grid. No lyric alignment is supplied by this engine.

## Run and compare

From `agent_system/`, with local audio, rendering and Prime configuration:

```sh
python -m vibacappella run recording.flac --config studio.toml --run-dir runs/new
python -m vibacappella export runs/new
python -m vibacappella assess runs/previous runs/new evaluation.json \
    --reference aligned-phrases.json --artist artist.musicxml --artist-part Solo \
    --listen 30 42
```

The normal `run` command defaults to `arrangement.engine = "reduction"`. The first command prints a local rehearsal page containing the full score, all parts and synchronized auditions. The second replays without inference. The third runs in the audio environment. Its optional reference windows use seconds in the original recording, its solo comparison uses concert pitches in printed order, and its MP3 plays the previous and candidate mixes on the same recording-time window. Both scores and their whole-score validation must have matching frozen receipts. See the [aligned-reference format](DATA_FORMAT.md).

Each run writes `agent/reduction/spec.json`, `agent/reduction/auditions.json`, and `generation.json`. The last contains the actual provider model, reported cost, input fingerprints and the frozen score identity. Per-part automatic agreement with an artist or earlier transcription is an evaluation result. Revisions start from the recording again.
