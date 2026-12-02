#!/usr/bin/env python3
"""Offline unit tests for scripts/orch/ev_bandit.py."""
from __future__ import annotations

import inspect
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import AgentCapabilityProfile, TaskDescriptor  # noqa: E402
from scripts.orch.ev_bandit import (  # noqa: E402
    ContextualThompsonMAB,
    TaskEVEstimate,
    compute_expected_utility,
    expected_utility_components,
    prioritize_tasks,
    select_arm_thompson,
)
import scripts.orch.ev_bandit as ev_bandit_module  # noqa: E402


def _profile(
    agent_id: str,
    *,
    strong: bool = True,
    family: str = "devin",
    model: str = "swe-2-1-max",
) -> AgentCapabilityProfile:
    stat_value = 82.0 if strong else 28.0
    return AgentCapabilityProfile(
        agent_id=agent_id,
        agent_family=family,
        model=model,
        role_archetype="burst",
        stats={
            "attack": stat_value,
            "attack_speed": stat_value,
            "burst": stat_value,
            "support": stat_value,
            "defense": stat_value,
            "recovery": stat_value,
            "synergy": stat_value,
            "sustain": stat_value,
        },
        alpha=9.0 if strong else 2.0,
        beta=2.0 if strong else 9.0,
        effective_n=9.0,
        rework_rate=0.1 if strong else 0.6,
    )


def _task(worker: str = "w", *, priority: int = 1, task_class: str = "python_script_edit") -> TaskDescriptor:
    return TaskDescriptor(
        worker=worker,
        title=worker,
        goal="edit one scoped python file",
        access="edit",
        priority=priority,
        difficulty="medium",
        task_class=task_class,
        allowed_paths=("scripts/orch/example.py",),
    )


class ExpectedUtilityTests(unittest.TestCase):
    def test_expected_utility_is_multi_objective_and_profile_aware(self) -> None:
        task = _task("ev-profile")
        strong = _profile("agent-strong", strong=True)
        weak = _profile("agent-weak", strong=False)

        strong_ev = compute_expected_utility(task, strong, 0.75, 300.0, 60.0, 400_000.0, 0.10, 0.05)
        weak_ev = compute_expected_utility(task, weak, 0.75, 300.0, 60.0, 400_000.0, 0.10, 0.05)
        low_p_ev = compute_expected_utility(task, strong, 0.25, 300.0, 60.0, 400_000.0, 0.10, 0.05)
        slow_ev = compute_expected_utility(task, strong, 0.75, 1_200.0, 60.0, 400_000.0, 0.10, 0.05)
        queued_ev = compute_expected_utility(task, strong, 0.75, 300.0, 900.0, 400_000.0, 0.10, 0.05)
        risky_ev = compute_expected_utility(task, strong, 0.75, 300.0, 60.0, 2_000_000.0, 0.70, 0.80)

        self.assertGreater(strong_ev, weak_ev)
        self.assertGreater(strong_ev, low_p_ev)
        self.assertGreater(strong_ev, slow_ev)
        self.assertGreater(strong_ev, queued_ev)
        self.assertGreater(strong_ev, risky_ev)

        parts = expected_utility_components(task, strong, 0.75, 300.0, 60.0, 400_000.0, 0.10, 0.05)
        for key in (
            "success_gain",
            "rework_cost",
            "duration_cost",
            "wait_cost",
            "token_cost",
            "cooldown_cost",
            "deadline_penalty",
            "utility",
        ):
            self.assertIn(key, parts)
        reconstructed = (
            parts["success_gain"]
            - parts["rework_cost"]
            - parts["duration_cost"]
            - parts["wait_cost"]
            - parts["token_cost"]
            - parts["cooldown_cost"]
            - parts["deadline_penalty"]
        )
        self.assertAlmostEqual(parts["utility"], reconstructed, places=7)

    def test_deadline_overrun_penalizes_total_duration_plus_wait(self) -> None:
        task = _task("deadline")
        task.deadline_sec = 500.0
        profile = _profile("agent-strong", strong=True)
        within = compute_expected_utility(task, profile, 0.75, 300.0, 100.0, 100_000.0, 0.1, 0.0)
        overrun = compute_expected_utility(task, profile, 0.75, 300.0, 400.0, 100_000.0, 0.1, 0.0)
        self.assertGreater(within, overrun)
        parts = expected_utility_components(task, profile, 0.75, 300.0, 400.0, 100_000.0, 0.1, 0.0)
        self.assertGreater(parts["deadline_penalty"], 0.0)


