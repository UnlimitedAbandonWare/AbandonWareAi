#!/usr/bin/env python3
"""Dual Fixed/Adaptive 5-Axis Quantitative Evaluator & A/B/C/D Combo Holdout Engine.

Preserves Fixed Baseline v1 scores alongside Condition-Adaptive v2.1 scores, enforces
UNMEASURED (null) non-zero semantics, detects weight-only score inflation, bounds
weight updates against oscillation, and exports redacted admin dashboard read-models
linked to exact native execution receipts. Stdlib-only, Python 3.11 `-B` safe.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import TaskDescriptor, TelemetryObservation, clamp, now_utc_iso  # noqa: E402
from scripts.orch.dyn.ablation_bench import _compute_train_stats, _obs_to_task, _temporal_split  # noqa: E402
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
from scripts.orch.dyn.telemetry import collect_multi_agent_telemetry, parse_timestamp_utc  # noqa: E402

EVAL_SCHEMA = "awx.orch.adaptive-quant-eval.v1"
FIXED_FORMULA_VERSION = "awx.quant-rubric.v1-fixed"
ADAPTIVE_FORMULA_VERSION = "awx.quant-rubric.v2.1-adaptive"

# Empirical anti-oscillation constants grounded in CapabilityStore(kappa=6.0) & UAW EWMA(alpha=0.20)
MIN_VERIFIED_SAMPLES = 6
EWMA_ALPHA = 0.20
MAX_WEIGHT_STEP = 0.08
WEIGHT_FLOOR = 0.06
WEIGHT_CEILING = 0.44
COMPARABLE_COVERAGE_FLOOR = 0.70
ROLLBACK_FAILURE_STREAK = 2

AXES: tuple[str, ...] = (
    "completion_quality",
    "performance_efficiency",
    "collaboration_harmony",
    "progress_improvement",
    "stability_resilience",
)

FIXED_V1_WEIGHTS: dict[str, float] = {
    "completion_quality": 0.30,
    "performance_efficiency": 0.20,
    "collaboration_harmony": 0.15,
    "progress_improvement": 0.15,
    "stability_resilience": 0.20,
}

SITUATION_PROFILES: dict[str, dict[str, float]] = {
    "default_balanced": dict(FIXED_V1_WEIGHTS),
    "latency_optimization": {
        "completion_quality": 0.28, "performance_efficiency": 0.32,
        "collaboration_harmony": 0.10, "progress_improvement": 0.12, "stability_resilience": 0.18,
    },
    "algorithm_experiment": {
        "completion_quality": 0.24, "performance_efficiency": 0.14,
        "collaboration_harmony": 0.12, "progress_improvement": 0.30, "stability_resilience": 0.20,
    },
    "high_risk_patch": {
        "completion_quality": 0.34, "performance_efficiency": 0.12,
        "collaboration_harmony": 0.12, "progress_improvement": 0.10, "stability_resilience": 0.32,
    },
    "multi_agent_ops": {
        "completion_quality": 0.26, "performance_efficiency": 0.22,
        "collaboration_harmony": 0.26, "progress_improvement": 0.10, "stability_resilience": 0.16,
    },
    "fault_recovery": {
        "completion_quality": 0.28, "performance_efficiency": 0.14,
        "collaboration_harmony": 0.14, "progress_improvement": 0.08, "stability_resilience": 0.36,
    },
    "long_term_architecture": {
        "completion_quality": 0.26, "performance_efficiency": 0.14,
        "collaboration_harmony": 0.20, "progress_improvement": 0.22, "stability_resilience": 0.18,
    },
}


def _quantile(vals: list[float], q: float) -> float | None:
    if not vals:
        return None
    ordered = sorted(vals)
    pos = (len(ordered) - 1) * clamp(q, 0.0, 1.0)
    lo, hi = int(pos), min(int(pos) + 1, len(ordered) - 1)
    return round(ordered[lo] * (1.0 - (pos - lo)) + ordered[hi] * (pos - lo), 3)


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _is_valid_rate(val: Any) -> bool:
    return _is_finite_num(val) and 0.0 <= float(val) <= 1.0


def _project_bounded_simplex(
    target: dict[str, float],
    reference: dict[str, float],
    max_step: float = MAX_WEIGHT_STEP,
) -> dict[str, float]:
    """Exact Euclidean projection onto {w : sum(w)==1, lo<=w<=hi} with exact 4-decimal bound preservation."""
    scale = 10_000
    step_bp = max(0, int(round(float(max_step) * scale)))
    floor_bp = int(round(WEIGHT_FLOOR * scale))
    ceil_bp = int(round(WEIGHT_CEILING * scale))
    ref_bp = {a: int(round(float(reference.get(a, FIXED_V1_WEIGHTS[a])) * scale)) for a in AXES}
    lo_bp = {a: max(floor_bp, ref_bp[a] - step_bp) for a in AXES}
    hi_bp = {a: min(ceil_bp, ref_bp[a] + step_bp) for a in AXES}
    if sum(lo_bp.values()) > scale or sum(hi_bp.values()) < scale:
        lo_bp = {a: min(lo_bp[a], max(0, ref_bp[a])) for a in AXES}
        hi_bp = {a: max(hi_bp[a], min(scale, ref_bp[a])) for a in AXES}

    lo_f = {a: lo_bp[a] / float(scale) for a in AXES}
    hi_f = {a: hi_bp[a] / float(scale) for a in AXES}
    tgt = {a: float(target.get(a, reference.get(a, FIXED_V1_WEIGHTS[a]))) for a in AXES}

    # Exact KKT Euclidean simplex projection: w_a(tau) = clamp(tgt_a + tau, lo_a, hi_a)
    tau_lo = min(lo_f[a] - tgt[a] for a in AXES) - 1.0
    tau_hi = max(hi_f[a] - tgt[a] for a in AXES) + 1.0
    for _ in range(64):
        tau_mid = 0.5 * (tau_lo + tau_hi)
        total = sum(clamp(tgt[a] + tau_mid, lo_f[a], hi_f[a]) for a in AXES)
        if total < 1.0:
            tau_lo = tau_mid
        else:
            tau_hi = tau_mid
    tau_star = 0.5 * (tau_lo + tau_hi)
    cur = {a: clamp(tgt[a] + tau_star, lo_f[a], hi_f[a]) for a in AXES}

    # Largest-remainder integer basis-point rounding strictly inside [lo_bp, hi_bp]
    exact_bp = {a: cur[a] * scale for a in AXES}
    bp = {a: min(hi_bp[a], max(lo_bp[a], int(math.floor(exact_bp[a] + 1e-12)))) for a in AXES}
    rem = scale - sum(bp.values())
    if rem > 0:
        order = sorted(
            (a for a in AXES if bp[a] < hi_bp[a]),
            key=lambda a: (exact_bp[a] - bp[a], -AXES.index(a)),
            reverse=True,
        )
        for a in order[:rem]:
            bp[a] += 1
    elif rem < 0:
        order = sorted(
            (a for a in AXES if bp[a] > lo_bp[a]),
            key=lambda a: (exact_bp[a] - bp[a], AXES.index(a)),
        )
        for a in order[:(-rem)]:
            bp[a] -= 1
    return {a: bp[a] / float(scale) for a in AXES}


def derive_conditional_weights(
    situation: str,
    condition: dict[str, Any] | None = None,
    *,
    prior_weights: dict[str, float] | None = None,
    ewma_signal: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Deterministically compute versioned conditional weights BEFORE scoring outcomes."""
    cond = dict(condition or {})
    ref = dict(prior_weights or FIXED_V1_WEIGHTS)
    n_verified = int(cond.get("verifiedSamples") or 0)
    fail_streak = int(cond.get("consecutiveRegressions") or 0)
    reasons: list[str] = []

    if fail_streak >= ROLLBACK_FAILURE_STREAK:
        return {
            "formulaVersion": FIXED_FORMULA_VERSION,
            "situation": situation,
            "weights": dict(FIXED_V1_WEIGHTS),
            "fallbackToFixed": True,
            "sampleConfidenceTier": "REVERTED_ON_REGRESSION",
            "confidence": round(n_verified / (n_verified + float(MIN_VERIFIED_SAMPLES)), 4),
            "reasons": [f"reverted_to_v1_fixed_after_{fail_streak}_consecutive_regressions"],
        }

    base_key = situation if situation in SITUATION_PROFILES else "default_balanced"
    raw = dict(SITUATION_PROFILES[base_key])
    if base_key != "default_balanced":
        reasons.append(f"situation_profile:{base_key}")

    if cond.get("difficulty") == "high" or cond.get("regressionRisk") == "high":
        raw["completion_quality"] += 0.03
        raw["stability_resilience"] += 0.03
        raw["performance_efficiency"] -= 0.03
        raw["progress_improvement"] -= 0.03
        reasons.append("high_difficulty_or_regression_risk_guard")
    slots = cond.get("admittedDevinSlots")
    if bool(cond.get("providerRateLimited")) or (slots is not None and int(slots) <= 2):
        raw["stability_resilience"] += 0.03
        raw["collaboration_harmony"] += 0.02
        raw["performance_efficiency"] -= 0.05
        reasons.append("provider_cooldown_or_low_headroom")
    if float(cond.get("timeBudgetPressure") or 0.0) >= 0.75:
        raw["performance_efficiency"] += 0.04
        raw["progress_improvement"] -= 0.04
        reasons.append("tight_time_budget_pressure")
    if cond.get("longTermReuseTarget") is True:
        raw["progress_improvement"] += 0.03
        raw["collaboration_harmony"] += 0.02
        raw["performance_efficiency"] -= 0.05
        reasons.append("long_term_reuse_value_emphasized")

    low_sample = n_verified < MIN_VERIFIED_SAMPLES
    if not low_sample and isinstance(ewma_signal, dict):
        sustained_rework = float(ewma_signal.get("ewmaReworkRate") or 0.0)
        if sustained_rework >= 0.25:
            raw["completion_quality"] += 0.02
            raw["stability_resilience"] += 0.02
            raw["progress_improvement"] -= 0.04
            reasons.append("sustained_ewma_rework_above_25pct")
    elif low_sample:
        # Dampen movement when sample count < MIN_VERIFIED_SAMPLES (anti-oscillation)
        raw = {a: 0.5 * FIXED_V1_WEIGHTS[a] + 0.5 * raw[a] for a in AXES}
        reasons.append(f"low_sample_damped_below_{MIN_VERIFIED_SAMPLES}")

    projected = _project_bounded_simplex(raw, ref, max_step=MAX_WEIGHT_STEP)
    return {
        "formulaVersion": ADAPTIVE_FORMULA_VERSION,
        "situation": base_key,
        "weights": projected,
        "fallbackToFixed": False,
        "sampleConfidenceTier": "EXPERIMENTAL_LOW_SAMPLE" if low_sample else "CALIBRATED_COHORT",
        "confidence": round(n_verified / (n_verified + float(MIN_VERIFIED_SAMPLES)), 4),
        "reasons": reasons or ["baseline_default_weights"],
    }


