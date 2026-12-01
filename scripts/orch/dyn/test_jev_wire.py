#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/dyn/jev_mock.py and scripts/orch/dyn/jev_wire.py."""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.orch.contracts import JEV_MODEL_ID, JEV_QUESTION_IDS  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from scripts.orch.dyn.jev_wire import (  # noqa: E402
    JevOrchClient,
    build_orch_jev_request,
    default_orchestration_questions,
)


class JevWireTests(unittest.TestCase):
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

    def test_loopback_roundtrip_all_six_questions(self) -> None:
        questions = default_orchestration_questions(include_swap=True)
        self.assertEqual([q.question_id for q in questions], list(JEV_QUESTION_IDS))
        with JevOrchMockServer(cost_usd="0.0000245") as srv:
            client = JevOrchClient(mode="loopback", endpoint=srv.url, timeout_sec=2.0)
            results = client.evaluate(self._sample_state(), questions)
            self.assertEqual(len(srv.records), 1)
            rec = srv.records[0]
            self.assertEqual(rec["path"], "/v1/evaluate")
            self.assertFalse(rec["zdrKeyPresent"])
            self.assertEqual(set(rec["questionIds"]), set(JEV_QUESTION_IDS))
            self.assertNotIn("body", rec)
            self.assertNotIn("Authorization", rec)
        for q in questions:
            res = results[q.question_id]
            self.assertEqual(res.verdict, "ok")
            self.assertEqual(res.mode, "loopback")
            self.assertIn(res.choice, q.criteria)
            self.assertAlmostEqual(math.fsum(res.probabilities.values()), 1.0, delta=1e-6)
            self.assertAlmostEqual(math.fsum(res.calibrated_probs.values()), 1.0, delta=1e-6)
            self.assertAlmostEqual(res.probability, res.probabilities[res.choice], delta=1e-6)
            self.assertAlmostEqual(res.cost_usd, 0.0000245, places=9)
            self.assertGreater(res.usage.get("inputTokens", 0), 0)
            self.assertGreater(res.usage.get("outputTokens", 0), 0)

    def test_fault_modes_no_retry(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        cases = [
            ("401", "error", "http_401:auth_invalid"),
            ("403_plan_gate", "blocked", "http_403:plan_gate"),
            ("429", "error", "http_429:rate_limited"),
            ("bad_prob_sum", "invalid_response", "invalid_prob_sum"),
        ]
        for fault, exp_verdict, exp_reason in cases:
            with self.subTest(fault=fault):
                with JevOrchMockServer(fault=fault) as srv:
                    client = JevOrchClient(mode="loopback", endpoint=srv.url, timeout_sec=1.5)
                    results = client.evaluate(self._sample_state(), questions)
                    self.assertEqual(len(srv.records), 1, f"unexpected retry for {fault}")
                    for res in results.values():
                        self.assertEqual(res.verdict, exp_verdict)
                        self.assertEqual(res.reason, exp_reason)
                        self.assertIsNone(res.choice)

    def test_timeout_fault_no_retry(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        with JevOrchMockServer(fault="timeout", timeout_delay_sec=1.2) as srv:
            client = JevOrchClient(mode="loopback", endpoint=srv.url, timeout_sec=0.12)
            results = client.evaluate(self._sample_state(), questions)
            self.assertEqual(len(srv.records), 1)
            for res in results.values():
                self.assertEqual(res.verdict, "error")
                self.assertEqual(res.reason, "timeout")
                self.assertIsNone(res.choice)

    def test_zdr_refused_by_mock_and_request_builder(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        zdr_key = "zero" + "DataRetention"
        zdr_flag = bool(1)
        bad_wire = {
            "model": JEV_MODEL_ID,
            "state": {"task_class": "python_script_edit"},
            "questions": {q.question_id: q.to_wire() for q in questions},
            "providerOptions": {"gateway": {"only": ["typesafe-ai"], zdr_key: zdr_flag}},
        }
        with JevOrchMockServer() as srv:
            req = urllib.request.Request(
                srv.url,
                data=json.dumps(bad_wire).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": "Bearer secret-ignored"},
                method="POST",
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(req, timeout=2.0)
            self.assertEqual(ctx.exception.code, 403)
            body = json.loads(ctx.exception.read().decode("utf-8"))
            self.assertEqual(body["error"]["code"], "plan_gate")
            self.assertTrue(srv.records[0]["zdrKeyPresent"])
            self.assertTrue(srv.records[0]["authHeaderPresent"])
            self.assertNotIn("secret-ignored", json.dumps(srv.records))

    def test_request_builder_redaction_and_size_guard(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        dirty_state = {
            "task_class": "python_script_edit",
            "transcript": "must be stripped",
            "history": ["secret history"],
            "note": "contact user@example.com token sk-1234567890abcdef1234",
            "zero" + "DataRetention": bool(1),
        }
        payload = build_orch_jev_request(dirty_state, questions)
        self.assertNotIn("transcript", payload["state"])
        self.assertNotIn("history", payload["state"])
        self.assertNotIn("sk-1234567890abcdef1234", payload["state"]["note"])
        self.assertNotIn("user@example.com", payload["state"]["note"])
        self.assertEqual(payload["providerOptions"]["gateway"], {"only": ["typesafe-ai"]})

        with self.assertRaises(ValueError) as ctx:
            build_orch_jev_request({"items": [f"entry-{i:04d}" for i in range(900)]}, questions)
        self.assertIn("size-state", str(ctx.exception))

    def test_off_and_local_calibrated_modes(self) -> None:
        questions = default_orchestration_questions(include_swap=True)
        off_res = JevOrchClient(mode="off").evaluate(self._sample_state(), questions)
        self.assertEqual(off_res["route_strategy"].reason, "mode_off_baseline")
        self.assertEqual(off_res["route_strategy"].verdict, "ok")

        healthy = self._sample_state()
        degraded = {**healthy, "repeated_failures": 4, "hot_loop": True, "stall_sec": 450.0}
        cal_client = JevOrchClient(mode="local_calibrated")
        res_ok = cal_client.evaluate(healthy, questions)
        res_bad = cal_client.evaluate(degraded, questions)
        self.assertGreater(
            res_ok["task_success_likelihood"].calibrated_probs["HIGH"],
            res_bad["task_success_likelihood"].calibrated_probs["HIGH"],
        )
        self.assertEqual(res_bad["swap_or_keep"].choice, "ESCALATE_SOL")
        self.assertAlmostEqual(
            math.fsum(res_bad["swap_or_keep"].calibrated_probs.values()), 1.0, delta=1e-6
        )

    def test_loopback_host_enforcement(self) -> None:
        with self.assertRaises(ValueError):
            JevOrchClient(mode="loopback", endpoint="https://ai-gateway.vercel.sh/v1/evaluate")
        questions = default_orchestration_questions(include_swap=False)
        blocked = JevOrchClient(
            mode="loopback", endpoint="http://127.0.0.1:59999/v1/evaluate", allow_loopback=False
        ).evaluate(self._sample_state(), questions)
        self.assertEqual(blocked["route_strategy"].verdict, "blocked")
        self.assertEqual(blocked["route_strategy"].reason, "loopback_disabled")

    def _live_env_vars(self, tmp: str) -> dict[str, str | None]:
        prev = {k: os.environ.get(k) for k in ("AWX_JEV_ALLOW_LIVE", "AWX_AGENT_SESSION", "AWX_JEV_CAMPAIGN_DIR", "AWX_JEV_LEDGER")}
        os.environ["AWX_JEV_ALLOW_LIVE"] = "1"
        os.environ["AWX_AGENT_SESSION"] = "test-live-gate"
        os.environ["AWX_JEV_CAMPAIGN_DIR"] = tmp
        os.environ["AWX_JEV_LEDGER"] = str(Path(tmp) / "ledger.jsonl")
        return prev

    def _restore_env(self, prev: dict[str, str | None]) -> None:
        for key, val in prev.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    def test_live_mode_fail_closed_gates(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        client = JevOrchClient(mode="live")
        res_flag = client.evaluate(self._sample_state(), questions, allow_live_spend=False)
        self.assertEqual(res_flag["route_strategy"].verdict, "blocked")
        self.assertEqual(res_flag["route_strategy"].reason, "live_spend_not_allowed")

        prev_live = os.environ.pop("AWX_JEV_ALLOW_LIVE", None)
        try:
            res_env = client.evaluate(self._sample_state(), questions, allow_live_spend=True)
            self.assertEqual(res_env["route_strategy"].verdict, "blocked")
            self.assertEqual(res_env["route_strategy"].reason, "env_live_flag_missing")
            with tempfile.TemporaryDirectory() as tmp:
                prev = self._live_env_vars(tmp)
                try:
                    res_expired = client.evaluate(
                        self._sample_state(), questions, campaign_id="camp-1", allow_live_spend=True
                    )
                    self.assertEqual(res_expired["route_strategy"].verdict, "blocked")
                    self.assertEqual(res_expired["route_strategy"].reason, "ledger_gate:period-ended")
                finally:
                    self._restore_env(prev)
        finally:
            if prev_live is not None:
                os.environ["AWX_JEV_ALLOW_LIVE"] = prev_live

    def test_live_mode_campaign_budget_fail_closed(self) -> None:
        from unittest import mock
        from scripts import jev_campaign_budget
        from scripts.apikit import jev_ledger

        questions = default_orchestration_questions(include_swap=False)
        client = JevOrchClient(mode="live")
        with tempfile.TemporaryDirectory() as tmp:
            prev = self._live_env_vars(tmp)
            try:
                with mock.patch.object(jev_ledger, "gate", return_value=None):
                    res_nocamp = client.evaluate(self._sample_state(), questions, allow_live_spend=True)
                    self.assertEqual(res_nocamp["route_strategy"].reason, "campaign_id_missing")
                    res_nopol = client.evaluate(
                        self._sample_state(), questions, campaign_id="missing-camp", allow_live_spend=True
                    )
                    self.assertEqual(res_nopol["route_strategy"].reason, "budget_preflight:policy-missing")
                    pol_src = Path(tmp) / "pol.json"
                    pol_src.write_text(json.dumps({
                        "approval_ref": "TEST-ADD", "campaign_id": "camp-full", "policy_revision": "1",
                        "startedAtUtc": "2026-11-28T00:00:00Z", "target_usd": "0.0001",
                        "hard_cap_usd": "0.0001", "allowed_providers": ["jev"],
                        "allowed_models": [JEV_MODEL_ID], "max_calls": 5, "planHash": "SYNTH",
                    }), encoding="utf-8")
                    jev_campaign_budget.init_policy("camp-full", pol_src, directory=tmp)
                    res_cap = client.evaluate(
                        self._sample_state(), questions, campaign_id="camp-full", allow_live_spend=True
                    )
                    self.assertEqual(res_cap["route_strategy"].verdict, "blocked")
                    self.assertEqual(res_cap["route_strategy"].reason, "budget_reserve:cap-exceeded")

                    # mark_dispatched refusal/noop must block BEFORE any outbound HTTP call
                    with mock.patch.object(jev_campaign_budget, "reserve", return_value={"ok": True}), \
                         mock.patch.object(jev_campaign_budget, "mark_dispatched", return_value={"ok": False, "noop": True, "reason": "already_dispatched"}), \
                         mock.patch.dict(os.environ, {"AI_GATEWAY_API_KEY": "synth-" + "z" * 24}), \
                         mock.patch.object(client, "_post_json") as post_mock:
                        res_disp = client.evaluate(self._sample_state(), questions, campaign_id="camp-full", allow_live_spend=True)
                    post_mock.assert_not_called()
                    self.assertEqual(res_disp["route_strategy"].verdict, "blocked")
            finally:
                self._restore_env(prev)

    def test_redaction_strips_bearer_and_sensitive_keys_and_rejects_out_of_criteria_probs(self) -> None:
        questions = default_orchestration_questions(include_swap=False)
        req = build_orch_jev_request(
            {
                "task_class": "python_script_edit",
                "note": "Authorization=Bearer synth_tok_12345 Authorization=\"quoted_tok_abc\" Authorization: Bearer \"spaced\\\"_esc1\" Authorization: 'single\\'tok' Bearer \"b\\\"_esc2\" Authorization:\nAuthorization: blank_next Authorization:  Authorization: sp_next Authorization: c1 Authorization: Bearer c2 and sk-short99",
                "auth_token": "should-be-dropped",
                "custom_secret": "drop-me",
            },
            questions,
        )
        raw = json.dumps(req)
        for leaked in ("synth_tok_12345", "quoted_tok_abc", "spaced", "_esc1", "single", "tok", "_esc2", "blank_next", "sp_next", "c1", "c2", "sk-short99", "should-be-dropped", "drop-me"):
            self.assertNotIn(leaked, raw)

        with JevOrchMockServer(
            overrides={"task_success_likelihood": {"choice": "HIGH", "probabilities": {"HIGH": 0.1, "OUT_OF_CRITERIA": 0.9}}}
        ) as srv:
            ans = JevOrchClient(mode="loopback", endpoint=srv.url).evaluate({}, [q for q in questions if q.question_id == "task_success_likelihood"])
        self.assertEqual(ans["task_success_likelihood"].verdict, "invalid_response")
        self.assertEqual(ans["task_success_likelihood"].reason, "probabilities_outside_criteria")


if __name__ == "__main__":
    unittest.main()
