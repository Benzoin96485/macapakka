# Composing with phrase scores

With `arrangement.engine = "composer"`, a recording run starts with a form and a small library of recurring motives. The composer sees the local key, meter, pickup length, chord changes, measured instrumental theme, sung pitches and rhythms, and drum accents in each phrase. It writes the Soprano, Alto, Tenor, Bass and VP parts in consecutive two-phrase windows. Lead and identified flute are carried from the recording. Each musician can see the rests, ties, attacks and phrase endings in their part.

## What the model can write

A motif is an ordered list of pitches and durations. For example, `G4:6 F#4:2 G4:8` gives a singer a dotted quarter, eighth and half note in 4/4. Changing the middle pitch changes the scored note. A motif such as `r:4 1:6 5:6` can return in another voice, with its degrees interpreted against the current chord. The model can also write diatonic degrees, rests, ties and accents. `v` requests joint chord voicing and `b` requests the indicated bass. Drum syllables use the same duration notation. A singer can rest for a bar, carry a common tone across a barline, quote an exposed theme, or give a metrical answer in a gap in the solo. Each part can have its own order of bars.

The smallest duration unit is a sixteenth. Foreground transcription retains the recording grid. Authored sung attacks have a minimum written duration of an eighth; the compiler checks these and per-bar attack limits when it accepts a phrase. The nominal measure follows the notated meter, including compound meters. A short opening pickup reads the end of its nominal measure. A short final measure reads the beginning. The current grammar supports the recorded count of measures and binary subdivisions.

The register solver places relative pitches across singers and preserves literal concert pitches. A written upper-voice crossing or out-of-range literal pitch returns a diagnostic to the composer. The Soprano ceiling is E5. In accompanied song passages an omitted defining chord tone or inversion can be added by a support singer. Each such addition is listed in the score under `harmonic_support_added`. A sparse free passage can keep its silence.

## Recording and rehearsal time

The recording clock locates the observations in the original file. The rehearsal clock controls MP3, MIDI and MusicXML playback. In sung phrases the rehearsal pulse comes from neighbourhood medians of the acoustic beats. Within an eligible opening, ending or effects passage the composer can ask the pulse to gather, linger or arch. The shape approaches the neighbouring song tempo. A section containing sung lead or attributed flute stays protected. Other interior instrumental themes can be carried by a named upper singer. A release records the mode for every phrase.

The composer receives a symbolic readback of both takes, with sounding attacks after ties, occupied time, pitch ranges, opening notes, leaps and repeated pitches. It writes an alternative for selected phrases and chooses per phrase after comparing both compiled scores. The complete plan, both readbacks and the model’s reasons are saved under `agent/composition/` in the run. The final renderer reconstructs the score from the plan and the recording evidence and checks its digest before engraving. The full score and every individual part are read back from MIDI and MusicXML. Pitched vocals use grand piano, whistle uses flute and VP uses percussion.

## Optional recording and score tools

During form planning, phrase writing, development and take selection, the model can submit immediately or request more evidence. Each result returns to the model in the same conversation. It can then change its musical decision, try a different method, or continue with the evidence at hand. Audio analysis runs in the configured local interpreter. Prime receives measurements, candidate notes and score excerpts as structured text.

| Tool | What the model can choose |
| --- | --- |
| `inspect_recording` | Look up saved lead, flute or accompaniment notes and their uncertainties in a passage. Read competing chord estimates, metrical positions on the recording clock, and drum evidence. |
| `check_note_pitch` | Choose one or two views and up to eight nearby source notes. To check a sound the transcription missed, supply its start and end in original recording seconds, a view and a proposed MIDI pitch. Compare alternative pitches using the same measured contour. |
| `transcribe_passage` | Choose the bars, the view and the estimator. Basic Pitch offers three onset and sustain threshold settings for chords and overlapping notes. GAME estimates vocal note boundaries, pYIN follows a single line, and the transient detector locates attacks. A beat tracker estimates the local pulse. With madmom installed, two chord recognizers can be compared on the mix and accompaniment. |
| `inspect_score` | Once the first take exists, read tied sounding notes for a singer, simultaneous intervals or texture. During selection the model can inspect either take. Note positions include recording and rehearsal seconds. |

