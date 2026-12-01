#!/usr/bin/env python3
"""ATIF survival-hazard evaluation for dynamic worker swap and escalation.

This module is the stable orchestration-level API for live ATIF telemetry.  The
EV kernel remains the reviewed implementation in ``scripts.orch.dyn.pacing_hazard``;
here we normalize real ATIF export shapes (``total_steps``, ``normalized_cache_pct``
and nested ``metrics`` rows) before invoking that kernel, avoiding a second drift-prone
implementation of the same survival math.
"""
from __future__ import annotations

import math
from typing import Any

from scripts.orch.contracts import SwapHazardDecision
from scripts.orch.dyn.pacing_hazard import evaluate_swap_hazard as _evaluate_swap_hazard_kernel

ATIF_SIGNAL_KEYS: tuple[str, ...] = (
    "steps",
    "cache_hit_pct",
    "tool_repeat_streak",
    "identical_error_loop",
    "duplicate_reads",
    "scope_drift_count",
    "unread_token_burn",
    "idle_seconds",
)

_STATUS_KEYS: tuple[str, ...] = (
    "httpStatus",
    "http_status",
    "statusCode",
    "state",
    "accepted",
    "acceptanceStatus",
    "reason",
    "verdict",
    "error",
    "run_id",
    "idle_seconds",
)


def _finite_float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _pick_number(source: dict[str, Any], metrics: dict[str, Any], names: tuple[str, ...], default: float | None) -> float | None:
    for mapping in (source, metrics):
        for name in names:
            if name not in mapping or mapping[name] is None:
                continue
            val = _finite_float(mapping[name])
            if val is not None:
                return val
    return default


def normalize_atif_signals(telemetry: dict[str, Any] | None = None, **overrides: Any) -> dict[str, Any]:
    """Normalize live ATIF/top-level/metrics telemetry into kernel signal names.

    Unknown or malformed values fall back to neutral values. Explicit keyword
    overrides win over telemetry and are coerced to the same canonical types.
    """
    raw = dict(telemetry) if isinstance(telemetry, dict) else {}
    metrics = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else {}

    err_loop_raw = _pick_number(raw, metrics, ("identical_error_loop", "identical_error_loop_count"), None)
    error_loop_fallback = _truthy(raw.get("error_loop")) or _truthy(metrics.get("error_loop"))
    hot_loop = any(
        _truthy(v)
        for v in (
            raw.get("hot_loop"),
            raw.get("hot_loop_detected"),
            metrics.get("hot_loop"),
            metrics.get("hot_loop_detected"),
        )
    )

    normalized: dict[str, Any] = {
        "steps": int(max(0.0, _pick_number(raw, metrics, ("steps", "total_steps"), 0.0) or 0.0)),
        "cache_hit_pct": float(_pick_number(raw, metrics, ("cache_hit_pct", "normalized_cache_pct", "cached_prompt_pct"), 60.0) or 0.0),
        "tool_repeat_streak": int(max(0.0, _pick_number(raw, metrics, ("tool_repeat_streak", "tool_repeat_count"), 0.0) or 0.0)),
        "identical_error_loop": int(max(0.0, err_loop_raw if err_loop_raw is not None else (2.0 if error_loop_fallback else 0.0))),
        "duplicate_reads": int(max(0.0, _pick_number(raw, metrics, ("duplicate_reads", "duplicate_read_count"), 0.0) or 0.0)),
        "scope_drift_count": int(max(0.0, _pick_number(raw, metrics, ("scope_drift_count", "scope_drifts"), 0.0) or 0.0)),
        "unread_token_burn": int(max(0.0, _pick_number(raw, metrics, ("unread_token_burn", "unread_tokens_burned"), 0.0) or 0.0)),
        "idle_seconds": float(max(0.0, _pick_number(raw, metrics, ("idle_seconds", "idle_sec"), 0.0) or 0.0)),
        "hot_loop": hot_loop,
        "hot_loop_detected": hot_loop,
    }

    for key, value in overrides.items():
        if key not in normalized or value is None:
            continue
        if key in ("hot_loop", "hot_loop_detected"):
            normalized[key] = _truthy(value)
            continue
        num = _finite_float(value)
        if num is None:
            continue
        if key in ("steps", "tool_repeat_streak", "identical_error_loop", "duplicate_reads", "scope_drift_count", "unread_token_burn"):
            normalized[key] = int(max(0.0, num))
        else:
            normalized[key] = float(max(0.0, num)) if key == "idle_seconds" else float(num)
    if "hot_loop" in overrides or "hot_loop_detected" in overrides:
        merged_hot = any(
            _truthy(overrides[key])
            for key in ("hot_loop", "hot_loop_detected")
            if key in overrides and overrides[key] is not None
        )
        normalized["hot_loop"] = merged_hot
        normalized["hot_loop_detected"] = merged_hot
    return normalized


def _merge_status_row(worker: dict[str, Any], status_row: dict[str, Any] | None, telemetry: dict[str, Any]) -> dict[str, Any]:
    merged = dict(status_row) if isinstance(status_row, dict) else {}
    for key in _STATUS_KEYS:
        if merged.get(key) not in (None, ""):
            continue
        for source in (telemetry, worker):
            if source.get(key) not in (None, ""):
                merged[key] = source[key]
                break
    return merged


def evaluate_swap_hazard(
    worker: dict[str, Any] | None = None,
    status_row: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    *,
    signals: dict[str, Any] | None = None,
    remaining_budget_sec: float = 1800.0,
) -> SwapHazardDecision:
    """Compare EV(KEEP), EV(COMPACT_RESPAWN), and EV(HOT_SWAP_SOL).

    Terminal invariants are fail-closed: 401/403/429/rate-limit evidence returns
    ``STOP_NO_RETRY`` and ``DELIVERY_UNKNOWN`` returns ``RECONCILE_DELIVERY`` before
    any EV comparison. On compact-respawn decisions the kernel emits a compressed
    hint containing ``replaces=<run id>``.
    """
    w = dict(worker) if isinstance(worker, dict) else {}
    raw_telemetry = dict(telemetry) if isinstance(telemetry, dict) else {}
    canonical = normalize_atif_signals(raw_telemetry, **(signals or {}))
    merged_telemetry = dict(raw_telemetry)
    merged_telemetry.update(canonical)
    merged_status = _merge_status_row(w, status_row, raw_telemetry)
    return _evaluate_swap_hazard_kernel(w, merged_status, merged_telemetry, remaining_budget_sec=remaining_budget_sec)


def evaluate_atif_signals(
    signals: dict[str, Any],
    *,
    worker: str = "worker",
    run_id: str | None = None,
    state: str = "RUNNING",
    accepted: bool | None = None,
    reason: str = "",
    remaining_budget_sec: float = 1800.0,
) -> SwapHazardDecision:
    """Evaluate a direct signal dictionary without requiring a status-row fixture."""
    w = {"worker": worker, "run_id": run_id}
    s: dict[str, Any] = {"run_id": run_id, "state": state, "reason": reason}
    if accepted is not None:
        s["accepted"] = accepted
    return evaluate_swap_hazard(w, s, signals, remaining_budget_sec=remaining_budget_sec)


__all__ = ["ATIF_SIGNAL_KEYS", "evaluate_atif_signals", "evaluate_swap_hazard", "normalize_atif_signals"]
