#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/swap_hazard.py."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import SwapHazardDecision  # noqa: E402
from scripts.orch import swap_hazard  # noqa: E402


class SwapHazardUnitTests(unittest.TestCase):
    def test_auth_and_rate_limit_codes_strictly_stop_without_retry(self) -> None:
        for code in (401, 403, 429):
            with self.subTest(code=code):
                decision = swap_hazard.evaluate_swap_hazard(
                    {"worker": "w-auth", "run_id": "r-auth"},
                    {"state": "FAILED", "httpStatus": code},
                    {"steps": 140, "cache_hit_pct": 5.0, "idle_seconds": 900},
                )
                self.assertIsInstance(decision, SwapHazardDecision)
                self.assertEqual(decision.action, "STOP_NO_RETRY")
                self.assertEqual(decision.continue_ev, -100.0)
                self.assertEqual(decision.reset_ev, -100.0)
                self.assertEqual(decision.sol_escalate_ev, -50.0)
                self.assertIn("no_retry_401_403_429_or_rate_limit", decision.signals)
                self.assertEqual(decision.compressed_context_hint, "")

    def test_auth_text_and_telemetry_status_are_fail_closed(self) -> None:
        for reason in ("http_429_rate_limit", "401 unauthorized", "403 forbidden"):
            with self.subTest(reason=reason):
                decision = swap_hazard.evaluate_atif_signals(
                    {"steps": 1, "cache_hit_pct": 90.0},
                    worker="w-reason",
                    run_id="r-reason",
                    state="FAILED",
                    reason=reason,
                )
                self.assertEqual(decision.action, "STOP_NO_RETRY")

        telemetry_status = swap_hazard.evaluate_swap_hazard(
            {"worker": "w-tel-status", "run_id": "r-tel-status"},
            {"state": "FAILED"},
            {"http_status": 429, "steps": 2},
        )
        self.assertEqual(telemetry_status.action, "STOP_NO_RETRY")

    def test_delivery_unknown_always_reconciles_before_ev_swap(self) -> None:
        decision = swap_hazard.evaluate_swap_hazard(
            {"worker": "w-delivery", "run_id": "r-delivery"},
            {"state": "DELIVERY_UNKNOWN"},
            {
                "steps": 120,
                "cache_hit_pct": 8.0,
                "tool_repeat_streak": 9,
                "identical_error_loop": 4,
                "duplicate_reads": 15,
                "scope_drift_count": 3,
                "unread_token_burn": 600_000,
                "idle_seconds": 900,
                "hot_loop_detected": True,
            },
        )
        self.assertEqual(decision.action, "RECONCILE_DELIVERY")
        self.assertEqual(decision.reset_ev, -50.0)
        self.assertEqual(decision.sol_escalate_ev, -50.0)
        self.assertIn("exact_id_receipt_required", decision.signals)
        self.assertEqual(decision.compressed_context_hint, "")

    def test_done_states_keep_or_verify_before_replacement(self) -> None:
        accepted = swap_hazard.evaluate_swap_hazard(
            {"worker": "w-done", "run_id": "r-done"},
            {"state": "DONE", "accepted": True, "acceptanceStatus": "PASS"},
            {"steps": 90, "cache_hit_pct": 10.0},
        )
        self.assertEqual(accepted.action, "KEEP_ACCEPTED")

        unconfirmed = swap_hazard.evaluate_swap_hazard(
            {"worker": "w-unconfirmed", "run_id": "r-unconfirmed"},
            {"state": "DONE", "accepted": False, "acceptanceStatus": "UNVERIFIED"},
            {"steps": 90, "cache_hit_pct": 10.0},
        )
        self.assertEqual(unconfirmed.action, "VERIFY_FIRST")

    def test_healthy_live_worker_keeps_with_highest_continue_ev(self) -> None:
        decision = swap_hazard.evaluate_atif_signals(
            {
                "steps": 14,
                "cache_hit_pct": 76.0,
                "tool_repeat_streak": 0,
                "identical_error_loop": 0,
                "duplicate_reads": 0,
                "scope_drift_count": 0,
                "unread_token_burn": 0,
                "idle_seconds": 10,
            },
            worker="w-healthy",
            run_id="r-healthy",
        )
        self.assertEqual(decision.action, "KEEP")
        self.assertGreaterEqual(decision.survival_prob, 0.9)
        self.assertGreater(decision.continue_ev, decision.reset_ev)
        self.assertGreater(decision.continue_ev, decision.sol_escalate_ev)
        self.assertEqual(decision.compressed_context_hint, "")

    def test_hot_loop_compaction_decision_includes_replaces_hint(self) -> None:
        decision = swap_hazard.evaluate_atif_signals(
            {
                "steps": 84,
                "cache_hit_pct": 22.0,
                "tool_repeat_streak": 6,
                "identical_error_loop": 1,
                "duplicate_reads": 8,
                "scope_drift_count": 0,
                "unread_token_burn": 360_000,
                "idle_seconds": 360,
                "hot_loop_detected": True,
            },
            worker="w-hot",
            run_id="run-hot-5",
        )
        self.assertEqual(decision.action, "COMPACT_RESPAWN")
        self.assertGreater(decision.reset_ev, decision.continue_ev)
        self.assertGreaterEqual(decision.reset_ev, decision.sol_escalate_ev)
        self.assertIn("replaces=run-hot-5", decision.compressed_context_hint)
        self.assertIn("hot_loop_detected", decision.signals)

    def test_scope_drift_and_error_loop_prefer_hot_swap_sol(self) -> None:
        decision = swap_hazard.evaluate_atif_signals(
            {
                "steps": 90,
                "cache_hit_pct": 18.0,
                "tool_repeat_streak": 0,
                "identical_error_loop": 3,
                "duplicate_reads": 0,
                "scope_drift_count": 2,
                "unread_token_burn": 0,
                "idle_seconds": 400,
            },
            worker="w-drift",
            run_id="run-drift-6",
        )
        self.assertEqual(decision.action, "HOT_SWAP_SOL")
        self.assertGreater(decision.sol_escalate_ev, decision.reset_ev)
        self.assertEqual(decision.compressed_context_hint, "")

    def test_real_atif_export_shape_is_normalized(self) -> None:
        telemetry = {
            "total_steps": "84",
            "normalized_cache_pct": "22.0",
            "hot_loop_detected": True,
            "metrics": {
                "tool_repeat_streak": "6",
                "identical_error_loop": 1,
                "duplicate_reads": 8,
                "scope_drift_count": 0,
                "unread_token_burn": 360_000,
                "idle_seconds": 360,
            },
        }
        normalized = swap_hazard.normalize_atif_signals(telemetry)
        self.assertEqual(normalized["steps"], 84)
        self.assertEqual(normalized["cache_hit_pct"], 22.0)
        self.assertEqual(normalized["tool_repeat_streak"], 6)
        self.assertEqual(normalized["unread_token_burn"], 360_000)
        self.assertEqual(normalized["idle_seconds"], 360.0)
        self.assertTrue(normalized["hot_loop"])

        decision = swap_hazard.evaluate_swap_hazard(
            {"worker": "w-atif", "run_id": "r-atif"},
            {"state": "RUNNING"},
            telemetry,
        )
        self.assertEqual(decision.action, "COMPACT_RESPAWN")
        self.assertIn("replaces=r-atif", decision.compressed_context_hint)

    def test_error_loop_bool_and_signal_overrides_are_canonicalized(self) -> None:
        normalized = swap_hazard.normalize_atif_signals(
            {"error_loop": True, "metrics": {"total_steps": 12}},
            steps=20,
            cache_hit_pct="81.5",
            scope_drift_count="1",
        )
        self.assertEqual(normalized["steps"], 20)
        self.assertEqual(normalized["cache_hit_pct"], 81.5)
        self.assertEqual(normalized["identical_error_loop"], 2)
        self.assertEqual(normalized["scope_drift_count"], 1)

    def test_decision_serializes_through_contract_dataclass(self) -> None:
        decision = swap_hazard.evaluate_atif_signals(
            {"steps": 2, "cache_hit_pct": 90.0}, worker="w-dict", run_id="r-dict"
        )
        row = decision.to_dict()
        for key in (
            "worker",
            "run_id",
            "survival_prob",
            "continue_ev",
            "reset_ev",
            "sol_escalate_ev",
            "action",
            "signals",
            "reason",
            "compressed_context_hint",
        ):
            self.assertIn(key, row)
        self.assertEqual(row["worker"], "w-dict")
        self.assertEqual(row["run_id"], "r-dict")


if __name__ == "__main__":
    unittest.main()
