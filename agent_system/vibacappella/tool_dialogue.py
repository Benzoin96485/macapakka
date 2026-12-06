"""Allow optional recording observations before submitting a typed musical decision."""

import json

from .agent import check_args, schema
from .llm import Client
from .recording_tools import GUIDANCE
from .storage import digest


def summary(name, args, result):
    if name == "inspect_lead_cases":
        detail = {"case_ids": result["case_ids"], "measurement_digest": digest(result["cases"])}
    elif name == "inspect_passage":
        detail = {
            "bar": result["bar"],
            "sixteenths": len(result["sixteenths"]),
            "attacks": len(result["attacks"]),
            "register_views": sorted(result.get("absolute_register_by_beat", {})),
            "rehearsal_views": sorted(result.get("audible", {})),
            "measurement_digest": digest(result),
        }
    elif name == "check_note_pitch":
        detail = [
            {
                "id": n["id"],
                "reference_midi": n["reference_midi"],
                "agreement": n["agreement"],
                "cents": {v: r.get("median_cents") for v, r in n["views"].items()},
            }
            for n in result["notes"]
        ]
    else:
        detail = {
            k: result[k]
            for k in ("method", "view", "total", "source_seconds", "counts", "estimated_bpm")
            if k in result
        }
        rows = result.get("rows", [])[:3]
        if rows:
            detail["sample"] = [
                {
                    k: r[k]
                    for k in (
                        "id",
                        "bar",
                        "offset_quarters",
                        "seconds",
                        "midi",
                        "pitch",
                        "label",
                        "candidates",
                    )
                    if k in r
                }
                for r in rows
            ]
    return {"tool": name, "arguments": args, "observed": detail}


