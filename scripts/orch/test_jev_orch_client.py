#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/jev_orch_client.py."""
from __future__ import annotations

import json
import math
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts import jev_campaign_budget  # noqa: E402
from scripts.apikit import jev_ledger  # noqa: E402
from scripts.orch.contracts import JEV_MODEL_ID, JEV_QUESTION_IDS  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from scripts.orch.jev_orch_client import (  # noqa: E402
    JevOrchClient,
    build_orch_jev_request,
    default_orchestration_questions,
    evaluate,
)


class _StaticResponseServer:
    """Tiny 127.0.0.1 HTTP server returning one fixed response body."""

    def __init__(self, body: dict | bytes, status: int = 200) -> None:
        response_body = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
        response_status = int(status)

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                self.send_response(response_status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(response_body)))
                self.end_headers()
                self.wfile.write(response_body)

            def log_message(self, fmt: str, *args: object) -> None:
                return

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}/v1/evaluate"

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2.0)

    def __enter__(self) -> _StaticResponseServer:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()


class JevOrchClientFacadeTests(unittest.TestCase):
    def _sample_state(self) -> dict:
        return {
            "task_class": "orch_core_edit",
            "access": "edit",
            "priority": 1,
            "n_allowed_paths": 3,
            "depends_on_count": 0,
            "free_slots": 6,
            "repeated_failures": 0,
            "hot_loop": False,
            "posterior_accept_mean": 0.82,
            "cooldown_survival": 0.91,
        }

    def test_module_evaluate_signature_off_and_local_calibrated(self) -> None:
        questions = default_orchestration_questions(include_swap=True)
        off = evaluate(questions, self._sample_state(), mode="off")
        self.assertEqual(set(off), set(JEV_QUESTION_IDS))
        self.assertEqual(off["route_strategy"].mode, "off")
        self.assertEqual(off["route_strategy"].reason, "mode_off_baseline")

        local = evaluate(questions, self._sample_state(), mode="local_calibrated")
        self.assertEqual(set(local), set(JEV_QUESTION_IDS))
        for question in questions:
            result = local[question.question_id]
            self.assertEqual(result.mode, "local_calibrated")
            self.assertEqual(result.verdict, "ok")
            self.assertIn(result.choice, question.criteria)
            self.assertAlmostEqual(math.fsum(result.probabilities.values()), 1.0, delta=1e-6)
            self.assertAlmostEqual(math.fsum(result.calibrated_probs.values()), 1.0, delta=1e-6)

    def test_loopback_roundtrip_parses_cost_usage_and_omits_zdr(self) -> None:
        questions = default_orchestration_questions(include_swap=True)
        with JevOrchMockServer(cost_usd="0.0000245") as server:
            results = evaluate(
                questions,
                self._sample_state(),
                mode="loopback",
                endpoint=server.url,
                timeout_sec=2.0,
            )
            self.assertEqual(len(server.records), 1)
            record = server.records[0]
            self.assertEqual(record["path"], "/v1/evaluate")
            self.assertFalse(record["zdrKeyPresent"])
            self.assertFalse(record["authHeaderPresent"])
            self.assertEqual(set(record["questionIds"]), set(JEV_QUESTION_IDS))

        for question in questions:
            result = results[question.question_id]
            self.assertEqual(result.verdict, "ok")
            self.assertEqual(result.mode, "loopback")
            self.assertIn(result.choice, question.criteria)
            self.assertAlmostEqual(result.probability, result.probabilities[result.choice], delta=1e-6)
            self.assertAlmostEqual(math.fsum(result.probabilities.values()), 1.0, delta=1e-6)
            self.assertAlmostEqual(math.fsum(result.calibrated_probs.values()), 1.0, delta=1e-6)
            self.assertAlmostEqual(result.cost_usd, 0.0000245, places=9)
            self.assertGreater(result.usage.get("inputTokens", 0), 0)
            self.assertGreater(result.usage.get("outputTokens", 0), 0)

    def test_loopback_strictly_requires_http_127_0_0_1(self) -> None:
        bad_endpoints = [
            "http://localhost:9/v1/evaluate",
            "http://[::1]:9/v1/evaluate",
            "https://127.0.0.1:9/v1/evaluate",
            "http://127.0.0.1/v1/evaluate",
            "http://user@127.0.0.1:9/v1/evaluate",
            "https://ai-gateway.vercel.sh/v1/evaluate",
        ]
        for endpoint in bad_endpoints:
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                JevOrchClient(mode="loopback", endpoint=endpoint)

        questions = default_orchestration_questions(include_swap=False)
        missing = evaluate(questions, self._sample_state(), mode="loopback", endpoint=None, timeout_sec=0.1)
        self.assertEqual(missing["route_strategy"].verdict, "blocked")
        self.assertEqual(missing["route_strategy"].reason, "loopback_endpoint_required")

    def test_loopback_401_403_429_never_retry(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        cases = [
            ("401", "error", "http_401:auth_invalid"),
            ("403_plan_gate", "blocked", "http_403:plan_gate"),
            ("429", "error", "http_429:rate_limited"),
        ]
        for fault, expected_verdict, expected_reason in cases:
            with self.subTest(fault=fault), JevOrchMockServer(fault=fault) as server:
                results = evaluate(
                    questions,
                    self._sample_state(),
                    mode="loopback",
                    endpoint=server.url,
                    timeout_sec=1.5,
                )
                self.assertEqual(len(server.records), 1, f"unexpected retry for {fault}")
                for result in results.values():
                    self.assertEqual(result.verdict, expected_verdict)
                    self.assertEqual(result.reason, expected_reason)
                    self.assertIsNone(result.choice)

    def test_loopback_rejects_invalid_json_wrong_model_and_bad_probabilities(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        with _StaticResponseServer(b"not-json") as server:
            invalid_json = evaluate(
                questions,
                self._sample_state(),
                mode="loopback",
                endpoint=server.url,
                timeout_sec=1.0,
            )
        self.assertEqual(invalid_json["route_strategy"].verdict, "invalid_response")
        self.assertEqual(invalid_json["route_strategy"].reason, "invalid_json")

        with _StaticResponseServer({"model": "wrong/model", "answers": {}}) as server:
            wrong_model = evaluate(
                questions,
                self._sample_state(),
                mode="loopback",
                endpoint=server.url,
                timeout_sec=1.0,
            )
        self.assertEqual(wrong_model["route_strategy"].verdict, "invalid_response")
        self.assertEqual(wrong_model["route_strategy"].reason, "wrong_model")

        with JevOrchMockServer(fault="bad_prob_sum") as server:
            bad_probs = evaluate(
                questions,
                self._sample_state(),
                mode="loopback",
                endpoint=server.url,
                timeout_sec=1.0,
            )
        self.assertEqual(bad_probs["route_strategy"].verdict, "invalid_response")
        self.assertEqual(bad_probs["route_strategy"].reason, "invalid_prob_sum")

    def test_request_builder_omits_zdr_keys_and_redacts_sensitive_state(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        zdr_key = "zero" + "DataRetention"
        email_like = "user" + "@example.com"
        secret_like = "sk-" + "1234567890abcdef1234"
        payload = build_orch_jev_request(
            {
                "task_class": "python_script_edit",
                zdr_key: True,
                "transcript": "must be stripped",
                "note": f"contact {email_like} token {secret_like}",
            },
            questions,
        )
        key_names: list[str] = []

        def _walk(node: object) -> None:
            if isinstance(node, dict):
                for key, value in node.items():
                    key_names.append(str(key).lower())
                    _walk(value)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)

        _walk(payload)
        self.assertFalse(any("zdr" in key or "zerodata" in key for key in key_names))
        encoded = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("transcript", encoded)
        self.assertNotIn(email_like, encoded)
        self.assertNotIn(secret_like, encoded)
        self.assertEqual(payload["model"], JEV_MODEL_ID)
        self.assertEqual(payload["providerOptions"]["gateway"], {"only": ["typesafe-ai"]})

    def test_live_mode_fail_closed_before_network(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        client = JevOrchClient(mode="live", timeout_sec=0.2)

        with mock.patch.dict(os.environ, {"AWX_JEV_ALLOW_LIVE": "1"}):
            not_allowed = client.evaluate(questions, self._sample_state(), allow_live_spend=False)
        self.assertEqual(not_allowed["route_strategy"].verdict, "blocked")
        self.assertEqual(not_allowed["route_strategy"].reason, "live_spend_not_allowed")

        with mock.patch.dict(os.environ, {"AWX_JEV_ALLOW_LIVE": ""}):
            missing_flag = client.evaluate(questions, self._sample_state(), allow_live_spend=True)
        self.assertEqual(missing_flag["route_strategy"].verdict, "blocked")
        self.assertEqual(missing_flag["route_strategy"].reason, "env_live_flag_missing")

        env = {"AWX_JEV_ALLOW_LIVE": "1", "AWX_AGENT_SESSION": "unit-jev-orch"}
        with mock.patch.dict(os.environ, env):
            with mock.patch.object(jev_ledger, "gate", return_value="unit-refusal"):
                ledger_blocked = client.evaluate(
                    questions,
                    self._sample_state(),
                    campaign_id="camp-unit",
                    allow_live_spend=True,
                )
            self.assertEqual(ledger_blocked["route_strategy"].reason, "ledger_gate:unit-refusal")

            with mock.patch.object(jev_ledger, "gate", return_value=None), \
                 mock.patch.object(jev_campaign_budget, "preflight", return_value="cap-exceeded"), \
                 mock.patch.object(jev_campaign_budget, "reserve") as reserve_mock:
                budget_blocked = client.evaluate(
                    questions,
                    self._sample_state(),
                    campaign_id="camp-unit",
                    allow_live_spend=True,
                )
            self.assertEqual(budget_blocked["route_strategy"].reason, "budget_preflight:cap-exceeded")
            reserve_mock.assert_not_called()

            with mock.patch.object(jev_ledger, "gate", return_value=None), \
                 mock.patch.object(jev_campaign_budget, "preflight", return_value=None), \
                 mock.patch.object(jev_campaign_budget, "reserve", return_value={"ok": False, "reason": "cap-exceeded"}), \
                 mock.patch.object(client._wire, "_post_json") as post_mock:
                reserve_blocked = client.evaluate(
                    questions,
                    self._sample_state(),
                    campaign_id="camp-unit",
                    allow_live_spend=True,
                )
            self.assertEqual(reserve_blocked["route_strategy"].reason, "budget_reserve:cap-exceeded")
            post_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
