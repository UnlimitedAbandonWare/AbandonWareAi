#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/rebalance_dynamic_bridge.py."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch import rebalance_dynamic_bridge as bridge  # noqa: E402
from scripts.orch.contracts import SwapHazardDecision  # noqa: E402


def hot_loop_telemetry() -> dict:
    return {
        "steps": 84,
        "cache_hit_pct": 22.0,
        "tool_repeat_streak": 6,
        "identical_error_loop": 1,
        "duplicate_reads": 8,
        "scope_drift_count": 0,
        "unread_token_burn": 360_000,
        "idle_seconds": 360,
        "hot_loop_detected": True,
    }


def drift_telemetry() -> dict:
    return {
        "steps": 90,
        "cache_hit_pct": 18.0,
        "tool_repeat_streak": 0,
        "identical_error_loop": 3,
        "duplicate_reads": 0,
        "scope_drift_count": 2,
        "unread_token_burn": 0,
        "idle_seconds": 400,
    }


class RebalanceDynamicBridgeTests(unittest.TestCase):
    def test_auth_and_rate_limit_invariants_stop_without_retry(self) -> None:
        for code in (401, 403, 429):
            with self.subTest(code=code):
                decision = bridge.evaluate_rebalance_hazard(
                    {"worker": "w-auth", "run_id": "r-auth"},
                    {"state": "FAILED", "httpStatus": code},
                    hot_loop_telemetry(),
                )
                self.assertIsInstance(decision, SwapHazardDecision)
                self.assertEqual(decision.action, "STOP_NO_RETRY")
                self.assertIn("no_retry_401_403_429_or_rate_limit", decision.signals)
                self.assertEqual(decision.compressed_context_hint, "")

    def test_delivery_unknown_invariant_reconciles_before_replacement(self) -> None:
        decision = bridge.evaluate_rebalance_hazard(
            {"worker": "w-delivery", "run_id": "r-delivery"},
            {"state": "DELIVERY_UNKNOWN"},
            hot_loop_telemetry(),
        )
        self.assertEqual(decision.action, "RECONCILE_DELIVERY")
        self.assertIn("exact_id_receipt_required", decision.signals)
        self.assertEqual(decision.compressed_context_hint, "")

    def test_compact_respawn_handoff_has_replaces_and_1200_char_cap(self) -> None:
        decision = bridge.evaluate_rebalance_hazard(
            {"worker": "w-hot", "run_id": "run-hot-5", "allowed_paths": ["scripts/example.py"]},
            {"state": "RUNNING", "idle_seconds": 360},
            hot_loop_telemetry(),
        )
        self.assertEqual(decision.action, "COMPACT_RESPAWN")
        hint = decision.compressed_context_hint
        self.assertTrue(hint.startswith("replaces=run-hot-5"))
        self.assertIn("mode=compact_respawn", hint)
        self.assertIn("hot_loop_detected", hint)
        self.assertLessEqual(len(hint), bridge.MAX_HANDOFF_CHARS)

    def test_hot_swap_recommends_sol_specialist_with_replaces_handoff(self) -> None:
        decision = bridge.evaluate_rebalance_hazard(
            {"worker": "w-drift", "run_id": "run-drift-6"},
            {"state": "RUNNING", "idle_seconds": 400},
            drift_telemetry(),
        )
        self.assertEqual(decision.action, "HOT_SWAP_SOL")
        hint = decision.compressed_context_hint
        self.assertTrue(hint.startswith("replaces=run-drift-6"))
        self.assertIn("mode=hot_swap_sol", hint)
        self.assertIn("specialist=codex:gpt-6.2-sol", hint)
        self.assertLessEqual(len(hint), bridge.MAX_HANDOFF_CHARS)

    def test_manual_oversized_handoff_is_truncated_but_keeps_replaces_prefix(self) -> None:
        decision = SwapHazardDecision(
            worker="w-long",
            run_id="r" * 1800,
            survival_prob=0.1,
            continue_ev=-1.0,
            reset_ev=10.0,
            sol_escalate_ev=5.0,
            action="COMPACT_RESPAWN",
            signals=["s" * 1800],
        )
        hint = bridge.suggest_compact_handoff(decision, {"run_id": "x" * 1800}, limit=bridge.MAX_HANDOFF_CHARS)
        self.assertTrue(hint.startswith("replaces="))
        self.assertLessEqual(len(hint), bridge.MAX_HANDOFF_CHARS)
        small = bridge.suggest_compact_handoff(decision, {"run_id": "x" * 1800}, limit=64)
        self.assertTrue(small.startswith("replaces="))
        self.assertLessEqual(len(small), 64)

    def test_default_enrichment_preserves_legacy_action_and_input_object(self) -> None:
        worker = {"worker": "w-live", "run_id": "run-live"}
        status = {"state": "RUNNING", "idle_seconds": 360}
        legacy = {"action": "WAIT_IN_FLIGHT", "retrySafe": False, "readyToRespawn": False}
        before = json.dumps(legacy, sort_keys=True)
        out = bridge.enrich_rebalance_health(worker, status, legacy, hot_loop_telemetry(), opt_in=False)
        self.assertEqual(json.dumps(legacy, sort_keys=True), before)
        self.assertEqual(out["action"], "WAIT_IN_FLIGHT")
        self.assertEqual(out["swapHazard"]["action"], "COMPACT_RESPAWN")
        self.assertEqual(out["swapHazard"]["rebalancerAction"], "WAIT_IN_FLIGHT")
        self.assertFalse(out["dynamicBridge"]["applied"])

    def test_opt_in_applies_compact_recommendation_for_live_in_flight_worker(self) -> None:
        out = bridge.enrich_rebalance_health(
            {"worker": "w-live", "run_id": "run-live"},
            {"state": "RUNNING", "idle_seconds": 360},
            {"action": "WAIT_IN_FLIGHT", "state": "RUNNING", "retrySafe": False, "readyToRespawn": False},
            hot_loop_telemetry(),
            opt_in=True,
        )
        self.assertEqual(out["action"], "RECOMMEND_COMPACT_REPLACE")
        self.assertTrue(out["dynamicBridge"]["applied"])
        self.assertFalse(out["readyToRespawn"])
        self.assertFalse(out["retrySafe"])

    def test_opt_in_hot_swap_maps_to_sol_escalation_with_specialist_metadata(self) -> None:
        out = bridge.enrich_rebalance_health(
            {"worker": "w-drift", "run_id": "run-drift-6"},
            {"state": "RUNNING", "idle_seconds": 400},
            {"action": "WAIT_IN_FLIGHT", "state": "RUNNING", "retrySafe": False, "readyToRespawn": False},
            drift_telemetry(),
            opt_in=True,
        )
        self.assertEqual(out["swapHazard"]["action"], "HOT_SWAP_SOL")
        self.assertEqual(out["action"], "ESCALATE_SOL")
        self.assertEqual(out["swapHazard"]["specialist"]["agentId"], "codex:gpt-6.2-sol")
        self.assertEqual(out["swapHazard"]["specialist"]["model"], "gpt-6.2-sol")

    def test_invariant_blocks_enforced_even_without_dynamic_opt_in(self) -> None:
        out = bridge.enrich_rebalance_health(
            {"worker": "w-rl", "run_id": "run-rl"},
            {"state": "FAILED", "httpStatus": 429},
            {"action": "WAIT_IN_FLIGHT", "retrySafe": True, "readyToRespawn": True},
            hot_loop_telemetry(),
            opt_in=False,
        )
        self.assertEqual(out["action"], "STOP_NO_RETRY")
        self.assertFalse(out["retrySafe"])
        self.assertFalse(out["readyToRespawn"])
        self.assertTrue(out["swapHazard"]["invariantOverride"])

        delivery = bridge.enrich_rebalance_health(
            {"worker": "w-del", "run_id": "run-del"},
            {"state": "DELIVERY_UNKNOWN"},
            {"action": "COMPACT_AND_RESPAWN", "retrySafe": True, "readyToRespawn": True},
            hot_loop_telemetry(),
            opt_in=False,
        )
        self.assertEqual(delivery["action"], "RECONCILE_DELIVERY")
        self.assertFalse(delivery["retrySafe"])
        self.assertFalse(delivery["readyToRespawn"])
        self.assertTrue(delivery["swapHazard"]["invariantOverride"])

    def test_verify_first_is_fail_closed_before_any_replacement(self) -> None:
        out = bridge.enrich_rebalance_health(
            {"worker": "w-done", "run_id": "run-done"},
            {"state": "DONE", "accepted": False, "acceptanceStatus": "UNVERIFIED"},
            {"action": "COMPACT_AND_RESPAWN", "state": "DONE", "readyToRespawn": True},
            hot_loop_telemetry(),
            opt_in=True,
        )
        self.assertEqual(out["action"], "VERIFY_UNCONFIRMED_DONE")
        self.assertEqual(out["swapHazard"]["dynamicAction"], "VERIFY_FIRST")
        self.assertTrue(out["swapHazard"]["invariantOverride"])
        self.assertFalse(out["readyToRespawn"])

    def test_protected_legacy_actions_are_not_reversed_even_when_opted_in(self) -> None:
        out = bridge.enrich_rebalance_health(
            {"worker": "w-conflict", "run_id": "run-conflict"},
            {"state": "RUNNING", "idle_seconds": 360},
            {"action": "RECONCILE_CONFLICT", "state": "RUNNING", "retrySafe": False, "readyToRespawn": False},
            hot_loop_telemetry(),
            opt_in=True,
        )
        self.assertEqual(out["action"], "RECONCILE_CONFLICT")
        self.assertEqual(out["swapHazard"]["action"], "COMPACT_RESPAWN")
        self.assertFalse(out["dynamicBridge"]["applied"])

    def test_malformed_nonfinite_telemetry_remains_json_safe(self) -> None:
        out = bridge.enrich_rebalance_health(
            {"worker": "w-nonfinite", "run_id": "run-nonfinite"},
            {"state": "RUNNING"},
            {"action": "WAIT_IN_FLIGHT"},
            {"steps": float("inf"), "cache_hit_pct": float("nan"), "metrics": {"idle_seconds": float("inf")}},
            opt_in=True,
        )
        encoded = json.dumps(out, allow_nan=False, sort_keys=True)
        self.assertIn("swapHazard", encoded)
        self.assertIn(out["swapHazard"]["action"], {"KEEP", "COMPACT_RESPAWN", "HOT_SWAP_SOL"})

    def test_enrichment_schema_and_handoff_counters_serialize(self) -> None:
        decision = bridge.evaluate_rebalance_hazard(
            {"worker": "w-hot", "run_id": "run-hot-5"},
            {"state": "RUNNING", "idle_seconds": 360},
            hot_loop_telemetry(),
        )
        row = bridge.decision_to_enrichment(
            decision,
            legacy_action="WAIT_IN_FLIGHT",
            rebalancer_action="RECOMMEND_COMPACT_REPLACE",
            opt_in=True,
        )
        self.assertEqual(row["schemaVersion"], bridge.BRIDGE_SCHEMA_VERSION)
        self.assertEqual(row["dynamicAction"], "COMPACT_RESPAWN")
        self.assertEqual(row["legacyAction"], "WAIT_IN_FLIGHT")
        self.assertEqual(row["rebalancerAction"], "RECOMMEND_COMPACT_REPLACE")
        self.assertEqual(row["handoffChars"], len(decision.compressed_context_hint))
        json.dumps(row, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
