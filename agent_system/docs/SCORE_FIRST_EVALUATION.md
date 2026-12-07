# Everytime You Kissed Me: A Seven-Part Rearrangement

This version spans 194 measures and 26 pages. The editable full score is a MuseScore file, and the full-length preview is native playback of that same file. The rehearsal pack also includes seven individual parts, one practice track highlighting each part, and four listening comparisons that can be opened offline. [MuseScore full score][native] · [Full score PDF][pdf] · [Full-length preview][mp3] · [Four listening comparisons][listen] · [Rehearsal pack][bundle]

## Four Passages to Compare by Ear

| Time in the original recording | Notation in the score |
| --- | --- |
| 0:07–0:20 | All seven parts move into free tempo together at measure 6 and return to the original tempo together at measure 11. All follow the same conducting beat. The introduction still notates a steep tempo change from 137 to 33 beats per minute. |
| 1:45–1:57 | The tenor takes up the piano phrase in measure 73, and the alto takes it over in measure 78. The arrangement has six such answering phrases drawn from lines heard behind the lead vocal or the whistling. |
| 2:50–2:58 | In measure 119 of the hand-arranged score, C6, B5, and G5 form a triplet on a single beat. The new version has two E5s, and the G5 arrives later. Listen again for both the melody and the rhythm here. |
| 3:30–3:40 | The music modulates to C-sharp minor at about 3:33. In the new version, the alto moves from F♯4 to E4 and the bass from A2 to C♯3. In the hand-arranged score, the bass descends a semitone from D3 to C♯3, and the tenor likewise descends from D to C♯. |

The listening comparison page lets you switch among the original recording, the pre-rearrangement version, the second draft, and the hand-arranged score. The excerpts from the two system-generated versions use the same samples and gain settings. The hand-arranged score was played back directly in MuseScore, then roughly aligned using the harmonic changes in the original recording. The melody or bass note onsets were checked separately in each of the four passages. [Four listening comparisons][listen]

## Musical Material and Texture

| Metric for the full arrangement | Before rearrangement | First draft | Second draft | Hand-arranged score |
| --- | ---: | ---: | ---: | ---: |
| Full measures of rest in the soprano part | 5 | 75 | 12 | 6 |
| Full-bar rests in the alto part | 2 | 80 | 3 | 8 |
| Full-bar rests in the tenor part | 58 | 20 | 24 | 4 |
| Full-bar rests in the bass part | 0 | 0 | 0 | 4 |
| Simultaneous onsets in all four backing parts | 67 | 25 | 100 | 176 |

The three system-generated scores have 194 bars each; the human-written score file has 195. Onsets in the table are counted by beat position in each score, excluding tied continuations. The longest unbroken tenor rest was 17 bars in the old version, down to 9 bars in the second draft; the longest in the human-written score was 1 bar.[Per-part statistics][metrics]

In passages where the piano is exposed, the old version identified 192 candidate onsets, of which 138 made it into the full score. The second draft identified 189, of which 158 can be traced in the score: 100 in the top line, 52 in the inner parts, and 6 in the bass. The backing parts contain a total of 29 separately articulated sixteenth notes, compared with 3 in the old version. Counting the lead vocal, whistle, and four backing parts, the time during which at least two parts sound the same pitch rose from 25.3 seconds to 44.2 seconds. Diction on the short notes and overlaps at the unison still need to be assessed in rehearsal.[Source material, interval, and rhythm statistics][metrics]

## Transcription check

The comparison uses the same set of recording excerpts held out in advance, with an onset tolerance of 95 milliseconds. Missed and extra notes in the table are counted using a match criterion that requires both pitch and onset to agree, so a note sung at the wrong pitch can count as both a missed note and an extra note. The four backing parts were arranged creatively, so only their notated texture is compared.[Detailed results for the same time windows][metrics]

| Part and version | Reference notes | Onset matches | Pitch and onset matches | Missed notes | Extra notes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Lead vocal, before rearrangement | 120 | 103 | 93 | 27 | 31 |
| Lead vocal, second draft | 120 | 103 | 94 | 26 | 30 |
| Whistle, before rearrangement | 25 | 20 | 20 | 5 | 4 |
| Whistle, second draft | 25 | 20 | 20 | 5 | 4 |

The whistle part in the hand-written score has ten additional grace notes and one triplet, all omitted from the second draft. Key signatures are still marked relatively often throughout the piece: counting the opening signature, the new version has 17 markings and the hand-written score has 10. [Hand-written and system-generated scores compared][metrics]

## Generation and Playback

For each draft, the system reanalyzed the same original FLAC file and reused the vocal and instrumental waveforms already separated from that recording. It generated the beats, note candidates, harmony, and all seven parts of the piece anew for each draft. The old version and the uploaded hand-written score were used only for evaluation, after each draft was finalized. The first draft used GLM-5.4 and Astra; the Prime receipt showed $4.95292114. The second draft used Astra, with 79 requests totaling $3.94283724. [First draft generation log][firstgen] · [Second draft generation log][gen]

MuseScore reopened the native full score and exported a MIDI file and a full-length MP3. Across all seven parts, each of the 2,056 note onsets matched the notated pitch and beat position. The native tempo map differed from the tempo map used for notation by at most 0.00011 seconds at the verification points. In the playback demo, piano represents the lead vocal and four backing vocal parts, flute represents the whistle, and a drum kit represents the vocal percussion (VP). [Native playback verification][proof] · [Part-by-part rehearsal page][practice]

[native]: ../runs/score-first-ensemble-eykm/exports/revision-00001/scores/Full_Score.mscz
[pdf]: ../runs/score-first-ensemble-eykm/exports/revision-00001/scores/Full_Score.pdf
[mp3]: ../runs/score-first-ensemble-eykm/exports/revision-00001/audio/MuseScore.mp3
[listen]: ../runs/score-first-ensemble-eykm/evaluation/listening.html
[bundle]: ../runs/score-first-ensemble-eykm/evaluation/Everytime-You-Kissed-Me-rehearsal.zip
[metrics]: ../runs/score-first-ensemble-eykm/evaluation/comparison.json
[gen]: ../runs/score-first-ensemble-eykm/generation.json
[firstgen]: ../runs/score-first-eykm/generation.json
[proof]: ../runs/score-first-ensemble-eykm/exports/revision-00001/native-performance.json
[practice]: ../runs/score-first-ensemble-eykm/exports/revision-00001/review.html
