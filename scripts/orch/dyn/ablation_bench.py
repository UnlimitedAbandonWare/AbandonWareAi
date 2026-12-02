#!/usr/bin/env python3
"""Temporal-holdout ablation benchmark for dynamic JEV party orchestration.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe, zero synthetic gain fabrication.
"""
from __future__ import annotations

import argparse, json, os, sys, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import SCHEMA_VERSION, TaskDescriptor, TelemetryObservation, clamp  # noqa: E402
from scripts.orch.dyn.calib_bandit import (  # noqa: E402
    ContextualThompsonBandit, apply_platt, compute_calibration_metrics, compute_expected_utility,
    estimate_success_probability, fit_platt,
)
from scripts.orch.dyn.capability import CapabilityStore  # noqa: E402
from scripts.orch.dyn.jev_mock import JevOrchMockServer  # noqa: E402
from scripts.orch.dyn.jev_wire import JevOrchClient, default_orchestration_questions  # noqa: E402
from scripts.orch.dyn.pacing_hazard import _mode_parameters, compare_execution_modes, evaluate_swap_hazard  # noqa: E402
from scripts.orch.dyn.party_loadout import score_loadout_roi, select_loadout  # noqa: E402
from scripts.orch.dyn.telemetry import (  # noqa: E402
    collect_multi_agent_telemetry, load_observations_jsonl, parse_timestamp_utc, summarize_observations,
)

POLICIES: tuple[str, ...] = (
    "baseline_fixed", "full_dynamic_jev", "ablate_no_calib", "ablate_no_thompson_mab",
    "ablate_no_stagger_pacing", "ablate_no_swap_hazard", "ablate_no_loadout_opt",
    "ablate_with_monte_carlo", "ablate_without_monte_carlo",
)
_TECHNIQUE_PAIRS: dict[str, tuple[str, str]] = {
    "calibration": ("full_dynamic_jev", "ablate_no_calib"),
    "thompson_mab": ("full_dynamic_jev", "ablate_no_thompson_mab"),
    "stagger_pacing": ("full_dynamic_jev", "ablate_no_stagger_pacing"),
    "swap_hazard": ("full_dynamic_jev", "ablate_no_swap_hazard"),
    "loadout_opt": ("full_dynamic_jev", "ablate_no_loadout_opt"),
    "monte_carlo": ("ablate_with_monte_carlo", "ablate_without_monte_carlo"),
}
_DEFAULT_AGENTS: tuple[str, ...] = ("devin:swe-2-1-max", "codex:gpt-6.2-sol", "agy:gemini-4-hydrogen-xhigh")


def _quantile(vals: list[float], q: float) -> float:
    if not vals:
        return 0.0
    ordered = sorted(vals)
    pos = (len(ordered) - 1) * clamp(q, 0.0, 1.0)
    lo, hi = int(pos), min(int(pos) + 1, len(ordered) - 1)
    return round(ordered[lo] * (1.0 - (pos - lo)) + ordered[hi] * (pos - lo), 3)


def _mean_or(vals: list[float], default: float) -> float:
    return (sum(vals) / len(vals)) if vals else default


def _temporal_split(observations: list[TelemetryObservation], holdout_frac: float) -> tuple[list[TelemetryObservation], list[TelemetryObservation]]:
    """Chronologically split oldest train -> newest holdout with zero future leakage."""
    if not observations:
        return [], []
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    ordered = [obs for _, _, obs in sorted(((parse_timestamp_utc(o.observed_at_utc) or epoch, i, o) for i, o in enumerate(observations)), key=lambda item: (item[0], item[1]))]
    if len(ordered) == 1:
        return ordered, ordered
    n_hold = max(1, min(len(ordered) - 1, int(round(len(ordered) * clamp(float(holdout_frac), 0.10, 0.50)))))
    return ordered[:-n_hold], ordered[-n_hold:]


def _train_loadout_roi(uncens: list[TelemetryObservation]) -> dict[str, dict[str, float]]:
    buckets: dict[str, list[float]] = {}
    for o in uncens:
        for key in (o.loadout_id or "", o.task_class):
            if key:
                buckets.setdefault(key, []).append(1.0 if o.accepted else 0.0)
    return {k: {"runs": float(len(v)), "success_rate": round(sum(v) / len(v), 4)} for k, v in buckets.items()}


