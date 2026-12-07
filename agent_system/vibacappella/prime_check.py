"""Check a Prime catalog ID and verify a full tool-result round trip with a local receipt."""

import json
import secrets
import tempfile
import urllib.error
import urllib.request
from copy import deepcopy
from urllib.parse import urlsplit

from .llm import Client, http_diagnosis
from .storage import Store


def check_prime(config, catalog_only=False):
    cfg = deepcopy(config)
    limits = cfg["llm"]
    limits["max_output_tokens"] = min(limits["max_output_tokens"], 800)
    limits["timeout_seconds"] = min(limits["timeout_seconds"], 45)
    with tempfile.TemporaryDirectory(prefix="vibacappella-prime-") as root:
        store = Store(root)
        client = Client(cfg, store)
        endpoint = urlsplit(client.url)
        if (endpoint.scheme, endpoint.netloc, endpoint.path) != (
            "https",
            "api.pinference.ai",
            "/api/v1/chat/completions",
        ):
            raise ValueError(
                "check-prime requires the direct Prime Inference endpoint. Inspect the effective base URL."
            )
        catalog = client.url.removesuffix("chat/completions") + "models"
        request = urllib.request.Request(catalog, headers=client.headers())
        try:
            with client.opener.open(request, timeout=limits["timeout_seconds"]) as response:
                models = json.load(response)["data"]
        except urllib.error.HTTPError as exc:
            code, _ = http_diagnosis(exc)
            exc.close()
            raise RuntimeError(f"Prime model catalog HTTP {exc.code} ({code or 'unspecified'}).") from None
        listed = any(model.get("id") == client.model for model in models)
        report = dict(
            endpoint=client.url,
            model=client.model,
            catalog_models=len(models),
            listed=listed,
            tool_mode=limits["tool_mode"],
            billing_scope="team" if client.team_id else "personal",
            inference_test="skipped",
        )
        if catalog_only:
            return report
        if client.model in ("z-ai/glm-5.3", "z-ai/glm-5.4") and not limits.get("reasoning_effort"):
            limits["reasoning_effort"] = "low"
        report.update(
            reasoning_effort=limits.get("reasoning_effort") or "provider default", completed_steps=[]
        )
        schemas = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": {
                        "type": "object",
                        "properties": {param: {"type": kind}},
                        "required": [param],
                        "additionalProperties": False,
                    },
                },
            }
            for name, description, param, kind in (
                ("mark_ready", "Request a local receipt.", "ready", "boolean"),
                ("confirm_receipt", "Confirm the exact receipt from the tool result.", "receipt", "string"),
            )
        ]
        messages = [
            {
                "role": "user",
                "content": "First call mark_ready with ready true. After its tool result, "
                "call confirm_receipt with the exact receipt string you received.",
            }
        ]
        receipt = secrets.token_hex(5)
        try:
            for name, args in (("mark_ready", {"ready": True}), ("confirm_receipt", {"receipt": receipt})):
                reply = client.complete(messages, schemas)
                calls = reply.get("tool_calls", [])
                if not (
                    len(calls) == 1
                    and calls[0]["function"]["name"] == name
                    and json.loads(calls[0]["function"]["arguments"]) == args
                ):
                    raise ValueError(f"Expected a valid {name} tool call.")
                report["completed_steps"].append(name)
                if name == "mark_ready":
                    messages.extend(
                        [
                            reply,
                            {
                                "role": "tool",
                                "tool_call_id": calls[0]["id"],
                                "content": json.dumps({"receipt": receipt}),
                            },
                        ]
                    )
            report["inference_test"] = "passed"
        except (RuntimeError, ValueError) as exc:
            report.update(inference_test="failed", error=store.redact(str(exc)))
        if store.path("events.jsonl").is_file():
            events = [json.loads(line) for line in store.path("events.jsonl").read_text().splitlines()]
            report["attempts"] = [
                {
                    k: e[k]
                    for k in (
                        "event",
                        "status",
                        "provider_code",
                        "retry_after",
                        "usage",
                        "finish_reason",
                        "cost_usd",
                    )
                    if k in e
                }
                for e in events
            ]
        return report
