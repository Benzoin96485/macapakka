"""Ask the configured Prime arranger to reorchestrate the measured phrases."""

import json
from urllib.parse import urlsplit
from features import RUN, PARENT, WORK
from timing import clock
from form_and_groove import sections, groove_evidence
from vibacappella.storage import Store, read_json, digest, write_json
from vibacappella.llm import Client
from vibacappella.agent import check_args


def direction():
    store = Store(RUN)
    cfg = read_json(PARENT / "config.json")
    cfg["arrangement"]["title"] = "Everytime You Kissed Me — GLM-5.4 | Recording-aligned revision"
    store.write("config.json", cfg)
    ti, bars = clock()
    form = sections(bars, ti)
    gr, ob = groove_evidence(bars, ti, form)
    tones = read_json(WORK / "foreground.json")

    def en(*choices):
        return dict(type="string", enum=list(choices))

    props = dict(
        section=en(*(s["name"] for s in form)),
        upper_voices=dict(type="integer", minimum=1, maximum=3),
        groove=en("silent", "downbeat", "light", "paired", "lift"),
        articulation=en("sustain", "release", "pulse"),
        bass=en("legato", "pulse", "lift"),
        foreground=en("Lead", "Alto", "Soprano", "Tenor", "Whistle"),
        comment=dict(type="string"),
    )
    schema = dict(
        type="function",
        function=dict(
            name="rescore_sections",
            description="Choose complementary singer roles and a recurring beatbox pattern from measured source accents.",
            parameters=dict(
                type="object",
                properties=dict(
                    sections=dict(
                        type="array",
                        items=dict(
                            type="object", properties=props, required=list(props), additionalProperties=False
                        ),
                    )
                ),
                required=["sections"],
                additionalProperties=False,
            ),
        ),
    )
    rows = [
        dict(
            **s,
            beat_evidence=item,
            previous_direction=next(
                (
                    x["intention"]
                    for x in read_json(PARENT / "work/form-decisions.json")
                    if abs(x["start_seconds"] - s["time"]) < 3
                ),
                "",
            ),
            foreground_attacks={
                k: sum(
                    s["time"] <= n["start"] < (form[i + 1]["time"] if i + 1 < len(form) else 300)
                    for n in tones[k]
                )
                for k in ("lead", "flute", "keyboard")
            },
        )
        for i, (s, item) in enumerate(zip(form, ob))
    ]
    messages = [
        dict(
            role="system",
            content="You are the Prime GLM arranger revising your full a cappella score of Everytime You Kissed Me. The listener found rubato and pitch transcription unreliable and the beatbox incoherent. The new recording-aligned solo, flute, keyboard, pulse and corrected harmony are supplied independently. Give one playable, restrained direction for EVERY section named. An upper voice count is the number of backing S/A/T singers, in addition to lead and bass. Each one has one coherent role and may breathe. Instrumental transition may carry a keyboard response. Foreground must be Alto/Soprano/Tenor for exposed keyboard or ensemble vocalise, Whistle for Flute interlude and Lead during the lyric. Pick a consistent recurring backbeat when acoustically present; no new drum fill should cover a rest, lyric or flute. light and paired preserve the measured two-pulse pattern; lift can add one quiet hat on an occasional bar. Give the exposed motif sufficient space, change the orchestration from verse to climax, retain the returning verse shape and give a playable low-register ending. Use the structured tool now. Do not claim you listened to the waveform.",
        ),
        dict(role="user", content=json.dumps(rows, ensure_ascii=False)),
    ]
    path = WORK / "prime-directions.json"
    stamp = digest([messages, schema])
    if path.is_file() and read_json(path)["request_digest"] == stamp:
        return read_json(path)["decisions"]
    client = Client(cfg, store)
    if urlsplit(client.url).hostname != "api.pinference.ai" or client.model != "z-ai/glm-5.4":
        raise ValueError("Use the configured Prime GLM-5.4 for this revision")
    for attempt in range(3):
        answer = client.complete(messages, [schema])
        function = answer["tool_calls"][0]["function"]
        if function["name"] != "rescore_sections":
            raise ValueError("Unexpected tool")
        args = json.loads(function["arguments"])
        if isinstance(args["sections"], str):
            args["sections"] = json.loads(args["sections"])
        try:
            check_args(args, schema["function"]["parameters"])
            if len(args["sections"]) != len(form) or set(x["section"] for x in args["sections"]) != {
                x["name"] for x in form
            }:
                raise ValueError("List each named section once")
        except ValueError as err:
            messages.append(dict(role="user", content="Correct and resubmit all sections. " + str(err)))
            continue
        decisions = {n["section"]: n for n in args["sections"]}
        write_json(path, dict(request_digest=stamp, model=client.model, decisions=decisions))
        store.log("creative_tool", model=client.model, tool=function["name"])
        return decisions
    raise ValueError("No complete Prime section directions")


if __name__ == "__main__":
    print(json.dumps(direction(), ensure_ascii=False), flush=True)