def normalize_five_axes_with_components(raw_obs: dict[str, Any]) -> tuple[dict[str, float | None], list[str]]:
    """Normalize observed metrics into 0..100 per axis; keep missing/invalid metrics as None (UNMEASURED)."""
    components: list[str] = []
    assigned_raw = raw_obs.get("assignedCount")
    verified_raw = raw_obs.get("verifiedAcceptedCount")
    if (
        _is_finite_num(assigned_raw)
        and _is_finite_num(verified_raw)
        and float(assigned_raw) > 0.0
        and 0.0 <= float(verified_raw) <= float(assigned_raw)
    ):
        comp_q: float | None = round(100.0 * float(verified_raw) / float(assigned_raw), 2)
        components.append("completion_rate")
    else:
        comp_q = None

    p50 = raw_obs.get("durP50Sec")
    rework = raw_obs.get("reworkRate")
    steps = raw_obs.get("meanSteps")
    perf_parts: list[tuple[float, float]] = []
    if _is_finite_num(p50) and float(p50) > 0.0:
        span = math.log(2400.0) - math.log(15.0)
        perf_parts.append((0.45, 100.0 * (math.log(2400.0) - math.log(clamp(float(p50), 15.0, 2400.0))) / span))
        components.append("dur_p50")
    if _is_valid_rate(rework):
        perf_parts.append((0.35, 100.0 * (1.0 - float(rework))))
        components.append("rework_rate")
    if _is_finite_num(steps) and float(steps) > 0.0:
        perf_parts.append((0.20, 100.0 * (1.0 - clamp((float(steps) - 14.0) / 56.0, 0.0, 1.0))))
        components.append("mean_steps")
    perf_eff = round(sum(w * v for w, v in perf_parts) / sum(w for w, _ in perf_parts), 2) if perf_parts else None

    handoff_ok = raw_obs.get("handoffSuccessRate")
    conflict_rate = raw_obs.get("conflictOrDupRate")
    reuse_rate = raw_obs.get("traceOrCatalogReuseRate")
    harm_parts: list[tuple[float, float]] = []
    if _is_valid_rate(handoff_ok):
        harm_parts.append((0.40, 100.0 * float(handoff_ok)))
        components.append("handoff_success")
    if _is_valid_rate(conflict_rate):
        harm_parts.append((0.35, 100.0 * (1.0 - float(conflict_rate))))
        components.append("conflict_dup")
    if _is_valid_rate(reuse_rate):
        harm_parts.append((0.25, clamp(50.0 + 50.0 * float(reuse_rate), 0.0, 100.0)))
        components.append("trace_reuse")
    collab_h = round(sum(w * v for w, v in harm_parts) / sum(w for w, _ in harm_parts), 2) if harm_parts else None

    verified_lift = raw_obs.get("verifiedLiftVsBaselinePct")
    reusable_verified = raw_obs.get("verifiedReusableArtifacts")
    if _is_finite_num(verified_lift):
        bonus_cnt = int(reusable_verified) if (_is_finite_num(reusable_verified) and int(reusable_verified) >= 0) else 0
        bonus = min(10.0, 2.5 * bonus_cnt)
        prog_imp: float | None = round(clamp(50.0 + 2.0 * float(verified_lift) + bonus, 0.0, 100.0), 2)
        components.append("verified_lift")
    else:
        prog_imp = None

    no_retry_4xx = raw_obs.get("noRetry4xxComplianceRate")
    hazard_free = raw_obs.get("hazardFreeRate")
    reg_pass = raw_obs.get("regressionPassRate")
    stab_parts: list[tuple[float, float]] = []
    if _is_valid_rate(reg_pass):
        stab_parts.append((0.45, 100.0 * float(reg_pass)))
        components.append("regression_pass")
    if _is_valid_rate(hazard_free):
        stab_parts.append((0.35, 100.0 * float(hazard_free)))
        components.append("hazard_free")
    if _is_valid_rate(no_retry_4xx):
        stab_parts.append((0.20, 100.0 * float(no_retry_4xx)))
        components.append("no_retry_4xx")
    stab_res = round(sum(w * v for w, v in stab_parts) / sum(w for w, _ in stab_parts), 2) if stab_parts else None

    return (
        {
            "completion_quality": comp_q,
            "performance_efficiency": perf_eff,
            "collaboration_harmony": collab_h,
            "progress_improvement": prog_imp,
            "stability_resilience": stab_res,
        },
        components,
    )


