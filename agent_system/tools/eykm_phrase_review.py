"""Review sustained doublings, voice leading and breathing across EYKM's phrase windows."""
import numpy as np

from vibacappella.arrange import source_spans
from vibacappella.music import GRID, TPQ, fill_rests, note, singing_range, sound_events, tick_to_seconds
from vibacappella.figures import exposed_figures
from vibacappella.phrasing import CHOIR, PITCHED, UPPER

PILOT_START, PILOT_END = 88*3*TPQ, 96*3*TPQ


def gestures(score, part):
    groups = []
    for i, measure in enumerate(score["score"][part]):
        base = score["bars"][i]["start_tick"]
        for ev in measure:
            if ev["pitch"] is None:
                continue
            a, b = base+ev["offset"], base+ev["offset"]+ev["duration"]
            if ev.get("tie_stop") and groups and groups[-1][1] == a:
                groups[-1][1] = b
                groups[-1][2].append((i, ev))
            else:
                groups.append([a, b, [(i, ev)]])
    return groups


def grid(score):
    end = score["bars"][-1]["start_tick"] + score["bars"][-1]["duration_ticks"]
    cells = {p:np.full(end//GRID, -100, dtype=int) for p in PITCHED}
    for p, pitches in cells.items():
        for e in sound_events(score, p):
            pitches[e["start"]//GRID:e["end"]//GRID] = e["pitch"]
    return cells


def locked(a, b, segments, features):
    return (a < PILOT_END and b > PILOT_START or
            any(i in features for _, e in segments for i in e["source_ids"]))


def smooth_octaves(score, features):
    """Same pitch classes, including every inversion. Price motion across attacks as well as vertical spacing."""
    cells = grid(score)
    for iteration in range(8):
        changed = False
        order = ("Bass", "Tenor", "Alto", "Soprano") if iteration%2 == 0 else CHOIR
        for part in order:
            idx = CHOIR.index(part)
            groups = gestures(score, part)
            history = []
            previous, previous_end, previous_start = {}, 0, 0
            for a, b, segments in groups:
                highlight = all(score["phrase_plans"].get(str(i+1), {}).get("soprano_highlight") for i,_ in segments)
                lo, hi = singing_range(part,highlight)
                x, y = a//GRID, b//GRID
                original = segments[0][1]["pitch"]
                candidates = [original] if locked(a, b, segments, features) else range(lo+(original-lo)%12, hi+1, 12)
                target = 46 if part == "Bass" else (lo+hi)/2
                length = y-x
                rest = tick_to_seconds(score,a)-tick_to_seconds(score,previous_end)
                costs, parents = {}, {}
                for pitch in candidates:
                    unison = np.any([cells[p][x:y] == pitch for p in PITCHED if p != part], axis=0).sum()
                    crossing = sum(((cells[p][x:y] >= 0) & (cells[p][x:y] < pitch)).sum() for p in CHOIR[:idx])
                    crossing += sum((cells[p][x:y] > pitch).sum() for p in CHOIR[idx+1:])
                    local = 250*crossing + 100*unison + length*(.052*abs(pitch-target) + .012*abs(pitch-original))
                    if previous:
                        def move(old):
                            jump = abs(old-pitch)
                            weight = .15 if rest >= 2 else .7 if rest >= .5 else (1.8 if a-previous_start <= 2*GRID else 1)
                            return (previous[old] + weight*(.5*jump + 1.7*max(0,jump-5)**1.6 + 4*max(0,jump-10))
                                    + (45*max(0,jump-12) if rest < 2 else 0))
                        parent = min(previous, key=move)
                        parents[pitch] = parent
                        local += move(parent)
                    costs[pitch] = float(local)
                previous, previous_start, previous_end = costs, a, b
                history.append(parents)
            if not previous:
                continue
            new_pitch = min(previous, key=previous.get)
            for (a,b,segments), parents in zip(reversed(groups), reversed(history)):
                changed |= new_pitch != segments[0][1]["pitch"]
                for _, e in segments:
                    e["pitch"] = new_pitch
                cells[part][a//GRID:b//GRID] = new_pitch
                if parents:
                    new_pitch = parents[new_pitch]
        if not changed:
            break


def vowel_answers(score, evidence, cues):
    """Two source notes can answer inside a held word once the consonant has cleared."""
    keys = [(a,b,n) for a,b,n in source_spans(evidence) if n["source"] in ("piano","guitar") and n["confidence"] >= .4]
    cells, leads, changes = grid(score), sound_events(score,"Lead"), []
    for section in cues:
        if not section["section"].startswith(("Chorus","Verse")):
            continue
        for phrase in section["phrases"]:
            if phrase.get("gesture") != "answer":
                continue
            p = phrase["singer"]
            i,j = phrase["bars"]
            highlight = all(score["phrase_plans"].get(str(k), {}).get("soprano_highlight") for k in range(i,j+1))
            low, high = singing_range(p,highlight)
            lo,hi = (i-1)*3*TPQ,j*3*TPQ
            candidates = []
            for lead in leads:
                if lead["start"] < lo or lead["end"] > hi or lead["end"]-lead["start"] < 2*TPQ:
                    continue
                options = []
                for a,b,n in keys:
                    if not lead["start"]+TPQ <= a < lead["end"]-GRID:
                        continue
                    end = min(b, lead["end"], a+TPQ, (a//(3*TPQ)+1)*3*TPQ)
                    if end-a < 2*GRID or n["pitch"]%12 == lead["pitch"]%12:
                        continue
                    options.append((a,end,n))
                for a,b,n in options:
                    for c,d,m in options:
                        if not a+2*GRID <= c <= a+TPQ or c//(3*TPQ) != a//(3*TPQ):
                            continue
                        if np.any(cells[p][a//GRID:d//GRID] >= 0):
                            continue
                        def clear(q, x, y):
                            return (all(not np.any((cells[v][x//GRID:y//GRID] >= 0)&(cells[v][x//GRID:y//GRID] <= q))
                                        for v in CHOIR[:CHOIR.index(p)])
                                    and all(not np.any(cells[v][x//GRID:y//GRID] >= q) for v in CHOIR[CHOIR.index(p)+1:]))
                        for u in range(low+(n["pitch"]-low)%12,high+1,12):
                            for v in range(low+(m["pitch"]-low)%12,high+1,12):
                                if not 1 <= abs(u-v) <= 4 or not clear(u,a,min(b,c)) or not clear(v,c,d):
                                    continue
                                rank = n["confidence"]+m["confidence"]-.16*abs(u-v)-.025*abs((u+v-low-high)/2)
                                candidates.append((rank,a,min(b,c),c,d,u,v,n,m))
            if candidates:
                _,a,b,c,d,u,v,n,m = max(candidates,key=lambda q:q[0])
                bi,off = divmod(a,3*TPQ)
                evs = [e for e in score["score"][p][bi] if e["pitch"] is not None]
                evs += [note(u,off,b-a,"piano",[n["id"]],57,"",n["confidence"]),
                        note(v,c-bi*3*TPQ,d-c,"piano",[m["id"]],54,"",m["confidence"])]
                score["score"][p][bi] = fill_rests(evs,3*TPQ)
                cells[p][a//GRID:b//GRID] = u
                cells[p][c//GRID:d//GRID] = v
                changes.append(dict(part=p,bar=bi+1,pitches=[u,v],source_ids=[n["id"],m["id"]]))
    return changes


def phrase_edges(score):
    """Expose the first consonant, whistle pickups and the final ringing chord."""
    def set_bar(part, i, events):
        score["score"][part][i] = fill_rests(events,score["bars"][i]["duration_ticks"])
    for p,delay in (("Alto",2*GRID),("Tenor",GRID)):
        events = [e for e in score["score"][p][0] if e["pitch"] is not None]
        e = events[0]
        if e["role"] == "harmonic_support" and e["offset"] == 0 and e["duration"] > delay:
            e["offset"],e["duration"] = delay,e["duration"]-delay
            set_bar(p,0,events)
    # The alto can take the closing E-flat below the soloist's new entry in verse three.
    upper = [e for e in score["score"]["Soprano"][144] if e["pitch"] is not None]
    inner = [e for e in score["score"]["Alto"][144] if e["pitch"] is not None]
    for e in upper[:]:
        if (e["role"] == "harmonic_support" and e["pitch"]%12 == 3 and not (e.get("tie_stop") or e.get("tie_start"))
                and all(v["offset"] >= e["offset"]+e["duration"] for v in inner)):
            upper.remove(e)
            inner.append(e)
            set_bar("Soprano",144,upper)
            set_bar("Alto",144,inner)
    # Release the optional fifth first; let the third and added ninth decay above the root.
    for i in (196,197):
        kept = [e for e in score["score"]["Soprano"][i] if e["pitch"] is not None
                and (e["role"]!="harmonic_support" or e["pitch"]%12 != 1)]
        set_bar("Soprano",i,kept)
    for p,release in (("Alto",3*GRID),("Tenor",2*GRID),("Bass",GRID)):
        evs = [e for e in score["score"][p][-1] if e["pitch"] is not None]
        if evs and evs[-1]["duration"] > release:
            evs[-1]["duration"] -= release
            set_bar(p,len(score["bars"])-1,evs)
    for part in CHOIR:
        for a,b in zip(score["score"][part],score["score"][part][1:]):
            if (a[-1]["pitch"] != b[0]["pitch"] or a[-1]["pitch"] is None
                    or not (a[-1].get("tie_start") and b[0].get("tie_stop"))):
                a[-1].pop("tie_start",None)
                b[0].pop("tie_stop",None)


def clear_foreground_edges(score, features):
    cells, edits = grid(score), []
    for p in UPPER:
        for a,b,segments in gestures(score,p):
            if len(segments)!=1 or locked(a,b,segments,features):
                continue
            i,ev = segments[0]
            x,y = a//GRID,b//GRID
            collision = (cells["Lead"][x:y] == ev["pitch"]) | (cells["Whistle"][x:y] == ev["pitch"])
            ix = np.flatnonzero(collision)
            if not len(ix) or len(ix)>2 or ix[-1]-ix[0]+1 != len(ix):
                continue
            left,right = int(ix[0]),int(len(collision)-ix[-1]-1)
            if left and right:
                continue
            duration = (left+right)*GRID
            if duration < 2*GRID:
                # A short leftover keyboard echo may go if its chord colour is covered.
                chord = [h for h in score["harmonies"] if h["end_tick"]>a and h["start_tick"]<b]
                indispensable = any(ev["pitch"]%12 in h["candidates"][0]["required_pcs"]
                    and not any(np.any((cells[v][h["start_tick"]//GRID:h["end_tick"]//GRID]>=0)&
                                       (cells[v][h["start_tick"]//GRID:h["end_tick"]//GRID]%12==ev["pitch"]%12))
                                for v in CHOIR if v!=p) for h in chord)
                if indispensable:
                    continue
                duration = 0
            original = ev["offset"]
            if duration and right:
                ev["offset"] += len(ix)*GRID
            ev["duration"] = duration
            score["score"][p][i] = fill_rests([n for n in score["score"][p][i] if n["pitch"] is not None and n["duration"]],
                                              score["bars"][i]["duration_ticks"])
            cells[p][x:y] = -100
            if duration:
                start = x+(ev["offset"]-original)//GRID
                cells[p][start:start+duration//GRID] = ev["pitch"]
            edits.append(dict(bar=i+1,part=p,pitch=ev["pitch"],removed_overlap_ticks=len(ix)*GRID))
    return edits


def singer_breaths(score, f0_path):
    with np.load(f0_path) as f:
        times, rms = (f[k].ravel() for k in ("t","rms"))
    changes = []
    for part in ("Lead",*CHOIR,"Whistle"):
        for _ in range(len(score["bars"])):
            groups = gestures(score,part)
            runs = []
            for g in groups:
                if not runs or tick_to_seconds(score,g[0])-tick_to_seconds(score,runs[-1][-1][1]) >= .12-1e-9:
                    runs.append([])
                runs[-1].append(g)
            long = next((r for r in runs if tick_to_seconds(score,r[-1][1])-tick_to_seconds(score,r[0][0]) > 9.9),None)
            if not long:
                break
            start_time = tick_to_seconds(score,long[0][0])
            choices = []
            for _,_,segments in long:
                for measure,e in segments:
                    if 88 <= measure < 96:
                        continue
                    bar = score["bars"][measure]
                    end = bar["start_tick"]+e["offset"]+e["duration"]
                    sec = tick_to_seconds(score,end)
                    elapsed = sec-start_time
                    if not 2.5 < elapsed <= 9.8:
                        continue
                    gap = GRID if sec-tick_to_seconds(score,end-GRID) >= .16 else 2*GRID
                    if e["duration"] < gap+GRID:
                        continue
                    cost = .25*abs(elapsed-6.4) + 2*bool(e.get("tie_start")) + .6*(end%TPQ != 0)
                    if part == "Lead":
                        i,j = np.searchsorted(times,[tick_to_seconds(score,end-gap),sec])
                        cost += (float(np.mean(rms[i:j]))*20 if i<j else 0) + 3*e["syllable"].endswith("-")
                    else:
                        phase = (CHOIR.index(part) if part in CHOIR else 1)%4
                        cost += .45*((measure-phase)%4)
                        cost += .3*sum(score["score"][p][measure][-1]["pitch"] is None for p in CHOIR if p!=part)
                    choices.append((cost,measure,end,gap,e))
            if not choices:
                break
            _,i,end,gap,e = min(choices,key=lambda c:c[0])
            if e.pop("tie_start",False) and i+1 < len(score["bars"]):
                score["score"][part][i+1][0].pop("tie_stop",None)
            e["duration"] -= gap
            score["score"][part][i] = fill_rests([n for n in score["score"][part][i] if n["pitch"] is not None],
                                                   score["bars"][i]["duration_ticks"])
            changes.append(dict(part=part, bar=i+1, release_tick=end-gap, gap_ticks=gap))
    return changes


def review(score, evidence, f0_path, cues):
    features = {n["id"] for n in evidence["notes"] if n.get("phrase_feature")}
    features.update(n["id"] for seq in exposed_figures(evidence).values() for n in seq)
    responses = vowel_answers(score,evidence,cues)
    phrase_edges(score)
    smooth_octaves(score,features)
    for part in CHOIR:
        for i,bar in enumerate(score["score"][part]):
            if not 88 <= i < 96:
                score["score"][part][i] = fill_rests([e for e in bar if e["pitch"] is not None],
                                                      score["bars"][i]["duration_ticks"])
    releases = clear_foreground_edges(score,features)
    breaths = singer_breaths(score,f0_path)
    return dict(responses=responses, foreground_releases=releases, breaths=breaths)
