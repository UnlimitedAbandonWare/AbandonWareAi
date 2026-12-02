#!/usr/bin/env python3
"""Offline unit tests for scripts/junie_benchmark_harness.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import junie_benchmark_harness as harness  # noqa: E402


class BenchmarkHarnessTests(unittest.TestCase):
    def test_dry_run_produces_report_for_all_stages(self):
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bench"
            report = harness.run_benchmark(stages=[1, 2, 3, 5], out_dir=out_dir, dry_run=True)
            self.assertTrue(report["ok"])
            self.assertEqual([s["concurrency"] for s in report["stages"]], [1, 2, 3, 5])
            self.assertTrue((out_dir / "benchmark-report.json").is_file())
            self.assertTrue((out_dir / "benchmark-report.md").is_file())

    def test_evaluate_task_result_requires_verify_and_real_diff_for_edits(self):
        edit_spec = {"id": "e1", "category": "edit", "access": "edit", "expectedTokens": ["fixed"]}
        cli_only = {"ok": True, "outcome": "OK", "billingRisk": False, "exitCode": 0, "changedFiles": [], "resultExcerpt": "fixed"}
        res1 = harness.evaluate_task_result(edit_spec, cli_only, verify_exit=0)
        self.assertEqual(res1["verdict"], "FAIL")
        self.assertIn("no_verified_file_diff", res1["reasons"])

        bad_verify = {
            "ok": True, "outcome": "OK", "billingRisk": False, "exitCode": 0,
            "changedFiles": [{"path": "a.py", "preSha256": "111", "postSha256": "222"}],
            "resultExcerpt": "fixed",
        }
        res2 = harness.evaluate_task_result(edit_spec, bad_verify, verify_exit=1)
        self.assertEqual(res2["verdict"], "FAIL")
        self.assertIn("verify_exit:1", res2["reasons"])

        good = dict(bad_verify)
        res3 = harness.evaluate_task_result(edit_spec, good, verify_exit=0)
        self.assertEqual(res3["verdict"], "PASS")

    def test_stage_progression_halts_on_429_or_capacity(self):
        def fake_parallel(tasks, **kwargs):
            conc = kwargs["concurrency"]
            if conc == 1:
                return {
                    "ok": True, "totalTasks": 1, "succeeded": 1, "durationMs": 500,
                    "ramFreeGb": 20.0, "cpuPct": 15.0, "haltedReason": None,
                    "results": [{"ok": True, "sessionId": "s1", "observedModels": ["junie-lite/gpt-6-luna"], "totalCost": 0.0, "durationMs": 500, "billingRisk": False}],
                }
            return {
                "ok": False, "totalTasks": conc, "succeeded": 0, "durationMs": 200,
                "ramFreeGb": 20.0, "cpuPct": 15.0, "haltedReason": "RATE_LIMITED_429",
                "results": [{"ok": False, "outcome": "RATE_LIMITED_429", "totalCost": 0.0, "durationMs": 200, "billingRisk": False}],
            }

        with tempfile.TemporaryDirectory() as td, patch("junie_provider_adapter.run_parallel_tasks", side_effect=fake_parallel):
            report = harness.run_benchmark(stages=[1, 2, 3, 5], out_dir=Path(td), dry_run=False)
            self.assertFalse(report["ok"])
            self.assertEqual(report["maxVerifiedConcurrency"], 1)
            self.assertEqual(report["haltedReason"], "RATE_LIMITED_429")
            self.assertEqual([s["status"] for s in report["stages"]], ["PASS", "FAIL", "SKIPPED_AFTER_HALT", "SKIPPED_AFTER_HALT"])

    def test_headless_free_auth_unsupported_halts_subsequent_stages(self):
        def fake_headless_fail(tasks, **kwargs):
            return {
                "ok": False, "totalTasks": len(tasks), "succeeded": 0, "durationMs": 120,
                "ramFreeGb": 20.0, "cpuPct": 15.0, "haltedReason": None,
                "results": [{"ok": False, "outcome": "HEADLESS_FREE_AUTH_UNSUPPORTED", "totalCost": 0.0, "durationMs": 120, "billingRisk": False}],
            }

        with tempfile.TemporaryDirectory() as td, patch("junie_provider_adapter.run_parallel_tasks", side_effect=fake_headless_fail):
            report = harness.run_benchmark(stages=[1, 2, 3], out_dir=Path(td), dry_run=False)
            self.assertFalse(report["ok"])
            self.assertEqual(report["haltedReason"], "HEADLESS_FREE_AUTH_UNSUPPORTED")
            self.assertEqual([s["status"] for s in report["stages"]], ["FAIL", "SKIPPED_AFTER_HALT", "SKIPPED_AFTER_HALT"])


if __name__ == "__main__":
    unittest.main()
