#!/usr/bin/env python3
"""Focused verification tests for scripts/benchmark_vibe_opt.py."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import benchmark_vibe_opt as bench


class BenchmarkVibeOptTests(unittest.TestCase):
    def test_build_benchmark_emits_all_seven_metrics_and_writes_json(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "SEVEN_METRIC_BENCHMARK.json"
            rep = bench.build_benchmark(ROOT, out)
            self.assertTrue(out.is_file())
            metrics = rep["metrics"]
            expected = (
                "1_completion_time",
                "2_agent_success_rate",
                "3_duplicate_exec_verify_count",
                "4_queue_wait_time",
                "5_context_token_usage",
                "6_patch_conflict_regression_rate",
                "7_result_return_adoption_rate",
            )
            for key in expected:
                self.assertIn(key, metrics)
            self.assertLess(metrics["1_completion_time"]["pairedWorkflowMsAfter"],
                            metrics["1_completion_time"]["pairedWorkflowMsBefore"])
            self.assertEqual(metrics["3_duplicate_exec_verify_count"]["pairedFalseBlocksAndDeferrals"]["after"], 0)
            self.assertEqual(metrics["6_patch_conflict_regression_rate"]["leaseOracleDivergence"]["after"], 0)
            self.assertEqual(metrics["5_context_token_usage"]["agentsMdTruncatedBytes"]["after"], 0)
            self.assertGreaterEqual(rep["pairedDetail"]["pairedChecksTotal"], 8)
            self.assertEqual(rep["pairedDetail"]["pairedChecksPassed"], rep["pairedDetail"]["pairedChecksTotal"])
            self.assertIsNotNone(rep["cohorts"]["liveAuditCohort"])
            self.assertGreaterEqual(metrics["6_patch_conflict_regression_rate"]["worktreeIsolationCheck"]["checkedReceipts"], 1)


if __name__ == "__main__":
    unittest.main()