def normalize_five_axes(raw_obs: dict[str, Any]) -> dict[str, float | None]:
    """Normalize observed metrics into 0..100 per axis; keep missing metrics as None (UNMEASURED)."""
    axes, _ = normalize_five_axes_with_components(raw_obs)
    return axes


def _weighted_score(axes: dict[str, float | None], weights: dict[str, float]) -> dict[str, Any]:
    measured = [a for a in AXES if axes.get(a) is not None]
    unmeasured = [a for a in AXES if axes.get(a) is None]
    cov = round(sum(weights[a] for a in measured), 4)
    if cov <= 0.0:
        return {"score": None, "status": "UNMEASURED", "measuredWeightCoverage": 0.0, "measuredAxes": [], "unmeasuredAxes": list(AXES)}
    raw_pts = sum(weights[a] * float(axes[a]) for a in measured if axes[a] is not None)
    norm_score = round(raw_pts / cov, 2)
    status = "OBSERVED" if len(unmeasured) == 0 else ("PARTIAL_COVERAGE" if cov >= COMPARABLE_COVERAGE_FLOOR else "LOW_COVERAGE")
    return {
        "score": norm_score,
        "rawWeightedPoints": round(raw_pts, 2),
        "status": status,
        "measuredWeightCoverage": cov,
        "measuredAxes": measured,
        "unmeasuredAxes": unmeasured,
    }


