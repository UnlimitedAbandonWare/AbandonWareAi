#!/usr/bin/env python3
"""Unit tests for w2-09 seven-signal matched measurement & guard evaluation."""
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from selfimprove.measure import SIGNAL_SCHEMA, measure_signals  # noqa: E402


def _ev(sig, arm, match_id, *, host="codex", task_class="orch", metrics=None, schema=SIGNAL_SCHEMA):
    return {
        "schemaVersion": schema,
        "eventId": f"{sig}-{arm}-{match_id}",
        "signalId": sig,
        "arm": arm,
        "match": {
            "matchId": match_id,
            "host": host,
            "taskClass": task_class,
            "workloadHash": "wl-1",
            "policyHash": "pol-1",
            "resourceState": "ready",
            "expectedReceiptsHash": "exp-1",
        },
        "metrics": metrics or {},
    }


def _clean_pair(idx, host="codex", *, treat_pass=True, ctrl_pass=False, treat_tokens=900, ctrl_tokens=1000, dup_work=0):
    mid = f"p-{host}-{idx}"
    return [
        _ev("task_outcome", "control", mid, host=host, metrics={"admitted": 1, "terminal": 1, "outcome": "PASS" if ctrl_pass else "FAIL", "receiptBacked": ctrl_pass}),
        _ev("task_outcome", "treatment", mid, host=host, metrics={"admitted": 1, "terminal": 1, "outcome": "PASS" if treat_pass else "FAIL", "receiptBacked": treat_pass}),
        _ev("tool_skill_roi", "control", mid, host=host, metrics={"measuredTokens": ctrl_tokens, "wallMs": 1000}),
        _ev("tool_skill_roi", "treatment", mid, host=host, metrics={"measuredTokens": treat_tokens, "wallMs": 900}),
        _ev("handoff_synergy", "treatment", mid, host=host, metrics={"duplicateWork": dup_work, "reworkMs": 0}),
    ]