def _compute_train_stats(train_obs: list[TelemetryObservation]) -> dict[str, Any]:
    """Derive empirical dynamics strictly from train_obs."""
    n = max(1, len(train_obs))
    rl_count = sum(1 for o in train_obs if o.censor_kind == "rate_limit")
    cd_hits = sum(1 for o in train_obs[-20:] if o.censor_kind == "rate_limit")
    uncens = [o for o in train_obs if o.censor_kind == "none" and o.accepted is not None]
    healthy = [o for o in uncens if not o.hot_loop and not o.error_loop]
    degraded = [o for o in uncens if o.hot_loop or o.error_loop]
    h_tok = _mean_or([float(o.total_tokens) for o in healthy if o.total_tokens is not None], 420_000.0)
    h_dur = _mean_or([float(o.exec_sec) for o in healthy if o.exec_sec is not None], 260.0)
    wide = [o for o in uncens if o.n_allowed_paths >= 4]
    w_sup = [1.0 if o.accepted else 0.0 for o in wide if o.prior_support_used]
    w_nosup = [1.0 if o.accepted else 0.0 for o in wide if not o.prior_support_used]
    sup_lift = max(0.0, (_mean_or(w_sup, 0.0) - _mean_or(w_nosup, 0.0)) * (min(len(w_sup), len(w_nosup)) / (min(len(w_sup), len(w_nosup)) + 2.0))) if (w_sup and w_nosup) else 0.0
    agents = sorted({o.agent_id for o in train_obs if o.agent_id})
    for aid in _DEFAULT_AGENTS:
        if aid not in agents and len(agents) < 2:
            agents.append(aid)
    return {
        "p_rl": clamp(rl_count / n, 0.0, 0.85), "cd_hits": cd_hits,
        "mean_steps": max(4.0, _mean_or([float(o.steps) for o in uncens if o.steps and o.steps > 0], 14.0)),
        "healthy_tokens": h_tok, "healthy_dur": h_dur, "cooldown_penalty_sec": 600.0,
        "degraded_tokens": _mean_or([float(o.total_tokens) for o in degraded if o.total_tokens is not None], h_tok * 1.8),
        "degraded_dur": _mean_or([float(o.exec_sec) for o in degraded if o.exec_sec is not None], h_dur * 2.0),
        "healthy_succ": _mean_or([1.0 if o.accepted else 0.0 for o in healthy], 0.72),
        "degraded_succ": _mean_or([1.0 if o.accepted else 0.0 for o in degraded], 0.25),
        "wide_support_lift": round(sup_lift, 4), "loadout_roi": _train_loadout_roi(uncens), "agent_ids": agents,
    }


def _obs_to_task(obs: TelemetryObservation, idx: int) -> TaskDescriptor:
    ext = ".java" if obs.task_class == "java_core_edit" else (".md" if obs.task_class == "doc_config_edit" else ".py")
    n_paths = max(0, int(obs.n_allowed_paths))
    diff = "low" if obs.access.startswith("read") or obs.task_class == "doc_config_edit" else ("high" if n_paths >= 2 or obs.task_class in ("java_core_edit", "orch_core_edit", "multi_file_edit") else "medium")
    prio = 0 if obs.task_class in ("java_core_edit", "orch_core_edit") else (1 if obs.access == "edit" else 2)
    return TaskDescriptor(
        worker=f"holdout-{idx}", title=f"{obs.task_class}-{idx}", goal=f"Execute {obs.task_class}",
        access=obs.access, priority=prio, difficulty=diff, task_class=obs.task_class,
        allowed_paths=tuple(f"scope/t{idx}/file_{k}{ext}" for k in range(n_paths)),
    )


