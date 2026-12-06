# Rebuilding the recording arranger

The earlier three-take evaluation covers held-out attacks, vocal workload and provider cost. [两首原录音的结果与试听](REBUILD_EVALUATION.md)

New runs compare the lead with local vocal measurements during transcription and again in the context of the full arrangement. The separate `review-lead` command inspects an analyzed recording or a saved score. [主唱自检与复听](LEAD_REVIEW.md)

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
2. Fit the notation grid within the measured barlines. Keep the original recording anchors for inspection. Derive the rehearsal tempo from stable blocks of bars, with limited rubato where the instrumental recording supports it. PDF, MIDI and rehearsal audio share this rehearsal clock.
3. Gather vocal re-attacks and stable pitches across available source views. An alternative sung onset requires corroborating measurements. A near-boundary flute candidate must agree with the detected instrument activity to earn its place in the whistle line. For exposed instrumental material, gather the top line, moving inner notes and bass with source IDs. Measure four register profiles every sixteenth and identify similar bars across transpositions.
4. The Prime director assigns singers and percussion across the form. For each phrase it receives the measured profiles, instrumental attacks, recurrence, vocal evidence and neighbouring harmony. It submits actual chord changes, vocal figures and recording-supported vocal decisions. A separate harmony reading then checks the bass, neighbouring chords, moving inner degrees and transposed returns across the full progression. For a sustained bass, compare the moving inner fundamentals in their original octave across barlines. Require a second recording view, follow the strongest supported line with the same singer and verify its sung duration. The cast receives the observed drum accents with their frequency across the phrase. The local voicer realizes those decisions on seven staves, with root position and a comfortable bass register as defaults.
5. Render the first reading. Give the director the written pitches, lengths and ties, source and rendered attack measurements, and nearby bars. The director can inspect one bar at full resolution, check a source pitch, transcribe an excerpt, recast a phrase, or replace a bar reading. Check a one-off upper-voice figure against the recorded instrumental contour, the preceding vocal call and neighbouring entries. The provider receives symbolic and acoustic measurements. The audio stays local.
6. Recompile the final spec and verify the sounding foreground, each selected keyboard lane, complete MusicXML and MIDI. The rehearsal page lets a listener switch between the original, first reading and final score at a shared musical position. Waveform peaks and implementation checks leave harmonic function, rubato and musical phrasing open to independent evaluation.

The `recording-score/2` format stores the initial and final readings, the pre-voicing harmonic review and the rendered-score review in `agent/phrase-score/`. Historical `recording-reduction/1` runs replay their recorded choices among three accompaniment treatments. Both use a sixteenth-note grid.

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

Each run writes `generation.json`, which contains the actual provider model, reported cost, input fingerprints and the frozen score identity. Per-part automatic agreement with an artist or earlier transcription is an evaluation result. Revisions start from the recording again.
