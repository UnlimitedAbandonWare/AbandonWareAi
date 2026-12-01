#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/execution_mode_eval.py."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import TaskDescriptor  # noqa: E402
from scripts.orch.execution_mode_eval import (  # noqa: E402
    compare_execution_modes,
    fit_lognormal,
    normalize_task_timings,
)


def _task(index: int, *, path: str | None = None, title: str | None = None, goal: str = "edit") -> TaskDescriptor:
    return TaskDescriptor(
        worker=f"w{index}",
        title=title or f"slice {index}",
        goal=goal,
        access="edit",
        allowed_paths=(path or f"src/m{index}.py",),
    )


def _batch(count: int) -> list[TaskDescriptor]:
    return [_task(i) for i in range(count)]


class ExecutionModeEvalTests(unittest.TestCase):
    def test_lognormal_fit_matches_p50_and_p90_quantiles(self) -> None:
        mu, sigma, mean = fit_lognormal(500.0, 1000.0)
        z90 = 1.2815515655446004
        self.assertAlmostEqual(math.exp(mu), 500.0, places=6)
        self.assertAlmostEqual(math.exp(mu + sigma * z90), 1000.0, places=4)
        self.assertGreater(mean, 500.0)

    def test_low_pressure_independent_batch_prefers_parallel_wave(self) -> None:
        result = compare_execution_modes(
            _batch(6),
            free_ram_gb=64.0,
            queue_depth=0,
            cooldown_hits_lookback=0,
            burst_rate_limit_prob=0.02,
        )
        self.assertEqual(result["recommended_mode"], "PARALLEL_WAVE")
        self.assertEqual(result["recommended_batch_size"], 6)
        self.assertEqual(result["recommended_stagger_sec"], 0.0)
        self.assertGreater(result["mode_scores"]["PARALLEL_WAVE"], result["mode_scores"]["STAGGERED_BATCH"])
        self.assertGreater(result["mode_scores"]["PARALLEL_WAVE"], result["mode_scores"]["SEQUENTIAL_CHAIN"])

    def test_cooldown_pressure_rejects_blind_20_burst_for_staggered_batch(self) -> None:
        result = compare_execution_modes(
            _batch(20),
            free_ram_gb=16.0,
            queue_depth=6,
            cooldown_hits_lookback=3,
            burst_rate_limit_prob=0.35,
            use_monte_carlo=True,
            mc_trials=80,
            seed=42,
        )
        self.assertEqual(result["recommended_mode"], "STAGGERED_BATCH")
        self.assertLess(result["recommended_batch_size"], 20)
        self.assertGreater(result["recommended_batch_size"], 1)
        self.assertGreater(result["recommended_stagger_sec"], 0.0)
        self.assertGreater(result["mode_scores"]["STAGGERED_BATCH"], result["mode_scores"]["PARALLEL_WAVE"])
        self.assertIn("STAGGERED_BATCH", result["mc_quantiles"])
        self.assertGreater(
            result["mc_quantiles"]["PARALLEL_WAVE"]["mean_cooldown_hits"],
            result["mc_quantiles"]["STAGGERED_BATCH"]["mean_cooldown_hits"],
        )

    def test_zero_free_ram_headroom_never_recommends_parallel_wave(self) -> None:
        result = compare_execution_modes(
            _batch(20),
            free_ram_gb=0.0,
            queue_depth=0,
            cooldown_hits_lookback=0,
            burst_rate_limit_prob=0.02,
        )
        self.assertEqual(result["ram_slots"], 0)
        self.assertNotEqual(result["recommended_mode"], "PARALLEL_WAVE")
        self.assertIn("zero_free_ram_headroom_guard", result["constraints"])
        self.assertLessEqual(result["recommended_batch_size"], 1)

    def test_dependency_on_same_path_prefers_sequential_chain(self) -> None:
        tasks = [
            TaskDescriptor(worker="a", title="a", goal="edit", access="edit", allowed_paths=("src/x.py",)),
            TaskDescriptor(worker="b", title="b", goal="edit", access="edit", allowed_paths=("src/x.py",), depends_on=("a",)),
        ]
        result = compare_execution_modes(tasks, free_ram_gb=32.0, burst_rate_limit_prob=0.05)
        self.assertEqual(result["recommended_mode"], "SEQUENTIAL_CHAIN")
        self.assertTrue(result["has_dependencies"])
        self.assertEqual(result["path_overlap_ratio"], 1.0)
        self.assertEqual(result["overlap_rework_risk"], 1.0)

    def test_path_and_semantic_overlap_are_reported_separately(self) -> None:
        semantic_tasks = [
            TaskDescriptor(worker="s1", title="Refactor oauth token refresh path", goal="harden oauth token refresh", access="edit", allowed_paths=("src/a.py",)),
            TaskDescriptor(worker="s2", title="Repair oauth token refresh handling", goal="verify oauth token refresh", access="edit", allowed_paths=("src/b.py",)),
        ]
        semantic = compare_execution_modes(semantic_tasks, free_ram_gb=32.0, burst_rate_limit_prob=0.01)
        self.assertEqual(semantic["path_overlap_ratio"], 0.0)
        self.assertGreater(semantic["semantic_overlap_ratio"], 0.0)
        self.assertGreater(semantic["overlap_rework_risk"], 0.0)

    def test_deterministic_ablation_disables_monte_carlo_quantiles(self) -> None:
        result = compare_execution_modes(_batch(8), free_ram_gb=32.0, burst_rate_limit_prob=0.10)
        self.assertEqual(result["scoring_basis"], "deterministic_expected")
        self.assertEqual(result["mc_quantiles"], {})
        for mode in ("PARALLEL_WAVE", "STAGGERED_BATCH", "SEQUENTIAL_CHAIN"):
            details = result["mode_details"][mode]
            for key in (
                "expected_cooldown_sec",
                "expected_rework_sec",
                "memory_penalty_sec",
                "queue_cost_sec",
                "schedule_makespan_sec",
                "total_cost_sec",
            ):
                self.assertIn(key, details)

    def test_seeded_monte_carlo_is_reproducible(self) -> None:
        kwargs = dict(
            free_ram_gb=16.0,
            queue_depth=3,
            cooldown_hits_lookback=2,
            burst_rate_limit_prob=0.20,
            use_monte_carlo=True,
            mc_trials=50,
            seed=123,
        )
        first = compare_execution_modes(_batch(10), **kwargs)
        second = compare_execution_modes(_batch(10), **kwargs)
        self.assertEqual(first["mc_quantiles"], second["mc_quantiles"])
        self.assertEqual(first["mode_scores"], second["mode_scores"])
        self.assertEqual(first["scoring_basis"], "monte_carlo_mean")

    def test_dict_tasks_and_duration_hints_fit_lognormal_completion_times(self) -> None:
        raw = [{
            "worker": "hinted",
            "title": "hinted task",
            "goal": "edit",
            "access": "edit",
            "allowed_paths": ["scripts/x.py"],
            "duration_p50_sec": 300.0,
            "duration_p90_sec": 900.0,
        }]
        timings = normalize_task_timings(raw)
        self.assertEqual(len(timings), 1)
        self.assertEqual(timings[0].p50_sec, 300.0)
        self.assertEqual(timings[0].p90_sec, 900.0)
        self.assertGreater(timings[0].mean_sec, 300.0)

        hinted = normalize_task_timings(
            [{"worker": "mapped", "title": "mapped", "goal": "edit", "access": "edit", "allowed_paths": ["scripts/y.py"]}],
            duration_hints={"mapped": {"duration_p50_sec": 120.0, "duration_p90_sec": 240.0}},
        )
        self.assertEqual(hinted[0].p50_sec, 120.0)
        self.assertEqual(hinted[0].p90_sec, 240.0)

    def test_queue_backlog_raises_adjusted_burst_hazard_and_queue_cost(self) -> None:
        result = compare_execution_modes(
            _batch(8),
            free_ram_gb=32.0,
            queue_depth=10,
            cooldown_hits_lookback=2,
            burst_rate_limit_prob=0.10,
        )
        self.assertAlmostEqual(result["adjusted_rate_limit_prob"], 0.46, places=4)
        for mode in ("PARALLEL_WAVE", "STAGGERED_BATCH", "SEQUENTIAL_CHAIN"):
            self.assertEqual(result["mode_details"][mode]["queue_cost_sec"], 120.0)

    def test_empty_batch_degrades_to_sequential_chain(self) -> None:
        result = compare_execution_modes([], free_ram_gb=0.0, use_monte_carlo=True)
        self.assertEqual(result["recommended_mode"], "SEQUENTIAL_CHAIN")
        self.assertEqual(result["task_count"], 0)
        self.assertEqual(result["ram_slots"], 0)
        self.assertIn("empty_task_batch", result["constraints"])


if __name__ == "__main__":
    unittest.main()