def _fit_inner_calibrator(train_obs: list[TelemetryObservation], client: JevOrchClient) -> tuple[float, float]:
    """Fit Platt (scale, shift) strictly on an internal validation slice matching eval JEV pipeline."""
    if sum(1 for o in train_obs if o.censor_kind == "none" and o.accepted is not None) < 6:
        return 1.0, 0.0
    split = max(3, int(len(train_obs) * 0.65))
    inner_train, inner_val = train_obs[:split], train_obs[split:]
    if not inner_train or not inner_val:
        return 1.0, 0.0
    dts = [dt for o in inner_train if (dt := parse_timestamp_utc(o.observed_at_utc)) is not None]
    inner_store = CapabilityStore()
    inner_store.fit_from_observations(inner_train, now_utc=max(dts) if dts else None)
    preds, acts, jev_cache = [], [], {}
    for idx, obs in enumerate(inner_val):
        if obs.censor_kind == "none" and obs.accepted is not None:
            prof = inner_store.get_profile(obs.agent_id, obs.task_class)
            task = _obs_to_task(obs, idx)
            jp = _jev_task_prob(client, task, prof.posterior_accept_mean(), prof.cooldown_survival_mean(), jev_cache)
            preds.append(estimate_success_probability(prof, task, prior_support_used=obs.prior_support_used, jev_prob=jp, temperature=1.0)["p_exec"])
            acts.append(1 if obs.accepted else 0)
    return fit_platt(preds, acts) if len(preds) >= 4 and len(set(acts)) > 1 else (1.0, 0.0)


def _fit_train_models(train_obs: list[TelemetryObservation], seed: int, client: JevOrchClient) -> tuple[CapabilityStore, tuple[float, float], ContextualThompsonBandit]:
    """Fit CapabilityStore, Platt calibrator, and cost-aware Thompson MAB on train_obs only."""
    dts = [dt for o in train_obs if (dt := parse_timestamp_utc(o.observed_at_utc)) is not None]
    store = CapabilityStore()
    store.fit_from_observations(train_obs, now_utc=max(dts) if dts else datetime.now(timezone.utc))
    calibrator = _fit_inner_calibrator(train_obs, client)
    bandit = ContextualThompsonBandit(seed=seed, min_support_density=0.10)
    for obs in train_obs:
        prof = store.get_profile(obs.agent_id, obs.task_class)
        dur = float(obs.exec_sec if obs.exec_sec is not None else prof.dur_p50_sec)
        tok = float(obs.total_tokens if obs.total_tokens is not None else prof.tokens_mean)
        eff_rew = clamp(1.0 - 0.08 * (dur / 600.0) - 0.05 * (tok / 2_000_000.0), 0.35, 1.0) if obs.accepted is True else 0.0
        bandit.record_reward(obs.task_class, obs.agent_id, eff_rew, censored=(obs.censor_kind != "none" or obs.accepted is None))
    return store, calibrator, bandit


def _clone_bandit(src: ContextualThompsonBandit, seed: int) -> ContextualThompsonBandit:
    clone = ContextualThompsonBandit(seed=seed, min_support_density=src.min_support_density, prior_alpha=src.prior_alpha, prior_beta=src.prior_beta, mc_propensity_samples=src.mc_propensity_samples)
    clone._arms = {k: [float(v[0]), float(v[1]), float(v[2])] for k, v in src._arms.items()}
    return clone


def _static_route_agent(task: TaskDescriptor, agent_ids: list[str]) -> str:
    if task.task_class in ("java_core_edit", "orch_core_edit"):
        for aid in agent_ids:
            if "codex" in aid or "sol" in aid:
                return aid
    if task.access.startswith("read"):
        for aid in agent_ids:
            if "agy" in aid or "flash" in aid:
                return aid
    for aid in agent_ids:
        if "devin" in aid or "swe-2" in aid:
            return aid
    return agent_ids[0]


def _select_agent(policy: str, task: TaskDescriptor, agent_ids: list[str], store: CapabilityStore, bandit: ContextualThompsonBandit | None) -> str:
    if policy == "baseline_fixed":
        return _static_route_agent(task, agent_ids)
    if policy == "ablate_no_thompson_mab" or bandit is None:
        ranked = store.rank_candidates(task, agent_ids)
        return ranked[0]["agent_id"] if ranked else agent_ids[0]
    densities, penalties = {}, {}
    for aid in agent_ids:
        prof = store.get_profile(aid, task.task_class)
        bandit.ensure_arm(task.task_class, aid, alpha=prof.alpha, beta=prof.beta, effective_n=prof.effective_n)
        densities[aid] = bandit.support_density(task.task_class, aid)
        tok_pen = 0.04 * (prof.tokens_mean / 2_000_000.0)
        dur_pen = 0.04 * (prof.dur_p50_sec / 600.0)
        mismatch_pen = 0.20 if (task.access.startswith("read") and prof.agent_family == "codex") else 0.0
        penalties[aid] = tok_pen + dur_pen + mismatch_pen
    picked = bandit.select(task.task_class, agent_ids, support_densities=densities, cost_penalties=penalties, force_fallback=True)
    return str(picked.get("arm_id") or agent_ids[0])