def request(client, store, label, instruction, data, fields, verify, probes=None, *, verify_observations=None):
    final = schema(label.split("-")[0], "Submit the completed musical decision.", fields, list(fields))
    submit = final["function"]["name"]
    offered = probes.schemas() if probes else []
    allowance = client.cfg.get("max_probes_per_stage", 8) if offered else 0
    allowance = min(allowance, getattr(probes, "max_probes", allowance))
    limits = getattr(probes, "per_tool_limits", {})
    turn_limit = client.cfg.get("max_turns_per_window", 12)
    messages = [
        {"role": "system", "content": instruction + ("\n" + getattr(probes, "guidance", GUIDANCE) if allowance else "")},
        {
            "role": "user",
            "content": json.dumps(
                {"brief": data, "recording": probes.context()} if probes else data,
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        },
    ]
    def signature_for(model):
        return digest([
            messages,
            final,
            offered,
            probes.signature() if probes else None,
            allowance,
            model,
            client.cfg.get("reasoning_effort"),
            client.cfg.get("tool_mode"),
            "tool-dialogue-1",
        ])
    signature = signature_for(client.model)
    dest = "agent/composition/" + label + ".json"
    progress = "agent/composition/" + label + ".turns.json"

    def remember(receipt):
        if probes:
            probes.stage_calls[label] = receipt["probe_calls"]
            probes.recent.extend(f for f in receipt["observations"] if f["tool"] != "inspect_score")

    invalidated = False
    if store.path(dest).is_file():
        cached = store.read(dest)
        prior = client.cfg.get("checkpoint_model")
        reusable = cached.get("signature") == signature
        if not reusable and prior and cached.get("model") == prior:
            # A named prior model's completed decision must pass the same input hash
            # and musical validation. Never adopt another run or an unfinished dialogue.
            reusable = cached.get("signature") == signature_for(prior)
        if reusable:
            try:
                if verify_observations:
                    verify_observations(cached["answer"], cached["observations"])
                verify(cached["answer"])
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                invalidated = True
                messages.append(
                    {
                        "role": "user",
                        "content": f"The previous submission failed validation: {exc}. Supply a corrected decision.",
                    }
                )
            else:
                remember(cached)
                return cached["answer"]
    state = store.read(progress) if store.path(progress).is_file() else {}
    if invalidated or state.get("signature") != signature:
        state = {
            "signature": signature,
            "messages": messages,
            "turns": 0,
            "reads": 0,
            "invalid": 0,
            "pending": [],
            "next": 0,
            "observations": [],
        }
    msgs = state["messages"]
    while state["pending"] or state["turns"] < turn_limit:
        if not state["pending"]:
            permit = state["reads"] < allowance and state["turns"] + 1 < turn_limit
            def remaining(name):
                return name not in limits or sum(o["tool"] == name for o in state["observations"]) < limits[name]
            if permit and hasattr(probes, "reserve_for_completion") and isinstance(client, Client):
                used = store.read("budget.json")["tokens"] if store.path("budget.json").is_file() else 0
                permit = client.cfg["max_total_tokens"] - used >= probes.reserve_for_completion(label)
            available = [s for s in offered if permit and remaining(s["function"]["name"])] + [final]
            if offered and not permit:
                msgs.append(
                    {
                        "role": "user",
                        "content": f"Submit {submit} now using the evidence already available.",
                    }
                )
            response = client.complete(msgs, available, stage=label) if isinstance(client, Client) else client.complete(msgs, available)
            msgs.append(response)
            state["turns"] += 1
            state["pending"] = response.get("tool_calls", [])
            state["next"] = 0
            if not state["pending"]:
                state["invalid"] += 1
                msgs.append(
                    {
                        "role": "user",
                        "content": f"Use an available tool to respond. Submit {submit} when ready.",
                    }
                )
            store.write(progress, store.redact(state))
            if state["invalid"] >= 4:
                raise ValueError(f"{label}: the model repeatedly failed to submit a valid tool call")
            if not state["pending"]:
                continue
        calls = state["pending"]
        while state["next"] < len(calls):
            call = calls[state["next"]]
            fn = call["function"]
            name = fn["name"]
            try:
                args = json.loads(fn["arguments"])
                if not isinstance(args, dict):
                    raise ValueError("Tool arguments must be an object")
                if name == submit:
                    if len(calls) != 1:
                        raise ValueError(f"Read the tool results first, then call {submit} alone")
                    for key, prop in fields.items():
                        if isinstance(args.get(key), str) and prop.get("type") in ("array", "object"):
                            args[key] = json.loads(args[key])
                    check_args(args, final["function"]["parameters"])
                    if verify_observations:
                        verify_observations(args, state["observations"])
                    verify(args)
                    receipt = store.redact(
                        {
                            "signature": signature,
                            "model": client.model,
                            "answer": args,
                            "turns": state["turns"],
                            "probe_calls": state["reads"],
                            "observations": state["observations"],
                        }
                    )
                    store.write(dest, receipt)
                    remember(receipt)
                    return args
                if not probes or state["reads"] >= allowance or state["turns"] >= turn_limit:
                    raise ValueError(f"Observation budget exhausted. Use {submit}")
                if name in limits and sum(o["tool"] == name for o in state["observations"]) >= limits[name]:
                    raise ValueError(f"The {name} reading is already available. Choose a recording measurement or submit.")
                state["reads"] += 1
                result = probes.dispatch(name, args)
                state["observations"].append(summary(name, args, result))
                ok = True
            except (KeyError, TypeError, IndexError, ValueError, OSError, RuntimeError) as exc:
                result = {"error": str(exc)}
                ok = False
                if name == submit and len(calls) == 1:
                    state["invalid"] += 1
            result = store.redact(result)
            msgs.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False, separators=(",", ":")),
                }
            )
            store.log(
                "composition_tool",
                stage=label,
                tool=name,
                call_id=call["id"],
                ok=ok,
                arguments=fn["arguments"],
                result_digest=digest(result),
            )
            state["next"] += 1
            store.write(progress, store.redact(state))
            if state["invalid"] >= 4:
                raise ValueError(f"{label}: {result.get('error', 'invalid model decision')}")
        state["pending"] = []
        store.write(progress, store.redact(state))
    raise RuntimeError(f"{label}: model turn limit reached; the dialogue is saved and can be resumed")
