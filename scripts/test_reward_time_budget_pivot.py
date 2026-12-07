#!/usr/bin/env python3
"""test_reward_time_budget_pivot.py - Work B 단위·경계·11대 반례·자동 선택 통합 테스트."""
from __future__ import annotations

from datetime import date
from pathlib import Path
import sys
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import awx_auto_trigger_engine as auto_trig
import deadline_scope_guard as dsg
import dot_tool_pick as dtp
import dynamic_time_budget_advisor as dtba
import fleet_context_policy as fcp
import reward_time_budget_pivot as rtbp


class WorkBRewardTimeBudgetPivotTest(unittest.TestCase):

    def test_deadline_scope_guard_ignores_expired_october_default_when_omitted(self):
        # Today 2026-12-07 without --deadline must NOT produce -52 days false over-budget
        res = dsg.judge("fix", ["scripts/foo.py"], 600, False, False, None, date(2026, 12, 7))
        self.assertEqual(res["verdict"], "adopt-minimal")
        self.assertIsNone(res["deadline"])
        self.assertIsNone(res["daysRemaining"])
        self.assertIsNone(res["remainingSeconds"])

        # Explicit approved parent budget is still strictly enforced
        over = dsg.judge("feature", ["scripts/foo.py"], 600, False, False, None, date(2026, 12, 7), approved_budget_seconds=500)
        self.assertEqual(over["verdict"], "reduce-scope")

        # External AI integration without approved deadline requests evidence instead of assuming stale date
        ai_unpinned = dsg.judge("ai-integration", ["scripts/ext.py"], 600, False, False, None, date(2026, 12, 7))
        self.assertEqual(ai_unpinned["verdict"], "insufficient-evidence")

    def test_dynamic_advisor_suppresses_blind_failure_inflation_and_clamps_parent_budget(self):
        base = dtba.calculate_dynamic_time_budget("fix bug", ["scripts/a.py"], system_safety_factor=1.0)
        same_fail = dtba.calculate_dynamic_time_budget(
            "fix bug", ["scripts/a.py"], previous_failed_turns=3,
            failure_cause="same_cause_repeat", has_new_evidence=False, system_safety_factor=1.0,
        )
        self.assertEqual(base["recommended"]["timeoutSec"], same_fail["recommended"]["timeoutSec"])
        self.assertEqual(same_fail["reconvergencePolicy"], "PIVOT_OR_REDUCE_NO_INFLATION")

        diff_retry = dtba.calculate_dynamic_time_budget(
            "fix bug", ["scripts/a.py"], previous_failed_turns=2,
            failure_cause="recoverable_new_evidence", has_new_evidence=True,
            approved_parent_budget_sec=500, parent_remaining_sec=400, reserve_sec=100,
            system_safety_factor=1.0,
        )
        self.assertEqual(diff_retry["reconvergencePolicy"], "RECONVERGENCE_WITH_NEW_EVIDENCE")
        self.assertLessEqual(diff_retry["approvedAllocation"]["allocatedTimeoutSec"], 300)

        # 429 / 401 -> STOP_NO_REPLAY
        rl = dtba.calculate_dynamic_time_budget(
            "fix bug", ["scripts/a.py"], previous_failed_turns=1,
            failure_cause="rate_limit_429", system_safety_factor=1.0,
        )
        self.assertFalse(rl["executionAllowed"])
        self.assertEqual(rl["reconvergencePolicy"], "STOP_NO_REPLAY")

        # 20 parallel workers x 600s = 12000s cumulative vs 600s wall clock
        par = dtba.compute_parallel_accounting([600.0] * 20, wall_elapsed_sec=600.0)
        self.assertEqual(par["wallElapsedSec"], 600.0)
        self.assertEqual(par["cumulativeAgentSec"], 12000.0)
        self.assertEqual(par["effectiveParallelism"], 20.0)

    def test_eleven_counterexamples_in_agent_pivot_and_compaction(self):
        # 1) High expected reward, low success prob, zero progress -> STOP / PIVOT
        trap = rtbp.evaluate_agent_investment(
            alternate_route=None, expected_raw_gain=0.90, success_prob=0.15, realized_verified_score=0.0,
            repeated_failures=2, same_failure_cause=True,
        )
        self.assertEqual(trap["action"], "STOP")
        self.assertEqual(trap["causeClass"], "DIMINISHING_MARGINAL_UTILITY")

        # 2) Low initial score with unresolved prerequisite & high prob -> DEEPEN
        deepen = rtbp.evaluate_agent_investment(
            alternate_route=None, realized_verified_score=0.05, expected_raw_gain=0.65,
            success_prob=0.75, has_unresolved_prerequisite=True, parent_budget_sec=1800.0, wall_elapsed_sec=120.0,
        )
        self.assertEqual(deepen["action"], "DEEPEN")

        # 3 & 4) Early sufficient verified score -> STOP
        early = rtbp.evaluate_agent_investment(realized_verified_score=0.88, wall_elapsed_sec=90.0, parent_budget_sec=1800.0)
        self.assertEqual(early["action"], "STOP")
        self.assertEqual(early["pivotReason"], "verified_goal_satisfied_early_stop")

        # 5 & 6) Parent exhausted vs HTTP 429 separated + anti-ping-pong
        exh = rtbp.evaluate_agent_investment(parent_budget_sec=600.0, parent_remaining_sec=30.0, reserve_sec=60.0, realized_verified_score=0.50)
        self.assertEqual(exh["action"], "RETURN_PARTIAL")
        self.assertEqual(exh["causeClass"], "PARENT_BUDGET_EXHAUSTED")

        rl429 = rtbp.evaluate_agent_investment(
            current_route="devin:swe-2-1-max", alternate_route="codex:gpt-6.2-sol",
            http_status=429, parent_remaining_sec=900.0,
        )
        self.assertEqual(rl429["action"], "PIVOT")
        self.assertEqual(rl429["causeClass"], "PROVIDER_RATE_LIMIT_429")
        self.assertEqual(rl429["selectedRoute"], "codex:gpt-6.2-sol")

        ping_pong = rtbp.evaluate_agent_investment(
            current_route="codex:gpt-6.2-sol", alternate_route="devin:swe-2-1-max",
            visited_routes=["devin:swe-2-1-max", "codex:gpt-6.2-sol"],
            http_status=429, realized_verified_score=0.40, parent_remaining_sec=900.0,
        )
        self.assertEqual(ping_pong["action"], "RETURN_PARTIAL")

        # 7 & 9) Compaction preserves parent deadline without reset, quarantines foreign task & hypotheses
        job = {"startedEpoch": 1000.0, "parentBudgetSec": 1800.0}
        b1 = fcp.preserve_parent_budget_across_compaction(job, now_epoch=1600.0, reserve_sec=100.0)
        self.assertEqual(b1["remainingSec"], 1200.0)
        b2 = fcp.preserve_parent_budget_across_compaction(job, now_epoch=2000.0, reserve_sec=100.0)
        self.assertEqual(b2["remainingSec"], 800.0)
        self.assertFalse(b2["resetOnCompaction"])

        pkt = rtbp.build_clean_compaction_packet(
            task_id="task-A",
            run_id="run-01",
            goal="Implement Work B skill",
            approved_scope=["scripts/reward_time_budget_pivot.py"],
            parent_budget_sec=1800.0,
            parent_started_epoch=1000.0,
            now_epoch=1750.0,
            reserve_sec=90.0,
            base_commit="9fa1e806a6f7",
            live_file_hashes={"scripts/a.py": "sha_live_1", "scripts/b.py": "sha_changed"},
            candidate_passes=[
                {"taskId": "task-A", "checkId": "unit_a", "verified": True, "path": "scripts/a.py", "sha256": "sha_live_1"},
                {"taskId": "task-A", "checkId": "unit_b", "verified": True, "path": "scripts/b.py", "sha256": "sha_old"},
                {"taskId": "task-A", "checkId": "unverified_guess", "verified": False},
                {"taskId": "task-FOREIGN", "checkId": "foreign_pass", "verified": True},
            ],
            remaining_checks=["run integration check"],
            failed_approaches=["blind 1.75x retry"],
            current_owner="agy-main-orchestrator",
            next_independent_check="python -B -m unittest scripts/test_reward_time_budget_pivot.py",
            user_model_directives={"commander": "Gemini 4 Carbon High", "sol": "gpt-6.2-sol", "devin": "swe-2-1-max"},
            raw_notes_or_hypotheses=[
                {"taskId": "task-A", "verifiedFact": False, "text": "maybe network is slow"},
                {"taskId": "task-FOREIGN", "verifiedFact": True, "text": "other task note"},
            ],
        )
        self.assertEqual(pkt["3_parentBudget"]["remainingSec"], 1050.0)
        self.assertFalse(pkt["3_parentBudget"]["budgetResetOnCompaction"])
        self.assertEqual(pkt["5_verifiedPasses"], ["unit_a"])
        self.assertIn("unit_b(STALE_PASS:hash_changed)", pkt["6_remainingItems"])
        self.assertEqual(pkt["contaminationAudit"]["foreignTaskEntriesQuarantined"], 2)
        self.assertEqual(pkt["contaminationAudit"]["unverifiedHypothesesExcluded"], 2)
        self.assertLessEqual(pkt["resumeBytes"], 3000)
        self.assertLessEqual(pkt["resumeLineCount"], 40)

        # 8) Concurrent multi-agent duplicate reward suppression
        dedup = rtbp.deduplicate_agent_rewards([
            {"taskId": "task-A", "agent": "D04", "criterionId": "guard_zero_ms", "targetSha256": "abc", "evidenceId": "test1", "verified": True, "receiptSha256": "r1", "rawReward": 1.0},
            {"taskId": "task-A", "agent": "D07", "criterionId": "guard_zero_ms", "targetSha256": "abc", "evidenceId": "test1", "verified": True, "receiptSha256": "r2", "rawReward": 1.0},
            {"taskId": "task-A", "agent": "D08", "criterionId": "unverified_claim", "verified": False, "rawReward": 5.0},
            {"taskId": "task-OTHER", "agent": "D19", "criterionId": "guard_zero_ms", "verified": True, "receiptSha256": "r3", "rawReward": 1.0},
        ], active_task_id="task-A")
        self.assertEqual(dedup["acceptedCount"], 1)
        self.assertEqual(dedup["duplicateSuppressedCount"], 1)
        self.assertEqual(dedup["unverifiedHeldCount"], 1)
        self.assertEqual(dedup["foreignRejectedCount"], 1)
        self.assertEqual(dedup["netVerifiedReward"], 1.0)

        # 10) Local wait expired vs remote termination + late arrival quarantine
        lw = rtbp.evaluate_agent_investment(local_wait_expired=True, remote_terminated_confirmed=False, realized_verified_score=0.5)
        self.assertEqual(lw["causeClass"], "LOCAL_WAIT_EXPIRED")
        self.assertFalse(lw["remoteTerminationConfirmed"])

        late = rtbp.quarantine_late_arrival(active_run_id="run-new", arriving_run_id="run-old", fallback_committed=True, parent_expired=False)
        self.assertFalse(late["adoptResult"])
        self.assertFalse(late["spawnFollowUp"])
        self.assertEqual(late["status"], "QUARANTINED_LATE_ARRIVAL")

    def test_skill_auto_selection_and_simple_task_non_interference(self):
        # Complex marginal-utility / repeated-failure / budget-pivot prompt selects demo1-reward-time-budget-pivot
        picked = dtp.pick(REPO_ROOT, "보상 대비 시간 예산과 한계효용 피벗 판단 및 반복 실패 예산 과투입 방지")
        skill_name = picked["skill"]["name"] if isinstance(picked.get("skill"), dict) else picked.get("skill")
        self.assertEqual(skill_name, "demo1-reward-time-budget-pivot")
        if isinstance(picked.get("skill"), dict):
            self.assertTrue(picked["skill"].get("exists"))

        trig = auto_trig.evaluate_trigger(
            "반복 실패 예산 과투입을 막고 한계효용 피벗으로 전환해줘",
            root=REPO_ROOT, client="agy", env={},
        )
        self.assertTrue(trig["triggered"])
        self.assertIn("reward_time_budget_pivot", trig["scenarios"])
        self.assertLessEqual(len(trig["hookHint"].encode("utf-8")), 379)

        # Simple task does NOT select demo1-reward-time-budget-pivot
        simple_pick = dtp.pick(REPO_ROOT, "db_agent preset counts 확인")
        simple_skill = simple_pick["skill"]["name"] if isinstance(simple_pick.get("skill"), dict) else simple_pick.get("skill")
        self.assertNotEqual(simple_skill, "demo1-reward-time-budget-pivot")

        simple_trig = auto_trig.evaluate_trigger("안녕하세요 오늘 날씨 어때요", root=REPO_ROOT, client="agy", env={})
        self.assertFalse(simple_trig["triggered"])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=1).run(suite)
    fails = len(res.failures) + len(res.errors)
    print(f"testCount={res.testsRun} failures={fails} skipped={len(res.skipped)}")
    sys.exit(0 if res.wasSuccessful() else 1)