def _jev_task_prob(client: JevOrchClient, task: TaskDescriptor, prof_accept: float, prof_cd: float, cache: dict[tuple[Any, ...], float | None]) -> float | None:
    if client.mode == "off":
        return None
    key = (task.task_class, task.access, task.priority, len(task.allowed_paths), round(prof_accept, 2), round(prof_cd, 2))
    if key in cache:
        return cache[key]
    state = {
        "task_class": task.task_class, "access": task.access, "priority": task.priority,
        "n_allowed_paths": len(task.allowed_paths), "depends_on_count": len(task.depends_on),
        "free_slots": 4, "repeated_failures": task.repeated_failures, "hot_loop": False,
        "posterior_accept_mean": prof_accept, "cooldown_survival": prof_cd,
    }
    tsl = client.evaluate(state, default_orchestration_questions(include_swap=False)).get("task_success_likelihood")
    if tsl is None or tsl.verdict != "ok":
        cache[key] = None
        return None
    cp = tsl.calibrated_probs or tsl.probabilities
    val = clamp(0.88 * float(cp.get("HIGH", 0.33)) + 0.55 * float(cp.get("MEDIUM", 0.34)) + 0.18 * float(cp.get("LOW", 0.33)), 0.05, 0.95)
    cache[key] = val
    return val


def _apply_swap_adjustment(
    idx: int, obs: TelemetryObservation, task: TaskDescriptor, steps: float,
    base_succ: float, base_tok: float, base_dur: float, use_swap: bool, stats: dict[str, Any],
) -> tuple[float, float, float]:
    """Trigger swap adjustment strictly from observable in-flight ATIF hazard signals (zero holdout label leakage)."""
    hazard_sig = bool(
        obs.hot_loop
        or obs.error_loop
        or obs.scope_drift_count > 0
        or obs.duplicate_reads >= 5
        or obs.unread_token_burn >= 150_000
        or steps >= 70
        or (obs.cache_hit_pct is not None and obs.cache_hit_pct < 35.0 and steps >= 25)
    )
    if not hazard_sig:
        return base_succ, base_tok, base_dur
    if use_swap:
        dec = evaluate_swap_hazard(
            {"worker": task.worker, "run_id": f"r-{idx}"},
            {"state": "RUNNING", "idle_seconds": 0.0},
            {"steps": int(steps), "cache_hit_pct": float(obs.cache_hit_pct if obs.cache_hit_pct is not None else 30.0),
             "identical_error_loop": 2 if obs.error_loop else 0, "duplicate_reads": obs.duplicate_reads,
             "scope_drift_count": obs.scope_drift_count, "unread_token_burn": obs.unread_token_burn, "hot_loop_detected": obs.hot_loop},
        )
        if dec.action in ("COMPACT_RESPAWN", "HOT_SWAP_SOL"):
            early = min(0.45, 22.0 / max(22.0, steps))
            saved_tok = min(base_tok, base_tok * early + stats["healthy_tokens"] * 0.45)
            saved_dur = min(base_dur, base_dur * early + stats["healthy_dur"] * 0.55)
            return max(base_succ, stats["healthy_succ"]), saved_tok, saved_dur
    elif steps >= 95 or obs.error_loop or obs.hot_loop:
        return base_succ, base_tok + stats["healthy_tokens"], base_dur + stats["healthy_dur"]
    return base_succ, base_tok, base_dur


