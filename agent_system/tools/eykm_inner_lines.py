"""Second full phrase arrangement of Everytime You Kissed Me. All revisions run locally."""
import argparse
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import sys

SYSTEM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SYSTEM))
from eykm_full_phrases import OUTPUT as PARENT_OUTPUT, RUN as PARENT_RUN, export, listening_page
from vibacappella.arrange import replace_events, source_spans
from vibacappella.music import GRID, PARTS, TPQ, note, tick_to_seconds
from vibacappella.storage import Store, digest, read_json, write_json
from vibacappella.texture import add_inner_line, inspect_texture
from vibacappella.validate import validate

RUN = SYSTEM / "runs/eykm-inner-lines-02"
OUTPUT = SYSTEM.parent / "outputs/EYKM_Phrase_Arrangement_v2"
EIGHTH = TPQ // 2
PARENT_DIGEST = "bad15d361ccd52acb840445c17c8be48c2820a22ec2e741430e5dfa622e7d629"

# Bar, starting eighth (zero-based), singer, vowel, velocity, (concert pitch, eighths), intention.
LINES = [
    (14, 4, "Alto", "oo", 55, [(67, 8), (63, 2)], "Hold G across the G-minor bar, then descend to E-flat under the next lyric."),
    (22, 2, "Alto", "oo", 53, [(65, 2)], "Pick up F from the bass on beat two and release before the lead reaches it."),
    (23, 1, "Alto", "oo", 55, [(67, 3), (62, 2)], "Answer the F with a delayed G and settle to D before the suspended cadence."),
    (31, 4, "Tenor", "oo", 59, [(55, 2), (56, 2)], "Walk from G to A-flat in fifths above the bass at the D-flat arrival."),
    (38, 0, "Tenor", "oo", 60, [(56, 2)], "Enter on the fifth of D-flat under the first half of the soprano phrase."),
    (38, 3, "Tenor", "oo", 62, [(58, 2)], "Lift to B-flat after an eighth rest, ahead of the C-minor arrival."),
    (39, 0, "Tenor", "oo", 61, [(60, 4)], "Let the tenor complete A-flat, B-flat, C and breathe before the suspension."),
    (42, 1, "Tenor", "oo", 56, [(60, 2)], "Give the second suspended cadence a short fifth after the alto releases."),
    (49, 2, "Alto", "oo", 53, [(67, 4), (68, 3)], "Leave the third to the whistle, move to the fifth and lean up a semitone into D-flat."),
    (65, 3, "Alto", "oo", 54, [(69, 3), (65, 2)], "A late A falls to F while the bass rises into B-flat."),
    (69, 0, "Soprano", "oo", 54, [(76, 4)], "Let the upper F lean into E over A minor and release as the tenor takes E below."),
    (78, 0, "Alto", "ah", 59, [(63, 2), (58, 3)], "Hold E-flat, then drop a fourth beneath the soprano figure."),
    (79, 2, "Alto", "oo", 58, [(65, 3)], "Pick up F after the lead leaves it and carry over its release."),
    (85, 4, "Alto", "ah", 58, [(57, 2), (58, 2)], "Answer the previous chorus figure a semitone higher at the E-flat arrival."),
    (98, 2, "Alto", "ah", 60, [(62, 2), (67, 2)], "Under the first wordless call, move from D to G as the soprano opens upward."),
    (104, 0, "Soprano", "oo", 53, [(74, 2)], "Take the third of B-flat for one beat before the tenor takes D."),
    (105, 1, "Soprano", "oo", 53, [(70, 2)], "Answer on the augmented fifth above D while the tenor passes through C."),
    (106, 2, "Tenor", "ah", 57, [(62, 2), (58, 2)], "Answer the returning soprano call in the lower register, this time going down to B-flat."),
    (119, 3, "Tenor", "oo", 52, [(57, 3)], "Place the fifth below the upper vowel and lead into the following B."),
    (135, 3, "Soprano", "oo", 54, [(65, 3), (62, 3)], "Carry F down to D underneath the long lead G at the bridge cadence."),
    (143, 3, "Tenor", "oo", 56, [(62, 3), (58, 3), (60, 2)], "Descend D to B-flat, then turn up to C below the instrumental transition."),
    (149, 1, "Alto", "oo", 52, [(64, 3)], "Support the held B with a late E, then clear the pickup."),
    (151, 1, "Alto", "oo", 55, [(56, 2), (59, 2)], "Lift the inner voice from G-sharp to B and release before the lead takes B."),
    (152, 0, "Alto", "oo", 54, [(57, 2)], "Resolve the preceding B down to A and give the rest of the bar to the lyric."),
    (158, 2, "Alto", "oo", 54, [(66, 2)], "Recall the first verse handoff a semitone higher, after the bass establishes F-sharp."),
    (159, 1, "Alto", "oo", 56, [(68, 3), (63, 2)], "Complete the returning verse idea on G-sharp and D-sharp."),
    (166, 4, "Alto", "ah", 64, [(59, 6), (56, 2), (57, 6), (56, 2)], "Keep B across the E7 entrance, then sing G-sharp, A, G-sharp before the cadence."),
    (174, 3, "Alto", "ah", 64, [(63, 7), (56, 2)], "Take D-sharp as the lead leaves it, then open downward while the lead returns."),
    (176, 4, "Alto", "oo", 59, [(61, 4)], "Enter on C-sharp under the upper third and sustain into the suspension."),
    (179, 2, "Soprano", "oo", 55, [(71, 4), (73, 2), (68, 3)], "Answer the held final refrain with B, C-sharp, G-sharp, then leave room for the tag."),
    (183, 2, "Alto", "oo", 52, [(61, 2), (64, 1)], "Give the long final word a small sixth-chord answer, C-sharp up to E."),
]


