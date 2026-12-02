#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/jev_orch_mock.py."""
from __future__ import annotations

import json
import math
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.orch.contracts import JEV_MODEL_ID, JEV_QUESTION_IDS  # noqa: E402
from scripts.orch.dyn.jev_wire import JevOrchClient, default_orchestration_questions  # noqa: E402
from scripts.orch.jev_orch_mock import FAULT_SCENARIOS, JevOrchMockServer  # noqa: E402


def _post_json(url: str, payload: dict[str, Any], *, timeout: float = 2.0, header_value: str | None = None) -> tuple[int, dict[str, Any], Any]:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if header_value is not None:
        headers["Authorization"] = header_value
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(262_144)
            return int(response.status), json.loads(raw.decode("utf-8")), response.headers
    except urllib.error.HTTPError as exc:
        raw = exc.read(65_536)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            body = {"rawBytes": len(raw)}
        return int(exc.code), body, exc.headers


def _sample_state() -> dict[str, Any]:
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


def _choice_payload(state: dict[str, Any] | None = None) -> dict[str, Any]:
    questions = default_orchestration_questions(include_swap=True)
    return {
        "model": JEV_MODEL_ID,
        "state": state if state is not None else _sample_state(),
        "questions": {question.question_id: question.to_wire() for question in questions},
        "providerOptions": {"gateway": {"only": ["typesafe-ai"]}},
    }