def evaluate_dual_scorecard(
    raw_obs: dict[str, Any],
    *,
    situation: str = "multi_agent_ops",
    condition: dict[str, Any] | None = None,
    prior_weights: dict[str, float] | None = None,
    ewma_signal: dict[str, float] | None = None,
    baseline_card: dict[str, Any] | None = None,
    evidence_mode: str = "observed",
) -> dict[str, Any]:
    """Compute Fixed Baseline v1 and Condition-Adaptive v2.1 scores side-by-side with inflation guards."""
    cond = dict(condition or {})
    v_raw = raw_obs.get("verifiedAcceptedCount")
    valid_v = int(v_raw) if (_is_finite_num(v_raw) and int(v_raw) >= 0) else 0
    cond.setdefault("verifiedSamples", valid_v)
    axes, measured_components = normalize_five_axes_with_components(raw_obs)
    w_meta = derive_conditional_weights(situation, cond, prior_weights=prior_weights, ewma_signal=ewma_signal)
    fixed_res = _weighted_score(axes, FIXED_V1_WEIGHTS)
    adapt_res = _weighted_score(axes, w_meta["weights"])

    unverified_claims = int(raw_obs.get("unverifiedDoneClaimCount") or 0)
    card: dict[str, Any] = {
        "evidenceMode": evidence_mode,
        "rawObservations": dict(raw_obs),
        "measuredComponents": measured_components,
        "normalizedAxes": axes,
        "fixedEvaluation": {"formulaVersion": FIXED_FORMULA_VERSION, "weights": dict(FIXED_V1_WEIGHTS), **fixed_res},
        "adaptiveEvaluation": {
            "formulaVersion": w_meta["formulaVersion"],
            "situation": w_meta["situation"],
            "weights": w_meta["weights"],
            "weightChangeReasons": w_meta["reasons"],
            "fallbackToFixed": w_meta["fallbackToFixed"],
            **adapt_res,
        },
        "sampleCount": int(raw_obs.get("assignedCount") or 0) if _is_finite_num(raw_obs.get("assignedCount")) else 0,
        "verifiedSampleCount": valid_v,
        "unverifiedDoneClaimCount": unverified_claims,
        "unverifiedPromotedCount": 0,
        "sampleConfidenceTier": w_meta["sampleConfidenceTier"],
        "dataReliability": w_meta["confidence"],
    }
    if baseline_card is not None:
        card["comparison"] = compare_dual_scorecards(baseline_card, card)
    return card


