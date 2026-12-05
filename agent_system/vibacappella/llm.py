"""Small OpenAI-compatible Chat Completions transport, with a text-JSON fallback.

No vendor SDK, provider-specific URL, credential persistence or audio uploads.
"""
import json
import math
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import IncompleteRead

from .config import endpoint_config, provider_values

ERROR_HINTS = {
    "model_not_found": "This model ID is unavailable to the account. Compare the effective ID with the live model catalog.",
    "upstream_error": "The inference provider reports an upstream failure.",
    "insufficient_funds": "Check the balance of the billing account selected by the key and team header.",
    "invalid_api_key": "Check the credential selected by the configured key variable.",
    "rate_limit_exceeded": "The provider is limiting requests.",
    "invalid_request_error": "The provider rejected the request parameters.",
}


class OutputTruncated(RuntimeError):
    """The provider exhausted its completion window before returning a usable decision."""


def provider_receipt(store, *, stage_prefix=None):
    path = store.path("events.jsonl")
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    replies = [r for r in rows if r["event"] in ("llm_response", "llm_incomplete_response")]
    if stage_prefix is not None:
        calls = {r["call"] for r in rows if r["event"] == "llm_request" and (r.get("stage") or "").startswith(stage_prefix)}
        replies = [r for r in replies if r.get("call") in calls]
    costs, tokens = [], []
    for reply in replies:
        count = (reply.get("usage") or {}).get("total_tokens")
        if isinstance(count, int) and count >= 0:
            tokens.append(count)
        try:
            cost = float(reply.get("cost_usd"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(cost) and cost >= 0:
            costs.append(cost)
    budget = store.read("budget.json") if store.path("budget.json").is_file() else {}
    return dict(
        requests=len(calls) if stage_prefix is not None else budget.get("calls", len(replies)),
        responses=len(replies),
        reported_tokens=sum(tokens) if tokens else None,
        cost_reports=len(costs),
        reported_cost_usd=round(sum(costs), 8) if costs else None,
    )


def http_diagnosis(exc):
    """Keep known machine-readable codes, never an arbitrary error message or echoed prompt."""
    try:
        body = json.loads(exc.read(8192))
    except (ValueError, OSError):
        body = {}
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    code = code if isinstance(code, str) and code in ERROR_HINTS else None
    value = (exc.headers or {}).get("Retry-After")
    delay = None
    if value:
        try:
            delay = max(0, int(value))
        except ValueError:
            try:
                delay = max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return code, delay


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward an API credential to a redirected host.
        return None


class Client:
    def __init__(self, cfg, store, opener=None):
        self.cfg, self.store = dict(cfg["llm"]), store
        self.url, self.model, self.key = endpoint_config(cfg)
        if self.model in ("z-ai/glm-5.3", "z-ai/glm-5.4") and not self.cfg.get("reasoning_effort"):
            self.cfg["reasoning_effort"] = "low"
        store.secrets = tuple(set(store.secrets+(self.key,)))
        self.team_id = provider_values(cfg).get(self.cfg.get("team_id_env", ""), "")
        self.opener = opener or urllib.request.build_opener(NoRedirect())

    def headers(self):
        c = self.cfg
        headers = {"Content-Type": "application/json", c["auth_header"]: c["auth_prefix"] + self.key}
        if self.team_id:
            headers["X-Prime-Team-ID"] = self.team_id
        return headers

    def complete(self, messages, schemas, *, stage=None):
        c = self.cfg
        payload = {"model": self.model, "messages": messages,
                   c["max_tokens_field"]: c["max_output_tokens"]}
        if c.get("reasoning_effort"):
            payload["reasoning_effort"] = c["reasoning_effort"]
        if c.get("include_usage", False):
            payload["usage"] = {"include": True}
        if c["tool_mode"] == "native":
            payload.update(tools=schemas, tool_choice="auto")
        else:
            # Works with models that can produce JSON but lack native tool calling.
            payload["messages"] = self.json_messages(messages, schemas)
        encoded = json.dumps(payload, ensure_ascii=False).encode()
        estimate = (len(encoded)+2)//3 + c["max_output_tokens"]
        for attempt in range(c["retries"]+1):
            budget = self.store.read("budget.json") if self.store.path("budget.json").exists() else {"calls": 0, "tokens": 0, "estimated": False}
            if budget["calls"] >= c["max_calls"] or budget["tokens"]+estimate > c["max_total_tokens"]:
                raise RuntimeError("LLM budget exhausted; checkpoints are saved. Increase the explicit budget before resuming.")
            # Reserve before the request so a crash/failure does not reset usage.
            budget.update(calls=budget["calls"]+1, tokens=budget["tokens"]+estimate)
            self.store.write("budget.json", budget)
            if stage is not None:
                self.store.log("llm_request", call=budget["calls"], stage=stage)
            request = urllib.request.Request(self.url, encoded, headers=self.headers())
            try:
                with self.opener.open(request, timeout=c["timeout_seconds"]) as response:
                    raw = response.read(4*1024*1024+1)
                    cost_usd = getattr(response, "headers", {}).get("x-parley-v1-cost")
                if len(raw) > 4*1024*1024:
                    raise RuntimeError("LLM response exceeded 4 MiB")
                result = json.loads(raw)
                usage_info = result.get("usage") or {}
                usage = usage_info.get("total_tokens")
                reported_cost = usage_info.get("cost")
                if isinstance(reported_cost, (int, float)):
                    cost_usd = reported_cost
                if isinstance(usage, int) and usage >= 0:
                    budget["tokens"] += usage-estimate
                else:
                    budget["estimated"] = True
                self.store.write("budget.json", budget)
                choices = result.get("choices", [])
                finish = choices[0].get("finish_reason") if choices else "no_choices"
                if finish in ("length", "content_filter", "no_choices"):
                    self.store.log("llm_incomplete_response", model=self.model, usage=usage_info,
                                   finish_reason=finish, cost_usd=cost_usd, call=budget["calls"])
                    if finish == "length":
                        details = usage_info.get("completion_tokens_details") or {}
                        reasoning = details.get("reasoning_tokens")
                        counts = f" ({reasoning} reasoning tokens reported)" if isinstance(reasoning, int) else ""
                        raise OutputTruncated(f"LLM output truncated at max_output_tokens={c['max_output_tokens']}"
                                           f"{counts}; increase the limit or reduce reasoning effort.")
                    raise RuntimeError(f"LLM returned no usable completion (finish_reason={finish}).")
                message = choices[0]["message"]
                if c["tool_mode"] == "json":
                    text = message.get("content") or ""
                    if text.startswith("```"):
                        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
                    action = json.loads(text)
                    message = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": f"json_{budget['calls']}", "type": "function",
                        "function": {"name": action["tool"], "arguments": json.dumps(action["arguments"])}}]}
                else:
                    message = {k: message[k] for k in ("role", "content", "tool_calls") if k in message}
                    calls = message.get("tool_calls", [])
                    if not isinstance(calls, list) or len(calls) > 64:
                        raise RuntimeError("Invalid or excessive tool calls from provider")
                    seen = set()
                    for call in calls:
                        if (not isinstance(call, dict) or not isinstance(call.get("id"), str) or
                            call["id"] in seen or not isinstance(call.get("function"), dict) or
                            not isinstance(call["function"].get("name"), str) or
                            not isinstance(call["function"].get("arguments"), str)):
                            raise RuntimeError("Malformed tool call from provider; no tools executed")
                        seen.add(call["id"])
                message["role"] = "assistant"
                self.store.log("llm_response", model=self.model, usage=usage_info, call=budget["calls"],
                               cost_usd=cost_usd)
                return self.store.redact(message)
            except urllib.error.HTTPError as exc:
                code = exc.code
                provider_code, retry_after = http_diagnosis(exc)
                exc.close()
                # An unavailable model never entered inference. Ambiguous upstream failures
                # keep the original reservation, explicitly labelled as an estimate.
                if provider_code == "model_not_found" and code == 404:
                    budget["tokens"] -= estimate
                else:
                    budget["estimated"] = True
                self.store.write("budget.json", budget)
                self.store.log("llm_http_error", status=code, model=self.model, provider_code=provider_code,
                               retry_after=retry_after, attempt=attempt+1)
                delay = max(retry_after or 0, min(30, 2**attempt))
                if code not in (429, 500, 502, 503, 504) or attempt == c["retries"]:
                    detail = ERROR_HINTS.get(provider_code, "Inspect the provider status and account configuration.")
                    raise RuntimeError(f"LLM HTTP {code} ({provider_code or 'unspecified'}) for {self.model}. {detail}") from None
                if delay > c["timeout_seconds"]:
                    raise RuntimeError(f"LLM HTTP {code} for {self.model}. Provider requested retry after {delay:g} seconds.") from None
                time.sleep(delay)
            except (urllib.error.URLError, TimeoutError, ConnectionError, IncompleteRead) as exc:
                budget["estimated"] = True
                self.store.write("budget.json", budget)
                self.store.log("llm_network_error", call=budget["calls"], error=type(exc).__name__, attempt=attempt+1)
                if attempt == c["retries"]:
                    raise RuntimeError(f"LLM network failure: {type(exc).__name__}; run is resumable") from None
                time.sleep(min(5, 2**attempt))
        raise RuntimeError("LLM request failed")

    @staticmethod
    def json_messages(messages, schemas):
        out = [{"role": "system", "content":
                "Return exactly one JSON object: {\"tool\": <name>, \"arguments\": {...}}. "
                "No prose. Available tools: "+json.dumps(schemas, ensure_ascii=False)}]
        for msg in messages:
            if msg["role"] == "tool":
                out.append({"role": "user", "content": "Tool result: "+msg["content"]})
            elif msg.get("tool_calls"):
                out.append({"role": "assistant", "content": json.dumps(msg["tool_calls"], ensure_ascii=False)})
            else:
                out.append(msg)
        return out