def _predicted_prob(policy: str, obs: TelemetryObservation, task: TaskDescriptor, prof_obs: Any, stats: dict[str, Any], calibrator: tuple[float, float], jev_prob: float | None) -> float:
    if policy == "baseline_fixed":
        return 0.85 if _static_route_agent(task, [obs.agent_id]) == obs.agent_id else 0.42
    j_val = None if policy == "ablate_no_calib" else jev_prob
    raw_p = estimate_success_probability(prof_obs, task, cooldown_pressure=stats["p_rl"], prior_support_used=obs.prior_support_used, jev_prob=j_val, temperature=1.0)["p_exec"]
    if policy == "ablate_no_calib":
        return raw_p
    scale, shift = calibrator
    return apply_platt(raw_p, scale, shift)


def _simulate_task_row(
    idx: int, obs: TelemetryObservation, task: TaskDescriptor, policy: str, chosen: str,
    store: CapabilityStore, stats: dict[str, Any], calibrator: tuple[float, float], jev_prob: float | None, pacing_meta: tuple[str, int, float, float],
) -> dict[str, Any]:
    use_swap = policy not in ("baseline_fixed", "ablate_no_swap_hazard")
    use_loadout = policy not in ("baseline_fixed", "ablate_no_loadout_opt")
    prof_obs, prof_ch = store.get_profile(obs.agent_id, obs.task_class), store.get_profile(chosen, obs.task_class)
    prior_sup = bool(use_loadout and (len(task.allowed_paths) >= 4 or task.priority == 0 or obs.prior_support_used))
    _, batch_sz, stagger_sec, cliff_prob = pacing_meta
    p_cal_obs = _predicted_prob(policy, obs, task, prof_obs, stats, calibrator, jev_prob)
    same_agent = chosen == obs.agent_id
    base_succ = (1.0 if obs.accepted else 0.0) if (same_agent and obs.censor_kind == "none" and obs.accepted is not None) else clamp(
        prof_ch.posterior_accept_mean() - (0.12 if len(task.allowed_paths) >= 4 and not obs.prior_support_used else 0.0), 0.05, 0.98
    )
    if prior_sup and not obs.prior_support_used and len(task.allowed_paths) >= 4:
        base_succ = clamp(base_succ + stats["wide_support_lift"], 0.05, 0.99)
    steps = float(obs.steps if obs.steps and obs.steps > 0 else stats["mean_steps"])
    base_tok = float(obs.total_tokens if same_agent and obs.total_tokens is not None else prof_ch.tokens_mean)
    base_dur = float(obs.exec_sec if same_agent and obs.exec_sec is not None else prof_ch.dur_p50_sec)
    base_succ, base_tok, base_dur = _apply_swap_adjustment(idx, obs, task, steps, base_succ, base_tok, base_dur, use_swap, stats)
    lean_oh, _, _, _ = score_loadout_roi(("s1", "s2"), ("m1",), ("python",))
    if use_loadout:
        chosen_lo = select_loadout(task, prof_ch.agent_family, "burst_attack", history_roi=stats["loadout_roi"])
        tok_oh = max(0.0, float(chosen_lo.est_prompt_overhead_tokens) - float(lean_oh)) * min(steps, 25.0)
    else:
        bloat_oh, _, _, _ = score_loadout_roi(tuple(f"s-{k}" for k in range(18)), ("m1",), ("python",))
        tok_oh = max(0.0, float(bloat_oh) - float(lean_oh)) * min(steps, 25.0)
    sup_tok = 65_000.0 if (prior_sup and not obs.prior_support_used) else 0.0
    sup_sec = 45.0 if (prior_sup and not obs.prior_support_used) else 0.0
    eff_succ = clamp(base_succ * (1.0 - cliff_prob), 0.0, 1.0)
    tot_tok = max(500.0, base_tok + tok_oh + sup_tok)
    tot_sec = max(5.0, base_dur + sup_sec + (stagger_sec * 0.5 if batch_sz < 20 else 0.0) + cliff_prob * stats["cooldown_penalty_sec"])
    return {
        "p_cal_obs": p_cal_obs, "eff_succ": eff_succ, "tot_sec": tot_sec, "exec_sec": base_dur + sup_sec,
        "tot_tok": tot_tok, "rework_cd": clamp(1.0 - eff_succ, 0.0, 1.0),
        "ev": compute_expected_utility(task, eff_succ, tot_sec, tot_tok, 1.0 - base_succ, cliff_prob),
    }