class JevOrchMockServerTests(unittest.TestCase):
    def test_ephemeral_loopback_binding_and_non_loopback_rejection(self) -> None:
        with JevOrchMockServer(port=0) as server:
            self.assertGreater(server.port, 0)
            self.assertTrue(server.url.startswith(f"http://127.0.0.1:{server.port}/"))
            self.assertEqual(server._httpd.server_address[0], "127.0.0.1")
        for host in ("0.0.0.0", "localhost", "::1", "example.com"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                JevOrchMockServer(host=host)

    def test_all_six_choice_questions_roundtrip_wire_contract(self) -> None:
        questions = default_orchestration_questions(include_swap=True)
        self.assertEqual([question.question_id for question in questions], list(JEV_QUESTION_IDS))
        header_marker = "synthetic-header-marker-not-a-credential"
        with JevOrchMockServer(cost_usd="0.0000245") as server:
            status, body, _headers = _post_json(server.url, _choice_payload(), header_value=header_marker)
            self.assertEqual(status, 200)
            self.assertEqual(body.get("model"), JEV_MODEL_ID)
            answers = body.get("answers")
            self.assertIsInstance(answers, dict)
            self.assertEqual(set(answers), set(JEV_QUESTION_IDS))
            for question in questions:
                answer = answers[question.question_id]
                self.assertEqual(answer.get("type"), "choice")
                self.assertIn(answer.get("choice"), question.criteria)
                probs = answer.get("probabilities")
                self.assertIsInstance(probs, dict)
                self.assertEqual(set(probs), set(question.criteria))
                self.assertAlmostEqual(math.fsum(float(v) for v in probs.values()), 1.0, delta=1e-6)
                self.assertAlmostEqual(float(answer.get("probability")), float(probs[answer["choice"]]), delta=1e-8)
                self.assertTrue(all(0.0 <= float(v) <= 1.0 for v in probs.values()))
            usage = body.get("usage")
            self.assertIsInstance(usage.get("inputTokens"), int)
            self.assertIsInstance(usage.get("outputTokens"), int)
            self.assertGreater(usage["inputTokens"], 0)
            self.assertGreater(usage["outputTokens"], 0)
            self.assertEqual(usage.get("totalTokens"), usage["inputTokens"] + usage["outputTokens"])
            self.assertEqual(body["providerMetadata"]["gateway"]["cost"], "0.0000245")

            self.assertEqual(len(server.records), 1)
            record = server.records[0]
            self.assertEqual(record["path"], "/v1/evaluate")
            self.assertEqual(set(record["questionIds"]), set(JEV_QUESTION_IDS))
            self.assertEqual(record["questionCount"], len(JEV_QUESTION_IDS))
            self.assertFalse(record["zdrKeyPresent"])
            self.assertTrue(record["authHeaderPresent"])
            self.assertNotIn("body", record)
            self.assertNotIn("raw", record)
            self.assertNotIn("Authorization", record)
            self.assertNotIn(header_marker, json.dumps(server.records, ensure_ascii=False))

    def test_existing_loopback_client_accepts_mock_distribution(self) -> None:
        questions = default_orchestration_questions(include_swap=True)
        with JevOrchMockServer(cost_usd="0.0000197") as server:
            client = JevOrchClient(mode="loopback", endpoint=server.url, timeout_sec=2.0)
            results = client.evaluate(_sample_state(), questions)
        self.assertEqual(len(results), len(JEV_QUESTION_IDS))
        for question in questions:
            result = results[question.question_id]
            self.assertEqual(result.verdict, "ok")
            self.assertEqual(result.mode, "loopback")
            self.assertIn(result.choice, question.criteria)
            self.assertAlmostEqual(math.fsum(result.probabilities.values()), 1.0, delta=1e-6)
            self.assertAlmostEqual(result.probability, result.probabilities[result.choice], delta=1e-6)
            self.assertEqual(result.cost_usd, 0.0000197)
            self.assertGreater(result.usage.get("inputTokens", 0), 0)
            self.assertGreater(result.usage.get("outputTokens", 0), 0)

    def test_distributions_move_with_empirical_state(self) -> None:
        healthy = _sample_state()
        degraded = {
            **healthy,
            "repeated_failures": 4,
            "hot_loop": True,
            "stall_sec": 450.0,
            "posterior_accept_mean": 0.25,
        }
        with JevOrchMockServer() as server:
            _status_ok, healthy_body, _headers = _post_json(server.url, _choice_payload(healthy))
            _status_bad, degraded_body, _headers = _post_json(server.url, _choice_payload(degraded))
        healthy_success = healthy_body["answers"]["task_success_likelihood"]["probabilities"]
        degraded_success = degraded_body["answers"]["task_success_likelihood"]["probabilities"]
        self.assertGreater(healthy_success["HIGH"], degraded_success["HIGH"])
        self.assertGreater(degraded_success["LOW"], healthy_success["LOW"])
        self.assertEqual(healthy_body["answers"]["swap_or_keep"]["choice"], "KEEP")
        self.assertEqual(degraded_body["answers"]["swap_or_keep"]["choice"], "ESCALATE_SOL")

    def test_boolean_and_score_primitives_return_structured_distributions(self) -> None:
        payload = _choice_payload()
        payload["questions"] = {
            "task_success_likelihood": {
                "type": "boolean",
                "instructions": "Will the first pass complete?",
            },
            "priority_recalibration": {
                "type": "score",
                "min": 0,
                "max": 1,
                "instructions": "Score blocker pressure.",
            },
        }
        with JevOrchMockServer() as server:
            status, body, _headers = _post_json(server.url, payload)
        self.assertEqual(status, 200)
        boolean_answer = body["answers"]["task_success_likelihood"]
        self.assertEqual(boolean_answer["type"], "boolean")
        self.assertIsInstance(boolean_answer["value"], bool)
        self.assertGreaterEqual(boolean_answer["probability"], 0.0)
        self.assertLessEqual(boolean_answer["probability"], 1.0)
        self.assertAlmostEqual(math.fsum(boolean_answer["probabilities"].values()), 1.0, delta=1e-6)

        score_answer = body["answers"]["priority_recalibration"]
        self.assertEqual(score_answer["type"], "score")
        self.assertIsInstance(score_answer["score"], (int, float))
        self.assertGreaterEqual(score_answer["score"], 0.0)
        self.assertLessEqual(score_answer["score"], 1.0)
        self.assertGreaterEqual(score_answer["probability"], 0.0)
        self.assertLessEqual(score_answer["probability"], 1.0)
        self.assertAlmostEqual(math.fsum(score_answer["probabilities"].values()), 1.0, delta=1e-6)

    def test_http_fault_scenarios_and_bad_probability_sum_are_injectable(self) -> None:
        self.assertEqual(set(FAULT_SCENARIOS), {"401", "403_plan_gate", "429", "timeout", "bad_prob_sum"})
        cases = (
            ("401", 401, "auth_invalid", None),
            ("403_plan_gate", 403, "plan_gate", None),
            ("429", 429, "rate_limited", "1"),
        )
        for fault, expected_status, expected_code, retry_after in cases:
            with self.subTest(fault=fault), JevOrchMockServer(fault=fault) as server:
                status, body, headers = _post_json(server.url, _choice_payload())
                self.assertEqual(status, expected_status)
                self.assertEqual(body["error"]["code"], expected_code)
                if retry_after is None:
                    self.assertIsNone(headers.get("Retry-After"))
                else:
                    self.assertEqual(headers.get("Retry-After"), retry_after)
                self.assertEqual(len(server.records), 1)
                self.assertEqual(server.records[0]["status"], expected_status)

        with JevOrchMockServer(fault="bad_prob_sum") as server:
            status, body, _headers = _post_json(server.url, _choice_payload())
            self.assertEqual(status, 200)
            for answer in body["answers"].values():
                self.assertGreater(abs(math.fsum(answer["probabilities"].values()) - 1.0), 1e-6)

    def test_timeout_scenario_hangs_past_client_deadline(self) -> None:
        with JevOrchMockServer(fault="timeout", timeout_delay_sec=0.35) as server:
            started = time.monotonic()
            try:
                _post_json(server.url, _choice_payload(), timeout=0.06)
                self.fail("timeout scenario unexpectedly returned before the client deadline")
            except (TimeoutError, urllib.error.URLError, ConnectionError, OSError):
                pass
            self.assertLess(time.monotonic() - started, 0.30)
            self.assertEqual(len(server.records), 1)
            self.assertEqual(server.records[0]["status"], 504)
            self.assertEqual(server.records[0]["fault"], "timeout")

    def test_zdr_presence_refused_without_retaining_secret_or_body_values(self) -> None:
        payload = _choice_payload({"task_class": "python_script_edit", "note": "synthetic-body-marker"})
        zdr_key = "zero" + "DataRetention"
        payload["providerOptions"]["gateway"][zdr_key] = bool(0)
        header_marker = "synthetic-header-marker"
        with JevOrchMockServer() as server:
            status, body, _headers = _post_json(server.url, payload, header_value=header_marker)
            self.assertEqual(status, 403)
            self.assertEqual(body["error"]["code"], "plan_gate")
            self.assertIn("hobby", body["error"]["message"])
            self.assertEqual(len(server.records), 1)
            record = server.records[0]
            self.assertTrue(record["zdrKeyPresent"])
            self.assertTrue(record["authHeaderPresent"])
            retained = json.dumps(server.records, ensure_ascii=False)
            self.assertNotIn(header_marker, retained)
            self.assertNotIn("synthetic-body-marker", retained)
            self.assertNotIn("body", record)
            self.assertNotIn("raw", record)

    def test_invalid_wire_shape_and_method_are_bounded(self) -> None:
        with JevOrchMockServer() as server:
            bad_payload = _choice_payload()
            bad_payload["model"] = "other-provider/other-model"
            status, body, _headers = _post_json(server.url, bad_payload)
            self.assertEqual(status, 400)
            self.assertEqual(body["error"]["type"], "bad_request_shape")

            request = urllib.request.Request(server.url, method="GET")
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(request, timeout=2.0)
            self.assertEqual(ctx.exception.code, 405)


if __name__ == "__main__":
    unittest.main()
