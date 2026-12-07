# Comparing arrangements of two original recordings

This rework made two verifiable improvements. Each phrase now has at least two written-out settings that can be auditioned against the same passage in the original recording. Both songs have fewer instances of late breaths and fewer unison overlaps between parts. Improvements to the lead vocal transcription were limited, and new issues have emerged with the workload across parts. Both full scores are rehearsal drafts pending review by human listeners.

## Original recordings and comparison method

For “Everytime You Kissed Me,” BS-RoFormer and Demucs were rerun on the full FLAC file. For “How Far I’ll Go,” Demucs was rerun on the full FLAC file in its default six-stem configuration. In this round, the experimental versions were frozen before the artist scores and the previously held-out recording windows were opened for evaluation. For the final versions, both FLAC files were read in again. The stem waveforms computed in this round were reused, but beats, notes, harmony, and phrasing were estimated from scratch before all seven parts were written. The experimental and final versions matched item for item on the original recordings, stem fingerprints, and all music analysis tables. In both runs, measure and section boundaries were determined from the recordings.

The comparison used `eykm-astra-composer-01` and `how-far-ill-go-composer-01`, saved in the original workspace. Those earlier versions used the stems available at the time. For this generation run, the lists of earlier scores and reference scores to read were both empty. Only the evaluation command takes the artist scores and alignment annotations as inputs. On entry, it verifies the fingerprints of the audio, the frozen full scores, and the whole-score validation records. [Evaluation method](../vibacappella/assessment.py) · [Alignment annotation format](DATA_FORMAT.md)

## How accurately were the lead vocal and whistle transcribed?

“Everytime You Kissed Me” has an artist reference score that can be aligned with the recording. The two held-out lead vocal excerpts span 190.43–201.86 seconds and 213.29–270.43 seconds in the original recording; the whistle excerpt spans 79–91 seconds. Pitch must match exactly, and the onset tolerance is 95 milliseconds. Each onset can be matched at most once. Missed and extra notes are counted using matches on both pitch and onset. Onset-only matches may include notes with the wrong pitch.

| Part and version | Reference onsets | Onsets in score | Pitch and onset matches | Matches when checking onset only | Missed notes | Extra notes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lead vocal, earlier Astra version | 120 | 126 | 92 | 102 | 28 | 34 |
| Lead vocal, experimental version | 120 | 125 | 89 | 99 | 31 | 36 |
| Lead vocal, final version | 120 | 125 | 92 | 102 | 28 | 33 |
| Whistle, same results for the earlier, experimental, and final versions | 25 | 23 | 20 | 20 | 5 | 3 |

When the two acoustic measurements agreed, the experimental version shifted the onset to an adjacent sixteenth-note position. Applying the old lead-melody notation method to the same new analysis immediately brought the match count back up from 89 to 92. The final version therefore leaves conflicts of this kind for review by ear. That left 15 identifiable onsets in “Everytime You Kissed Me” and 3 in “How Far I’ll Go.” The same rule was also tested through the entire foreground-part notation workflow on excerpts with different keys, tempos, meters, and rhythms. Since these reference excerpts informed the decision on the rule, it still needs separate validation on independent new recordings. [Experimental comparison](../../work/evaluation/eykm-foreground-control.json) · [Cross-material regression tests](../tests/test_reduction.py)

Following the printed order of the complete artist’s score, counting tied notes as single events and comparing sounding pitches, the mezzo-soprano solo has 324 onsets. The old version matched 282 in sequence; the final version matched 281. This count ignores durations and measures only pitch order. The old version, the final version, and the artist’s score for “Everytime You Kissed Me” all have 195 measures in 3/4 time. The whistle part has 120 onsets in the artist’s score and 52 in the final version; the excerpt result of 20/25 is not representative of the full whistle part either. For “How Far I’ll Go,” only the recording and the old version were available for comparison; there were no independent note-by-note annotations for this evaluation. [Lead vocal and whistle breakdown](../../work/evaluation/eykm-release.json)

## Voicing, breathing, and vocal workload

| Metric | Everytime old version | Everytime final version | How Far old version | How Far final version |
| --- | ---: | ---: | ---: | ---: |
| Measures / automatically segmented phrases | 195 / 35 | 195 / 36 | 56 / 10 | 56 / 11 |
| Warnings for excessive time between breaths | 13 | 2 | 7 | 3 |
| Time with at least two parts singing the same pitch (seconds) | 18.014 | 0.853 | 8.125 | 1.098 |
| Exposure time for minor seconds, major sevenths, or minor ninths (seconds) | 20.878 | 17.183 | 3.642 | 2.202 |
| Mean number of SATB parts sounding simultaneously | 2.909 | 2.868 | 2.397 | 2.701 |
| Vocal workload warnings | 4 | 6 | 2 | 5 |
| Theme onsets notated in the full score / theme onsets detected by that version | 74 / 91 | 79 / 79 | 0 / 3 | 5 / 5 |

