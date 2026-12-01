#!/usr/bin/env python3
"""Execution pacing comparison (wave/stagger/sequential) and worker swap hazard evaluation.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe.
Strict invariants: 401/403/429/RATE_LIMITED -> STOP_NO_RETRY,
DELIVERY_UNKNOWN -> RECONCILE_DELIVERY, unconfirmed DONE -> VERIFY_FIRST.
"""
from __future__ import annotations

import math
import random
import re
from typing import Any

from scripts.orch.contracts import SwapHazardDecision, TaskDescriptor, clamp

_RATE_AUTH_RE = re.compile(r"(?:^|[^0-9])(401|403|429)(?:$|[^0-9])|rate_?limit|unauthorized|forbidden|quota", re.I)


def _task_duration_sec(task: TaskDescriptor) -> float:
    base = 240.0 if str(task.access).startswith("read") else 480.0
    diff = {"low": 0.65, "medium": 1.0, "high": 1.45}.get(task.difficulty, 1.0)
    path_scale = 1.0 + 0.12 * max(0, len(task.allowed_paths) - 1)
    return base * diff * path_scale


def _batch_topology(tasks: list[TaskDescriptor]) -> tuple[float, bool]:
    n = len(tasks)
    if n <= 1:
        return 0.0, False
    has_deps = any(bool(t.depends_on) for t in tasks)
    path_sets = [{p.lower().replace("\\", "/") for p in t.allowed_paths if p} for t in tasks]
    overlaps = 0
    total_pairs = n * (n - 1) // 2
    for i in range(n):
        for j in range(i + 1, n):
            if path_sets[i] and path_sets[j] and (path_sets[i] & path_sets[j]):
                overlaps += 1
    return overlaps / max(1, total_pairs), has_deps