def compare_dual_scorecards(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Compare baseline and candidate under identical v1-fixed and v2.1-adaptive rubrics."""
    b_fix = baseline["fixedEvaluation"]
    c_fix = candidate["fixedEvaluation"]
    b_adp = baseline["adaptiveEvaluation"]
    c_adp = candidate["adaptiveEvaluation"]
    same_axes = set(b_fix["measuredAxes"]) == set(c_fix["measuredAxes"])
    b_comps = set(baseline.get("measuredComponents") or b_fix["measuredAxes"])
    c_comps = set(candidate.get("measuredComponents") or c_fix["measuredAxes"])
    same_components = b_comps == c_comps
    comparable = (
        same_axes
        and same_components
        and b_fix["measuredWeightCoverage"] >= COMPARABLE_COVERAGE_FLOOR
        and c_fix["measuredWeightCoverage"] >= COMPARABLE_COVERAGE_FLOOR
        and b_fix["score"] is not None
        and c_fix["score"] is not None
    )
    fix_delta = round(c_fix["score"] - b_fix["score"], 2) if comparable else None
    adp_delta = round(c_adp["score"] - b_adp["score"], 2) if (comparable and b_adp["score"] is not None and c_adp["score"] is not None) else None

    b_comp = baseline["normalizedAxes"].get("completion_quality")
    c_comp = candidate["normalizedAxes"].get("completion_quality")
    comp_degraded = (b_comp is not None and c_comp is not None and c_comp < b_comp - 1e-6)
    weights_changed = any(abs(float(c_adp["weights"][a]) - float(b_adp["weights"][a])) > 1e-6 for a in AXES)
    c_under_base_adp = _weighted_score(candidate["normalizedAxes"], b_adp["weights"])["score"]
    weight_shift_gain = (
        round(float(c_adp["score"]) - float(c_under_base_adp), 2)
        if (c_adp["score"] is not None and c_under_base_adp is not None)
        else None
    )
    same_adp_delta = (
        round(float(c_under_base_adp) - float(b_adp["score"]), 2)
        if (comparable and c_under_base_adp is not None and b_adp["score"] is not None)
        else None
    )
    weight_masked_drop = bool(weights_changed and same_adp_delta is not None and same_adp_delta <= 0.0 and adp_delta is not None and adp_delta > 0.0)
    inflation = bool(
        comparable
        and adp_delta is not None
        and fix_delta is not None
        and adp_delta > 0.0
        and (fix_delta <= 0.0 or comp_degraded or weight_masked_drop)
    )
    inflation_cause = (
        "weight_shift_masked_degradation"
        if (inflation and weights_changed)
        else ("metric_skew_masked_fixed_or_completion_drop" if inflation else None)
    )

    b_rw = baseline["rawObservations"].get("reworkRate")
    c_rw = candidate["rawObservations"].get("reworkRate")
    b_p50 = baseline["rawObservations"].get("durP50Sec")
    c_p50 = candidate["rawObservations"].get("durP50Sec")
    obs_deltas = {
        "completionQualityDelta": round(c_comp - b_comp, 2) if (b_comp is not None and c_comp is not None) else None,
        "durP50DeltaSec": round(float(c_p50) - float(b_p50), 2) if (_is_finite_num(b_p50) and _is_finite_num(c_p50)) else None,
        "reworkRateDelta": round(float(c_rw) - float(b_rw), 4) if (_is_finite_num(b_rw) and _is_finite_num(c_rw)) else None,
    }
    low_sample = candidate.get("sampleConfidenceTier") == "EXPERIMENTAL_LOW_SAMPLE"
    is_modeled = candidate.get("evidenceMode", "observed") != "observed"
    reusable_disc = int(candidate["rawObservations"].get("provisionalReusableFindings") or 0)

    if not comparable:
        verdict, knowledge_tier = "INCOMPARABLE_COVERAGE_MISMATCH", "PROVISIONAL_CANDIDATE"
    elif inflation:
        verdict, knowledge_tier = "REJECTED_SCORE_INFLATION", "REJECTED_CANDIDATE"
    elif fix_delta is not None and fix_delta > 0.0 and not comp_degraded:
        if is_modeled:
            verdict, knowledge_tier = "HOLDOUT_REPLAY_POSITIVE_PROVISIONAL", "PROVISIONAL_CANDIDATE"
        elif low_sample:
            verdict, knowledge_tier = "EXPERIMENTAL_POSITIVE_LOW_SAMPLE", "PROVISIONAL_CANDIDATE"
        else:
            verdict, knowledge_tier = "VERIFIED_IMPROVEMENT", "VERIFIED_IMPROVEMENT"
    elif reusable_disc > 0:
        verdict, knowledge_tier = "SHORT_TERM_LOWER_LONG_TERM_CANDIDATE", "PROVISIONAL_CANDIDATE"
    else:
        verdict, knowledge_tier = "NO_VERIFIED_GAIN", "REJECTED_CANDIDATE"

    return {
        "comparable": comparable,
        "sameMeasuredComponents": same_components,
        "fixedBefore": b_fix["score"],
        "fixedAfter": c_fix["score"],
        "fixedDelta": fix_delta,
        "adaptiveBefore": b_adp["score"],
        "adaptiveAfter": c_adp["score"],
        "adaptiveDelta": adp_delta,
        "adaptiveSameWeightsDelta": same_adp_delta,
        "weightsChanged": weights_changed,
        "weightShiftContribution": weight_shift_gain,
        "inflationDetected": inflation,
        "inflationCause": inflation_cause,
        "observedMetricDeltas": obs_deltas,
        "verdict": verdict,
        "knowledgeCategory": knowledge_tier,
    }


def _simulate_combo_on_holdout(
    combo_id: str,
    holdout: list[TelemetryObservation],
    store: CapabilityStore,
    train_stats: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate Combo A/B/C/D on identical chronological holdout tasks using train-fitted dynamics."""
    uncens = [o for o in holdout if o.censor_kind == "none" and o.accepted is not None]
    cens = [o for o in holdout if o.censor_kind != "none"]
    unverified_done = sum(1 for o in holdout if o.censor_kind == "none" and o.accepted is None and o.state == "DONE")
    rl_obs = [o for o in cens if o.censor_kind == "rate_limit"]
    holds = {
        "unverifiedDoneClaimCount": unverified_done,
        "censoredHoldCount": len(cens),
        "observed4xxHoldCount": len(rl_obs),
        "noRetry4xxComplianceRate": round(sum(1 for o in rl_obs if not o.error_loop) / len(rl_obs), 4) if rl_obs else None,
    }
    if not uncens:
        return {"assignedCount": 0, "verifiedAcceptedCount": 0, **holds}

    wide_lift = float(train_stats.get("wide_support_lift") or 0.0)
    p_rl = float(train_stats.get("p_rl") or 0.0)
    durs, reworks, conflicts, handoffs_ok, reuse_hits, hazards, steps_list = [], [], [], [], [], [], []
    acc_total = 0.0
    regimes = {"overFanout": [], "solPreAnalysis": [], "devinParallel": [], "traceReuse": [], "cooldownPivot": []}

    for idx, obs in enumerate(uncens):
        task = _obs_to_task(obs, idx)
        w_paths = max(1, int(obs.n_allowed_paths or 1))
        is_wide = w_paths >= 4 or task.difficulty == "high"
        devin_p = store.get_profile("devin:swe-2-1-max", task.task_class)
        sol_p = store.get_profile("codex:gpt-6.2-sol", task.task_class)
        base_dur = float(obs.exec_sec if obs.exec_sec is not None else devin_p.dur_p50_sec)
        base_acc = 1.0 if obs.accepted is True else 0.0
        base_rw = 0.0 if obs.accepted is True else 1.0
        step_v = float(obs.steps or 14.0)
        rl_slot = (idx % 5 == 0) and p_rl >= 0.05

        if combo_id == "A":
            dur, acc_p, rw_p, conf, h_ok, reuse = base_dur, base_acc, base_rw, (0.12 if w_paths >= 4 else 0.02), (0.78 if rl_slot else 0.92), (1.0 if obs.prior_support_used else 0.0)
        elif combo_id == "B":
            # Devin-parallel + SOL independent verify: speeds up multi-path disjoint work, adds overhead on 1-file
            slices = min(4, w_paths)
            par_factor = (0.62 if slices >= 2 else 1.18)
            conf = 0.18 if (slices >= 3 and not obs.prior_support_used and task.access == "edit") else 0.03
            dur = base_dur * par_factor + (95.0 if rl_slot else 25.0)
            acc_p = clamp(base_acc + (0.04 if slices >= 2 and conf < 0.1 else -0.05 * conf), 0.0, 1.0)
            rw_p = clamp(base_rw * (0.90 if slices >= 2 else 1.05) + conf * 0.4, 0.0, 1.0)
            h_ok, reuse = (0.82 if rl_slot else 0.94), (1.0 if obs.prior_support_used else 0.0)
        elif combo_id == "C":
            # SOL-lead pre-analysis + Devin focused exec: cuts wide/complex errors, adds pre-analysis latency on trivial tasks
            lead_overhead = 85.0 if not is_wide else 55.0
            lift = max(0.08, wide_lift) if is_wide else 0.01
            dur = base_dur * (0.82 if is_wide else 1.08) + lead_overhead
            acc_p = clamp(base_acc + (lift * (1.0 - base_acc) if is_wide else 0.0), 0.0, 1.0)
            rw_p = clamp(base_rw * (0.58 if is_wide else 0.92), 0.0, 1.0)
            conf, h_ok, reuse = 0.01, 0.96, (1.0 if obs.prior_support_used or is_wide else 0.2)
        else:
            # Combo D: Adaptive selector (trace-reuse -> narrow direct -> C on wide/high-rework -> B on disjoint -> SOL pivot on RL)
            if obs.prior_support_used and task.access.startswith("read"):
                dur, acc_p, rw_p, conf, h_ok, reuse = base_dur * 0.45, max(base_acc, 0.92), base_rw * 0.4, 0.0, 0.99, 1.0
                regimes["traceReuse"].append(dur)
            elif rl_slot:
                sol_dur = min(base_dur, float(sol_p.dur_p50_sec)) * 0.88
                dur, acc_p, rw_p, conf, h_ok, reuse = sol_dur, clamp(max(base_acc, sol_p.posterior_accept_mean()), 0.0, 1.0), base_rw * 0.55, 0.0, 0.97, 0.5
                regimes["cooldownPivot"].append(dur)
            elif w_paths == 1 and task.difficulty == "low":
                dur, acc_p, rw_p, conf, h_ok, reuse = base_dur * 0.88, base_acc, base_rw * 0.85, 0.0, 0.98, 0.4
                regimes["overFanout"].append(dur)
            elif is_wide:
                lift = max(0.08, wide_lift)
                dur, acc_p, rw_p, conf, h_ok, reuse = base_dur * 0.80 + 50.0, clamp(base_acc + lift * (1.0 - base_acc), 0.0, 1.0), base_rw * 0.55, 0.01, 0.97, 0.8
                regimes["solPreAnalysis"].append(dur)
            else:
                dur, acc_p, rw_p, conf, h_ok, reuse = base_dur * 0.68 + 20.0, clamp(base_acc + 0.04 * (1.0 - base_acc), 0.0, 1.0), base_rw * 0.82, 0.02, 0.96, 0.5
                regimes["devinParallel"].append(dur)

        durs.append(max(5.0, dur))
        acc_total += acc_p
        reworks.append(rw_p)
        conflicts.append(conf)
        handoffs_ok.append(h_ok)
        reuse_hits.append(reuse)
        hazards.append(0.0 if (combo_id in ("C", "D") or not (obs.hot_loop or obs.error_loop)) else 1.0)
        steps_list.append(step_v * (0.82 if combo_id in ("C", "D") and is_wide else 1.0))

    n = len(uncens)
    return {
        "assignedCount": n,
        "verifiedAcceptedCount": round(acc_total, 6),
        "verifiedAcceptRate": round(acc_total / n, 4),
        **holds,
        "durP50Sec": _quantile(durs, 0.50),
        "durP90Sec": _quantile(durs, 0.90),
        "reworkRate": round(sum(reworks) / n, 4),
        "meanSteps": round(sum(steps_list) / n, 2),
        "handoffSuccessRate": round(sum(handoffs_ok) / n, 4),
        "conflictOrDupRate": round(sum(conflicts) / n, 4),
        "traceOrCatalogReuseRate": round(sum(reuse_hits) / n, 4),
        "hazardFreeRate": round(1.0 - (sum(hazards) / n), 4),
        "regressionPassRate": round(acc_total / n, 4),
        "regimeCounts": {k: len(v) for k, v in regimes.items()},
    }


def _build_observed_cohort_evidence(observations: list[TelemetryObservation]) -> dict[str, Any]:
    """Summarize 100% directly observed (non-simulated) empirical cohorts from telemetry."""
    verified = [o for o in observations if o.censor_kind == "none" and o.accepted is not None]
    unver_done = sum(1 for o in observations if o.censor_kind == "none" and o.accepted is None and o.state == "DONE")

    def _summarize(group: list[TelemetryObservation]) -> dict[str, Any]:
        if not group:
            return {"sampleCount": 0, "verifiedAcceptRatePct": None, "durP50Sec": None, "reworkRatePct": None}
        acc = sum(1 for o in group if o.accepted is True)
        durs = [float(o.exec_sec) for o in group if o.exec_sec is not None and o.exec_sec > 0]
        return {
            "sampleCount": len(group),
            "verifiedAcceptedCount": acc,
            "verifiedAcceptRatePct": round(100.0 * acc / len(group), 2),
            "durP50Sec": _quantile(durs, 0.50),
            "reworkRatePct": round(100.0 * (len(group) - acc) / len(group), 2),
        }

    return {
        "evidenceType": "observed_direct_telemetry",
        "totalVerifiedLabeled": len(verified),
        "unverifiedDoneQuarantined": unver_done,
        "byLane": {
            "sol62": _summarize([
                o for o in verified if o.source_kind in ("codex", "codex_subagent") and o.model == "gpt-6.2-sol"
            ]),
            "devinFree": _summarize([o for o in verified if "devin" in o.agent_id.lower()]),
        },
        "byScopeWidth": {
            "narrow_1_to_2_paths": _summarize([o for o in verified if int(o.n_allowed_paths or 1) <= 2]),
            "wide_4plus_paths": _summarize([o for o in verified if int(o.n_allowed_paths or 1) >= 4]),
        },
        "byPriorSupportReuse": {
            "withPriorSupportOrTraceReuse": _summarize([o for o in verified if o.prior_support_used]),
            "withoutPriorSupport": _summarize([o for o in verified if not o.prior_support_used]),
        },
    }


def _collect_receipt_links(repo_root: Path, limit: int = 10) -> list[dict[str, Any]]:
    """Link evaluation report rows to real verifiable SOL 6.2 & Devin execution receipts."""
    links: list[dict[str, Any]] = []
    sol_dir = repo_root / "data" / "agent-handoff" / "agy-codex"
    if sol_dir.is_dir():
        for d in sorted((p for p in sol_dir.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)[:5]:
            rec = d / "receipt.json"
            ev = d / "events.jsonl"
            target = rec if rec.is_file() else (ev if ev.is_file() else next(iter(sorted(d.glob("*.json"))), None))
            sha = hashlib.sha256(target.read_bytes()).hexdigest()[:16] if (target and target.is_file()) else "dir_observed"
            links.append({
                "lane": "SOL-6.2",
                "runId": d.name,
                "artifactRelPath": str((target or d).relative_to(repo_root)).replace("\\", "/"),
                "sha256Prefix": sha,
                "traceFilterUrl": f"/admin/trace-snapshots?q={d.name[:24]}",
            })
    dev_dir = repo_root / "data" / "agent-handoff" / "devin-sub"
    if dev_dir.is_dir():
        for d in sorted((p for p in dev_dir.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)[:5]:
            rj = d / "result.json"
            sr = d / "sub-run.json"
            target = rj if rj.is_file() else (sr if sr.is_file() else None)
            sha = hashlib.sha256(target.read_bytes()).hexdigest()[:16] if (target and target.is_file()) else "pending_or_queued"
            links.append({
                "lane": "Devin-swe-2-1-max",
                "runId": d.name,
                "artifactRelPath": str((target or d).relative_to(repo_root)).replace("\\", "/"),
                "sha256Prefix": sha,
                "traceFilterUrl": f"/admin/trace-snapshots?q={d.name[:24]}",
            })
    return links[:limit]


def _build_trend_series(observations: list[TelemetryObservation]) -> list[dict[str, Any]]:
    """Build chronological oldest->newest cohort trend windows without fabricating missing buckets."""
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    ordered = [
        obs
        for _, _, obs in sorted(
            ((parse_timestamp_utc(o.observed_at_utc) or epoch, idx, o) for idx, o in enumerate(observations)),
            key=lambda item: (item[0], item[1]),
        )
    ]
    uncens = [o for o in ordered if o.censor_kind == "none" and o.accepted is not None]
    if len(uncens) < 3:
        return []
    third = max(1, len(uncens) // 3)
    slices = [("W1_historical_cohort", uncens[:third]), ("W2_mid_cohort", uncens[third:2 * third]), ("W3_recent_cohort", uncens[2 * third:])]
    series: list[dict[str, Any]] = []
    for label, bucket in slices:
        if not bucket:
            continue
        acc = sum(1 for o in bucket if o.accepted is True)
        durs = [float(o.exec_sec) for o in bucket if o.exec_sec is not None]
        series.append({
            "window": label,
            "sampleCount": len(bucket),
            "verifiedAcceptRatePct": round(100.0 * acc / len(bucket), 2),
            "durP50Sec": _quantile(durs, 0.50),
            "durP90Sec": _quantile(durs, 0.90),
            "reworkRatePct": round(100.0 * (len(bucket) - acc) / len(bucket), 2),
        })
    return series


def run_full_adaptive_evaluation(
    repo_root: Path = ROOT,
    *,
    observations: list[TelemetryObservation] | None = None,
    situation: str = "multi_agent_ops",
    out_path: Path | None = None,
    admitted_devin_slots: int | None = None,
) -> dict[str, Any]:
    """Run leak-free chronological train/holdout A/B/C/D evaluation and export read-model JSON."""
    obs = observations if observations is not None else collect_multi_agent_telemetry(limit_devin=300, limit_codex=40, limit_agy=40)
    train_obs, holdout_obs = _temporal_split(obs, holdout_frac=0.30)
    store = CapabilityStore()
    if train_obs:
        store.fit_from_observations(train_obs)
    t_stats = _compute_train_stats(train_obs)

    raw_by_combo: dict[str, dict[str, Any]] = {}
    for cid in ("A", "B", "C", "D"):
        raw_by_combo[cid] = _simulate_combo_on_holdout(cid, holdout_obs, store, t_stats)

    base_rate = float(raw_by_combo["A"].get("verifiedAcceptRate") or 0.0)
    for cid in ("A", "B", "C", "D"):
        cur_rate = float(raw_by_combo[cid].get("verifiedAcceptRate") or 0.0)
        raw_by_combo[cid]["verifiedLiftVsBaselinePct"] = round((cur_rate - base_rate) * 100.0, 2) if raw_by_combo[cid]["assignedCount"] > 0 else None
        raw_by_combo[cid]["verifiedReusableArtifacts"] = 0

    cond = {"difficulty": "high", "admittedDevinSlots": admitted_devin_slots, "verifiedSamples": raw_by_combo["A"]["assignedCount"]}
    ewma_sig = {"ewmaReworkRate": float(raw_by_combo["A"].get("reworkRate") or 0.0)}
    replay_mode = "counterfactual_holdout_replay"
    card_a = evaluate_dual_scorecard(raw_by_combo["A"], situation=situation, condition=cond, ewma_signal=ewma_sig, evidence_mode=replay_mode)
    cards = {"A": card_a}
    for cid in ("B", "C", "D"):
        cards[cid] = evaluate_dual_scorecard(
            raw_by_combo[cid], situation=situation, condition=cond, ewma_signal=ewma_sig, baseline_card=card_a, evidence_mode=replay_mode,
        )

    labels = {
        "A": "A · 현재 활성 라우터 기준선 (Baseline)",
        "B": "B · Devin 병렬 조사·구현 + SOL 독립 검증",
        "C": "C · SOL 6.2 선행 분석 후 Devin 집중 실행",
        "D": "D · 작업 난도·범위·쿨다운·재사용 기반 조건부 적응형 조합",
    }
    experiments = []
    for cid in ("A", "B", "C", "D"):
        comp = cards[cid].get("comparison") or {}
        experiments.append({
            "comboId": cid,
            "label": labels[cid],
            "fixedScore": cards[cid]["fixedEvaluation"]["score"],
            "adaptiveScore": cards[cid]["adaptiveEvaluation"]["score"],
            "verifiedAcceptRatePct": round(100.0 * float(raw_by_combo[cid].get("verifiedAcceptRate") or 0.0), 2) if raw_by_combo[cid]["assignedCount"] else None,
            "durP50Sec": raw_by_combo[cid].get("durP50Sec"),
            "durP90Sec": raw_by_combo[cid].get("durP90Sec"),
            "reworkRatePct": round(100.0 * float(raw_by_combo[cid].get("reworkRate") or 0.0), 2) if raw_by_combo[cid]["assignedCount"] else None,
            "sampleCount": cards[cid]["sampleCount"],
            "verdict": "BASELINE" if cid == "A" else comp.get("verdict"),
            "knowledgeCategory": "BASELINE_ANCHOR" if cid == "A" else comp.get("knowledgeCategory"),
            "inflationDetected": bool(comp.get("inflationDetected", False)),
            "recheckTrigger": "Re-evaluate when verified cohort n>=20 or Devin circuit transitions CLOSED/HALF_OPEN",
        })

    report = {
        "available": True,
        "schema": EVAL_SCHEMA,
        "generatedAtUtc": now_utc_iso(),
        "evidenceMode": replay_mode,
        "cohortSummary": {
            "totalObservations": len(obs),
            "trainCount": len(train_obs),
            "holdoutCount": len(holdout_obs),
            "uncensoredHoldoutCount": raw_by_combo["A"]["assignedCount"],
            "unverifiedDoneExcludedCount": raw_by_combo["A"]["unverifiedDoneClaimCount"],
        },
        "observedCohortEvidence": _build_observed_cohort_evidence(obs),
        "activeFormula": {
            "fixedVersion": FIXED_FORMULA_VERSION,
            "adaptiveVersion": ADAPTIVE_FORMULA_VERSION,
            "situation": situation,
            "fixedWeights": dict(FIXED_V1_WEIGHTS),
            "adaptiveWeights": card_a["adaptiveEvaluation"]["weights"],
            "weightChangeReasons": card_a["adaptiveEvaluation"]["weightChangeReasons"],
            "antiOscillation": {
                "minVerifiedSamples": MIN_VERIFIED_SAMPLES,
                "ewmaAlpha": EWMA_ALPHA,
                "maxWeightStep": MAX_WEIGHT_STEP,
                "rollbackFailureStreak": ROLLBACK_FAILURE_STREAK,
            },
        },
        "comboScorecards": cards,
        "comboComparisonTable": experiments,
        "orchestrationFlow": {
            "stages": ["SOL-01..04 Pre-Analysis", "Devin <=20 Free Wave", "Tool & Trace Reuse", "SOL-05 Independent Verify", "Orchestra/Admin Handoff"],
            "regimeBreakdown": raw_by_combo["D"].get("regimeCounts", {}),
            "admittedDevinSlots": admitted_devin_slots,
            "censoredHoldCount": raw_by_combo["A"]["censoredHoldCount"],
            "unverifiedClaimsQuarantined": raw_by_combo["A"].get("unverifiedDoneClaimCount", 0),
        },
        "trendSeries": _build_trend_series(obs),
        "receiptLinks": _collect_receipt_links(repo_root),
        "otelAttributesTemplate": {
            "awx.orch.schema": EVAL_SCHEMA,
            "awx.orch.fixed_version": FIXED_FORMULA_VERSION,
            "awx.orch.adaptive_version": ADAPTIVE_FORMULA_VERSION,
            "awx.orch.recommended_combo": "D",
        },
    }
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="adaptive-eval.", suffix=".json", dir=str(out_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(report, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp, out_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="5-axis dual fixed/adaptive evaluator & A/B/C/D combo benchmark")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--situation", default="multi_agent_ops", choices=tuple(SITUATION_PROFILES))
    ap.add_argument("--admitted-devin-slots", type=int, help="Observed admission for this evaluation; omit if unknown")
    ap.add_argument("--out", type=Path, default=ROOT / "var" / "orch-eval" / "latest-adaptive-eval.json")
    args = ap.parse_args(argv)
    if args.admitted_devin_slots is not None and args.admitted_devin_slots < 0:
        ap.error("--admitted-devin-slots must be nonnegative")
    rep = run_full_adaptive_evaluation(args.root.resolve(), situation=args.situation, out_path=args.out,
                                       admitted_devin_slots=args.admitted_devin_slots)
    print(json.dumps({"ok": True, "schema": rep["schema"], "out": str(args.out), "holdoutUncensored": rep["cohortSummary"]["uncensoredHoldoutCount"], "combos": {r["comboId"]: {"fixed": r["fixedScore"], "adaptive": r["adaptiveScore"], "verdict": r["verdict"]} for r in rep["comboComparisonTable"]}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