The theme metric tests whether detected thematic material makes it into the score. Source separation and recognition determine the denominator, so the metric cannot show how much of the original theme went undetected. Across the two final versions, there were 47 phrases: 41 had three genuinely distinct voicing options, and 6 had two. The model’s choice of a different draft can also change the textural density across the piece, so the backing-vocal differences in the table reflect both automatic arranging and draft selection.

In “Everytime You Kissed Me,” one long phrase occurs in the lead and the other in the alto part. The vocal percussion part also has two warnings for rapid repetition. The soprano part has 456 note onsets in the artist's score and 74 in the final version. In “How Far I’ll Go,” the soprano onset count dropped from 26 in the old version to 6. There is no aesthetic target for note counts, but this distribution deserves a focused comparison during the listening review. The final versions of the two songs also have 154 and 51 chords awaiting confirmation, respectively. The three backing-vocal patterns, the sixteenth-note grid, and the lack of lyric alignment in the lead part still limit what the arrangements can express. [Everytime phrase-by-phrase playback](../runs/release-eykm/exports/revision-00001-render-002/review.html) · [How Far phrase-by-phrase playback](../runs/release-how-far/exports/revision-00001-render-002/review.html)

## Models and costs

The table below uses the amounts Prime actually returned and includes only model inference costs.

| Recording and version | Model | Requests | Tokens | USD |
| --- | --- | ---: | ---: | ---: |
| Everytime, old version | openai/gpt-6.2-astra | 40 | 512,463 | 3.71730516 |
| Everytime, experimental version | z-ai/glm-5.4 | 6 | 35,793 | 0.05207120 |
| Everytime, final version | z-ai/glm-5.4 | 6 | 36,226 | 0.04528616 |
| How Far, old version | openai/gpt-6.2-astra | 12 | 57,791 | 0.84491768 |
| How Far, experimental version | z-ai/glm-5.4 | 2 | 8,415 | 0.01410200 |
| How Far, final version | z-ai/glm-5.4 | 2 | 8,262 | 0.01345920 |

The two final versions cost a total of 0.05874536 USD. Including the two experimental versions, the total for this run was 0.12491856 USD. Playback, score layout, export, and reference score evaluation all ran locally. [Everytime billing and validation results](../../work/evaluation/eykm-release.json) · [How Far billing and validation results](../../work/evaluation/how-far-release.json)

## Playback and review

The phrase-by-phrase listening page lets you switch between the sparse arrangement, sustained harmony, call and response, and the local copy of the original recording. Selecting “Onset to verify” starts playback of the original recording near the disputed onset. Each of the two full scores has seven individual parts. The five pitched vocal parts use piano sounds, the whistle part uses a flute sound, and VP uses a drum kit. A separate comparison uses identical sounds and gain settings for the passage at 190.43–201.86 seconds in the original recording of Everytime You Kissed Me. It plays the old arrangement first, followed by the final version after a 0.8-second gap. [Old and new arrangements compared (about 24 seconds)](../../work/evaluation/eykm-release.mp3)

131 automated tests passed. File fingerprints were verified for 108 files in each of the two exports. All eight sets of MusicXML and MIDI files matched their respective frozen scores. The full scores and individual parts totaled 61 pages, all of which were rendered and checked. Testing in an actual browser confirmed that users could skip between phrases, switch to the original recording at the same playback position, replay a phrase, and jump to an onset marked for verification. It also confirmed that playback stopped at the end of each phrase.

| File identifier | Everytime You Kissed Me | How Far I’ll Go |
| --- | --- | --- |
| SHA-256 of the original FLAC file | `cd778800ffa27af355596d968563eba26520a95cd367935b2f0952778505b2db` | `db89cba907ac96e084e7fa2fbbbd0e34990745dc4b5e69c55cb865552283563e` |
| SHA-256 of the final full-score data | `b768e5f1a9fb920d9e6cbb29f626c24da446d4449d80731fecf41d8e05d70533` | `f3b73e271b935631d17b6a5c2b47f595377f0e4f411ccd80d5589bfe7fdcfa45` |

The run results, audio previews, artist scores, and original recordings for this page are stored locally. The branch contains the general-purpose code, test cases, verification methods, and summary results. [Generation and verification commands](RECORDING_REDUCTION.md)