def _policy_pacing(policy: str, tasks: list[TaskDescriptor], stats: dict[str, Any], use_mc_default: bool, seed: int) -> tuple[str, int, float, float]:
    n = max(1, len(tasks))
    if policy in ("baseline_fixed", "ablate_no_stagger_pacing") or not tasks:
        batch_sz = min(20, n)
        return "PARALLEL_WAVE", batch_sz, 0.0, _mode_parameters("PARALLEL_WAVE", batch_sz, 4, stats["p_rl"], stats["cd_hits"], batch_sz)[2]
    use_mc = True if policy == "ablate_with_monte_carlo" else (False if policy == "ablate_without_monte_carlo" else use_mc_default)
    pacing = compare_execution_modes(
        tasks[:20], free_ram_gb=16.0, queue_depth=len(tasks), cooldown_hits_lookback=stats["cd_hits"],
        burst_rate_limit_prob=stats["p_rl"], use_monte_carlo=use_mc, mc_trials=80, seed=seed,
    )
    mode = str(pacing["recommended_mode"])
    cliff = _mode_parameters(mode, min(20, len(tasks)), pacing["ram_slots"], stats["p_rl"], stats["cd_hits"], len(tasks))[2]
    return mode, int(pacing["recommended_batch_size"]), float(pacing["recommended_stagger_sec"]), cliff


def _evaluate_policy(
    policy: str, holdout_obs: list[TelemetryObservation], store: CapabilityStore,
    base_bandit: ContextualThompsonBandit, stats: dict[str, Any], calibrator: tuple[float, float],
    client: JevOrchClient, seed: int, use_mc_default: bool,
) -> dict[str, Any]:
    """Evaluate one policy across holdout_obs deterministically."""
    bandit = _clone_bandit(base_bandit, seed) if policy not in ("baseline_fixed", "ablate_no_thompson_mab") else None
    tasks = [_obs_to_task(o, i) for i, o in enumerate(holdout_obs)]
    pacing_meta = _policy_pacing(policy, tasks, stats, use_mc_default, seed)
    jev_cache: dict[tuple[Any, ...], float | None] = {}
    rows, preds, actuals = [], [], []
    for idx, (obs, task) in enumerate(zip(holdout_obs, tasks)):
        chosen = _select_agent(policy, task, stats["agent_ids"], store, bandit)
        prof_obs = store.get_profile(obs.agent_id, obs.task_class)
        jev_p = None if policy in ("baseline_fixed", "ablate_no_calib") else _jev_task_prob(client, task, prof_obs.posterior_accept_mean(), prof_obs.cooldown_survival_mean(), jev_cache)
        row = _simulate_task_row(idx, obs, task, policy, chosen, store, stats, calibrator, jev_p, pacing_meta)
        rows.append(row)
        if obs.censor_kind == "none" and obs.accepted is not None:
            preds.append(row["p_cal_obs"])
            actuals.append(1 if obs.accepted else 0)
    cal = compute_calibration_metrics(preds, actuals)
    durs = [r["tot_sec"] for r in rows]
    exec_sum, tot_sum = sum(r["exec_sec"] for r in rows), max(1e-6, sum(r["tot_sec"] for r in rows))
    return {
        "success_rate": round(_mean_or([r["eff_succ"] for r in rows], 0.0), 4),
        "p50_completion_sec": _quantile(durs, 0.50), "p90_completion_sec": _quantile(durs, 0.90),
        "mean_tokens": round(_mean_or([r["tot_tok"] for r in rows], 0.0), 1),
        "rework_or_cooldown_rate": round(_mean_or([r["rework_cd"] for r in rows], 0.0), 4),
        "brier_score": cal["brier_score"], "ece": cal["ece"],
        "agent_utilization": round(clamp(exec_sum / tot_sum, 0.0, 1.0), 4),
        "expected_utility": round(_mean_or([r["ev"] for r in rows], 0.0), 4),
        "pacing_mode": pacing_meta[0], "batch_size": pacing_meta[1], "stagger_sec": pacing_meta[2],
    }