class MeasureSignalsTests(unittest.TestCase):
    def test_matched_improvement_with_seeded_bootstrap_and_stratum_coverage(self):
        events = []
        for host in ("codex", "agy"):
            for i in range(6):
                events.extend(_clean_pair(i, host=host, ctrl_pass=False, treat_pass=True))
        with tempfile.TemporaryDirectory() as d:
            r1 = measure_signals(events, output=Path(d), trial_id="t-1", min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=400)
            r2 = measure_signals(events, trial_id="t-1", min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=400)
            self.assertEqual(r1["verdict"], "IMPROVED")
            self.assertEqual(r1["matchedPairs"], 12)
            self.assertEqual(r1["bootstrap"], r2["bootstrap"])
            self.assertTrue(r1["bootstrap"]["excludesNoImprovement"])
            self.assertEqual(r1["guardBreaches"], [])
            self.assertTrue((Path(d) / "measure_signals.json").is_file())

    def test_zero_denominator_and_unmatched_evidence(self):
        events = [
            _ev("task_outcome", "control", "m1", metrics={"admitted": 1, "terminal": 0, "outcome": "PENDING", "receiptBacked": False}),
            _ev("task_outcome", "treatment", "m2", metrics={"admitted": 1, "terminal": 1, "outcome": "INTERRUPTED", "receiptBacked": False}),
        ]
        res = measure_signals(events, min_pairs=1, min_pairs_per_stratum=1)
        self.assertEqual(res["matchedPairs"], 0)
        self.assertEqual(res["unmatchedPairs"], 2)
        self.assertEqual(res["controlSummary"]["receiptCompletion"]["status"], "unavailable")
        self.assertEqual(res["controlSummary"]["receiptCompletion"]["reason"], "zero_denominator")
        self.assertEqual(res["verdict"], "INSUFFICIENT_COVERAGE")

    def test_incompatible_schema_and_stale_pack_rejected_from_pairs(self):
        events = [
            _ev("task_outcome", "control", "m1", schema="wrong.v0", metrics={"admitted": 1, "terminal": 1, "outcome": "PASS", "receiptBacked": True}),
            _ev("context_regression", "treatment", "m2", metrics={"stalePack": True, "policyMatch": True}),
        ]
        res = measure_signals(events, min_pairs=1, min_pairs_per_stratum=1)
        self.assertEqual(res["verdict"], "INCOMPATIBLE")
        self.assertEqual(res["incompatibleCount"], 2)

    def test_harm_detected_overrides_lower_tokens(self):
        events = []
        for i in range(6):
            # Tokens dropped from 2000 to 500, yet duplicateWork=1 OR completion dropped -> HARM_DETECTED!
            events.extend(_clean_pair(i, host="codex", ctrl_pass=True, treat_pass=True, ctrl_tokens=2000, treat_tokens=500, dup_work=1))
        for i in range(6):
            events.extend(_clean_pair(i, host="agy", ctrl_pass=True, treat_pass=True, ctrl_tokens=2000, treat_tokens=500, dup_work=0))
        res = measure_signals(events, primary_metric="cost_tokens", min_pairs=12, min_pairs_per_stratum=3, bootstrap_resamples=300)
        self.assertEqual(res["verdict"], "HARM_DETECTED")
        self.assertIn("duplicate_work_forbidden", res["guardBreaches"])

    def test_proxy_completion_never_counts_as_receipt_backed_pass(self):
        events = []
        for i in range(3):
            mid = f"px-{i}"
            events.append(_ev("task_outcome", "control", mid, metrics={"admitted": 1, "terminal": 1, "outcome": "FAIL", "receiptBacked": False}))
            events.append(_ev("task_outcome", "treatment", mid, metrics={"admitted": 1, "terminal": 1, "outcome": "PASS", "receiptBacked": False}))
        res = measure_signals(events, min_pairs=3, min_pairs_per_stratum=3, bootstrap_resamples=200)
        self.assertEqual(res["treatmentSummary"]["proxyCompletionCount"], 3)
        self.assertEqual(res["treatmentSummary"]["receiptCompletion"]["numerator"], 0)
        self.assertNotEqual(res["verdict"], "IMPROVED")

    def test_signals_v1_fleet_receipts_rework_and_overlap_duplicate_work(self):
        import json
        from selfimprove.signals import collect_seven_signals

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "data/agent-handoff/devin-fleet").mkdir(parents=True, exist_ok=True)
            (root / "data/agent-handoff/devin-sub/run-1").mkdir(parents=True, exist_ok=True)
            sol_dir = root / "data/agent-handoff/devin-fleet/sol62-fallback/m1/d02"
            sol_dir.mkdir(parents=True, exist_ok=True)
            (root / "var/central-coord").mkdir(parents=True, exist_ok=True)

            n_res = {
                "status": "DONE",
                "acceptance": [{"check": "ok", "result": "PASS", "evidence": "pytest 3/3"}],
            }
            (root / "data/agent-handoff/devin-sub/run-1/result.json").write_text(
                json.dumps(n_res), encoding="utf-8"
            )
            import hashlib
            canon_sha = hashlib.sha256(json.dumps(n_res, sort_keys=True, ensure_ascii=True).encode("utf-8")).hexdigest()

            (sol_dir / "handoff.json").write_text(json.dumps({"id": "ho-1"}), encoding="utf-8")
            (sol_dir / "result.json").write_text(
                json.dumps({"ok": True, "status": "DONE", "failoverLatencySec": 1.5, "durationSec": 4.25}),
                encoding="utf-8",
            )
            (sol_dir / "verify-sol2.json").write_text(
                json.dumps({"ok": True, "verdict": "PASS", "independentSession": True, "evidence": ["verified"], "durationSec": 2.25}),
                encoding="utf-8",
            )
            manifest = {
                "jobs": {
                    "d01": {"stage": "PASS", "state": "DONE", "run_id": "run-1", "registrationStartedAt": "t0", "resultSha256": canon_sha},
                    "d02": {"executor": "sol62_fallback", "stage": "PASS", "state": "DONE", "continuityHandoffId": "ho-1", "solFallback": {"artifactDir": str(sol_dir)}},
                    "d03": {"stage": "READY", "state": "READY", "run_id": None},
                }
            }
            (root / "data/agent-handoff/devin-fleet/m1.fleet-progress.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )
            # Disjoint claims -> duplicateWork must stay 0; overlapping workers -> 1.
            (root / "var/central-coord/state.json").write_text(
                json.dumps({
                    "claims": [
                        {"worker": "w1", "paths": ["scripts/a.py"]},
                        {"worker": "w2", "paths": ["scripts/b.py"]},
                    ],
                    "verifyQueue": [],
                }),
                encoding="utf-8",
            )
            sigs_disjoint = {s["signalId"]: s for s in collect_seven_signals(root)}
            self.assertNotEqual(sigs_disjoint["devin_lifecycle"]["match"]["expectedReceiptsHash"], "live-local")
            self.assertEqual(sigs_disjoint["devin_lifecycle"]["metrics"]["devinAccepted"], 1)
            self.assertEqual(sigs_disjoint["devin_lifecycle"]["metrics"]["solAccepted"], 1)
            self.assertEqual(sigs_disjoint["handoff_synergy"]["metrics"]["duplicateWork"], 0)
            self.assertEqual(sigs_disjoint["handoff_synergy"]["metrics"]["failoverMs"], 1500)
            self.assertEqual(sigs_disjoint["handoff_synergy"]["metrics"]["solWorkerMs"], 4250)
            self.assertEqual(sigs_disjoint["handoff_synergy"]["metrics"]["solVerifyMs"], 2250)
            self.assertEqual(sigs_disjoint["handoff_synergy"]["metrics"]["reworkMs"], 8000)

            (root / "var/central-coord/state.json").write_text(
                json.dumps({
                    "claims": [
                        {"worker": "w1", "paths": ["scripts/shared/a.py"]},
                        {"worker": "w2", "paths": ["scripts/shared"]},
                    ],
                    "verifyQueue": [],
                }),
                encoding="utf-8",
            )
            sigs_overlap = {s["signalId"]: s for s in collect_seven_signals(root)}
            self.assertEqual(sigs_overlap["handoff_synergy"]["metrics"]["duplicateWork"], 1)

    def test_signals_rejects_uncollected_or_bare_done_and_verifier_only_fixtures(self):
        import json
        from selfimprove.signals import _collect_fleet_and_rework

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            sol_dir = root / "data/agent-handoff/devin-fleet/sol62-fallback/m2/d01"
            sol_dir.mkdir(parents=True, exist_ok=True)
            (root / "data/agent-handoff/devin-sub/bare-done").mkdir(parents=True, exist_ok=True)
            (root / "data/agent-handoff/devin-sub/bare-done/result.json").write_text(
                json.dumps({"status": "DONE"}), encoding="utf-8"
            )
            (sol_dir / "verify-sol2.json").write_text(
                json.dumps({"ok": True, "verdict": "PASS", "independentSession": True, "evidence": ["x"]}),
                encoding="utf-8",
            )
            manifest = root / "m2.fleet-progress.json"
            manifest.write_text(json.dumps({
                "jobs": {
                    "s_only": {"executor": "sol62_fallback", "stage": "PASS", "solFallback": {"artifactDir": str(sol_dir)}},
                    "n_missing": {"stage": "PASS", "state": "DONE", "run_id": "missing-run", "registrationStartedAt": "t0"},
                    "n_bare": {"stage": "PASS", "state": "DONE", "run_id": "bare-done", "registrationStartedAt": "t0"},
                }
            }), encoding="utf-8")
            fleet, _ = _collect_fleet_and_rework(root, fleet_paths=[manifest])
            self.assertEqual(fleet["solAccepted"], 0)
            self.assertEqual(fleet["devinAccepted"], 0)
            self.assertEqual(fleet["devinCollected"], 1)
            self.assertEqual(fleet["receiptItemCount"], 2)


if __name__ == "__main__":
    unittest.main()