def _mode_parameters(
    mode: str,
    n: int,
    ram_slots: int,
    p_rl: float,
    cooldown_hits: int,
    queue_depth: int,
) -> tuple[int, float, float]:
    if mode == "PARALLEL_WAVE":
        batch = max(1, n)
        stagger = 0.0
        cliff = 1.0 - (1.0 - p_rl) ** max(1.0, batch / 3.0)
        return batch, stagger, cliff
    if mode == "STAGGERED_BATCH":
        throttle = 1.0 - 0.50 * clamp(p_rl, 0.0, 0.9)
        cap = max(1, n // 2) if n >= 2 else 1
        batch = max(1, min(cap, max(1, min(ram_slots, int(round(ram_slots * throttle))))))
        stagger = round(15.0 + 45.0 * p_rl + 10.0 * min(6, cooldown_hits) + 5.0 * min(10, queue_depth), 1)
        relief = 1.0 - math.exp(-stagger / 60.0)
        p_eff = p_rl * (1.0 - 0.65 * relief)
        cliff = 1.0 - (1.0 - p_eff) ** max(1.0, batch / 3.0)
        return batch, stagger, cliff
    batch = 1
    stagger = 0.0
    cliff = clamp(p_rl * 0.25, 0.0, 0.95)
    return batch, stagger, cliff


def _score_mode_analytic(
    mode: str,
    durations: list[float],
    ram_slots: int,
    overlap_ratio: float,
    has_deps: bool,
    p_rl: float,
    cooldown_hits: int,
    queue_depth: int,
) -> tuple[float, int, float, float]:
    n = len(durations)
    batch, stagger, cliff = _mode_parameters(mode, n, ram_slots, p_rl, cooldown_hits, queue_depth)
    eff_parallel = max(1, min(batch, ram_slots))
    waves = math.ceil(n / eff_parallel)
    avg_dur = sum(durations) / max(1, n)
    if mode == "SEQUENTIAL_CHAIN":
        makespan = sum(durations)
        ram_overflow = 0.0
        conflict_pen = 0.0
    elif mode == "PARALLEL_WAVE":
        makespan = max(durations) * max(1, math.ceil(n / ram_slots))
        ram_overflow = max(0, n - ram_slots) * 18.0
        conflict_pen = (overlap_ratio * 220.0) + (180.0 if has_deps else 0.0)
    else:
        makespan = avg_dur * waves + max(0, waves - 1) * stagger
        ram_overflow = max(0, batch - ram_slots) * 12.0
        conflict_pen = (overlap_ratio * 95.0) + (120.0 if has_deps else 0.0)
    cliff_delay = cliff * (750.0 + 90.0 * max(0, cooldown_hits))
    time_cost = (makespan + cliff_delay) / 25.0
    score = 1000.0 - time_cost - ram_overflow - conflict_pen - (cliff * 280.0)
    return round(score, 3), batch, stagger, round(cliff, 4)


def _simulate_mode_mc(
    mode: str,
    durations: list[float],
    ram_slots: int,
    overlap_ratio: float,
    batch: int,
    stagger: float,
    cliff: float,
    trials: int,
    rng: random.Random,
) -> dict[str, float]:
    samples: list[float] = []
    cliff_hits = 0
    sigma = 0.35
    mu_shift = -0.5 * (sigma ** 2)
    eff_par = 1 if mode == "SEQUENTIAL_CHAIN" else max(1, min(batch, ram_slots))
    waves = math.ceil(len(durations) / eff_par)
    for _ in range(max(1, trials)):
        drawn = [d * rng.lognormvariate(mu_shift, sigma) for d in durations]
        if mode == "SEQUENTIAL_CHAIN":
            t_sec = sum(drawn)
        else:
            wave_max = max(drawn) if mode == "PARALLEL_WAVE" else (sum(drawn) / len(drawn)) * waves
            t_sec = wave_max + max(0, waves - 1) * stagger
            if mode == "PARALLEL_WAVE" and len(durations) > ram_slots:
                t_sec *= math.ceil(len(durations) / ram_slots)
        if rng.random() < cliff:
            cliff_hits += 1
            t_sec += rng.lognormvariate(math.log(600.0), 0.4)
        if mode != "SEQUENTIAL_CHAIN" and rng.random() < overlap_ratio:
            t_sec += 180.0
        samples.append(t_sec)
    samples.sort()
    p50 = samples[int(0.50 * (len(samples) - 1))]
    p90 = samples[int(0.90 * (len(samples) - 1))]
    return {
        "p50_sec": round(p50, 2),
        "p90_sec": round(p90, 2),
        "mean_sec": round(sum(samples) / len(samples), 2),
        "cliff_rate": round(cliff_hits / max(1, trials), 4),
    }


def _empty_pacing_result(free_ram_gb: float) -> dict[str, Any]:
    return {
        "recommended_mode": "SEQUENTIAL_CHAIN",
        "mode_scores": {"PARALLEL_WAVE": 0.0, "STAGGERED_BATCH": 0.0, "SEQUENTIAL_CHAIN": 1.0},
        "recommended_batch_size": 1,
        "recommended_stagger_sec": 0.0,
        "mc_quantiles": {},
        "ram_slots": max(1, int(max(0.0, free_ram_gb) // 4.0)),
        "overlap_ratio": 0.0,
    }


def compare_execution_modes(
    tasks: list[TaskDescriptor],
    *,
    free_ram_gb: float = 16.0,
    queue_depth: int = 0,
    cooldown_hits_lookback: int = 0,
    burst_rate_limit_prob: float = 0.25,
    use_monte_carlo: bool = False,
    mc_trials: int = 200,
    seed: int = 42,
) -> dict[str, Any]:
    """Compare PARALLEL_WAVE vs STAGGERED_BATCH vs SEQUENTIAL_CHAIN pacing modes."""
    if not tasks:
        return _empty_pacing_result(free_ram_gb)
    ram_slots = max(1, int(max(0.0, float(free_ram_gb)) // 4.0))
    overlap_ratio, has_deps = _batch_topology(tasks)
    durations = [_task_duration_sec(t) for t in tasks]
    p_rl = clamp(float(burst_rate_limit_prob) + 0.08 * max(0, int(cooldown_hits_lookback)) + 0.02 * max(0, int(queue_depth)), 0.0, 0.95)
    modes = ("PARALLEL_WAVE", "STAGGERED_BATCH", "SEQUENTIAL_CHAIN")
    meta = {
        m: _score_mode_analytic(m, durations, ram_slots, overlap_ratio, has_deps, p_rl, cooldown_hits_lookback, queue_depth)
        for m in modes
    }
    scores = {m: meta[m][0] for m in modes}
    mc_quantiles: dict[str, dict[str, float]] = {}
    if use_monte_carlo:
        rng = random.Random(seed)
        mc_quantiles = {
            m: _simulate_mode_mc(m, durations, ram_slots, overlap_ratio, meta[m][1], meta[m][2], meta[m][3], mc_trials, rng)
            for m in modes
        }
    rec = max(("STAGGERED_BATCH", "PARALLEL_WAVE", "SEQUENTIAL_CHAIN"), key=lambda m: scores[m])
    return {
        "recommended_mode": rec, "mode_scores": scores,
        "recommended_batch_size": meta[rec][1], "recommended_stagger_sec": meta[rec][2],
        "mc_quantiles": mc_quantiles, "ram_slots": ram_slots, "overlap_ratio": round(overlap_ratio, 4),
    }


def _extract_worker_context(
    worker: dict[str, Any],
    status_row: dict[str, Any] | None,
    telemetry: dict[str, Any] | None,
) -> dict[str, Any]:
    s = status_row if isinstance(status_row, dict) else {}
    t = telemetry if isinstance(telemetry, dict) else {}
    metrics = t.get("metrics") if isinstance(t.get("metrics"), dict) else {}
    wid = str(worker.get("worker") or worker.get("title") or "")
    raw_run = worker.get("run_id") or s.get("run_id")
    run_id = str(raw_run) if raw_run else None
    state = str(s.get("state") or worker.get("state") or "UNKNOWN").upper()
    accepted = s.get("accepted") if "accepted" in s else worker.get("accepted")
    acc_status = str(s.get("acceptanceStatus") or worker.get("acceptanceStatus") or "").upper()
    reason = str(s.get("reason") or worker.get("reason") or s.get("verdict") or s.get("error") or t.get("error") or "")
    http_code = s.get("httpStatus") or s.get("http_status") or s.get("statusCode") or worker.get("httpStatus") or t.get("http_status")
    return {
        "wid": wid, "run_id": run_id, "state": state, "accepted": accepted,
        "acc_status": acc_status, "reason": reason, "http_code": http_code,
        "s": s, "t": t, "metrics": metrics,
    }


def _collect_telemetry_signals(ctx: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    s, t, m = ctx["s"], ctx["t"], ctx["metrics"]
    def _num(key: str, default: float, *, check_s: bool = False) -> float:
        raw = s[key] if (check_s and key in s and s[key] is not None) else (
            t[key] if (key in t and t[key] is not None) else (m[key] if (key in m and m[key] is not None) else None)
        )
        if raw is None or isinstance(raw, bool):
            return default
        try:
            val = float(raw)
        except (TypeError, ValueError, OverflowError):
            return default
        return val if math.isfinite(val) else default

    vals = {
        "steps": max(0, min(1_000_000, int(_num("steps", 0)))),
        "cache_hit_pct": clamp(_num("cache_hit_pct", 60.0), 0.0, 100.0),
        "tool_repeat_streak": max(0, min(10_000, int(_num("tool_repeat_streak", 0)))),
        "identical_error_loop": max(0, min(10_000, int(_num("identical_error_loop", 2 if t.get("error_loop") else 0)))),
        "duplicate_reads": max(0, min(10_000, int(_num("duplicate_reads", 0)))),
        "scope_drift_count": max(0, min(10_000, int(_num("scope_drift_count", 0)))),
        "unread_token_burn": max(0, min(100_000_000, int(_num("unread_token_burn", 0)))),
        "idle_seconds": max(0.0, _num("idle_seconds", 0.0, check_s=True)),
        "hot_loop": bool(t.get("hot_loop") or t.get("hot_loop_detected")),
    }
    sigs: list[str] = []
    if vals["steps"] >= 70:
        sigs.append("high_steps")
    if vals["cache_hit_pct"] < 35.0:
        sigs.append("low_cache_hit")
    if vals["tool_repeat_streak"] >= 4:
        sigs.append("tool_repeat_streak")
    if vals["identical_error_loop"] >= 2:
        sigs.append("identical_error_loop")
    if vals["duplicate_reads"] >= 5:
        sigs.append("duplicate_reads")
    if vals["scope_drift_count"] >= 1:
        sigs.append("scope_drift")
    if vals["unread_token_burn"] >= 150_000:
        sigs.append("unread_token_burn")
    if vals["idle_seconds"] >= 300.0:
        sigs.append("idle_stall")
    if vals["hot_loop"]:
        sigs.append("hot_loop_detected")
    return vals, sigs


def _check_terminal_invariants(ctx: dict[str, Any]) -> SwapHazardDecision | None:
    wid, run_id, state = ctx["wid"], ctx["run_id"], ctx["state"]
    reason, http_code = ctx["reason"], ctx["http_code"]
    if str(http_code) in ("401", "403", "429") or state in ("RATE_LIMITED", "AUTH_FAILED", "QUOTA_EXCEEDED") or _RATE_AUTH_RE.search(reason):
        return SwapHazardDecision(
            worker=wid, run_id=run_id, survival_prob=0.0, continue_ev=-100.0, reset_ev=-100.0, sol_escalate_ev=-50.0,
            action="STOP_NO_RETRY", signals=["no_retry_401_403_429_or_rate_limit"],
            reason=reason or f"http_{http_code or state}",
        )
    if state == "DELIVERY_UNKNOWN":
        return SwapHazardDecision(
            worker=wid, run_id=run_id, survival_prob=0.5, continue_ev=0.0, reset_ev=-50.0, sol_escalate_ev=-50.0,
            action="RECONCILE_DELIVERY", signals=["exact_id_receipt_required"],
            reason=reason or "delivery_unknown_reconcile_first",
        )
    if state == "DONE":
        if ctx["accepted"] is True:
            return SwapHazardDecision(
                worker=wid, run_id=run_id, survival_prob=1.0, continue_ev=100.0, reset_ev=-20.0, sol_escalate_ev=-30.0,
                action="KEEP_ACCEPTED", signals=[], reason="verified_done",
            )
        if not ctx["accepted"] and ctx["acc_status"] in ("", "UNKNOWN", "UNVERIFIED", "NONE"):
            return SwapHazardDecision(
                worker=wid, run_id=run_id, survival_prob=0.9, continue_ev=80.0, reset_ev=-20.0, sol_escalate_ev=-25.0,
                action="VERIFY_FIRST", signals=["terminal_done_unconfirmed"],
                reason=reason or "verify_unconfirmed_done_before_respawn",
            )
    return None


def _compute_hazard_score(vals: dict[str, Any], state: str) -> float:
    return (
        max(0.0, (vals["steps"] - 45) / 25.0) * 0.7
        + max(0.0, (45.0 - vals["cache_hit_pct"]) / 20.0) * 0.6
        + max(0.0, vals["tool_repeat_streak"] - 2) * 0.45
        + vals["identical_error_loop"] * 0.85
        + max(0.0, vals["duplicate_reads"] - 2) * 0.22
        + vals["scope_drift_count"] * 0.90
        + (vals["unread_token_burn"] / 200_000.0) * 0.45
        + max(0.0, (vals["idle_seconds"] - 180.0) / 180.0) * 0.65
        + (1.2 if vals["hot_loop"] else 0.0)
        + (2.0 if state in ("FAILED", "BLOCKED", "TIMED_OUT", "STALLED") else 0.0)
    )


def evaluate_swap_hazard(
    worker: dict[str, Any],
    status_row: dict[str, Any] | None,
    telemetry: dict[str, Any] | None = None,
    *,
    remaining_budget_sec: float = 1800.0,
) -> SwapHazardDecision:
    """Evaluate worker survival hazard and KEEP vs COMPACT_RESPAWN vs HOT_SWAP_SOL."""
    ctx = _extract_worker_context(worker, status_row, telemetry)
    invariant = _check_terminal_invariants(ctx)
    if invariant is not None:
        return invariant

    wid, run_id, state, reason = ctx["wid"], ctx["run_id"], ctx["state"], ctx["reason"]
    vals, sigs = _collect_telemetry_signals(ctx)
    surv = clamp(math.exp(-0.55 * _compute_hazard_score(vals, state)), 0.01, 0.99)
    v = 100.0 * clamp(float(remaining_budget_sec) / 1800.0, 0.25, 1.5)
    keep_ev = v * surv * (0.90 if not sigs else 0.78) - (12.0 * (1.0 - surv) + 0.02 * vals["steps"] + vals["idle_seconds"] / 40.0 + vals["scope_drift_count"] * 10.0)

    p_fresh = clamp(0.76 - 0.08 * vals["scope_drift_count"] - 0.06 * max(0, vals["identical_error_loop"] - 1), 0.25, 0.85)
    reset_ev = (v * p_fresh * clamp(float(remaining_budget_sec) / 900.0, 0.20, 1.0)) - 18.0
    p_sol = clamp(0.88 - 0.03 * max(0, vals["scope_drift_count"] - 1), 0.55, 0.95)
    sol_cost = 34.0 if (vals["scope_drift_count"] == 0 and vals["identical_error_loop"] < 2) else 15.0
    sol_ev = (v * p_sol * clamp(float(remaining_budget_sec) / 600.0, 0.30, 1.0)) - sol_cost

    if keep_ev >= reset_ev and keep_ev >= sol_ev:
        action = "KEEP"
    elif sol_ev > reset_ev:
        action = "HOT_SWAP_SOL"
    else:
        action = "COMPACT_RESPAWN"
    hint = f"replaces={run_id or wid}; signals={','.join(sigs[:4]) or 'none'}; scope_only"[:1100] if action == "COMPACT_RESPAWN" else ""
    return SwapHazardDecision(
        worker=wid, run_id=run_id, survival_prob=round(surv, 4),
        continue_ev=round(keep_ev, 3), reset_ev=round(reset_ev, 3), sol_escalate_ev=round(sol_ev, 3),
        action=action, signals=sigs, reason=reason or (",".join(sigs) if sigs else "healthy"),
        compressed_context_hint=hint,
    )
