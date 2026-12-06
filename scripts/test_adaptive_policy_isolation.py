import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from scripts.orch.dyn.bridges import (
    record_fleet_outcomes_to_store,
    record_progress_outcomes_to_store,
)
from scripts.selfimprove.prescribe import compile_signal_candidates


class AdaptivePolicyIsolationTest(unittest.TestCase):
    def _sample_proposal(self, target_id: str, batch_limit: int = 8) -> dict:
        return {
            "targetId": target_id,
            "kind": "fluid_parameter",
            "beforeRevision": 1,
            "proposal": {
                "briefProfile": "compact",
                "readyBatchLimit": batch_limit,
                "contextWeights": {"fixed": 35, "fluid": 45, "exp": 20},
            },
            "evidenceIds": ["ev-1", "ev-2", "ev-3"],
            "sessionIds": ["sess-1", "sess-2"],
            "controlHash": "ctrl-hash",
            "canaryHash": "canary-hash",
            "score": 2.0,
        }

    def test_synthetic_progress_jobs_without_run_id_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            store_path = repo / "cap_store.json"
            progress_doc = {
                "jobs": {
                    "w1-synthetic": {"worker": "w1", "stage": "PASS", "run_id": ""},
                    "w2-prefixed": {"worker": "w2", "stage": "FAIL", "run_id": "progress-w2"},
                    "w3-real": {
                        "worker": "w3",
                        "stage": "PASS",
                        "run_id": "run-real-003",
                        "access": "read-only",
                        "modelSeen": "swe-2-1-max",
                    },
                }
            }
            res = record_progress_outcomes_to_store(
                progress_doc,
                store_path=store_path,
                repo_root=repo,
                refresh_strategy=False,
            )
            self.assertEqual(res["syntheticSkipped"], 2)
            self.assertEqual(res["recorded"], 1)
            self.assertFalse(res["strategy_refreshed"])
            self.assertIsNone(res["strategy_path"])

    def test_refresh_strategy_false_records_telemetry_without_mutating_live_strategy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            store_path = repo / "cap_store.json"
            manifest = {
                "workers": [
                    {
                        "worker": "w1",
                        "run_id": "r-unverified-1",
                        "access": "edit",
                        "model": "swe-2-1-max",
                        "allowed_paths": ["scripts/a.py"],
                    }
                ]
            }
            by_id = {
                "r-unverified-1": {
                    "state": "DONE",
                    "terminal": True,
                    "accepted": False,
                    "acceptanceStatus": "FAIL",
                }
            }
            res = record_fleet_outcomes_to_store(
                manifest,
                by_id,
                store_path=store_path,
                repo_root=repo,
                refresh_strategy=False,
            )
            self.assertEqual(res["recorded"], 1)
            self.assertFalse(res["strategy_refreshed"])
            strat_file = repo / "data" / "agent-handoff" / "orch-dynamic" / "allocation_strategy.json"
            self.assertFalse(strat_file.exists())

    def test_unbound_global_measurement_does_not_auto_activate_multiple_distinct_targets(self) -> None:
        proposals = [
            self._sample_proposal("fluid.target_alpha", 6),
            self._sample_proposal("fluid.target_beta", 10),
        ]
        compiled = compile_signal_candidates(
            proposals,
            measurement={"verdict": "IMPROVED", "guardBreaches": []},
        )
        self.assertEqual(compiled["compiledCount"], 2)
        self.assertEqual(compiled["rejectedCount"], 0)
        for cand in compiled["candidates"]:
            self.assertFalse(
                cand["activationReady"],
                f"Unbound multi-target global verdict must not auto-activate {cand['targetId']}",
            )

    def test_bound_target_measurement_activates_only_measured_target(self) -> None:
        proposals = [
            self._sample_proposal("fluid.target_alpha", 6),
            self._sample_proposal("fluid.target_beta", 10),
        ]
        compiled = compile_signal_candidates(
            proposals,
            measurement={
                "verdict": "IMPROVED",
                "guardBreaches": [],
                "measuredTargets": ["fluid.target_alpha"],
            },
        )
        by_target = {c["targetId"]: c["activationReady"] for c in compiled["candidates"]}
        self.assertEqual(by_target, {"fluid.target_alpha": True, "fluid.target_beta": False})

    def test_per_target_verdict_map_isolates_improved_from_harmed_targets(self) -> None:
        proposals = [
            self._sample_proposal("fluid.target_alpha", 6),
            self._sample_proposal("fluid.target_beta", 10),
        ]
        compiled = compile_signal_candidates(
            proposals,
            measurement={
                "verdict": "NO_IMPROVEMENT",
                "guardBreaches": [],
                "targetVerdicts": {
                    "fluid.target_alpha": {"verdict": "IMPROVED", "guardBreaches": []},
                    "fluid.target_beta": {"verdict": "HARM_DETECTED", "guardBreaches": ["latency_regression"]},
                },
            },
        )
        by_target = {c["targetId"]: c["activationReady"] for c in compiled["candidates"]}
        self.assertEqual(by_target, {"fluid.target_alpha": True, "fluid.target_beta": False})


if __name__ == "__main__":
    unittest.main()
