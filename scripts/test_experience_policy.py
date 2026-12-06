"""Unit tests for distilled execution experience policy: root-provenance dedupe,
dynamic 8-factor weighting, REM gating, and closed-loop feedback folding.
"""
from __future__ import annotations

import json
from pathlib import Path

from scripts.orch.experience_policy import (
    EIGHT_STAGE_KEYS,
    ExperienceClaim,
    ExperienceStats,
    FeedbackEvent,
    OriginReceipt,
    RequestFeatures,
    SourceBinding,
    deduplicate_claims,
    fold_feedback,
    score_experience,
    validate_distilled_bundle,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _stages() -> dict[str, str]:
    return {k: "verified non-empty stage description for unit testing" for k in EIGHT_STAGE_KEYS}


def test_runtime_distilled_bundle_validates_against_live_anchors_and_secret_guard():
    bundle_path = REPO_ROOT / "main" / "resources" / "uaw" / "distilled-execution-experiences.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    issues = validate_distilled_bundle(bundle, REPO_ROOT)
    assert issues == []


def test_deduplicate_claims_collapses_same_commit_summaries_and_keeps_paired_refute():
    stages = _stages()
    c_git = ExperienceClaim(
        experience_id="E-GIT",
        claim_kind="POSITIVE_STRATEGY",
        condition_key="cond-a",
        strategy_code="STRAT_A",
        surface="agent_tooling",
        era="2026-12",
        origin=OriginReceipt("git", "abc1234", "exec-1", "abc1234", True),
        stages=stages,
        source_bindings=(SourceBinding("scripts/git_experience_recall.py", "recall"),),
        stats=ExperienceStats(),
    )
    c_jrn = ExperienceClaim(
        experience_id="E-JRN",
        claim_kind="POSITIVE_STRATEGY",
        condition_key="cond-a",
        strategy_code="STRAT_A",
        surface="agent_tooling",
        era="2026-12",
        origin=OriginReceipt("journal", "task-1", "exec-1", "abc1234", True),
        stages=stages,
        source_bindings=(SourceBinding("scripts/git_experience_recall.py", "recall"),),
        stats=ExperienceStats(),
    )
    c_refute = ExperienceClaim(
        experience_id="E-REF",
        claim_kind="FAILURE_COUNTEREXAMPLE",
        condition_key="cond-a",
        strategy_code="AVOID_B",
        surface="agent_tooling",
        era="2026-12",
        origin=OriginReceipt("git", "abc1234", "exec-1", "abc1234", True),
        stages=stages,
        source_bindings=(SourceBinding("scripts/git_experience_recall.py", "recall"),),
        stats=ExperienceStats(),
    )
    dedup = deduplicate_claims([c_jrn, c_git, c_refute])
    assert dedup.collapsed_duplicate_count == 1
    assert {c.experience_id for c in dedup.canonical_claims} == {"E-GIT", "E-REF"}


def test_dynamic_weighting_prefers_low_freq_high_efficiency_and_blocks_counterexample_or_rem():
    stages = _stages()
    low_freq = ExperienceClaim(
        experience_id="LOW-FREQ-HIGH-EFF",
        claim_kind="POSITIVE_STRATEGY",
        condition_key="public_relation_evidence_gap",
        strategy_code="PREFER_CORROBORATED_RELATION_ANCHOR",
        surface="chat_runtime",
        era="2026-12",
        origin=OriginReceipt("sol", "s3", "exec-s3", "d325a1e2", True),
        stages=stages,
        source_bindings=(SourceBinding("scripts/git_experience_recall.py", "recall"),),
        stats=ExperienceStats(
            independent_passes=3.0,
            recent_uses_30d=1,
            mean_efficiency_gain=0.88,
            paired_improvement_delta=0.22,
            tool_calls_ratio=0.15,
            latency_ratio=0.15,
            token_ratio=0.15,
        ),
    )
    noisy = ExperienceClaim(
        experience_id="HIGH-FREQ-LOW-EFF",
        claim_kind="POSITIVE_STRATEGY",
        condition_key="public_relation_evidence_gap",
        strategy_code="PREFER_CORROBORATED_RELATION_ANCHOR",
        surface="chat_runtime",
        era="2026-12",
        origin=OriginReceipt("journal", "j40", "exec-j40", "11112222", True),
        stages=stages,
        source_bindings=(SourceBinding("scripts/git_experience_recall.py", "recall"),),
        stats=ExperienceStats(
            independent_passes=2.0,
            recent_uses_30d=45,
            mean_efficiency_gain=0.10,
            paired_improvement_delta=0.03,
            tool_calls_ratio=0.80,
            latency_ratio=0.80,
            token_ratio=0.80,
        ),
    )
    cex = ExperienceClaim(
        experience_id="CEX-429",
        claim_kind="FAILURE_COUNTEREXAMPLE",
        condition_key="public_relation_evidence_gap",
        strategy_code="BLOCK_ON_429",
        surface="chat_runtime",
        era="2026-12",
        origin=OriginReceipt("sol", "s4", "exec-s4", "d325a1e2", True),
        stages=stages,
        source_bindings=(),
        stats=ExperienceStats(),
        counterexample_triggers=("provider_401_403_429",),
    )

    eligible_req = RequestFeatures(surface="chat_runtime", condition_key="public_relation_evidence_gap")
    s_good = score_experience(low_freq, eligible_req, counterexamples=[cex], repo_root=REPO_ROOT)
    s_noisy = score_experience(noisy, eligible_req, counterexamples=[cex], repo_root=REPO_ROOT)
    assert s_good.eligible is True and s_good.score > 80.0
    assert s_noisy.eligible is False and s_noisy.score < 72.0

    rem_blocked = score_experience(
        low_freq,
        RequestFeatures(surface="chat_runtime", condition_key="public_relation_evidence_gap", base_route="DIRECT_ANSWER"),
        repo_root=REPO_ROOT,
    )
    assert rem_blocked.eligible is False and rem_blocked.blocked_reason == "rem_pregate_skipped"

    cex_blocked = score_experience(
        low_freq,
        RequestFeatures(
            surface="chat_runtime",
            condition_key="public_relation_evidence_gap",
            active_signals=("provider_401_403_429",),
        ),
        counterexamples=[cex],
        repo_root=REPO_ROOT,
    )
    assert cex_blocked.eligible is False and "CEX-429" in cex_blocked.blocked_reason

    folded, seen = fold_feedback(
        low_freq.stats,
        [
            FeedbackEvent("r1", "sel1", "v1", "PASS", applied=True, efficiency_gain=0.9),
            FeedbackEvent("r1", "sel1", "v1", "PASS", applied=True, efficiency_gain=0.9),
            FeedbackEvent("r2", "sel2", "v1", "INVALID", applied=False),
        ],
    )
    assert folded.independent_passes == 4.0
    assert folded.invalid_observations == 1
    quarantined, _ = fold_feedback(
        folded,
        [FeedbackEvent("r3", "sel3", "v1", "FAIL", applied=True, policy_violation=True)],
        seen_event_keys=seen,
    )
    assert quarantined.quarantined is True
