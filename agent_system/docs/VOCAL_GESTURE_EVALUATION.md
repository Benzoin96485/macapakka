# EYKM: Revisions After the Second Listening Review

The new arrangement of *Everytime You Kissed Me*, made from the original FLAC, runs to 194 bars. The rehearsal track uses piano for the lead vocal and four harmony parts, flute for the whistling, and drum kit for the vocal percussion (VP). The full score is 23 pages, and each of the seven individual parts is 3 pages. [Full MP3 preview, 4 min 51 sec][mix] · [Full score PDF][pdf] · [Editable MusicXML][xml] · [Seven individual parts][parts] · [Bar-by-bar comparison and individual part practice][player]

The comparison page uses the **new bar numbers** and lets you switch between the original recording, the first draft, an alternate vocal arrangement, and this version at the same bar. The notes below retain the **old bar numbers** used in the listening review. Each of the seven short clips plays the original recording first, then the old score as heard in the review, then this version. The two three-beat bars at 3:01.80–3:04.71 in the original recording had been counted as three bars. Both the tempo on either side of the passage and the independent drum hits support the revised count. Old bars 125–127 correspond to new bars 125–126; from old bar 128 onward, subtract one from the old number. The old version and the hand-prepared score were used for comparison only after this version was finalized. [45 review points with timestamps in the original recording](../../work/evaluation/vocal-gestures/listener-windows.json)

## What the Singers Actually Sing

| Whole-song metric | Version heard in review | This version |
| --- | ---: | ---: |
| Notes in the four backing parts with a distinct attack and a sounding duration of just one sixteenth | 148 | 3 |
| Written sixteenth notes and rests, including notes split by ties | 242 | 10 |
| Of these, sixteenth rests | 25 | 0 |
| Full bars of rest in the soprano | 65 / 195 | 5 / 194 |
| Full bars of rest in the alto and tenor, respectively | 24, 35 | 2, 58 |
| Average number of backing parts sounding at once | 3.20 | 3.52 |

The three short notes are in the soprano at new bar 35 and in the alto at new bars 137 and 186. The other seven printed sixteenth notes are tied segments of longer notes. In bar 24, the tenor now holds B♭3 for the full bar instead of singing five separate attacks. In bar 29, the tenor's three attacks become a single A♭3 sustained into the next bar. In bar 31, the alto sustains C4 and then takes a breath. The repeated short notes in bar 37 are gone. The soprano has just one attack in each of bars 54 and 114, as does the tenor in bar 104. The lowest bass note in the piece is F2. [Notation and sounding-note statistics](../../work/evaluation/vocal-gestures/score-and-notation.json) · [Compare old bars 24–37][clip24]

### Piano Intro, Modulation, and Coda

The soprano sings three quarter notes in each of bars 4 and 6. Across bars 8–9, the soprano onset count drops from ten to four, and the hold in bar 9 is restored from 1.82 seconds to 5.41 seconds. In bar 10, the soprano retains the three-beat G4–B4–D5 arpeggio. Once the lead enters, rehearse at 126.2 quarter notes per minute. In bar 94, the soprano's six onsets are reduced to four: two eighth notes followed by two quarter notes. Bars 95–98 retain Gsus4–G–Gsus2–G. [Compare old bars 1–10][clip1] · [Compare old bars 94–101][clip94]

The following check uses independent transient detection on the original mix to assess how much material survived simplification. A match requires onsets no more than 110 milliseconds apart and at least one pitch class in common. Fast strums can themselves trigger the detector, so listen to both recordings when interpreting the counts. [Hits, misses, and extra onsets by window, with piano stem for comparison](../../work/evaluation/vocal-gestures/keyboard-comparison.json)

| Old bars | Onset groups detected in the original mix | Matches in the two versions, old → new | Extra onset groups in the score, old → new |
| --- | ---: | ---: | ---: |
| 1–6 | 28 | 24 → 16 | 3 → 3 |
| 7–9 | 10 | 7 → 7 | 6 → 2 |
| 10 | 3 | 3 → 3 | 0 → 0 |
| 140–147 | 43 | 42 → 35 | 11 → 0 |
| Of which, 146–147 | 12 | 11 → 10 | 7 → 0 |
| 189–195 | 19 | 16 → 13 | 13 → 7 |

The bass now sings G2 in both old bars 142 and 144. In old bars 146–147, the combined soprano and alto onset count drops from 28 to 17. The harmony moves through E♭/G and Asus4 into C♯m in the next section; old bar 149 is G♯m. The upper voices still cross in new bars 141 and 145. The combined soprano and alto onset count drops from eight to four in old bar 191 and from twelve to six in old bar 195. The holds are restored to 4.29 seconds and 6.02 seconds, respectively. Coverage of onsets in the original recording has dropped in both the intro and the coda; these phrases still need a listening check to determine which notes carry the melody. [Compare old bars 140–147][clip140] · [Compare old bars 189–195][clip189]

### Flute, Lead Vocal, and Harmony

The system identified a second flute passage in the same recording, at approximately 2:45–3:18. The whistle part in old bars 115–139 goes from zero onsets to 52. Matching its pitch classes in sequence against the 56 notes in the manual whistle transcription yields 33 matches, with 23 unmatched notes in the manual transcription and 19 in this version. This comparison ignores octave differences and millisecond-scale timing offsets. In old bars 125–127, the alto drops from nine onsets to two, while five whistle notes span the passage. Old bars 131–135 contain both 13 lead vocal onsets and 5 whistle onsets. [Compare old bars 115–130][clip115] · [Compare old bars 131–139][clip131]

