# Everytime You Kissed Me: Intro and Full-Score Harmony Review

All seven vocal parts were regenerated from the original FLAC across 194 measures. The soprano sings G4–C5 as a pickup; the other singers enter in the next measure. The first ten measures contain 24 melodic onsets traceable to the recording: 21 in the soprano and 3 in the mezzo-soprano. The previous draft had 0. In measure 2, the soprano sings E♭5–C5–E♭5 while each of the three lower voices sustains a single note for three beats. Across eight excerpts, you can switch between the original recording, the previous draft, the new draft, and the hand-arranged score at the same musical position. [Listen to the intro](../runs/rolled-phrases-eykm/evaluation/%E5%89%8D%E5%A5%8F.mp3) · [Compare eight synchronized excerpts](../runs/rolled-phrases-eykm/evaluation/listening.html) · [MuseScore full score](../runs/rolled-phrases-eykm/exports/revision-00001-render-002/scores/Full_Score.mscz)

## Key Moments in the Full Score

| Measures in the new version | Vocal writing and evidence from the recording |
| --- | --- |
| 1–7 | Measures 2, 3, and 5 land on Cm, Gm, and E♭, respectively. An intermediate draft changed these to A♭, E♭, and A♭, but the common tones in the upper voices were not enough to establish the new roots. The final draft keeps the roots from the first transcription of the recording, while still allowing B♭ to become B♭7 on beat two of measure 7. |
| 8–10 | In measure 8, the mezzo-soprano sings A♭4 first, and the soprano enters on C5 in the second half of beat two. Measure 9 stretches to about 5.4 seconds in the original recording. Neither chord-recognition method returned a label, but G, B, and D are audible in the accompaniment stem. The four voices come together on a G major chord on beat one, then stagger their releases. In measure 10, the soprano sings G4–B4–D5, one note per beat. |
| 75–76, 137–140 | At 75→76, the soprano descends a perfect fourth from G4 to D4. The bass holds G2 through measures 137–139, providing a G root beneath the upper-voice G sustained into measure 138. Measure 140 begins on Dm and moves to B♭ on beat two. |
| 146–147 | Measure 146 firmly establishes F major. As the music moves into C♯ minor, the mezzo-soprano rises from C4 to C♯4 and the tenor descends from A3 to G♯3. The backing voices establish the root and fifth before the lead supplies the minor third, E4, on beat three. |
| 190, 194 | The bass sings A2–C♯3 in measure 190; the two readings of the recording disagree on the second half of the measure. In measure 194, all four voices enter together on an F♯ major triad, sustain it for the full three beats, and release together. |

Measure numbers follow the system's full score, and all pitches are given at concert pitch. The measure-by-measure data identify note onsets, sustained notes, vocal roles, and recording sources. [Note-by-note log of the intro, modulation, and ending](../runs/rolled-phrases-eykm/evaluation/intro-and-harmony.json)

## Note-by-Note Comparison

The MIDI from the hand-arranged score was mapped to both versions using the same recording-alignment curve. In the table below, a full match requires identical pitches and onsets no more than 95 milliseconds apart. Each note can be matched only once. A note with a matching onset but the wrong pitch counts as both one missing note and one extra note. The intro comparison pairs the soprano lines from the two scores, so the way the human arranger distributed the material among the voices also affects this metric.

| Excerpt and version | Reference notes | Notated onsets | Matches by onset alone | Matches by both pitch and onset | Missed notes | Extra notes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1–10 soprano, previous draft | 27 | 9 | 6 | 0 | 27 | 9 |
| 1–10 soprano, final draft | 27 | 21 | 16 | 15 | 12 | 6 |
| 113–136 flute, previous draft | 66 | 57 | 36 | 17 | 49 | 40 |
| 113–136 flute, final draft | 66 | 58 | 36 | 18 | 48 | 40 |
| Held-out lead vocal excerpt, previous draft | 120 | 123 | 103 | 93 | 27 | 30 |
| Held-out lead vocal excerpt, final draft | 120 | 124 | 103 | 93 | 27 | 31 |

For the 15 notes in the intro that matched in both pitch and onset, the median onset deviation was 44 milliseconds. The flute comparison includes ornaments from the manually prepared score; many short notes and onset timings still need review. [Note-by-note flute comparison](../runs/rolled-phrases-eykm/evaluation/wind-contour.pdf) · [Independent test excerpt](../runs/rolled-phrases-eykm/evaluation/comparison.json)

## Harmony and Voice Leading

Of the 580 beats in the piece, the two chord recognizers, one analyzing the original mix and the other the accompaniment stem, agreed on both root and quality for major or minor triads on 450 beats. The final draft matched both on 437 beats and retained open harmonies with the same root on the remaining 13. On 45 of those same 450 beats, the previous draft differed in root or quality. This check used evidence that was also available during arranging. The other 130 beats still need to be assessed using the original recording, the score, and critical listening.

The backing vocals triggered neither the “extra onset in block chords” warning nor the “three onsets in rapid succession” warning anywhere in the piece. On beat one of bar 131, the lead sustains D5 over E♭3 in the bass, retaining the major-seventh color. The soprano in bar 158 and the bass in bar 161 each leap a sixth. On beat two of bar 189, the soprano's D4 briefly falls below the alto's F♯4. [All score checks](../runs/rolled-phrases-eykm/validation.json)

## Shared System and Reproducibility

- When an independent line sits above a roll, choose a principal note, a passing tone, or a sustained inner-voice note supported by the recording. The singer taking that line can start with a rest or release a note early; automatic harmonization assigns sustained notes to the remaining singers. A change of root must be supported by the chord interpretation, the actual bass note, or enough material in the upper voices to spell a different chord. [Interpreting rolls](../vibacappella/rolled_harmony.py) · [Realizing the vocal parts](../vibacappella/vocal_score.py)
- Rewrites of modulations and phrase transitions take the verified sustained bass and its accompanying inner voices into account. Breaths and dynamic changes are allowed, but rewrites that would erase a measured sustained note or mask its harmony are blocked. All 40 structural points were notated and independently read back from the score; at 17 of them, the system identified a change of key. [Section arranging and verification record](../runs/rolled-phrases-eykm/exports/revision-00001-render-002/passage-writing.json)
- This run reused the verified full-length waveforms for the vocals, accompaniment, and flute, all separated from the same recording. All seven vocal parts were generated from fresh measurements of the beat, pitches, and part material in the original recording. The old score and the manually prepared score were used only for comparison after the new score was frozen. An intermediate draft was also saved separately. The earlier versions of EYKM and HFIG both passed a full-score replay of the original decisions. [Generation sources](../runs/rolled-phrases-eykm/generation.json) · [Intermediate draft](../runs/rolled-phrases-first-eykm/evaluation/intro-and-harmony.json)
- All 1,820 note onsets in MuseScore's native playback matched the frozen score. The 24-page full score and 111 exported files were verified. All 208 tests passed, including musical test cases in different keys, tempos, and meters. The 239 Astra requests in this run yielded 237 billing receipts totaling 15.35 US dollars; two requests had no receipt stating an amount. [Native playback and billing reconciliation](../runs/rolled-phrases-eykm/evaluation/release.json)
