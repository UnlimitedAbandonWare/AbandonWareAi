#!/usr/bin/env python3
"""Focused regression tests for selfimprove.measure S4-S6 repairs (aggregate devin_lifecycle & zero-control rework)."""
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from selfimprove.measure import SIGNAL_SCHEMA, measure_signals  # noqa: E402


def _ev(sig, arm, match_id, *, host="codex", metrics=None):
    return {
        "schemaVersion": SIGNAL_SCHEMA,
        "eventId": f"{sig}-{arm}-{match_id}",
        "signalId": sig,
        "arm": arm,
        "match": {
            "matchId": match_id,
            "host": host,
            "taskClass": "orch",
            "workloadHash": "wl-cohort-1",
            "policyHash": "swe21-max-free",
            "resourceState": "ready",
            "expectedReceiptsHash": "a" * 32,
        },
        "metrics": metrics or {},
    }


class MeasureCohortTests(unittest.TestCase):
    def test_aggregate_devin_lifecycle_counts_without_phase_field(self):
        events = []
        for host in ("codex", "agy"):
            for i in range(6):
                mid = f"agg-{host}-{i}"
                events.extend([
                    _ev("task_outcome", "control", mid, host=host, metrics={"admitted": 1, "terminal": 1, "outcome": "FAIL", "receiptBacked": False}),
                    _ev("task_outcome", "treatment", mid, host=host, metrics={"admitted": 1, "terminal": 1, "outcome": "PASS", "receiptBacked": True}),
                    _ev("devin_lifecycle", "control", mid, host=host, metrics={"devinLaunched": 10, "devinAccepted": 4, "noReplayBreaches": 0}),
                    _ev("devin_lifecycle", "treatment", mid, host=host, metrics={"devinLaunched": 10, "devinAccepted": 9, "noReplayBreaches": 0}),
                ])
        res = measure_signals(events, primary_metric="accepted_rate", min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=200)
        self.assertEqual(res["verdict"], "IMPROVED")
        self.assertAlmostEqual(res["controlSummary"]["devinAccepted"]["rate"], 0.4)
        self.assertAlmostEqual(res["treatmentSummary"]["devinAccepted"]["rate"], 0.9)

    def test_zero_control_rework_with_positive_treatment_rework_triggers_breach(self):
        events = []
        for host in ("codex", "agy"):
            for i in range(6):
                mid = f"rw-{host}-{i}"
                events.extend([
                    _ev("task_outcome", "control", mid, host=host, metrics={"admitted": 1, "terminal": 1, "outcome": "PASS", "receiptBacked": True}),
                    _ev("task_outcome", "treatment", mid, host=host, metrics={"admitted": 1, "terminal": 1, "outcome": "PASS", "receiptBacked": True}),
                    _ev("handoff_synergy", "control", mid, host=host, metrics={"duplicateWork": 0, "reworkMs": 0}),
                    _ev("handoff_synergy", "treatment", mid, host=host, metrics={"duplicateWork": 0, "reworkMs": 12000}),
                ])
        res = measure_signals(events, min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=200)
        self.assertEqual(res["verdict"], "HARM_DETECTED")
        self.assertIn("handoff_rework_regression", res["guardBreaches"])


if __name__ == "__main__":
    unittest.main()