| Independent excerpts aligned to the original recording, 95-millisecond tolerance | Correct onset and pitch, old → new | Onset-only hits | Missed notes | Extra notes |
| --- | ---: | ---: | ---: | ---: |
| Lead vocal, 120 notes | 94 → 93 | 103 → 103 | 26 → 27 | 30 → 31 |
| First whistle passage, 25 notes | 20 → 20 | 20 → 20 | 5 → 5 | 4 → 4 |

Among the aligned lead vocal onsets, the number of incorrect pitches rises from 9 to 10. In bar 101, the alto still sings F♯4 when the written harmony reaches Dm, but on that beat both the guitar and backing tracks provide stronger evidence for F4 in that register. Throughout old bar 139 (new bar 138), the bass G♭2 clashes with the lead vocal G4. After the score was frozen, a retrospective check using the newly added general-purpose test found zero issues in either the first or the alternate draft, but six in the rehearsal draft that the model had rewritten phrase by phrase. Both issues described above remained in the delivered score. Reapplying the new final-review rules for selecting excerpts places all six issues within the five phrases prioritized for rechecking. Open “Pitches to review by ear” on the comparison page to play each one. [Diagnostics by draft and excerpt selection](../../work/evaluation/vocal-gestures/pitch-conflicts.json) · [Audio comparison with six flagged passages][player]

Measure 18 still ends with Gm, measure 25 still has an extra Csus2 before C, and D♭–E♭7 still appears in measure 33. A♭ now spans all of measure 34. Across the piece, the total time that close dissonant intervals sound has increased from 20.50 to 25.16 seconds. [Alignment assessment against the original recording](../../work/evaluation/vocal-gestures/score-and-notation.json)

## System and run log

- The analysis tool uses pitch, note onsets, register, and the degree of synchronization between upper and lower voices to distinguish rolled piano chords from melodic arpeggios. The shared compiler can reduce rolled chords to block chords, retain subdivisions that serve a melodic function, and tie common tones across barlines. It checks separately for genuine syllable repetitions, tempo changes supported by the drumbeat, and flute playing beneath the vocals. The tests cover transposition, tempo changes, compound meter, and simultaneous vocals and flute. [Compiler](../vibacappella/vocal_gestures.py) · [Regression tests](../tests/test_vocal_gestures.py)
- Astra reviewed 38 arranged phrases individually in 19 batches. For each phrase, it could retranscribe a passage, recheck pitches, and inspect each part's notation and measurements from its actual rehearsal audio before choosing an alternative vocal arrangement or rewriting the phrase. In a final check of five passages, it chose to replace the phrase starting at measure 182 in the new score and logged the spots that remained uncertain. The source and rendered audio were analyzed locally; the model read the measurements. In subsequent runs, both the phrase-by-phrase review and the post-revision review will also show semitone clashes and corroborating evidence from voices in the same register. [Actual phrase-by-phrase decisions][readback] · [Post-revision review log][gestures] · [Shared workflow](RECORDING_REDUCTION.md)
- This run reused only the waveforms separated from the original FLAC by BS-RoFormer and six-stem Demucs. Measure boundaries, keys, sections, notes, and part assignments were all generated afresh. The model was Prime's `openai/gpt-6.2-astra`. Resuming the run partway through repeated some transcription requests, bringing the total to 171 requests. The 170 usage receipts accounted for 782,177 tokens and $7.2350; one request had no usage receipt. [Run records][generation]
- Both the old and new versions can be regenerated from their respective frozen evidence and arrangement decisions, reproducing their original score fingerprints. The MusicXML and MIDI for the new full score and individual parts were checked note by note. A sample-by-sample comparison of the released rehearsal mix with the render used for the model's final review found a maximum difference of 0.0000304. The full score and parts were rendered and visually checked page by page. All seven solo tracks, all seven part-emphasis tracks, the mix without lead vocals, and the full mix are playable. Some closely spaced chord symbols still pile up on the page. [Export verification][render] · [File manifest][manifest]

[mix]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/audio/Full_Mix.mp3
[pdf]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/scores/Full_Score.pdf
[xml]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/scores/Full_Score.musicxml
[parts]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/scores/
[player]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/review.html
[readback]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/phrase-readback.json
[gestures]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/gesture-review.json
[generation]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/generation.json
[render]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/render_validation.json
[manifest]: ../runs/vocal-gesture-eykm/exports/revision-00001-render-003/manifest.json
[clip1]: ../../work/evaluation/vocal-gestures/old-bars-001-010.mp3
[clip24]: ../../work/evaluation/vocal-gestures/old-bars-024-037.mp3
[clip94]: ../../work/evaluation/vocal-gestures/old-bars-094-101.mp3
[clip115]: ../../work/evaluation/vocal-gestures/old-bars-115-130.mp3
[clip131]: ../../work/evaluation/vocal-gestures/old-bars-131-139.mp3
[clip140]: ../../work/evaluation/vocal-gestures/old-bars-140-147.mp3
[clip189]: ../../work/evaluation/vocal-gestures/old-bars-189-195.mp3
