#!/usr/bin/env python3
"""Historical replay and JEV loopback ablation benchmark engine.

This is the stable ``scripts.orch.ablation_bench`` interface for evaluating the
static routing baseline against the dynamic JEV party policy and each ablation.
The deterministic temporal-holdout replay kernel lives in
``scripts.orch.dyn.ablation_bench``; this module canonicalizes policy names,
metric names, technique deltas, and KEEP/PRUNE verdicts for orchestration
callers.  It does not fabricate gains: every counterfactual duration, rate-limit,
loadout, hazard, or pacing adjustment comes from the fitted train split and the
seeded policy being replayed.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Iterable
import uuid

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import TelemetryObservation  # noqa: E402
from scripts.orch.dyn import ablation_bench as _dyn_bench  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from scripts.orch.dyn.telemetry import collect_multi_agent_telemetry, load_observations_jsonl  # noqa: E402

CANONICAL_SCHEMA_VERSION = "awx.orch.ablation-bench.v1"

BASELINE_STATIC_POLICY = "baseline_static"
FULL_DYNAMIC_JEV_PARTY_POLICY = "full_dynamic_jev_party"
NO_BAYES_CALIB_POLICY = "no_bayes_calib"
NO_THOMPSON_MAB_POLICY = "no_thompson_mab"
NO_STAGGER_PACING_POLICY = "no_stagger_pacing"
NO_HAZARD_SWAP_POLICY = "no_hazard_swap"
NO_LOADOUT_OPT_POLICY = "no_loadout_opt"
WITH_MONTE_CARLO_POLICY = "with_monte_carlo"
WITHOUT_MONTE_CARLO_POLICY = "without_monte_carlo"

POLICIES: tuple[str, ...] = (
    BASELINE_STATIC_POLICY,
    FULL_DYNAMIC_JEV_PARTY_POLICY,
    NO_BAYES_CALIB_POLICY,
    NO_THOMPSON_MAB_POLICY,
    NO_STAGGER_PACING_POLICY,
    NO_HAZARD_SWAP_POLICY,
    NO_LOADOUT_OPT_POLICY,
    WITH_MONTE_CARLO_POLICY,
    WITHOUT_MONTE_CARLO_POLICY,
)

DYN_POLICY_FOR: dict[str, str] = {
    BASELINE_STATIC_POLICY: "baseline_fixed",
    FULL_DYNAMIC_JEV_PARTY_POLICY: "full_dynamic_jev",
    NO_BAYES_CALIB_POLICY: "ablate_no_calib",
    NO_THOMPSON_MAB_POLICY: "ablate_no_thompson_mab",
    NO_STAGGER_PACING_POLICY: "ablate_no_stagger_pacing",
    NO_HAZARD_SWAP_POLICY: "ablate_no_swap_hazard",
    NO_LOADOUT_OPT_POLICY: "ablate_no_loadout_opt",
    WITH_MONTE_CARLO_POLICY: "ablate_with_monte_carlo",
    WITHOUT_MONTE_CARLO_POLICY: "ablate_without_monte_carlo",
}

TECHNIQUE_POLICY_PAIRS: tuple[tuple[str, str, str], ...] = (
    ("bayes_calib", FULL_DYNAMIC_JEV_PARTY_POLICY, NO_BAYES_CALIB_POLICY),
    ("thompson_mab", FULL_DYNAMIC_JEV_PARTY_POLICY, NO_THOMPSON_MAB_POLICY),
    ("stagger_pacing", FULL_DYNAMIC_JEV_PARTY_POLICY, NO_STAGGER_PACING_POLICY),
    ("hazard_swap", FULL_DYNAMIC_JEV_PARTY_POLICY, NO_HAZARD_SWAP_POLICY),
    ("loadout_opt", FULL_DYNAMIC_JEV_PARTY_POLICY, NO_LOADOUT_OPT_POLICY),
    ("monte_carlo", WITH_MONTE_CARLO_POLICY, WITHOUT_MONTE_CARLO_POLICY),
)
TECHNIQUES: tuple[str, ...] = tuple(row[0] for row in TECHNIQUE_POLICY_PAIRS)

REQUIRED_METRIC_KEYS: tuple[str, ...] = (
    "completion_rate",
    "p50_time_sec",
    "p90_time_sec",
    "token_usage",
    "rework_cooldown_waste_rate",
    "brier_score",
    "ece",
    "agent_utilization",
)

assert set(DYN_POLICY_FOR) == set(POLICIES)
assert set(DYN_POLICY_FOR.values()) == set(_dyn_bench.POLICIES)

__all__ = [
    "AblationBenchmarkConfig",
    "AblationBenchmarkEngine",
    "BASELINE_STATIC_POLICY",
    "CANONICAL_SCHEMA_VERSION",
    "DYN_POLICY_FOR",
    "FULL_DYNAMIC_JEV_PARTY_POLICY",
    "POLICIES",
    "REQUIRED_METRIC_KEYS",
    "TECHNIQUE_POLICY_PAIRS",
    "TECHNIQUES",
    "canonicalize_result",
    "compute_ablation_verdicts",
    "evaluate_trace_file",
    "load_trace_jsonl",
    "main",
    "normalize_observations",
    "run_ablation_benchmark",
    "run_benchmark",
]


def _float(raw: Any, default: float = 0.0) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return val if val == val and abs(val) != float("inf") else default


def _canonicalize_metrics(raw: dict[str, Any], holdout_count: int) -> dict[str, Any]:
    """Translate kernel metric names into the stable canonical metric contract."""
    completion = _float(raw.get("success_rate"))
    p50 = _float(raw.get("p50_completion_sec"))
    p90 = _float(raw.get("p90_completion_sec"))
    mean_tokens = _float(raw.get("mean_tokens"))
    total_tokens = round(mean_tokens * max(0, int(holdout_count)), 1)
    rework = _float(raw.get("rework_or_cooldown_rate"))
    return {
        "evaluated_tasks": int(holdout_count),
        "completion_rate": completion,
        "success_rate": completion,
        "p50_time_sec": p50,
        "p50_sec": p50,
        "p50_completion_sec": p50,
        "p90_time_sec": p90,
        "p90_sec": p90,
        "p90_completion_sec": p90,
        "token_usage": total_tokens,
        "token_usage_total": total_tokens,
        "token_usage_mean": mean_tokens,
        "mean_tokens": mean_tokens,
        "rework_cooldown_waste_rate": rework,
        "rework_or_cooldown_rate": rework,
        "brier_score": _float(raw.get("brier_score")),
        "ece": _float(raw.get("ece")),
        "agent_utilization": _float(raw.get("agent_utilization")),
        "expected_utility": _float(raw.get("expected_utility")),
        "pacing_mode": str(raw.get("pacing_mode") or "UNKNOWN"),
        "batch_size": int(_float(raw.get("batch_size"), 0.0)),
        "stagger_sec": _float(raw.get("stagger_sec")),
    }


def _pair_deltas(with_metrics: dict[str, Any], without_metrics: dict[str, Any]) -> dict[str, float]:
    """Positive deltas mean the technique helped the with-policy counterpart."""
    return {
        "delta_completion_rate": round(_float(with_metrics.get("completion_rate")) - _float(without_metrics.get("completion_rate")), 6),
        "delta_p50_time_sec": round(_float(without_metrics.get("p50_time_sec")) - _float(with_metrics.get("p50_time_sec")), 3),
        "delta_p90_time_sec": round(_float(without_metrics.get("p90_time_sec")) - _float(with_metrics.get("p90_time_sec")), 3),
        "delta_token_usage": round(_float(without_metrics.get("token_usage_mean")) - _float(with_metrics.get("token_usage_mean")), 2),
        "delta_rework_cooldown_waste_rate": round(_float(without_metrics.get("rework_cooldown_waste_rate")) - _float(with_metrics.get("rework_cooldown_waste_rate")), 6),
        "delta_brier": round(_float(without_metrics.get("brier_score")) - _float(with_metrics.get("brier_score")), 6),
        "delta_ece": round(_float(without_metrics.get("ece")) - _float(with_metrics.get("ece")), 6),
        "delta_expected_utility": round(_float(with_metrics.get("expected_utility")) - _float(without_metrics.get("expected_utility")), 4),
    }


def compute_ablation_verdicts(policy_metrics: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    """Compute per-technique deltas and conservative KEEP/PRUNE verdicts.

    A technique is kept only when at least one measured criterion improves and
    the change does not materially regress completion rate or expected utility.
    Otherwise it is pruned.  No improvement is invented when the replay is flat.
    """
    deltas: dict[str, dict[str, float]] = {}
    verdicts: dict[str, str] = {}
    for technique, with_policy, without_policy in TECHNIQUE_POLICY_PAIRS:
        if with_policy not in policy_metrics or without_policy not in policy_metrics:
            continue
        delta = _pair_deltas(policy_metrics[with_policy], policy_metrics[without_policy])
        deltas[technique] = delta
        has_gain = any((
            delta["delta_expected_utility"] > 1e-4,
            delta["delta_completion_rate"] > 1e-4,
            delta["delta_brier"] > 1e-4,
            delta["delta_ece"] > 1e-4,
            delta["delta_p50_time_sec"] > 1.0,
            delta["delta_p90_time_sec"] > 1.0,
            delta["delta_token_usage"] > 100.0,
            delta["delta_rework_cooldown_waste_rate"] > 1e-4,
        ))
        keep = has_gain and delta["delta_expected_utility"] >= -0.05 and delta["delta_completion_rate"] >= -0.01
        verdicts[technique] = "KEEP" if keep else "PRUNE"
    return deltas, verdicts


def canonicalize_result(
    dyn_result: dict[str, Any],
    *,
    jev_mode: str | None = None,
    loopback_requests: int | None = None,
    seed: int | None = None,
    use_monte_carlo: bool | None = None,
) -> dict[str, Any]:
    """Convert the deterministic kernel result into the canonical public contract."""
    split = dict(dyn_result.get("split") or {})
    holdout_count = int(_float(split.get("holdout"), 0.0))
    raw_policies = dyn_result.get("policies") if isinstance(dyn_result.get("policies"), dict) else {}
    policies: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for canonical_name in POLICIES:
        dyn_name = DYN_POLICY_FOR[canonical_name]
        raw_metrics = raw_policies.get(dyn_name)
        if isinstance(raw_metrics, dict):
            policies[canonical_name] = _canonicalize_metrics(raw_metrics, holdout_count)
        else:
            missing.append(canonical_name)

    complete = not missing and len(policies) == len(POLICIES)
    deltas, verdicts = compute_ablation_verdicts(policies) if complete else ({}, {})
    techniques = {
        technique: {
            "verdict": verdicts[technique],
            "with_policy": with_policy,
            "without_policy": without_policy,
            "deltas": deltas[technique],
        }
        for technique, with_policy, without_policy in TECHNIQUE_POLICY_PAIRS
        if technique in verdicts
    }
    ok = bool(dyn_result.get("ok")) and complete
    reason = str(dyn_result.get("reason") or "ok")
    if missing and bool(dyn_result.get("ok")):
        reason = "missing_policy_metrics:" + ",".join(missing)
    mode = str(jev_mode or dyn_result.get("jev_mode") or "local_calibrated")
    requests = int(loopback_requests if loopback_requests is not None else _float(dyn_result.get("loopback_requests"), 0.0))
    return {
        "schema_version": CANONICAL_SCHEMA_VERSION,
        "ok": ok,
        "reason": reason,
        "engine": {
            "core_schema_version": dyn_result.get("schema_version"),
            "kind": "historical_temporal_holdout_counterfactual_replay",
            "deterministic": True,
            "seed": seed,
            "parameterization": "train_split_observed_stats_only",
            "future_leakage": "none_by_temporal_holdout",
            "synthetic_gain_fabrication": False,
        },
        "jev": {
            "mode": mode,
            "loopback": mode == "loopback",
            "mock_url_used": bool(dyn_result.get("mock_url_used") or mode == "loopback"),
            "loopback_requests": requests,
        },
        "monte_carlo": {
            "default_enabled": bool(use_monte_carlo) if use_monte_carlo is not None else True,
            "comparison_policies": [WITH_MONTE_CARLO_POLICY, WITHOUT_MONTE_CARLO_POLICY],
        },
        "split": split,
        "fitted_calibrator": dict(dyn_result.get("fitted_calibrator") or {}),
        "train_summary": dyn_result.get("train_summary") or {},
        "policy_aliases": dict(DYN_POLICY_FOR),
        "policies": policies,
        "techniques": techniques,
        "ablation_deltas": deltas,
        "technique_verdicts": verdicts,
    }


def normalize_observations(rows: Iterable[TelemetryObservation | dict[str, Any]]) -> list[TelemetryObservation]:
    """Normalize TelemetryObservation objects or redacted JSON dictionaries."""
    out: list[TelemetryObservation] = []
    for row in rows or []:
        if isinstance(row, TelemetryObservation):
            out.append(row)
        elif isinstance(row, dict):
            out.append(TelemetryObservation.from_dict(row))
        else:
            raise TypeError(f"unsupported_observation_type:{type(row).__name__}")
    return out


def load_trace_jsonl(path: str | Path) -> list[TelemetryObservation]:
    """Load a redacted TelemetryObservation JSONL trace fixture."""
    return load_observations_jsonl(Path(path))


def run_ablation_benchmark(
    observations: Iterable[TelemetryObservation | dict[str, Any]],
    *,
    jev_mode: str = "local_calibrated",
    mock_url: str | None = None,
    holdout_frac: float = 0.30,
    seed: int = 42,
    use_monte_carlo: bool = True,
) -> dict[str, Any]:
    """Run the historical replay ablation benchmark over recorded observations.

    ``jev_mode='loopback'`` is fully local.  When no ``mock_url`` is supplied a
    strict 127.0.0.1 JevOrchMockServer is started only for this benchmark run;
    no remote JEV endpoint is contacted.  Thompson sampling and optional Monte
    Carlo pacing are seeded, so repeated calls over the same trace are stable.
    """
    obs = normalize_observations(observations)
    loopback_requests: int | None = None
    if jev_mode == "loopback" and mock_url is None:
        with JevOrchMockServer() as server:
            dyn_result = _dyn_bench.run_ablation_benchmark(
                obs,
                jev_mode="loopback",
                mock_url=server.url,
                holdout_frac=holdout_frac,
                seed=seed,
                use_monte_carlo=use_monte_carlo,
            )
            loopback_requests = len(server.records)
    else:
        dyn_result = _dyn_bench.run_ablation_benchmark(
            obs,
            jev_mode=jev_mode,
            mock_url=mock_url,
            holdout_frac=holdout_frac,
            seed=seed,
            use_monte_carlo=use_monte_carlo,
        )
    return canonicalize_result(
        dyn_result,
        jev_mode=jev_mode,
        loopback_requests=loopback_requests,
        seed=seed,
        use_monte_carlo=use_monte_carlo,
    )


def run_benchmark(
    observations: Iterable[TelemetryObservation | dict[str, Any]],
    **kwargs: Any,
) -> dict[str, Any]:
    """Backward-friendly alias for :func:`run_ablation_benchmark`."""
    return run_ablation_benchmark(observations, **kwargs)


@dataclass(frozen=True)
class AblationBenchmarkConfig:
    """Reproducible benchmark configuration."""

    jev_mode: str = "local_calibrated"
    mock_url: str | None = None
    holdout_frac: float = 0.30
    seed: int = 42
    use_monte_carlo: bool = True


class AblationBenchmarkEngine:
    """Small reusable engine facade bound to one reproducible configuration."""

    def __init__(self, config: AblationBenchmarkConfig | None = None) -> None:
        self.config = config or AblationBenchmarkConfig()

    def run(self, observations: Iterable[TelemetryObservation | dict[str, Any]]) -> dict[str, Any]:
        return run_ablation_benchmark(
            observations,
            jev_mode=self.config.jev_mode,
            mock_url=self.config.mock_url,
            holdout_frac=self.config.holdout_frac,
            seed=self.config.seed,
            use_monte_carlo=self.config.use_monte_carlo,
        )


def evaluate_trace_file(
    dataset: str | Path,
    *,
    jev_mode: str = "local_calibrated",
    mock_url: str | None = None,
    holdout_frac: float = 0.30,
    seed: int = 42,
    use_monte_carlo: bool = True,
) -> dict[str, Any]:
    """Load a JSONL trace file and evaluate it."""
    return run_ablation_benchmark(
        load_trace_jsonl(dataset),
        jev_mode=jev_mode,
        mock_url=mock_url,
        holdout_frac=holdout_frac,
        seed=seed,
        use_monte_carlo=use_monte_carlo,
    )


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Historical replay ablation benchmark for dynamic JEV party orchestration")
    parser.add_argument("--dataset", default=None, help="Path to redacted TelemetryObservation JSONL; omitted means collect local telemetry")
    parser.add_argument("--out", default=None, help="Optional output JSON path")
    parser.add_argument("--loopback", action="store_true", help="Use a strict 127.0.0.1 JEV loopback server")
    parser.add_argument("--jev-mode", choices=("off", "local_calibrated", "loopback"), default=None)
    parser.add_argument("--holdout-frac", type=float, default=0.30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--no-monte-carlo", action="store_true", help="Make the full dynamic policy use analytic pacing; explicit ablations still compare both")
    args = parser.parse_args(argv)

    observations = load_trace_jsonl(args.dataset) if args.dataset else collect_multi_agent_telemetry()
    mode = args.jev_mode or ("loopback" if args.loopback else "local_calibrated")
    if args.loopback:
        mode = "loopback"
    result = run_ablation_benchmark(
        observations,
        jev_mode=mode,
        holdout_frac=args.holdout_frac,
        seed=args.seed,
        use_monte_carlo=not args.no_monte_carlo,
    )
    if args.out:
        _write_json_atomic(Path(args.out), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
