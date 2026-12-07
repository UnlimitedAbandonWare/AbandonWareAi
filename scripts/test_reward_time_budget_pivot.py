#!/usr/bin/env python3
"""Unit & mandatory counterexample tests for Work B:
- scripts/reward_time_budget_pivot.py
- scripts/dynamic_time_budget_advisor.py
- scripts/fleet_context_policy.py
- scripts/dot_tool_pick.py & scripts/awx_auto_trigger_engine.py
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import awx_auto_trigger_engine as auto_trig  # noqa: E402
import dot_tool_pick as dtp  # noqa: E402
import dynamic_time_budget_advisor as advisor  # noqa: E402
import fleet_context_policy as fcp  # noqa: E402
import reward_time_budget_pivot as rtbp  # noqa: E402


class RewardTimeBudgetPivotTests(unittest.TestCase):
    def test_advisor_separates_recommended_from_approved_parent_and_blocks_blind_175x(self):
        # Same-cause repeated failure without new evidence must NOT get 1.75x inflation
        stalled = advisor.calculate_dynamic_time_budget(
            goal="fix time budget edge case",
            files=["scripts/a.py", "scripts/b.py"],
            task_type="quick_fix",
            previous_failed_turns=2,
            failure_cause="same_cause_repeat",
            has_new_evidence=False,
            approved_parent_budget_sec=300,
            parent_remaining_sec=240,
            reserve_sec=30,
            parallel_worker_durations_sec=[60.0, 60.0, 60.0, 60.0],
            wall_elapsed_sec=60.0,
        )
        self.assertEqual(stalled["reconvergencePolicy"], "PIVOT_OR_REDUCE_NO_INFLATION")
        self.assertLessEqual(stalled["approvedAllocation"]["usableParentRemainingSec"], 210)
        self.assertLessEqual(stalled["approvedAllocation"]["allocatedTimeoutSec"], 210)
        self.assertEqual(stalled["parallelAccounting"]["wallElapsedSec"], 60.0)
        self.assertEqual(stalled["parallelAccounting"]["cumulativeAgentSec"], 240.0)

        # Rate-limit 429 and Auth 401/403 must stop without replay or budget expansion
        rl = advisor.calculate_dynamic_time_budget(
            goal="verify rag",
            previous_failed_turns=1,
            failure_cause="rate_limit_429",
            approved_parent_budget_sec=600,
            parent_remaining_sec=500,
        )
        self.assertEqual(rl["reconvergencePolicy"], "STOP_NO_REPLAY")
        self.assertFalse(rl["executionAllowed"])
        self.assertEqual(rl["approvedAllocation"]["allocatedTimeoutSec"], 0)
        self.assertEqual(rl["runtimeGuards"]["max_turns"], 0)

    def test_eleven_counterexamples_and_compaction_safety(self):
        # 1) High expected reward, low success prob, zero progress -> PIVOT once or STOP without alternate
        no_alt = rtbp.evaluate_agent_investment(
            current_route="devin:swe-2-1-max",
            alternate_route=None,
            wall_elapsed_sec=300.0,
            parent_budget_sec=900.0,
            realized_verified_score=0.02,
            expected_raw_gain=0.90,
            success_prob=0.12,
            repeated_failures=1,
            same_failure_cause=True,
        )
        self.assertEqual(no_alt["action"], "STOP")
        self.assertEqual(no_alt["causeClass"], "DIMINISHING_MARGINAL_UTILITY")

        one_pivot = rtbp.execute_with_budget_pivot(
            {
                "current_route": "devin:swe-2-1-max",
                "alternate_route": "codex:gpt-6.2-sol",
                "wall_elapsed_sec": 300.0,
                "parent_budget_sec": 900.0,
                "realized_verified_score": 0.0,
                "expected_raw_gain": 0.90,
                "success_prob": 0.10,
                "alternate_expected_gain": 0.70,
                "alternate_success_prob": 0.85,
                "repeated_failures": 1,
                "same_failure_cause": True,
            },
            primary_fn=lambda: self.fail("Stalled primary route must not be invoked"),
            alternate_fn=lambda route: f"executed:{route}",
        )
        self.assertEqual(one_pivot["decision"]["action"], "PIVOT")
        self.assertEqual(one_pivot["primaryCalls"], 0)
        self.assertEqual(one_pivot["alternateCalls"], 1)
        self.assertEqual(one_pivot["result"], "executed:codex:gpt-6.2-sol")

        # 2) Low initial score on complex task with prerequisite -> DEEPEN (do NOT abort early)
        deep = rtbp.evaluate_agent_investment(
            current_route="codex:gpt-6.2-sol",
            alternate_route=None,
            wall_elapsed_sec=120.0,
            parent_budget_sec=1200.0,
            est_next_step_sec=180.0,
            realized_verified_score=0.08,
            expected_raw_gain=0.65,
            success_prob=0.75,
            uncertainty=0.15,
            has_unresolved_prerequisite=True,
        )
        self.assertEqual(deep["action"], "DEEPEN")

        # 3) Search count rises with 0 items used & 0 quality delta -> DIMINISHING_MARGINAL_UTILITY (RETURN_PARTIAL / REDUCE)
        zero_contrib = rtbp.evaluate_agent_investment(
            current_route="devin:swe-2-1-max",
            alternate_route=None,
            wall_elapsed_sec=200.0,
            parent_budget_sec=900.0,
            realized_verified_score=0.55,
            search_items_added=6,
            search_items_used=0,
            quality_delta=0.0,
        )
        self.assertEqual(zero_contrib["action"], "RETURN_PARTIAL")
        self.assertEqual(zero_contrib["causeClass"], "DIMINISHING_MARGINAL_UTILITY")

        # 4) Early sufficient verified gain -> STOP
        suff = rtbp.evaluate_agent_investment(
            wall_elapsed_sec=60.0,
            parent_budget_sec=900.0,
            realized_verified_score=0.88,
        )
        self.assertEqual(suff["action"], "STOP")
        self.assertEqual(suff["pivotReason"], "verified_goal_satisfied_early_stop")

        # 5) Parent budget exhausted ALWAYS beats local_wait_expired and 429 (SOL-05 exact repros!)
        exp_with_local_wait = rtbp.evaluate_agent_investment(
            wall_elapsed_sec=900.0,
            parent_budget_sec=900.0,
            parent_remaining_sec=0.0,
            local_wait_expired=True,
            remote_terminated_confirmed=False,
            realized_verified_score=0.0,
        )
        self.assertEqual(exp_with_local_wait["action"], "STOP")
        self.assertEqual(exp_with_local_wait["causeClass"], "PARENT_BUDGET_EXHAUSTED")

        exp_wall_exceeds_budget_429 = rtbp.evaluate_agent_investment(
            wall_elapsed_sec=61.0,
            parent_budget_sec=60.0,
            parent_remaining_sec=900.0,
            http_status=429,
            alternate_route="codex:gpt-6.2-sol",
            realized_verified_score=0.0,
        )
        self.assertEqual(exp_wall_exceeds_budget_429["action"], "STOP")
        self.assertEqual(exp_wall_exceeds_budget_429["causeClass"], "PARENT_BUDGET_EXHAUSTED")

        # 6) HTTP 429 with budget remaining -> PIVOT once, then anti-ping-pong blocks return
        p429 = rtbp.evaluate_agent_investment(
            current_route="devin:swe-2-1-max",
            alternate_route="codex:gpt-6.2-sol",
            wall_elapsed_sec=100.0,
            parent_budget_sec=900.0,
            http_status=429,
        )
        self.assertEqual(p429["action"], "PIVOT")
        self.assertEqual(p429["causeClass"], "PROVIDER_RATE_LIMIT_429")
        self.assertEqual(p429["selectedRoute"], "codex:gpt-6.2-sol")

        blocked_back = rtbp.evaluate_agent_investment(
            current_route="codex:gpt-6.2-sol",
            alternate_route="devin:swe-2-1-max",
            visited_routes=["devin:swe-2-1-max", "codex:gpt-6.2-sol"],
            wall_elapsed_sec=200.0,
            parent_budget_sec=900.0,
            http_status=429,
            realized_verified_score=0.50,
        )
        self.assertEqual(blocked_back["action"], "RETURN_PARTIAL")

        # 7) Compaction & replacement job preserves original parent deadline & approvalId; blocks missing upstream provenance!
        prior_job = {"startedEpoch": 100.0, "parentBudgetSec": 1000.0, "approvalId": "appr-20261207-01"}
        b1 = fcp.preserve_parent_budget_across_compaction(prior_job, now_epoch=400.0, reserve_sec=50.0)
        self.assertEqual(b1["deadlineEpoch"], 1100.0)
        self.assertEqual(b1["remainingSec"], 700.0)
        self.assertEqual(b1["approvalId"], "appr-20261207-01")

        replacement_job = {"replaces": "run-01", "startedEpoch": 1050.0, "parentBudgetSec": 1800.0}
        b2 = fcp.preserve_parent_budget_across_compaction(
            replacement_job, prior_job=prior_job, now_epoch=1050.0, reserve_sec=50.0
        )
        self.assertEqual(b2["deadlineEpoch"], 1100.0, "Replacement job must NEVER extend original parent deadline 1100 to 2850")
        self.assertEqual(b2["remainingSec"], 50.0)
        self.assertEqual(b2["approvalId"], "appr-20261207-01")
        self.assertFalse(b2["resetOnCompaction"])

        # Missing upstream parent provenance MUST fail-closed (never mint 2850 / 1800s!)
        missing_upstream_1 = fcp.preserve_parent_budget_across_compaction({"startedEpoch": 1050.0}, now_epoch=1050.0)
        self.assertEqual(missing_upstream_1["status"], "BLOCKED_MISSING_PARENT_BUDGET")
        self.assertEqual(missing_upstream_1["remainingSec"], 0.0)
        self.assertFalse(missing_upstream_1["executionAllowed"])

        missing_upstream_3 = fcp.preserve_parent_budget_across_compaction(
            {"replaces": "run-01", "startedEpoch": 1050.0, "deadlineEpoch": 2850.0}, now_epoch=1050.0
        )
        self.assertEqual(missing_upstream_3["status"], "BLOCKED_MISSING_PARENT_BUDGET")
        self.assertEqual(missing_upstream_3["remainingSec"], 0.0)
        self.assertFalse(missing_upstream_3["executionAllowed"])

        # 9) Fail-closed compaction packet rejects missing-taskId, missing-runId, self-approved allowedRunIds, and missing-hash PASS claims!
        pkt = rtbp.build_clean_compaction_packet(
            task_id="task-A",
            run_id="run-01",
            approval_id="appr-20261207-01",
            goal="Implement Work B skill",
            approved_scope=["scripts/reward_time_budget_pivot.py"],
            parent_budget_sec=1800.0,
            parent_started_epoch=1000.0,
            now_epoch=1750.0,
            reserve_sec=90.0,
            base_commit="9fa1e806a6f7",
            live_file_hashes={"scripts/a.py": "sha_live_1", "scripts/b.py": "sha_changed"},
            candidate_passes=[
                {"taskId": "task-A", "runId": "run-01", "checkId": "unit_a", "verified": True, "path": "scripts/a.py", "sha256": "sha_live_1"},
                {"taskId": "task-A", "runId": "run-01", "checkId": "unit_b", "verified": True, "path": "scripts/b.py", "sha256": "sha_old"},
                {"taskId": "task-A", "checkId": "unverified_guess", "verified": False},
                {"taskId": "task-FOREIGN", "checkId": "foreign_pass", "verified": True, "path": "scripts/a.py", "sha256": "sha_live_1"},
                {"checkId": "spoof_missing_task", "verified": True},
                {"taskId": "task-A", "runId": "run-01", "checkId": "spoof_missing_hash", "verified": True},
                {"taskId": "task-A", "checkId": "spoof_missing_run_id", "verified": True, "path": "scripts/a.py", "sha256": "sha_live_1"},
                {"taskId": "task-A", "runId": "rogue-run-99", "allowedRunIds": ["rogue-run-99"], "checkId": "spoof_self_allowed_list", "verified": True, "path": "scripts/a.py", "sha256": "sha_live_1"},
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
        self.assertEqual(pkt["3_parentBudget"]["approvalId"], "appr-20261207-01")
        self.assertEqual(pkt["3_parentBudget"]["remainingSec"], 1050.0)
        self.assertFalse(pkt["3_parentBudget"]["budgetResetOnCompaction"])
        self.assertEqual(pkt["5_verifiedPasses"], ["unit_a"])
        self.assertIn("unit_b(STALE_PASS:hash_changed)", pkt["6_remainingItems"])
        self.assertIn("spoof_missing_hash(UNPROVEN_PASS:missing_path_or_hash)", pkt["6_remainingItems"])
        self.assertIn("spoof_missing_run_id(UNPROVEN_PASS:missing_run_id)", pkt["6_remainingItems"])
        self.assertIn("spoof_self_allowed_list(UNATTRIBUTED_RUN)", pkt["6_remainingItems"])
        self.assertGreaterEqual(pkt["contaminationAudit"]["foreignTaskEntriesQuarantined"], 3)
        self.assertEqual(pkt["contaminationAudit"]["unattributedPassesQuarantined"], 3)
        self.assertLessEqual(pkt["resumeBytes"], 3000)
        self.assertLessEqual(pkt["resumeLineCount"], 40)

        # 8) Concurrent & cross-batch multi-agent duplicate reward suppression (AgentRewardLedger)
        def _build_claim(idx: int):
            return {
                "taskId": "task-A",
                "agent": f"D{idx:02d}",
                "criterionId": "guard_zero_ms",
                "targetSha256": "abc",
                "evidenceId": "test1",
                "verified": True,
                "receiptSha256": f"r{idx}",
                "rawReward": 1.0,
            }

        with ThreadPoolExecutor(max_workers=6) as pool:
            parallel_claims = list(pool.map(_build_claim, range(1, 7)))
        parallel_claims.append({"taskId": "task-OTHER", "agent": "D06", "criterionId": "x", "verified": True, "receiptSha256": "r9", "rawReward": 1.0})
        parallel_claims.append({"taskId": "task-A", "agent": "D07", "criterionId": "unverified", "verified": False, "rawReward": 1.0})

        reward_ledger = rtbp.AgentRewardLedger("task-A")
        dedup = reward_ledger.record_batch(parallel_claims)
        self.assertEqual(dedup["acceptedCount"], 1)
        self.assertEqual(dedup["duplicateSuppressedCount"], 5)
        self.assertEqual(dedup["foreignRejectedCount"], 1)
        self.assertEqual(dedup["unverifiedHeldCount"], 1)
        self.assertEqual(dedup["netVerifiedReward"], 1.0)

        # Second batch with identical criterion/target/evidence MUST yield 0.0 (cross-batch suppression!)
        batch2 = reward_ledger.record_batch([_build_claim(8)])
        self.assertEqual(batch2["acceptedCount"], 0)
        self.assertEqual(batch2["duplicateSuppressedCount"], 1)
        self.assertEqual(batch2["netVerifiedReward"], 0.0)
        self.assertEqual(batch2["cumulativeVerifiedReward"], 1.0)

        # 10) Slot replacement & late arrival quarantine (including remainingSec=0 without lateAfterDeadline & missing runId!)
        expired_slot = {"activeRunId": "run-01", "parentBudget": {"remainingSec": 0.0}}
        expired_adopt = fcp.apply_slot_result_guarding_late_arrivals(expired_slot, {"runId": "run-01", "summary": "too-late-no-flag"})
        self.assertFalse(expired_adopt["adopted"])
        self.assertEqual(expired_adopt["reason"], "parent_expired")

        stale_rem_slot = {"activeRunId": "run-01", "parentBudget": {"deadlineEpoch": 1.0, "remainingSec": 100.0}}
        stale_rem_adopt = fcp.apply_slot_result_guarding_late_arrivals(
            stale_rem_slot, {"runId": "run-01", "summary": "past-wall-deadline"}, now_epoch=50.0
        )
        self.assertFalse(stale_rem_adopt["adopted"])
        self.assertEqual(stale_rem_adopt["reason"], "parent_expired")

        no_budget_slot = {"activeRunId": "run-01"}
        no_budget_adopt = fcp.apply_slot_result_guarding_late_arrivals(no_budget_slot, {"runId": "run-01", "summary": "no-budget"})
        self.assertFalse(no_budget_adopt["adopted"])
        self.assertEqual(no_budget_adopt["reason"], "missing_parent_budget")

        missing_run_slot = {"activeRunId": "run-02", "parentBudget": {"remainingSec": 120.0}}
        missing_run_adopt = fcp.apply_slot_result_guarding_late_arrivals(missing_run_slot, {"summary": "anonymous-result"})
        self.assertFalse(missing_run_adopt["adopted"])
        self.assertEqual(missing_run_adopt["reason"], "missing_run_id")

        slot = {"activeRunId": "run-replacement-02", "parentBudget": {"remainingSec": 120.0}}
        adopted = fcp.apply_slot_result_guarding_late_arrivals(slot, {"runId": "run-replacement-02", "summary": "verified-replacement"})
        self.assertTrue(adopted["adopted"])
        late_from_old = fcp.apply_slot_result_guarding_late_arrivals(slot, {"runId": "run-old-01", "summary": "stale-late-answer"})
        self.assertFalse(late_from_old["adopted"])
        self.assertFalse(late_from_old["spawnFollowUp"])
        self.assertEqual(slot["committedResult"], "verified-replacement")
        self.assertEqual(len(slot["quarantinedLateResults"]), 1)

    def test_work_a_and_work_b_do_not_share_runtime_objects_or_config(self):
        res = rtbp.evaluate_agent_investment(wall_elapsed_sec=50.0, parent_budget_sec=600.0)
        self.assertEqual(res["schema"], "awx.agent-reward-time-budget-pivot.v1")
        self.assertNotIn("timeBudget.policy.userNoticeCode", res)

    def test_auto_selection_routes_complex_budget_tasks_preserves_graphrag_and_ignores_simple_tasks(self):
        picked = dtp.pick(REPO_ROOT, "Devin 슬롯 한계효용 피벗 및 반복 실패 예산 최적화 점검")
        skill_name = picked["skill"]["name"] if isinstance(picked.get("skill"), dict) else picked.get("skill")
        self.assertEqual(skill_name, "demo1-reward-time-budget-pivot")

        trig = auto_trig.evaluate_trigger(
            "반복 실패 예산 과투입을 막고 한계효용 피벗으로 전환해줘",
            root=REPO_ROOT, client="agy", env={},
        )
        self.assertTrue(trig["triggered"])
        self.assertIn("reward_time_budget_pivot", trig["scenarios"])
        self.assertNotIn("--parent-budget-sec 1800", trig["hookHint"])
        self.assertLessEqual(len(trig["hookHint"].encode("utf-8")), 379)

        # Counterexample 11: GraphRAG issue preserves RAG/GraphRAG routing without pivot-skill interference
        graphrag_trig = auto_trig.evaluate_trigger(
            "GraphRAG citation missing after retrieval",
            root=REPO_ROOT, client="agy", env={},
        )
        self.assertIn("rag_graphrag_trace", graphrag_trig["scenarios"])
        self.assertNotEqual(graphrag_trig["primarySkill"], "demo1-reward-time-budget-pivot")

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
