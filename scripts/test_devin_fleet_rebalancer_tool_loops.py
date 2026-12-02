import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import devin_fleet_rebalancer as fleet


class SpringLoopRecoveryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.export = self.root / "conversation.export"
        self.worker = {"worker": "spring", "run_id": "run-spring", "state": "FAILED",
                       "access": "read-only", "goal": "Inspect candidate build " * 80,
                       "acceptance": [f"verify candidate result {index}" * 20 for index in range(5)]}
        self.status = {**self.worker, "terminal": True}

    def telemetry(self, *observations):
        steps = [{"source": "agent", "step_id": index, "tool_calls": [
            {"function_name": "shell", "arguments": {"command": "run isolated spring candidate"},
             "result": observation},
        ]} for index, observation in enumerate(observations)]
        self.export.write_text(json.dumps({"steps": steps}), encoding="utf-8")
        with patch.object(fleet, "locate_atif_export", return_value=self.export):
            return fleet.read_atif_telemetry(self.status)

    def health(self, telemetry, status=None):
        return fleet.evaluate_worker_health(self.worker, status or self.status, telemetry,
                                            pid_alive_fn=lambda _: False)

    def test_repeated_failure_in_real_atif_intake_adds_bounded_safe_hint(self):
        diagnostic = Mock(return_value={"failureClass": "port_in_use", "retryable": True,
                                         "recommendedAction": "private-fixture-action",
                                         "recommendedCommand": "private-fixture-command"})
        errors = ["BindException: Address already in use on a private-fixture-path"] * 3
        with patch.object(fleet, "classify_spring_cycle_failure", diagnostic, create=True):
            telemetry = self.telemetry(*errors)
            health = self.health(telemetry)
            spec = fleet.build_replacement_spec(self.worker, self.status, health, telemetry, repo_root=self.root)
        self.assertGreaterEqual(diagnostic.call_count, 2)
        self.assertEqual(health["action"], "COMPACT_AND_RESPAWN")
        self.assertTrue(spec["context"].startswith("replaces=run-spring\n"))
        self.assertLessEqual(len(spec["context"]), 1200)
        self.assertIn("recoveryHint=port_in_use", spec["context"])
        self.assertNotIn("private-fixture", spec["context"])

    def test_status_reason_requires_independent_repeat_evidence(self):
        diagnostic = Mock(return_value={"failureClass": "gradle_lock_busy"})
        status = {**self.status, "reason": "Timeout waiting to lock Gradle cache"}
        with patch.object(fleet, "classify_spring_cycle_failure", diagnostic, create=True):
            no_loop = self.health({}, status)
            loop = self.health({"identical_error_streak": 3}, status)
            spec = fleet.build_replacement_spec(self.worker, status, loop, repo_root=self.root)
        self.assertNotIn("springFailureClass", no_loop)
        self.assertIn("recoveryHint=gradle_lock_busy", spec["context"])

    def test_single_or_resolved_failure_has_no_hint(self):
        diagnostic = Mock(side_effect=lambda text, exit_code=None: {
            "failureClass": "port_in_use" if "BindException" in text else "unknown"})
        error = "BindException: Address already in use"
        with patch.object(fleet, "classify_spring_cycle_failure", diagnostic, create=True):
            for observations in ((error,), (error, error, error, "JVM ready")):
                with self.subTest(observations=observations):
                    self.assertNotIn("springFailureClass", self.health(self.telemetry(*observations)))

    def test_provider_status_blocks_respawn_even_without_classifier(self):
        with patch.object(fleet, "classify_spring_cycle_failure", None, create=True):
            for code in (401, 403, 429):
                with self.subTest(code=code):
                    telemetry = self.telemetry(f"Provider returned HTTP {code}")
                    health = self.health(telemetry)
                    self.assertEqual(health["action"], "STOP_NO_RETRY")
                    self.assertFalse(health["readyToRespawn"])
                    self.assertNotIn("springFailureClass", health)
            port = self.health(self.telemetry("BindException: port 4290 was already in use"))
            self.assertEqual(port["action"], "COMPACT_AND_RESPAWN")
            self.assertNotIn("springFailureClass", port)

    def test_new_provider_stop_between_inspection_and_dispatch(self):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps({"runs": [self.worker]}), encoding="utf-8")
        stopped = self.telemetry("Provider returned HTTP 429")
        submit = Mock(side_effect=AssertionError("provider STOP must preempt dispatch"))
        with patch.object(fleet, "read_atif_telemetry", side_effect=[None, stopped]):
            report = fleet.rebalance_fleet(
                manifest, apply=True, repo_root=self.root, runs_dir=self.root,
                batch_status_fn=lambda _: {"ok": True, "results": [self.status]},
                delegate_fn=submit, pid_alive_fn=lambda _: False,
            )
        submit.assert_not_called()
        self.assertEqual(report["actionCounts"], {"STOP_NO_RETRY": 1})
        self.assertEqual(report["respawns"], [])
        self.assertEqual(report["skippedBlocked"], [{
            "worker": "spring", "run_id": "run-spring",
            "reason": "STOP_NO_RETRY_401_403_429", "stopReason": "http_429",
        }])
        self.assertEqual(report["reallocationPlan"][0]["retryAllowed"], False)
