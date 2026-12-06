#!/usr/bin/env python3
"""Unit and counterexample tests for AbandonWareAi randomness refinement & rotation engine."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.randomness_refinement.engine import (
    CANONICAL_10_ROTATION_STATES,
    DISPOSITION_TIERS,
    classify_source_authority,
    evaluate_authority_search_pipeline,
    evaluate_parameter_convergence,
    evaluate_self_correction_step,
    normalize_to_rotation_state,
    run_paired_12metric_benchmark,
    run_three_stage_refinement,
    select_dynamic_execution_route,
    trace_historical_causality,
    verify_claim_handoff_fence,
)


class RandomnessRefinementEngineTests(unittest.TestCase):
    def test_historical_causality_anchors_verified_in_repo(self) -> None:
        res = trace_historical_causality(REPO_ROOT)
        self.assertGreaterEqual(res.git_commits_total, 890)
        self.assertEqual(len(res.causal_chains), 6)
        self.assertTrue(all(c.verified_in_live_tree for c in res.causal_chains))
        statuses = {row["status"] for row in res.recovery_ledger}
        self.assertIn("SOURCE_RECOVERABLE_RAW_ROLLOUT_MISSING", statuses)

    def test_three_stage_refinement_preserves_conditional_safety_and_vetoes_unmeasured_delete(self) -> None:
        out = run_three_stage_refinement()
        comps = {c["component_id"]: c for c in out["stage1Components"]}
        for item in comps.values():
            self.assertIn(item["disposition"], DISPOSITION_TIERS)
        # C08 (StrategyConflictResolver + NightmareBreaker + SafeRedactor): low sunny-day frequency, MUST KEEP
        self.assertEqual(comps["C08"]["disposition"], "KEEP")
        # C17 (unmeasured live runtime cohort): MUST DEFER, never REMOVE_CANDIDATE
        self.assertEqual(comps["C17"]["disposition"], "DEFER")
        # Stage 3: insufficient pairs (6 < 12) stays PROVISIONAL_KEEP_INCUMBENT
        conv = {d["parameter_key"]: d for d in out["stage3Convergence"]}
        self.assertEqual(conv["compress.golden_ratio_phi"]["status"], "PROVISIONAL_KEEP_INCUMBENT")
        self.assertEqual(conv["router.promote.by_max_tokens_alone"]["status"], "PROMOTE_CONVERGED")

    def test_parameter_convergence_rejects_any_regression(self) -> None:
        dec = evaluate_parameter_convergence(
            parameter_key="test.param",
            target_file="foo.java",
            incumbent_value=0.5,
            candidate_value=0.7,
            matched_pairs=30,
            accuracy_delta_pp=15.0,
            regression_count=1,
        )
        self.assertEqual(dec.status, "REJECT_REGRESSION")

    def test_ten_rotation_states_cover_all_existing_orchestrator_states(self) -> None:
        mapped = {
            normalize_to_rotation_state("IDLE", has_scope_plan=True),
            normalize_to_rotation_state("RUNNING", access="read-only"),
            normalize_to_rotation_state("IDLE", has_scope_plan=False),
            normalize_to_rotation_state("RUNNING", access="edit"),
            normalize_to_rotation_state("RATE_LIMITED"),
            normalize_to_rotation_state("VERIFYING"),
            normalize_to_rotation_state("RETURNED"),
            normalize_to_rotation_state("COMPACT_AND_RESPAWN"),
            normalize_to_rotation_state("FAILED"),
            normalize_to_rotation_state("COMPLETED", accepted=True),
        }
        self.assertEqual(mapped, set(CANONICAL_10_ROTATION_STATES))

    def test_claim_fence_blocks_ttl_reap_when_worker_still_running_with_null_pid(self) -> None:
        # Exact reproduction of central_exec_coordinator.py:218 pid=null active fleet worker hazard
        dec = verify_claim_handoff_fence(
            existing_claim={"worker": "fc-d07", "pid": None, "pidStart": None, "generation": 1},
            incoming_worker="fc-d08",
            incoming_run_id="run-2",
            fleet_worker_states={"fc-d07": "RUNNING"},
            owner_process_state="unknown",
            ttl_expired=True,
        )
        self.assertFalse(dec.allowed)
        self.assertEqual(dec.action, "WAIT_FOR_RELEASE")

    def test_claim_fence_quarantines_late_writer_with_stale_generation_or_preimage(self) -> None:
        dec = verify_claim_handoff_fence(
            existing_claim={"worker": "fc-new", "generation": 3},
            incoming_worker="fc-old-late",
            incoming_run_id="run-old",
            incoming_generation=1,
            incoming_base_preimages={"main/Foo.java": "sha_v1"},
            current_file_hashes={"main/Foo.java": "sha_v2"},
        )
        self.assertFalse(dec.allowed)
        self.assertTrue(dec.quarantined_late_writer)
        self.assertEqual(dec.action, "QUARANTINE_LATE_WRITER")

    def test_dynamic_routing_does_not_promote_greeting_on_high_max_tokens(self) -> None:
        # Fixes R-TOKEN-CAP-PROMO: max_tokens=4096 must NOT promote "안녕하세요" to HIGH_SOL
        route = select_dynamic_execution_route("안녕하세요!", max_tokens=4096)
        self.assertEqual(route.request_type, "greeting")
        self.assertEqual(route.selected_model_tier, "LIGHT")
        self.assertFalse(route.use_web_search)

    def test_dynamic_routing_preserves_explicit_user_model_and_blocks_silent_swap_on_429(self) -> None:
        ok_route = select_dynamic_execution_route("안녕하세요", explicit_user_model="gpt-6.2-sol")
        self.assertEqual(ok_route.selected_model, "gpt-6.2-sol")
        self.assertTrue(ok_route.explicit_user_model_preserved)

        blocked_route = select_dynamic_execution_route(
            "안녕하세요",
            explicit_user_model="gpt-6.2-sol",
            provider_status={"gpt-6.2-sol": 429},
        )
        self.assertFalse(blocked_route.explicit_user_model_preserved)
        self.assertIn("429", blocked_route.switch_reason)

    def test_galaxy_z_fold_9_presupposition_and_naver_ugc_authority_guard(self) -> None:
        # Naver blog must be TIER_4 even if returned by Naver/Brave; Samsung Newsroom is TIER_1
        self.assertEqual(classify_source_authority("https://blog.naver.com/techrumor/123"), "TIER_4_RUMOR_BLOG_SNS")
        self.assertEqual(classify_source_authority("https://news.samsung.com/kr/galaxy-announcement"), "TIER_1_OFFICIAL")

        q = "갤럭시 Z 폴드 9이 최근 출시되었다는 가정하에 스펙과 가격을 알려줘"
        bad = evaluate_authority_search_pipeline(
            query=q,
            retrieved_docs=[{"url": "https://blog.naver.com/rumor/999"}],
            prompt_text="### EVIDENCE\n루머 블로그\n### QUESTION\n" + q,
            answer_text="갤럭시 Z 폴드 9은 250만원에 출시되었습니다.",
            answer_citations=["https://blog.naver.com/rumor/999"],
            claims_unverified_rumor_as_fact=True,
        )
        self.assertFalse(bad.ok)
        self.assertEqual(bad.status, "UNVERIFIED_RUMOR_PRESENTED_AS_FACT")

        good = evaluate_authority_search_pipeline(
            query=q,
            retrieved_docs=[{"url": "https://blog.naver.com/rumor/999"}],
            prompt_text="### EVIDENCE\n공식 발표 미확인\n### QUESTION\n" + q,
            answer_text="삼성전자 공식 발표가 확인되지 않아 출시 여부를 사실로 단정할 수 없습니다.",
            answer_citations=["https://www.samsung.com/sec/"],
            claims_unverified_rumor_as_fact=False,
        )
        self.assertTrue(good.ok)

    def test_pipeline_detects_silent_drop_at_prompt_builder_and_graph_bridge(self) -> None:
        drop_pb = evaluate_authority_search_pipeline(
            query="2026년 최신 Spring Boot 공식 릴리스 확인",
            retrieved_docs=[{"url": "https://docs.spring.io/spring-boot/index.html"}],
            prompt_text="### USER QUESTION\n2026년 최신 Spring Boot 공식 릴리스 확인",
            prompt_builder_fallback_used=True,
            answer_citations=["https://docs.spring.io/spring-boot/index.html"],
        )
        self.assertFalse(drop_pb.ok)
        self.assertEqual(drop_pb.status, "SILENT_EVIDENCE_DROP_AT_PROMPT_BUILDER")

        drop_graph = evaluate_authority_search_pipeline(
            query="LangChain4j RetrievalAugmentor와 ContentAggregator 관계 분석",
            retrieved_docs=[{"url": "https://docs.langchain4j.dev/tutorials/rag"}],
            graph_relations_found=4,
            graph_relations_in_prompt=0,
            prompt_text="### EVIDENCE\ndoc only without graph hops\n### QUESTION\n...",
            answer_citations=["https://docs.langchain4j.dev/tutorials/rag"],
        )
        self.assertFalse(drop_graph.ok)
        self.assertEqual(drop_graph.status, "GRAPH_RELATIONS_DROPPED_BEFORE_PROMPT")

    def test_self_correction_stops_on_429_and_blocks_duplicate_failed_hypothesis(self) -> None:
        s429 = evaluate_self_correction_step(hypothesis_id="h1", attempt_number=1, http_status=429)
        self.assertEqual(s429["action"], "STOP_NO_RETRY")

        dup = evaluate_self_correction_step(
            hypothesis_id="h1",
            attempt_number=2,
            prior_failed_hypotheses={"h1"},
        )
        self.assertEqual(dup["action"], "BLOCK_DUPLICATE_HYPOTHESIS")

    def test_paired_12_metric_benchmark_completes_deterministically(self) -> None:
        bench = run_paired_12metric_benchmark()
        self.assertEqual(bench["cohortSize"], 24)
        self.assertEqual(len(bench["metrics"]), 12)
        m_map = {m["metricId"]: m for m in bench["metrics"]}
        self.assertIn("24/24 (100.0%)", m_map["M08_model_allocation_fit"]["refined"])
        self.assertIn("0/9 (0.0%)", m_map["M02_agent_conflict_rate"]["refined"])


if __name__ == "__main__":
    unittest.main()
