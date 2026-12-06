#!/usr/bin/env python3
"""Distilled execution-experience policy: 8-stage schema, root-provenance dedupe,
dynamic 8-factor weighting, closed-loop feedback folding, and bundle validation.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Iterable, Literal, Mapping, Sequence

SCHEMA_VERSION = "uaw.distilled-experience.v1"
SECRET_GUARD_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|ghp_[A-Za-z0-9]{20,}"
    r"|(?:api[_-]?key|secret|password|token|authorization)\s*[:=]\s*['\"]?[A-Za-z0-9._-]{8,})",
    re.IGNORECASE,
)

EIGHT_STAGE_KEYS: tuple[str, ...] = (
    "problemContext",
    "informationDiscovery",
    "strategyAndToolChoice",
    "intermediateCheck",
    "failureRecoveryOrPivot",
    "finalVerification",
    "reuseConditions",
    "exclusionConditions",
)

ClaimKind = Literal["POSITIVE_STRATEGY", "FAILURE_COUNTEREXAMPLE", "QUARANTINED"]
OutcomeVerdict = Literal["PASS", "FAIL", "INVALID"]


def clip01(value: float) -> float:
    if math.isnan(value):
        return 0.0
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return float(value)


def canonical_json_sha256(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class SourceBinding:
    repo_path: str
    symbol: str
    expected_sha256: str = ""
    contract_version: int = 1


@dataclass(frozen=True)
class OriginReceipt:
    source_kind: str  # git | journal | memsync | devin | sol | agy
    raw_id: str
    canonical_execution_id: str
    commit_sha: str = ""
    verified: bool = False
    receipt_digest: str = ""


@dataclass(frozen=True)
class ExperienceStats:
    independent_passes: float = 1.0
    independent_failures: float = 0.0
    verification_prior: float = 0.85
    recent_uses_30d: int = 1
    mean_efficiency_gain: float = 0.75
    paired_improvement_delta: float = 0.20
    tool_calls_ratio: float = 0.25
    latency_ratio: float = 0.25
    token_ratio: float = 0.20
    base_risk_floor: float = 0.08
    last_verified_days: float = 0.0
    invalid_observations: int = 0
    quarantined: bool = False
    quarantine_reason: str = ""


@dataclass(frozen=True)
class ExperienceClaim:
    experience_id: str
    claim_kind: ClaimKind
    condition_key: str
    strategy_code: str
    surface: str  # chat_runtime | agent_tooling | orchestration
    era: str
    origin: OriginReceipt
    stages: Mapping[str, str]
    source_bindings: tuple[SourceBinding, ...]
    stats: ExperienceStats
    tags: tuple[str, ...] = ()
    counterexample_triggers: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequestFeatures:
    surface: str
    condition_key: str
    base_route: str = "GRAPH_RAG"
    effective_route: str = "GRAPH_RAG"
    explicit_no_search: bool = False
    explicit_user_correction: bool = False
    has_evidence_gap: bool = True
    active_signals: tuple[str, ...] = ()
    scope_match: float = 1.0
    feature_similarity: float = 1.0


@dataclass(frozen=True)
class ScoreCard:
    experience_id: str
    root_id: str
    score: float
    eligible: bool
    blocked_reason: str
    factors: Mapping[str, float]


@dataclass(frozen=True)
class FeedbackEvent:
    scoped_run_digest: str
    selection_id: str
    snapshot_version: str
    verdict: OutcomeVerdict
    applied: bool
    policy_violation: bool = False
    efficiency_gain: float = 0.0

    @property
    def event_key(self) -> str:
        return canonical_json_sha256(
            {
                "run": self.scoped_run_digest,
                "sel": self.selection_id,
                "ver": self.snapshot_version,
            }
        )


@dataclass(frozen=True)
class DedupResult:
    canonical_claims: list[ExperienceClaim]
    root_aliases: dict[str, list[str]]
    collapsed_duplicate_count: int


def resolve_root_id(origin: OriginReceipt) -> str:
    anchor = (origin.commit_sha or "").strip().lower() or (origin.canonical_execution_id or "").strip()
    if not anchor:
        anchor = f"{origin.source_kind}:{origin.raw_id}"
    return canonical_json_sha256(
        {
            "v": 1,
            "anchor": anchor,
            "verified": bool(origin.verified),
        }
    )[:24]


def deduplicate_claims(claims: Iterable[ExperienceClaim]) -> DedupResult:
    """Collapse multiple summaries of the same canonical execution into 1 statistical sample
    per (root_id, claim_kind, condition_key, strategy_code), while keeping paired POSITIVE_STRATEGY
    and FAILURE_COUNTEREXAMPLE records from the same execution distinct.
    """
    grouped: dict[tuple[str, str, str, str], ExperienceClaim] = {}
    aliases: dict[str, list[str]] = {}
    collapsed = 0
    authority_rank = {"sol": 5, "git": 4, "devin": 3, "journal": 2, "agy": 2, "memsync": 1}

    for claim in claims:
        root_id = resolve_root_id(claim.origin)
        key = (root_id, claim.claim_kind, claim.condition_key, claim.strategy_code)
        raw_tag = f"{claim.origin.source_kind}:{claim.origin.raw_id}"
        aliases.setdefault(root_id, [])
        if raw_tag not in aliases[root_id]:
            aliases[root_id].append(raw_tag)
        existing = grouped.get(key)
        if existing is None:
            grouped[key] = claim
            continue
        collapsed += 1
        cur_rank = (
            1 if claim.origin.verified else 0,
            authority_rank.get(claim.origin.source_kind, 0),
        )
        old_rank = (
            1 if existing.origin.verified else 0,
            authority_rank.get(existing.origin.source_kind, 0),
        )
        if cur_rank > old_rank:
            grouped[key] = claim

    return DedupResult(
        canonical_claims=list(grouped.values()),
        root_aliases=aliases,
        collapsed_duplicate_count=collapsed,
    )


def check_source_fitness(bindings: Sequence[SourceBinding], repo_root: Path | None) -> float:
    if not bindings:
        return 0.0
    if repo_root is None:
        return 1.0
    for binding in bindings:
        target = (repo_root / binding.repo_path).resolve()
        if not target.is_file():
            return 0.0
        if binding.expected_sha256:
            live_sha = hashlib.sha256(target.read_bytes()).hexdigest()
            if live_sha.lower() != binding.expected_sha256.lower():
                return 0.0
    return 1.0


def score_experience(
    claim: ExperienceClaim,
    request: RequestFeatures,
    *,
    counterexamples: Sequence[ExperienceClaim] = (),
    repo_root: Path | None = None,
) -> ScoreCard:
    root_id = resolve_root_id(claim.origin)
    stats = claim.stats

    # Gate 0: REM zero-overhead pre-gate for simple/restricted turns
    if request.surface == "chat_runtime":
        if (
            request.base_route == "DIRECT_ANSWER"
            or request.effective_route == "DIRECT_ANSWER"
            or request.explicit_no_search
            or request.explicit_user_correction
            or not request.has_evidence_gap
        ):
            return ScoreCard(claim.experience_id, root_id, 0.0, False, "rem_pregate_skipped", {})

    if claim.claim_kind != "POSITIVE_STRATEGY" or stats.quarantined:
        reason = stats.quarantine_reason or f"non_positive_kind:{claim.claim_kind}"
        return ScoreCard(claim.experience_id, root_id, 0.0, False, reason, {})

    if claim.surface != request.surface or claim.condition_key != request.condition_key:
        return ScoreCard(claim.experience_id, root_id, 0.0, False, "scope_or_condition_mismatch", {})

    # Counterexample hard fence before numeric promotion
    active_signal_set = set(request.active_signals)
    for guard in counterexamples:
        if guard.claim_kind != "FAILURE_COUNTEREXAMPLE":
            continue
        if guard.surface == request.surface and (
            guard.condition_key == request.condition_key
            or (guard.counterexample_triggers and active_signal_set.intersection(guard.counterexample_triggers))
        ):
            if guard.counterexample_triggers and active_signal_set.intersection(guard.counterexample_triggers):
                return ScoreCard(
                    claim.experience_id,
                    root_id,
                    0.0,
                    False,
                    f"blocked_by_counterexample:{guard.experience_id}",
                    {},
                )

    s_fit = check_source_fitness(claim.source_bindings, repo_root)
    if s_fit <= 0.0:
        return ScoreCard(claim.experience_id, root_id, 0.0, False, "source_binding_drifted_or_missing", {"S": 0.0})

    p = max(0.0, stats.independent_passes)
    f = max(0.0, stats.independent_failures)
    v_rel = clip01((2.0 * clip01(stats.verification_prior) + p) / (2.0 + p + f))
    r_rep = clip01((1.0 + p) / (2.0 + p + f))
    n_uses = max(0, int(stats.recent_uses_30d))
    eff = clip01(stats.mean_efficiency_gain)
    f_eff = clip01(1.0 - 0.65 * (n_uses / (n_uses + 8.0)) * (1.0 - eff))
    i_imp = clip01(0.5 + 0.5 * max(-1.0, min(1.0, stats.paired_improvement_delta / 0.25)))
    a_scope = clip01(request.scope_match)
    c_cost = clip01(
        0.50 * clip01(stats.tool_calls_ratio)
        + 0.30 * clip01(stats.latency_ratio)
        + 0.20 * clip01(stats.token_ratio)
    )
    k_risk = clip01(max(stats.base_risk_floor, (1.0 + f) / (5.0 + p + f)))
    decay = math.pow(2.0, -max(0.0, stats.last_verified_days) / 90.0)
    similarity = clip01(request.feature_similarity)

    weighted_sum = (
        0.22 * v_rel
        + 0.14 * r_rep
        + 0.12 * f_eff
        + 0.22 * i_imp
        + 0.14 * a_scope
        + 0.08 * (1.0 - c_cost)
        + 0.08 * (1.0 - k_risk)
    )
    raw_score = round(100.0 * similarity * s_fit * decay * weighted_sum, 2)
    factors = {
        "V": round(v_rel, 4),
        "R": round(r_rep, 4),
        "S": round(s_fit, 4),
        "F": round(f_eff, 4),
        "I": round(i_imp, 4),
        "A": round(a_scope, 4),
        "C": round(c_cost, 4),
        "K": round(k_risk, 4),
        "D": round(decay, 4),
        "L": round(similarity, 4),
    }

    if not claim.origin.verified:
        return ScoreCard(claim.experience_id, root_id, raw_score, False, "unverified_origin", factors)
    if v_rel < 0.75:
        return ScoreCard(claim.experience_id, root_id, raw_score, False, "reliability_below_floor", factors)
    if i_imp < 0.55:
        return ScoreCard(claim.experience_id, root_id, raw_score, False, "improvement_below_floor", factors)
    if k_risk > 0.40:
        return ScoreCard(claim.experience_id, root_id, raw_score, False, "risk_above_cap", factors)
    if raw_score < 72.0:
        return ScoreCard(claim.experience_id, root_id, raw_score, False, "score_below_threshold", factors)

    return ScoreCard(claim.experience_id, root_id, raw_score, True, "", factors)


def fold_feedback(
    stats: ExperienceStats,
    events: Iterable[FeedbackEvent],
    *,
    seen_event_keys: set[str] | None = None,
) -> tuple[ExperienceStats, set[str]]:
    """Idempotently fold runtime outcomes without letting INVALID events or duplicate SSE
    deliveries inflate reliability.
    """
    seen = set(seen_event_keys or ())
    cur = stats
    for ev in events:
        key = ev.event_key
        if key in seen:
            continue
        seen.add(key)
        if ev.policy_violation:
            cur = replace(
                cur,
                independent_failures=cur.independent_failures + 1.0,
                quarantined=True,
                quarantine_reason="policy_or_attribution_boundary_violation",
            )
            continue
        if not ev.applied or ev.verdict == "INVALID":
            cur = replace(cur, invalid_observations=cur.invalid_observations + 1)
            continue
        if ev.verdict == "PASS":
            next_uses = cur.recent_uses_30d + 1
            ewma_eff = 0.80 * cur.mean_efficiency_gain + 0.20 * clip01(ev.efficiency_gain)
            cur = replace(
                cur,
                independent_passes=cur.independent_passes + 1.0,
                recent_uses_30d=next_uses,
                mean_efficiency_gain=round(ewma_eff, 4),
            )
        elif ev.verdict == "FAIL":
            next_fail = cur.independent_failures + 1.0
            p = cur.independent_passes
            risk = max(cur.base_risk_floor, (1.0 + next_fail) / (5.0 + p + next_fail))
            cur = replace(
                cur,
                independent_failures=next_fail,
                recent_uses_30d=cur.recent_uses_30d + 1,
                quarantined=cur.quarantined or (risk > 0.40),
                quarantine_reason=cur.quarantine_reason or ("failure_risk_exceeded" if risk > 0.40 else ""),
            )
    return cur, seen


def validate_distilled_bundle(bundle: Mapping[str, Any], repo_root: Path | None = None) -> list[str]:
    issues: list[str] = []
    if bundle.get("schemaVersion") != SCHEMA_VERSION:
        issues.append(f"unexpected schemaVersion: {bundle.get('schemaVersion')}")
    serialized = json.dumps(bundle, ensure_ascii=False)
    if SECRET_GUARD_RE.search(serialized):
        issues.append("secret_guard_triggered")
    for section in ("positiveStrategies", "failureCounterexamples", "quarantinedOrRetired"):
        rows = bundle.get(section)
        if not isinstance(rows, list) or not rows:
            issues.append(f"missing_or_empty_section:{section}")
            continue
        for row in rows:
            exp_id = row.get("experienceId", "<missing>")
            stages = row.get("stages") or {}
            for stage_key in EIGHT_STAGE_KEYS:
                val = stages.get(stage_key)
                if not isinstance(val, str) or len(val.strip()) < 8:
                    issues.append(f"{exp_id}:missing_stage:{stage_key}")
            if section == "positiveStrategies" and repo_root is not None:
                for binding in row.get("sourceBindings") or []:
                    rel = binding.get("repoPath", "")
                    if not rel or not (repo_root / rel).is_file():
                        issues.append(f"{exp_id}:missing_live_anchor:{rel}")
    return issues