For example, if an inner part seems to clash with the solo, the model can read the simultaneous pitches, locate the solo note in the recording and test two possible pitches on the vocal stems. pYIN reports the median deviation in cents, its spread, the beginning, middle and end of the note, and the number of usable voiced frames. A positive value means the recording is sharper than the proposed pitch. The tool flags glides, sparse voicing and disagreements. Both separations can retain the same backing voice or share a tracking error. The composer can use these findings when writing the other voices or choosing a take. The foreground decoder retains ownership of the protected lead and flute.

Models can select existing aligned stems or request a fresh Demucs or BS-RoFormer separation of an excerpt. For example, `view="piano"` reads the supplied piano stem and `view="demucs/piano"` splits the original recording locally with a six-stem model. Each passage covers up to four bars and each waveform query covers up to 24 seconds. Repeated queries reuse local measurements, and different methods on the same freshly separated excerpt share the separated audio. The list of views and methods reflects the recording and the installed environment. `analysis.probe_demucs_model` defaults to the configured Demucs model. For a custom BS-RoFormer installation set `analysis.roformer_implementation`, `analysis.roformer_config` and `analysis.roformer_checkpoint`. The project's locally cached Viperx installation is detected automatically. [Basic Pitch](https://github.com/spotify/basic-pitch) · [pYIN](https://librosa.org/doc/latest/generated/librosa.pyin.html) · [Demucs](https://github.com/adefossez/demucs) · [BS-RoFormer](https://github.com/lucidrains/BS-RoFormer)

To ask the same tools a question about a saved run, from the `agent_system` directory run

```bash
python -m vibacappella ask-recording runs/how-far-ill-go-composer-01 \
  "At bar 20 beat 4, does the lead sound closer to B4 or C5 on the two vocal stems?"
```

The command saves its answer, conversation and provider-reported cost in a separate consultation directory and prints the answer path. Use `--output DIR` for a different location or `--config FILE` to choose another Prime model or local audio environment. New arrangements record the number of optional calls per stage in `generation.json`. The corresponding `agent/composition/*.turns.json` files record the exact requests and measurements. The default allowance is eight optional calls per stage. Set `llm.max_probes_per_stage = 0` for a run using only the initial evidence and symbolic readbacks.

## Running and cost

Select `arrangement.engine = "composer"` for this historical workflow. Fresh runs default to the [recording reduction](RECORDING_REDUCTION.md). Set it to `"ensemble"` to run the earlier casting engine. Existing runs retain their recorded format. The configured Prime default is GLM-5.4 with low reasoning effort. A different model can be selected for one run. Each inference response writes its reported usage and cost to the run’s `events.jsonl`. Matching validated model responses are cached. After generation, `python -m vibacappella export RUN_DIR` engraves and renders the frozen score locally.

## Design references

The reusable motif library and phrase development draw on the composition workflow. [Motivic development](https://github.com/jtydhr88/music-composition-skills/blob/e283141babb8806f2798d5fd2d9e833e75c1bd26/plugins/music-composition/skills/mc-development/SKILL.md)

The protected foreground retains its recording provenance. Two alternative separation views can contribute acoustic evidence. [Transcription fidelity](https://github.com/kiri603/To-Sheet-Music-Skill/blob/8776444b1ca002aa64790cf55868e6d985493cf1/references/transcription-fidelity.md) · [Demucs](https://github.com/adefossez/demucs) · [BS-RoFormer](https://github.com/lucidrains/BS-RoFormer)

The recorded candidate decision and readback of the exported rehearsal files draw on earlier take-selection and packaging workflows. [Take checks](https://github.com/bitwize-music-studio/claude-ai-music-skills/blob/8e0e19c0fe7072830ba2918e351102c3c0be9dc4/servers/bitwize-music-server/handlers/take_check.py) · [Candidate ranking](https://github.com/AgriciDaniel/claude-music/blob/5aa0173a6b329e059568bef4253e2a62efe8b412/skills/claude-music/scripts/rank.py) · [Score and audio bundles](https://github.com/KaleLjl/music-skill/blob/2ad5fd36d8a8ca838c1949c58b50744fcfe0a3f0/references/organize-midi-data-bundles.md)
