# Rebuilding the recording arranger

The earlier three-take evaluation covers held-out attacks, vocal workload and provider cost. [Results and listening samples for both original recordings](REBUILD_EVALUATION.md)

New runs compare the lead with local vocal measurements during transcription and again in the context of the full arrangement. The separate `review-lead` command inspects an analyzed recording or a saved score. [Lead vocal self-check and playback review](LEAD_REVIEW.md)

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
2. Fit the notation grid to the recording. A short group of apparently faster bars can be recounted when both neighbouring spans agree on the meter and independent drum attacks favour the slower pulse. Save the source window, both counts and drum agreement. Stable sung passages share a rehearsal tempo. An isolated long instrumental release can retain its measured duration.
3. Measure vocal re-attacks in the available separation views. Identify flute timbre independently of vocal activity and transcribe its line into Whistle. In a wind solo the director can move a measured wordless vocal candidate to an inner singer. Nearby groups of syllables support simultaneous Lead and Whistle. The decisions and original observations are available for inspection.
4. Assign the upper contour, inner voice and bass of an exposed keyboard phrase to singers. The director can choose block chords, a melodic outline or an articulated figure. The reducer keeps the selected pitches tied to their measured sources. Clearly articulated melodic subdivisions can survive a rolled-chord reduction. Common pitches can carry across arranging roles on a single syllable. The director checks the harmonic rhythm, the bass and changes of third against multiple instrumental registers. A confirmed suspension over a pedal retains its inner voice.
5. Render two complete readings. The director sees the actual notes, ties, attack envelopes and available pitch and transcription probes. It can choose the alternate by phrase, recast voices, or write a new harmonic reading or reply. Source audio and rehearsal audio stay local. The model receives measurements from them.
6. Render the post-edit reading and compare the remaining short attacks, printed sixteenth rests and ties, leaps and sustained absences against the alternative. The score inspection tool identifies sustained bass/melody semitones across octaves and flags an editorial chromatic note when two measured instrumental views favour a neighbouring chord tone in the same register. Both the phrase reader and the post-edit reviewer see these conflicts. Outstanding flags cue the corresponding bars on the rehearsal page. The final review records the changes in each printed and rendered part as well as outstanding doubts. Export checks the accepted keyboard pitches and durations, the chosen vocal interpretations, MusicXML and MIDI. The sampled playback export also compares every decoded sample of the full released mix against the approved rehearsal at its encoding precision.

The `recording-score/2` format stores the arrangements, harmony review and rehearsal receipts in `agent/phrase-score/`. Newly measured scores use version 9 of the recording material. Older scores replay with their saved interpretation. The rehearsal page can switch at a common bar between the recording, the first take, the alternate and the released mix.

Version 9 measures each separated layer on the same dBFS scale and keeps its beat profile alongside the two independent chord readings. The director can inspect the loudest upper pitches and their relative levels with `inspect_ensemble_balance`. Spectral concentration, attack shape and the independence of the measured lines distinguish a rolled chord, a featured tune and an atmospheric texture. A rolled accompaniment can retain a sustained top melody. For atmospheric openings the director can write an original vocal figure that fits the recording.

The director commissions the approach and arrival for each change of key, including changes within a section. Openings and handovers receive editable backing figures, breaths and dynamics. After hearing the rendered measurements, a second model pass reviews the realized notes, their register and relative strength. `passage-writing.json` binds both decisions to their rehearsal audio. The same score-time dynamics become printed hairpins, MIDI expression and continuous gain in each sampled part. Two related public projects illustrate these choices. One specifies section energy, entrances and exits in a bar-based arrangement plan. The other lets an agent inspect a score, write dynamics and render the result with MuseScore. [Arrangement skills](https://github.com/jtydhr88/music-composition-skills) · [MuseScore agent tools](https://github.com/tskovlund/mcp-score)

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