def reshape_pad(score, part, bar, spec, reason):
    """Re-score one existing editorial pad. Offsets and lengths in sixteenth-note grid units."""
    row = [e for e in score["score"][part][bar-1] if e["pitch"] is not None]
    if len(row) != 1 or row[0]["role"] != "harmonic_support" or row[0]["source_ids"]:
        raise ValueError(f"Expected an editorial pad in {part}, bar {bar}")
    old = row[0]
    events = []
    for onset, length, pitch in spec:
        e = dict(old, offset=onset*TPQ//4, duration=length*TPQ//4, pitch=pitch)
        e.pop("tie_start", None)
        e.pop("tie_stop", None)
        if events:
            e["syllable"] = ""
        events.append(e)
    replace_events(score, part, bar, events, reason)


def join_vowel(score, part, bar, cell):
    """Retain both segments' evidence and suppress only a contiguous, wordless reattack."""
    t = score["bars"][bar-1]["start_tick"] + cell*TPQ//4
    segments = [(m["start_tick"]+e["offset"], e) for m, row in zip(score["bars"], score["score"][part])
                for e in row if e["pitch"] is not None]
    i = next(i for i, (a, _) in enumerate(segments) if a == t)
    a, left = segments[i-1]
    _, right = segments[i]
    if (a+left["duration"] != t or left["pitch"] != right["pitch"] or
            left["syllable"] not in ("", "oo") or right["syllable"] not in ("", "oo") or
            left.get("tie_start") or right.get("tie_stop")):
        raise ValueError(f"Expected adjacent vowel articulations at {part}, bar {bar}, cell {cell}")
    left["tie_start"] = right["tie_stop"] = True
    right["syllable"] = ""
    score["decisions"].append(dict(tool="tie_vowel", part=part, bar=bar, offset=cell*TPQ//4,
                                   reason="Carry the wordless vowel through the repeated pitch."))


def bass_handoff(score, sources, bar, cell, pickup_ids, reason):
    """Let a choir singer take the pedal, or connect short detections into one bass pickup."""
    base = score["bars"][bar-1]["start_tick"]
    events = [dict(e) for e in score["score"]["Bass"][bar-1] if e["pitch"] is not None]
    anchor = events[-1]
    cut = cell*GRID
    end = anchor["offset"] + anchor["duration"]
    if not anchor["offset"] < cut < end:
        raise ValueError(f"No held bass note at the handoff in bar {bar}")
    if anchor.pop("tie_start", False):
        following = [dict(e) for e in score["score"]["Bass"][bar] if e["pitch"] is not None]
        if following[0]["offset"] or not following[0].pop("tie_stop", False):
            raise ValueError(f"Expected a continued bass note after bar {bar}")
        replace_events(score, "Bass", bar+1, following, "Re-enter on the inversion after the bass pickup.")
    anchor["duration"] = cut-anchor["offset"]
    if pickup_ids:
        group = [sources[key] for key in pickup_ids]
        if (group[0][0] != base+cut or group[-1][1] > base+end or
                any(a[1] != b[0] for a, b in zip(group,group[1:])) or
                len({n["pitch"] for _, _, n in group}) != 1):
            raise ValueError(f"Bass detections disagree with the written pickup in bar {bar}")
        events.append(note(group[0][2]["pitch"], cut, group[-1][1]-base-cut, "bass", pickup_ids,
                           anchor["velocity"]-4, "dm", min(n["confidence"] for _,_,n in group)))
    replace_events(score, "Bass", bar, events, reason)


def arrange(store):
    parent = read_json(PARENT_RUN/"score.json")
    if digest(parent) != PARENT_DIGEST or digest(read_json(PARENT_OUTPUT/"score.json")) != PARENT_DIGEST:
        raise ValueError("The session edits refer to a different parent score")
    evidence = read_json(PARENT_RUN/"evidence.json")
    score = deepcopy(parent)
    score["revision"] += 1
    score["title"] = "Everytime You Kissed Me | Inner voices"
    start_decisions = len(score["decisions"])
    pads = [
        ("Tenor",47,[(3,7,60)],"Delay the tenor third under the whistle, keeping the A-flat major seventh audible."),
        ("Alto",49,[(0,4,63)],"Hand the minor third to the whistle on beat two and free the alto for its upward answer."),
        ("Tenor",53,[],"Let the whistle carry E-flat; the alto supplies the choral third in the final beat."),
        ("Tenor",55,[(0,4,60)],"Release C as the whistle takes over the long note."),
        ("Soprano",71,[(0,4,77),(4,6,81)],"Approach the upper A from F after the start of the lead vowel."),
        ("Tenor",77,[(0,4,53),(4,5,57)],"Leave F when the lead arrives, and release A as the soprano picks it up."),
        ("Soprano",82,[(0,8,70),(8,4,74)],"Hold B-flat under the lead D and lift to the third as the lead turns to E-flat."),
        ("Tenor",174,[(0,8,54)],"Let the lead take the seventh across the barline."),
        ("Tenor",175,[(4,8,54)],"Return to the seventh on beat two, after the lead has moved away."),
        ("Soprano",176,[(0,8,73),(8,4,77)],"Open on C-sharp, then give the upper voice the third as the melody leaves it."),
    ]
    for part, bar, spec, reason in pads:
        reshape_pad(score, part, bar, spec, reason)
    bass_sources = {n["id"]:(a,b,n) for a,b,n in source_spans(evidence) if n["source"]=="bass"}
    for bar, cell, pickup, reason in [
            (15,8,[],"Hold the G inversion into the second harmony, then hand G to the alto."),
            (22,6,[],"Let the delayed alto F carry the root while the bass breathes."),
            (39,4,[],"State low C on the downbeat; give the remainder of the arrival to the tenor."),
            (78,9,["bass:raw:470","bass:raw:469","bass:raw:468"],"Gather the detected low Fs into one pickup to B-flat."),
            (117,6,["bass:raw:243","bass:raw:242"],"Sing the recorded F-sharp pickup once and leave a breath for A minor."),
            (143,6,[],"Hand the low D to the tenor at the start of its transition phrase."),
            (158,6,[],"Mirror the first verse handoff from bass to alto on F-sharp."),
            (179,8,[],"Release the low B underneath the soprano response on the held final refrain.")]:
        bass_handoff(score,bass_sources,bar,cell,pickup,reason)
    for part, bar, cell in [("Alto",101,0),("Soprano",115,0),("Alto",116,0),("Soprano",119,8),
                            ("Soprano",129,0),("Alto",137,0)]:
        join_vowel(score, part, bar, cell)
    for bar, eighth, part, vowel, velocity, pitches, reason in LINES:
        notes = [dict(pitch=p, duration=n*EIGHTH) for p, n in pitches]
        add_inner_line(score, part, bar, eighth*EIGHTH, notes, reason, velocity, vowel)
    score["review_notes"].append(dict(role="arranger", bars=[1,len(score["bars"])],
        note="Local second pass on the Prime-planned arrangement. The new SAT lines are editorial. "
             "The vocalise has two different lower responses; the final chorus gains a long alto line."))
    if any(score["score"][p] != parent["score"][p] for p in ("Lead","VP","Whistle")) or any(
            score["score"][p][88:96] != parent["score"][p][88:96] for p in PARTS):
        raise ValueError("A protected voice or the approved pilot changed")
    report = validate(score, evidence)
    if report["errors"] or report["warnings"]:
        raise ValueError(dict(errors=report["errors"], warnings=report["warnings"]))
    section_list = read_json(PARENT_RUN/"sections.json")
    edits = score["decisions"][start_decisions:]
    for section in section_list:
        section["revision_edits"] = [e for e in edits if section["start"] <= e["bar"] <= section["end"]]
    config = read_json(PARENT_RUN/"config.json")
    config["arrangement"]["title"] = score["title"]
    audit = dict(parent_digest=PARENT_DIGEST, edits=edits, model_calls=0)
    for label, version in [("previous",parent),("revised",score)]:
        clip = inspect_texture(version,1,len(version["bars"]),limit=1)
        audit[label] = {k:clip[k] for k in ("seconds_by_active_upper_voices","doubling_seconds")}
    for name, data in [("config",config),("score",score),("validation",report),("evidence",evidence),
                       ("voicing_review",audit),("sections",section_list)]:
        store.write(name+".json", data)
    for name in ("section_plan.json","source_alignment.json"):
        shutil.copyfile(PARENT_RUN/name, store.path(name))
    print("Revised score", report["score_digest"], report["texture"], flush=True)


def comparison(dest, exported, previous, score, config):
    old = dest/"comparison"
    shutil.copyfile(previous/"audio/SATB.mp3",old/"previous_SATB.mp3")
    # Restore a common mix gain before sequencing the two takes. Both are on the recording timeline.
    old_gain = read_json(previous/"audio_render.json")["metrics"]["Full_Mix"]["gain"]
    new_gain = read_json(exported/"audio_render.json")["metrics"]["Full_Mix"]["gain"]
    gain = min(old_gain, new_gain)
    first, stop = [tick_to_seconds(score,score["bars"][n-1]["start_tick"])-tick_to_seconds(score,0)
                   for n in (166,178)]
    duration = stop-first
    filters = []
    for i, scale in enumerate((old_gain, new_gain)):
        filters.append(f"[{i}:a]atrim=start={first:.9f}:end={stop:.9f},asetpts=PTS-STARTPTS,"
                       f"volume={gain/scale:.9f},afade=in:d=0.02,afade=out:st={duration-.09:.9f}:d=0.09[t{i}]")
    filters.extend(["anullsrc=r=44100:cl=stereo,atrim=duration=0.8[gap]",
                    "[t0][gap][t1]concat=n=3:v=0:a=1[out]"])
    subprocess.run([config["render"]["ffmpeg"],"-nostdin","-v","error","-i",str(old/"previous.mp3"),
                    "-i",str(exported/"audio/Full_Mix.wav"),"-filter_complex",";".join(filters),"-map","[out]",
                    "-c:a","libmp3lame","-b:a","192k",str(old/"Bars_166-177_AB.mp3")], check=True)
    listening_page(dest,read_json(dest/"sections.json"),score,previous_label="上一版乐句编曲",
                   extra_cues=[(38,"第 38 小节 · 男高音上行"),(78,"第 78 小节 · 低音上拍"),
                               (166,"第 166 小节 · 女低音副歌线"),(174,"第 174 小节 · 属七和弦")], section_audio=True)
    write_json(old/"excerpt.json", dict(bars=[166,177], old_then_new=True, excerpt_seconds=duration,
                                        gap_seconds=.8, shared_mix_gain=gain))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["arrange","export"])
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    store = Store(args.run)
    with store.lock():
        if args.stage == "arrange":
            arrange(store)
        else:
            export(store,args.output.resolve(),PARENT_OUTPUT,comparison)
