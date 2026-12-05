import io
import json
import os
import unittest
from http.client import RemoteDisconnected
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from vibacappella.config import load_config
from vibacappella.llm import Client, provider_receipt
from vibacappella.prime_check import check_prime
from vibacappella.storage import Store


def response(value):
    return io.BytesIO(json.dumps(value).encode())


def http_error(status, code, headers=None):
    return HTTPError(
        "https://api.pinference.ai/api/v1/chat/completions",
        status,
        "request failed",
        headers or {},
        response({"error": {"code": code, "message": "Private response must never enter logs."}}),
    )


class PrimeProtocol(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name)
        self.cfg = load_config()
        self.cfg["llm"]["secrets_file"] = ""
        env = patch.dict(os.environ, {"PRIME_API_KEY": "a-fake-prime-key"}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_removed_model_records_one_attempt_and_releases_token_reservation(self):
        opener = Mock()
        opener.open.side_effect = http_error(404, "model_not_found")
        with self.assertRaisesRegex(RuntimeError, "404 .*model_not_found"):
            Client(self.cfg, self.store, opener).complete([], [])
        self.assertEqual(opener.open.call_count, 1)
        self.assertEqual(self.store.read("budget.json"), {"calls": 1, "tokens": 0, "estimated": False})
        self.assertNotIn("Private response", self.store.path("events.jsonl").read_text())

    def test_transient_503_uses_provider_delay_and_preserves_usage_and_cost(self):
        opener = Mock()
        opener.open.side_effect = [
            http_error(503, "upstream_error", {"Retry-After": "2"}),
            response(
                {
                    "choices": [{"message": {"content": "ready"}}],
                    "usage": {"total_tokens": 15, "cost": 0.001},
                }
            ),
        ]
        with patch("vibacappella.llm.time.sleep") as sleep:
            Client(self.cfg, self.store, opener).complete([], [])
        sleep.assert_called_once_with(2)
        a, b = [json.loads(line) for line in self.store.path("events.jsonl").read_text().splitlines()]
        self.assertEqual((a["provider_code"], b["cost_usd"]), ("upstream_error", 0.001))
        self.assertTrue(self.store.read("budget.json")["estimated"])

    def test_reasoning_exhaustion_is_counted_at_http_success(self):
        opener = Mock()
        self.cfg["llm"].update(max_output_tokens=1200, reasoning_effort="low")
        opener.open.return_value = response(
            {
                "choices": [{"finish_reason": "length", "message": {}}],
                "usage": {
                    "total_tokens": 1500,
                    "completion_tokens_details": {"reasoning_tokens": 1175},
                    "cost": 0.002,
                },
            }
        )
        with self.assertRaisesRegex(RuntimeError, "truncated.*1200.*1175"):
            Client(self.cfg, self.store, opener).complete([], [])
        self.assertEqual(json.loads(opener.open.call_args.args[0].data)["reasoning_effort"], "low")
        event = json.loads(self.store.path("events.jsonl").read_text())
        self.assertEqual(
            (event["event"], event["finish_reason"], event["cost_usd"]),
            ("llm_incomplete_response", "length", 0.002),
        )
        self.assertEqual(self.store.read("budget.json")["tokens"], 1500)

    def test_disconnected_review_retries_without_fabricating_a_cost_receipt(self):
        opener = Mock()
        opener.open.side_effect = [
            RemoteDisconnected("closed"),
            response({
                "choices": [{"message": {"content": "ready"}}],
                "usage": {"total_tokens": 8, "cost": 0.001},
            }),
        ]
        with patch("vibacappella.llm.time.sleep"):
            Client(self.cfg, self.store, opener).complete([], [], stage="reviewlead-L001-L002")
        bill = provider_receipt(self.store, stage_prefix="reviewlead-")
        self.assertEqual(
            (bill["requests"], bill["responses"], bill["cost_reports"], bill["reported_cost_usd"]),
            (2, 1, 1, 0.001),
        )
        self.assertTrue(self.store.read("budget.json")["estimated"])

    def test_health_check_proves_local_tool_result_returned_to_the_model(self):
        calls = []
        listed_model = self.cfg["llm"]["model"]

        def open_request(req, timeout):
            calls.append(req)
            if req.data is None:
                return response({"data": [{"id": listed_model}]})
            messages = json.loads(req.data)["messages"]
            if len(messages) == 1:
                name, args = "mark_ready", {"ready": True}
            else:
                self.assertEqual(messages[-1]["tool_call_id"], messages[-2]["tool_calls"][0]["id"])
                name, args = "confirm_receipt", json.loads(messages[-1]["content"])
            return response(
                {
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "test",
                                        "function": {"name": name, "arguments": json.dumps(args)},
                                    }
                                ]
                            },
                        }
                    ],
                    "usage": {"total_tokens": 8},
                }
            )

        opener = Mock()
        opener.open.side_effect = open_request
        with patch("vibacappella.llm.urllib.request.build_opener", return_value=opener):
            result = check_prime(self.cfg)
            self.assertEqual(
                (result["inference_test"], result["completed_steps"]),
                ("passed", ["mark_ready", "confirm_receipt"]),
            )
            self.cfg["llm"]["model"] = "archived/model"
            check = check_prime(self.cfg, catalog_only=True)
        self.assertFalse(check["listed"])
        self.assertEqual(len(calls), 4)
        self.assertFalse(self.cfg["llm"]["reasoning_effort"])