class ContextualThompsonMABTests(unittest.TestCase):
    def test_seeded_selection_is_deterministic_and_posteriors_are_loadout_scoped(self) -> None:
        arms = [("agent-a", "loadout-one"), ("agent-b", "loadout-one")]
        first = ContextualThompsonMAB(seed=42)
        second = ContextualThompsonMAB(seed=42)
        seq_first = [first.select_arm_thompson("python_script_edit", arms)["arm_id"] for _ in range(6)]
        seq_second = [second.select_arm_thompson("python_script_edit", arms)["arm_id"] for _ in range(6)]
        self.assertEqual(seq_first, seq_second)

        for _ in range(6):
            first.record_reward("python_script_edit", "agent-a", "loadout-one", 1.0)
        trained = first.get_arm_state("python_script_edit", "agent-a", "loadout-one")
        other_loadout = first.get_arm_state("python_script_edit", "agent-a", "loadout-two")
        other_task = first.get_arm_state("doc_config_edit", "agent-a", "loadout-one")
        self.assertGreater(trained["mean"], 0.70)
        self.assertAlmostEqual(other_loadout["mean"], 0.5, places=6)
        self.assertAlmostEqual(other_task["mean"], 0.5, places=6)

    def test_functional_select_cold_start_floor_and_censoring(self) -> None:
        result = select_arm_thompson(
            "python_script_edit",
            [("agent-z", "loadout"), ("agent-a", "loadout")],
            seed=3,
            cold_start_floor=0.95,
        )
        self.assertFalse(result["abstained"])
        self.assertGreaterEqual(min(result["sampled_values"].values()), 0.95)
        self.assertTrue(result["cold_start_floor_applied"])

        bandit = ContextualThompsonMAB(seed=5)
        before = bandit.get_arm_state("python_script_edit", "agent-a", "loadout")
        after = bandit.record_reward(
            "python_script_edit", "agent-a", "loadout", 0.0, censored=True
        )
        self.assertEqual(before, {k: v for k, v in after.items() if k != "censored"})
        self.assertEqual(bandit.select_arm_thompson("python_script_edit", [])["reason"], "no_arms")

    def test_average_regret_decreases_as_posterior_learns(self) -> None:
        true_p = {"good": 0.8, "bad": 0.2}
        bandit = ContextualThompsonMAB(seed=123, forgetting_factor=1.0, cold_start_floor=0.2)
        env = random.Random(999)
        regrets: list[float] = []
        picks = {"good": 0, "bad": 0}
        for _ in range(180):
            selected = bandit.select_arm_thompson("python_script_edit", [("good", "l"), ("bad", "l")])
            arm = str(selected["agent_id"])
            picks[arm] += 1
            reward = 1.0 if env.random() < true_p[arm] else 0.0
            bandit.record_reward("python_script_edit", arm, "l", reward)
            regrets.append(0.8 - true_p[arm])

        early_avg_regret = sum(regrets[:30]) / 30.0
        late_avg_regret = sum(regrets[-30:]) / 30.0
        self.assertLess(late_avg_regret, early_avg_regret)
        self.assertLess(late_avg_regret, 0.05)
        self.assertGreater(picks["good"], picks["bad"])

    def test_thompson_adapts_when_reward_distribution_shifts(self) -> None:
        bandit = ContextualThompsonMAB(seed=77, forgetting_factor=0.90, cold_start_floor=0.2)
        env = random.Random(1234)
        counts_pre = {"a": 0, "b": 0}
        counts_post = {"a": 0, "b": 0}
        counts_late = {"a": 0, "b": 0}
        for i in range(220):
            probs = {"a": 0.8, "b": 0.2} if i < 80 else {"a": 0.2, "b": 0.8}
            selected = bandit.select_arm_thompson("shift_task", [("a", "l"), ("b", "l")])
            arm = str(selected["agent_id"])
            reward = 1.0 if env.random() < probs[arm] else 0.0
            bandit.record_reward("shift_task", arm, "l", reward)
            if i < 80:
                counts_pre[arm] += 1
            else:
                counts_post[arm] += 1
            if i >= 160:
                counts_late[arm] += 1

        self.assertGreater(counts_pre["a"], counts_pre["b"])
        self.assertGreater(counts_post["b"], counts_post["a"])
        self.assertGreater(counts_late["b"], 3 * counts_late["a"])
        self.assertGreater(
            bandit.get_arm_state("shift_task", "b", "l")["mean"],
            bandit.get_arm_state("shift_task", "a", "l")["mean"],
        )


class DynamicPrioritizationTests(unittest.TestCase):
    def test_prioritize_tasks_orders_by_ev_and_reorders_after_bandit_feedback(self) -> None:
        task_class = "python_script_edit"
        first_task = _task("candidate-first", priority=2, task_class=task_class)
        second_task = _task("candidate-second", priority=2, task_class=task_class)
        blank_a = _profile("agent-a", strong=True)
        blank_b = _profile("agent-b", strong=True)
        blank_a.effective_n = 0.0
        blank_a.alpha = 1.0
        blank_a.beta = 1.0
        blank_b.effective_n = 0.0
        blank_b.alpha = 1.0
        blank_b.beta = 1.0
        estimates = [
            TaskEVEstimate(first_task, blank_a, 0.78, 300.0, 20.0, 300_000.0, 0.15, 0.05, "agent-a", "l"),
            TaskEVEstimate(second_task, blank_b, 0.77, 300.0, 20.0, 300_000.0, 0.15, 0.05, "agent-b", "l"),
        ]

        initial = prioritize_tasks(estimates)
        self.assertEqual([row["rank"] for row in initial], [1, 2])
        self.assertGreaterEqual(initial[0]["expected_utility"], initial[1]["expected_utility"])
        self.assertEqual(initial[0]["worker"], "candidate-first")

        bandit = ContextualThompsonMAB(seed=11)
        for _ in range(12):
            bandit.record_reward(task_class, "agent-a", "l", 0.0)
        reranked = prioritize_tasks(estimates, bandit=bandit)
        self.assertEqual(reranked[0]["worker"], "candidate-second")
        self.assertEqual(reranked[1]["worker"], "candidate-first")
        self.assertGreater(reranked[0]["expected_utility"], reranked[1]["expected_utility"])
        self.assertGreater(reranked[1]["bandit_posterior_weight"], 0.0)


def tearDownModule() -> None:
    cites = [
        ("compute_expected_utility", ev_bandit_module.compute_expected_utility),
        ("ContextualThompsonMAB.select_arm_thompson", ev_bandit_module.ContextualThompsonMAB.select_arm_thompson),
        ("prioritize_tasks", ev_bandit_module.prioritize_tasks),
    ]
    for name, obj in cites:
        print(f"CITE {name} scripts/orch/ev_bandit.py:{inspect.getsourcelines(obj)[1]}")


if __name__ == "__main__":
    unittest.main()