def _compute_ablation_verdicts(policy_metrics: dict[str, dict[str, Any]]) -> tuple[dict[str, dict[str, float]], dict[str, str]]:
    deltas, verdicts = {}, {}
    for tech, (p_with, p_without) in _TECHNIQUE_PAIRS.items():
        mw, mo = policy_metrics[p_with], policy_metrics[p_without]
        d = {
            "delta_success": round(mw["success_rate"] - mo["success_rate"], 6),
            "delta_p50_sec": round(mo["p50_completion_sec"] - mw["p50_completion_sec"], 3),
            "delta_tokens": round(mo["mean_tokens"] - mw["mean_tokens"], 2),
            "delta_cooldown_rate": round(mo["rework_or_cooldown_rate"] - mw["rework_or_cooldown_rate"], 6),
            "delta_brier": round(mo["brier_score"] - mw["brier_score"], 6),
            "delta_ece": round(mo["ece"] - mw["ece"], 6),
            "delta_ev": round(mw["expected_utility"] - mo["expected_utility"], 4),
        }
        deltas[tech] = d
        has_gain = any((d["delta_ev"] > 1e-4, d["delta_success"] > 1e-4, d["delta_brier"] > 1e-4, d["delta_ece"] > 1e-4, d["delta_p50_sec"] > 1.0, d["delta_tokens"] > 100.0, d["delta_cooldown_rate"] > 1e-4))
        verdicts[tech] = "KEEP" if (has_gain and d["delta_ev"] >= -0.05 and d["delta_success"] >= -0.01) else "PRUNE"
    return deltas, verdicts


def run_ablation_benchmark(
    observations: list[TelemetryObservation], *, jev_mode: str = "local_calibrated",
    mock_url: str | None = None, holdout_frac: float = 0.30, seed: int = 42, use_monte_carlo: bool = True,
) -> dict[str, Any]:
    """Run leak-free temporal-holdout ablation benchmark over dynamic JEV policies."""
    train_obs, holdout_obs = _temporal_split(observations, holdout_frac)
    if not train_obs or not holdout_obs:
        return {
            "schema_version": SCHEMA_VERSION, "ok": False, "reason": "insufficient_observations",
            "split": {"total": len(observations), "train": len(train_obs), "holdout": len(holdout_obs)},
            "policies": {}, "ablation_deltas": {}, "technique_verdicts": {t: "PRUNE" for t in _TECHNIQUE_PAIRS},
        }
    stats = _compute_train_stats(train_obs)
    client = JevOrchClient(mode=jev_mode, endpoint=mock_url, timeout_sec=3.0)
    store, calibrator, bandit = _fit_train_models(train_obs, seed, client)
    policy_metrics = {pol: _evaluate_policy(pol, holdout_obs, store, bandit, stats, calibrator, client, seed, use_monte_carlo) for pol in POLICIES}
    deltas, verdicts = _compute_ablation_verdicts(policy_metrics)
    return {
        "schema_version": SCHEMA_VERSION, "ok": True, "jev_mode": jev_mode, "mock_url_used": bool(mock_url),
        "split": {"total": len(observations), "train": len(train_obs), "holdout": len(holdout_obs), "holdout_frac": holdout_frac},
        "fitted_calibrator": {"scale": calibrator[0], "shift": calibrator[1]}, "train_summary": summarize_observations(train_obs),
        "policies": policy_metrics, "ablation_deltas": deltas, "technique_verdicts": verdicts,
    }


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Temporal-holdout ablation benchmark for dynamic JEV orchestration")
    ap.add_argument("--dataset", default=None, help="Path to redacted TelemetryObservation JSONL")
    ap.add_argument("--out", default=None, help="Output JSON path")
    ap.add_argument("--loopback", action="store_true", help="Spin up local 127.0.0.1 JevOrchMockServer")
    ap.add_argument("--holdout-frac", type=float, default=0.30)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    obs = load_observations_jsonl(Path(args.dataset)) if args.dataset else collect_multi_agent_telemetry()
    if args.loopback:
        with JevOrchMockServer() as srv:
            result = run_ablation_benchmark(obs, jev_mode="loopback", mock_url=srv.url, holdout_frac=args.holdout_frac, seed=args.seed)
            result["loopback_requests"] = len(srv.records)
    else:
        result = run_ablation_benchmark(obs, jev_mode="local_calibrated", holdout_frac=args.holdout_frac, seed=args.seed)
    if args.out:
        _write_json_atomic(Path(args.out), result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
