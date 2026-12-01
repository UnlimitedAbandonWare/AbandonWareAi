#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/ablation_bench.py."""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import TelemetryObservation  # noqa: E402
from scripts.orch.ablation_bench import (  # noqa: E402
    CANONICAL_SCHEMA_VERSION,
    POLICIES,
    REQUIRED_METRIC_KEYS,
    TECHNIQUE_POLICY_PAIRS,
    TECHNIQUES,
    main as bench_main,
    run_ablation_benchmark,
)
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402


def _make_dataset(n: int = 44) -> list[TelemetryObservation]:
    """Deterministic recorded-trace fixture with success, failure, loop, and rate-limit rows."""
    base = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)
    rows: list[TelemetryObservation] = []
    for i in range(n):
        ts = (base + timedelta(hours=i)).isoformat()
        is_wide = (i % 4 == 0)
        prior_sup = is_wide and (i % 8 == 0)
        is_loop = (i % 5 == 0)
        is_rl = (i % 7 == 0)
        if i % 3 == 0:
            aid, mod = "codex:gpt-6.2-sol", "gpt-6.2-sol"
            tclass, access = "java_core_edit", "edit"
            acc_ok = (not is_loop) and (not is_wide or prior_sup)
            tok, dur, cache = (2_400_000 if is_loop else 450_000), (950.0 if is_loop else 220.0), (22.0 if is_loop else 80.0)
        elif i % 3 == 1:
            aid, mod = "devin:swe-2-1-max", "swe-2-1-max"
            tclass, access = "multi_file_edit", "edit"
            acc_ok = (not is_loop) and (not is_wide or prior_sup)
            tok, dur, cache = (2_900_000 if is_loop else 700_000), (1100.0 if is_loop else 340.0), (25.0 if is_loop else 72.0)
        else:
            aid, mod = "agy:gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-xhigh"
            tclass, access = "analysis_readonly", "read-only"
            acc_ok = True
            tok, dur, cache = 180_000, 110.0, 84.0
        rows.append(TelemetryObservation(
            source_kind="codex" if "codex" in aid else ("agy" if "agy" in aid else "devin_sub"),
            agent_id=aid,
            model=mod,
            task_class=tclass,
            access=access,
            n_allowed_paths=5 if is_wide else 2,
            state="RATE_LIMITED" if is_rl else ("DONE" if acc_ok else "FAILED"),
            accepted=None if is_rl else acc_ok,
            censor_kind="rate_limit" if is_rl else "none",
            exec_sec=None if is_rl else dur,
            queue_wait_sec=400.0 if is_loop else 20.0,
            steps=105 if is_loop else 14,
            total_tokens=None if is_rl else tok,
            cache_hit_pct=None if is_rl else cache,
            hot_loop=is_loop,
            error_loop=is_loop,
            duplicate_reads=6 if is_loop else 0,
            prior_support_used=prior_sup,
            observed_at_utc=ts,
        ))
    return rows


class AblationBenchCanonicalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.observations = _make_dataset(44)
        cls.result = run_ablation_benchmark(
            cls.observations,
            jev_mode="local_calibrated",
            holdout_frac=0.30,
            seed=42,
        )

    def test_policy_metric_contract_and_temporal_holdout(self) -> None:
        res = self.result
        self.assertTrue(res["ok"], res.get("reason"))
        self.assertEqual(res["schema_version"], CANONICAL_SCHEMA_VERSION)
        self.assertEqual(res["split"]["train"], 31)
        self.assertEqual(res["split"]["holdout"], 13)
        self.assertEqual(set(res["policies"].keys()), set(POLICIES))
        required = set(REQUIRED_METRIC_KEYS) | {"expected_utility", "evaluated_tasks"}
        for policy, metrics in res["policies"].items():
            self.assertTrue(required.issubset(metrics.keys()), f"missing canonical metrics in {policy}")
            self.assertEqual(metrics["evaluated_tasks"], 13)
            self.assertGreaterEqual(metrics["completion_rate"], 0.0)
            self.assertLessEqual(metrics["completion_rate"], 1.0)
            self.assertGreaterEqual(metrics["brier_score"], 0.0)
            self.assertLessEqual(metrics["brier_score"], 1.0)
            self.assertGreaterEqual(metrics["ece"], 0.0)
            self.assertLessEqual(metrics["ece"], 1.0)
            self.assertGreaterEqual(metrics["agent_utilization"], 0.0)
            self.assertLessEqual(metrics["agent_utilization"], 1.0)
            self.assertAlmostEqual(metrics["token_usage"], metrics["token_usage_mean"] * 13, places=1)

        full = res["policies"]["full_dynamic_jev_party"]
        base = res["policies"]["baseline_static"]
        self.assertGreater(full["completion_rate"], base["completion_rate"])
        self.assertLess(full["token_usage_mean"], base["token_usage_mean"])
        self.assertLess(full["brier_score"], base["brier_score"])
        self.assertGreater(full["expected_utility"], base["expected_utility"])

    def test_keep_prune_verdicts_cover_every_technique(self) -> None:
        res = self.result
        self.assertEqual(set(res["technique_verdicts"].keys()), set(TECHNIQUES))
        self.assertEqual(set(res["ablation_deltas"].keys()), set(TECHNIQUES))
        for technique, with_policy, without_policy in TECHNIQUE_POLICY_PAIRS:
            row = res["techniques"][technique]
            self.assertEqual(row["with_policy"], with_policy)
            self.assertEqual(row["without_policy"], without_policy)
            self.assertIn(row["verdict"], ("KEEP", "PRUNE"))
            self.assertEqual(row["verdict"], res["technique_verdicts"][technique])
            self.assertIn("delta_completion_rate", row["deltas"])
            self.assertIn("delta_brier", row["deltas"])
            self.assertIn("delta_expected_utility", row["deltas"])
        self.assertEqual(res["technique_verdicts"]["loadout_opt"], "KEEP")
        self.assertEqual(res["technique_verdicts"]["monte_carlo"], "PRUNE")

    def test_replay_is_deterministic_for_same_trace_and_seed(self) -> None:
        first = run_ablation_benchmark(self.observations, jev_mode="local_calibrated", holdout_frac=0.30, seed=42)
        second = run_ablation_benchmark(self.observations, jev_mode="local_calibrated", holdout_frac=0.30, seed=42)
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        self.assertEqual(first["engine"]["parameterization"], "train_split_observed_stats_only")
        self.assertFalse(first["engine"]["synthetic_gain_fabrication"])

    def test_loopback_jev_wire_is_local_and_zdr_free(self) -> None:
        obs = _make_dataset(36)
        with JevOrchMockServer() as server:
            res = run_ablation_benchmark(obs, jev_mode="loopback", mock_url=server.url, holdout_frac=0.30, seed=7)
            records = server.records
        self.assertTrue(res["ok"], res.get("reason"))
        self.assertEqual(res["jev"]["mode"], "loopback")
        self.assertTrue(res["jev"]["loopback"])
        self.assertGreater(len(records), 0)
        for record in records:
            self.assertEqual(record["path"], "/v1/evaluate")
            self.assertEqual(record["status"], 200)
            self.assertFalse(record["zdrKeyPresent"])

    def test_cli_jsonl_loopback_output_and_insufficient_history_honesty(self) -> None:
        obs = _make_dataset(36)
        with tempfile.TemporaryDirectory() as td:
            dataset_path = Path(td) / "observations.jsonl"
            out_path = Path(td) / "ablation-result.json"
            dataset_path.write_text("\n".join(json.dumps(o.to_dict()) for o in obs) + "\n", encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = bench_main(["--dataset", str(dataset_path), "--out", str(out_path), "--loopback", "--seed", "7"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(stdout.getvalue())["ok"])
            saved = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["jev"]["mode"], "loopback")
            self.assertGreater(saved["jev"]["loopback_requests"], 0)
            self.assertEqual(set(saved["policies"].keys()), set(POLICIES))

        empty = run_ablation_benchmark([], jev_mode="local_calibrated")
        self.assertFalse(empty["ok"])
        self.assertEqual(empty["reason"], "insufficient_observations")
        self.assertEqual(empty["policies"], {})
        self.assertEqual(empty["technique_verdicts"], {})


if __name__ == "__main__":
    unittest.main()
