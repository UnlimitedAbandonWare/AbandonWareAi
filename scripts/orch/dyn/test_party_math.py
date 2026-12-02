#!/usr/bin/env python3
"""Unit tests for dynamic JEV party math: calibration, MAB, pacing, hazard, loadouts."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.orch.contracts import AgentCapabilityProfile, TaskDescriptor  # noqa: E402
from scripts.orch.dyn.calib_bandit import (  # noqa: E402
    ContextualThompsonBandit,
    compute_calibration_metrics,
    compute_expected_utility,
    estimate_success_probability,
    estimate_time_and_cost,
    fit_temperature,
)
from scripts.orch.dyn.pacing_hazard import (  # noqa: E402
    compare_execution_modes,
    evaluate_swap_hazard,
)
from scripts.orch.dyn.party_loadout import (  # noqa: E402
    compose_party,
    score_loadout_roi,
    select_loadout,
)


def _scale_probs(preds: list[float], temp: float) -> list[float]:
    out: list[float] = []
    for p in preds:
        pc = max(1e-5, min(1.0 - 1e-5, p))
        z = math.log(pc / (1.0 - pc)) / temp
        out.append(1.0 / (1.0 + math.exp(-z)))
    return out


def _make_profiles() -> dict[str, AgentCapabilityProfile]:
    return {
        "agy:scout": AgentCapabilityProfile(
            agent_id="agy-scout-1",
            agent_family="agy",
            model="gemini-scout",
            role_archetype="support",
            alpha=8.0,
            beta=2.0,
            cooldown_alpha=9.0,
            cooldown_beta=1.0,
            dur_p50_sec=120.0,
            dur_p90_sec=240.0,
            tokens_mean=180_000.0,
            effective_n=8.0,
            stats={"attack": 45.0, "support": 85.0, "attack_speed": 80.0, "synergy": 75.0, "defense": 60.0},
        ),
        "devin:swe-2-1-max": AgentCapabilityProfile(
            agent_id="devin-swe21-1",
            agent_family="devin",
            model="swe-2-1-max",
            role_archetype="burst",
            alpha=9.0,
            beta=3.0,
            cooldown_alpha=7.0,
            cooldown_beta=3.0,
            dur_p50_sec=500.0,
            dur_p90_sec=1000.0,
            tokens_mean=1_400_000.0,
            effective_n=10.0,
            stats={"attack": 78.0, "burst": 82.0, "support": 55.0, "synergy": 70.0, "defense": 65.0},
        ),
        "codex:gpt-6.2-sol": AgentCapabilityProfile(
            agent_id="codex-sol-1",
            agent_family="codex",
            model="gpt-6.2-sol",
            role_archetype="judge",
            alpha=11.0,
            beta=2.0,
            cooldown_alpha=9.0,
            cooldown_beta=1.0,
            dur_p50_sec=420.0,
            dur_p90_sec=800.0,
            tokens_mean=900_000.0,
            effective_n=11.0,
            stats={"attack": 88.0, "burst": 86.0, "defense": 90.0, "synergy": 72.0, "support": 60.0},
        ),
    }


class TestCalibrationAndBandit(unittest.TestCase):
    def test_temperature_fit_improves_brier_and_ece(self) -> None:
        preds = [0.95, 0.94, 0.92, 0.93, 0.91, 0.95, 0.92, 0.93, 0.94, 0.91,
                 0.06, 0.07, 0.08, 0.05, 0.09, 0.06, 0.08, 0.07, 0.05, 0.08]
        actuals = [1, 1, 1, 0, 1, 1, 0, 1, 1, 0,
                   0, 0, 1, 0, 0, 1, 0, 0, 1, 0]
        raw_m = compute_calibration_metrics(preds, actuals)
        temp = fit_temperature(preds, actuals)
        self.assertGreater(temp, 1.0)
        self.assertLessEqual(temp, 3.0)
        cal_m = compute_calibration_metrics(_scale_probs(preds, temp), actuals)
        self.assertLess(cal_m["brier_score"], raw_m["brier_score"])
        self.assertLess(cal_m["ece"], raw_m["ece"])
        self.assertLess(cal_m["log_loss"], raw_m["log_loss"])

    def test_success_prob_penalizes_four_plus_paths_unless_decomposed(self) -> None:
        prof = _make_profiles()["devin:swe-2-1-max"]
        wide_task = TaskDescriptor(
            worker="w-wide", title="wide edit", goal="edit 5 files", access="edit",
            priority=1, difficulty="medium", task_class="multi_file_edit",
            allowed_paths=("a.py", "b.py", "c.py", "d.py", "e.py"),
        )
        raw_est = estimate_success_probability(prof, wide_task, prior_support_used=False, jev_prob=0.80)
        decomp_est = estimate_success_probability(prof, wide_task, prior_support_used=True, jev_prob=0.80)
        self.assertGreater(decomp_est["p_exec"], raw_est["p_exec"] + 0.08)
        self.assertFalse(raw_est["abstain_off_support"])

        blank = AgentCapabilityProfile(agent_id="new", agent_family="devin", model="swe-2-1-max", role_archetype="burst")
        blank_est = estimate_success_probability(blank, wide_task)
        self.assertEqual(blank_est["support_density"], 0.0)
        self.assertTrue(blank_est["abstain_off_support"])

        tc = estimate_time_and_cost(prof, wide_task, queue_depth=2, cooldown_remaining_sec=45.0)
        self.assertEqual(set(tc.keys()), {"est_queue_wait_sec", "est_exec_p50_sec", "est_exec_p90_sec", "est_total_sec", "est_tokens", "est_cost_usd"})
        self.assertEqual(tc["est_cost_usd"], 0.0)
        ev_good = compute_expected_utility(wide_task, decomp_est["p_effective"], tc["est_total_sec"], tc["est_tokens"], 0.1, 0.05)
        ev_bad = compute_expected_utility(wide_task, 0.15, tc["est_total_sec"] * 2, tc["est_tokens"], 0.6, 0.7)
        self.assertGreater(ev_good, ev_bad)

    def test_thompson_bandit_adapts_logs_propensity_and_respects_censoring(self) -> None:
        bandit = ContextualThompsonBandit(seed=7, min_support_density=0.15)
        abstain = bandit.select("java_core_edit", ["arm_a", "arm_b"])
        self.assertTrue(abstain["abstained"])
        self.assertIsNone(abstain["arm_id"])

        forced = bandit.select("java_core_edit", ["arm_a", "arm_b"], force_fallback=True)
        self.assertFalse(forced["abstained"])
        self.assertIn(forced["arm_id"], ("arm_a", "arm_b"))

        bandit.ensure_arm("java_core_edit", "arm_bad", alpha=2.0, beta=2.0, effective_n=2.0)
        bandit.ensure_arm("java_core_edit", "arm_good", alpha=2.0, beta=2.0, effective_n=2.0)
        picks: dict[str, int] = {"arm_bad": 0, "arm_good": 0}
        for i in range(60):
            res = bandit.select("java_core_edit", ["arm_bad", "arm_good"])
            self.assertFalse(res["abstained"])
            self.assertGreater(res["propensity"], 0.0)
            self.assertLessEqual(res["propensity"], 1.0)
            arm = str(res["arm_id"])
            picks[arm] += 1
            reward = 1.0 if (arm == "arm_good" and i % 5 != 0) or (arm == "arm_bad" and i % 6 == 0) else 0.0
            bandit.record_reward("java_core_edit", arm, reward, censored=False)

        self.assertGreater(picks["arm_good"], picks["arm_bad"])
        before_censor = bandit.get_arm_state("java_core_edit", "arm_good")
        bandit.record_reward("java_core_edit", "arm_good", 0.0, censored=True)
        after_censor = bandit.get_arm_state("java_core_edit", "arm_good")
        self.assertEqual(before_censor, after_censor)


class TestPacingAndSwapHazard(unittest.TestCase):
    def test_staggered_batch_beats_20_burst_under_cooldown_pressure(self) -> None:
        tasks = [
            TaskDescriptor(worker=f"w{i}", title=f"slice {i}", goal="edit", access="edit", allowed_paths=(f"src/m{i}.py",))
            for i in range(20)
        ]
        res = compare_execution_modes(
            tasks, free_ram_gb=16.0, queue_depth=6, cooldown_hits_lookback=3,
            burst_rate_limit_prob=0.35, use_monte_carlo=True, mc_trials=120, seed=42,
        )
        self.assertEqual(res["recommended_mode"], "STAGGERED_BATCH")
        self.assertGreater(res["mode_scores"]["STAGGERED_BATCH"], res["mode_scores"]["PARALLEL_WAVE"])
        self.assertLess(res["recommended_batch_size"], 20)
        self.assertGreater(res["recommended_stagger_sec"], 0.0)
        self.assertIn("STAGGERED_BATCH", res["mc_quantiles"])
        self.assertGreater(res["mc_quantiles"]["PARALLEL_WAVE"]["cliff_rate"], res["mc_quantiles"]["STAGGERED_BATCH"]["cliff_rate"])

        low_press = compare_execution_modes(tasks[:6], free_ram_gb=64.0, queue_depth=0, cooldown_hits_lookback=0, burst_rate_limit_prob=0.02)
        self.assertEqual(low_press["recommended_mode"], "PARALLEL_WAVE")

        dep_tasks = [
            TaskDescriptor(worker="a", title="a", goal="edit", access="edit", allowed_paths=("src/x.py",)),
            TaskDescriptor(worker="b", title="b", goal="edit", access="edit", allowed_paths=("src/x.py",), depends_on=("a",)),
        ]
        seq_res = compare_execution_modes(dep_tasks, free_ram_gb=32.0, burst_rate_limit_prob=0.05)
        self.assertEqual(seq_res["recommended_mode"], "SEQUENTIAL_CHAIN")

    def test_swap_hazard_strict_invariants_and_hot_loop(self) -> None:
        for code in (401, 403, 429):
            d = evaluate_swap_hazard({"worker": "w1", "run_id": "r1"}, {"state": "FAILED", "httpStatus": code})
            self.assertEqual(d.action, "STOP_NO_RETRY")
        d_rl = evaluate_swap_hazard({"worker": "w1", "run_id": "r1"}, {"state": "RATE_LIMITED"})
        self.assertEqual(d_rl.action, "STOP_NO_RETRY")

        d_unk = evaluate_swap_hazard({"worker": "w2", "run_id": "r2"}, {"state": "DELIVERY_UNKNOWN"})
        self.assertEqual(d_unk.action, "RECONCILE_DELIVERY")

        d_unconf = evaluate_swap_hazard({"worker": "w3", "run_id": "r3"}, {"state": "DONE", "accepted": False, "acceptanceStatus": "UNVERIFIED"})
        self.assertEqual(d_unconf.action, "VERIFY_FIRST")

        d_ok = evaluate_swap_hazard(
            {"worker": "w4", "run_id": "r4"}, {"state": "RUNNING", "idle_seconds": 10},
            {"steps": 14, "cache_hit_pct": 76.0, "tool_repeat_streak": 0},
        )
        self.assertEqual(d_ok.action, "KEEP")

        d_loop = evaluate_swap_hazard(
            {"worker": "w5", "run_id": "run-hot-5"},
            {"state": "RUNNING", "idle_seconds": 360},
            {
                "steps": 84, "cache_hit_pct": 22.0, "tool_repeat_streak": 6,
                "identical_error_loop": 1, "duplicate_reads": 8,
                "scope_drift_count": 0, "unread_token_burn": 360_000, "hot_loop_detected": True,
            },
        )
        self.assertEqual(d_loop.action, "COMPACT_RESPAWN")
        self.assertIn("replaces=run-hot-5", d_loop.compressed_context_hint)

        d_drift = evaluate_swap_hazard(
            {"worker": "w6", "run_id": "run-drift-6"},
            {"state": "RUNNING", "idle_seconds": 400},
            {"steps": 90, "cache_hit_pct": 18.0, "identical_error_loop": 3, "scope_drift_count": 2},
        )
        self.assertEqual(d_drift.action, "HOT_SWAP_SOL")


class TestPartyCompositionAndLoadout(unittest.TestCase):
    def test_loadout_three_skill_cap_and_scatter_penalty(self) -> None:
        task = TaskDescriptor(
            worker="w-java", title="fix chat", goal="edit java", access="edit",
            task_class="java_core_edit", allowed_paths=("main/java/ChatService.java",),
        )
        loadout = select_loadout(task, "codex", "burst_attack", registry=object())
        self.assertLessEqual(len(loadout.skills), 3)
        self.assertGreaterEqual(len(loadout.skills), 1)

        lean_oh, _, _, lean_roi = score_loadout_roi(("s1", "s2"), ("m1",), ("python",))
        bloat_oh, _, _, bloat_roi = score_loadout_roi(("s1", "s2", "s3", "s4", "s5", "s6"), ("m1",), ("python",))
        self.assertGreater(bloat_oh, lean_oh + 1000)
        self.assertGreater(lean_roi, bloat_roi + 0.30)

    def test_compose_party_single_vs_multi_stage_and_observed_synergy(self) -> None:
        profiles = _make_profiles()
        narrow_task = TaskDescriptor(
            worker="w-narrow", title="doc update", goal="update doc", access="edit",
            priority=2, difficulty="low", task_class="doc_config_edit", allowed_paths=("docs/note.md",),
        )
        single = compose_party(narrow_task, profiles)
        self.assertEqual(single.decision_mode, "SINGLE_AGENT")
        self.assertEqual(len(single.stages), 1)

        wide_p0 = TaskDescriptor(
            worker="w-wide-p0", title="core refactor", goal="refactor 5 files", access="edit",
            priority=0, difficulty="high", task_class="java_core_edit",
            allowed_paths=("a.java", "b.java", "c.java", "d.java", "e.java"),
        )
        party = compose_party(wide_p0, profiles, queue_state={"cooldown_pressure": 0.45, "free_ram_gb": 16.0})
        self.assertEqual(party.decision_mode, "MULTI_STAGE_PARTY")
        stage_names = [s.stage for s in party.stages]
        self.assertIn("pre_support", stage_names)
        self.assertIn("burst_attack", stage_names)
        self.assertIn("parallel_linkage", stage_names)
        self.assertIn("defense_verify", stage_names)
        pre = next(s for s in party.stages if s.stage == "pre_support")
        self.assertNotIn(pre.model, ("gpt-6.2-sol", "swe-2-1-max"))
        self.assertGreater(party.party_synergy_lift, 0.0)

        blank_profiles = {
            "devin:swe-2-1-max": AgentCapabilityProfile(
                agent_id="devin-blank", agent_family="devin", model="swe-2-1-max", role_archetype="burst"
            )
        }
        blank_party = compose_party(wide_p0, blank_profiles)
        self.assertEqual(blank_party.party_synergy_lift, 0.0)


if __name__ == "__main__":
    unittest.main()
