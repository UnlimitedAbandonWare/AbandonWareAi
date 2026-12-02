#!/usr/bin/env python3
"""Empirical-Bayes success, duration, token/cost, and calibration estimator.

The estimator is stdlib-only and offline-safe.  Its cold-start Beta prior is
exactly Beta(1, 1); once outcomes are supplied, prior means are derived from
observed neighbouring (same-agent or same-task-class) sample summaries rather
than invented constants.  Infrastructure-censored rows update cooldown state
only and never masquerade as execution failures.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import math
from typing import Any

from scripts.orch.contracts import AgentCapabilityProfile, TaskDescriptor, clamp

PROB_EPS = 1e-6
INFRA_CENSOR_KINDS = frozenset({"rate_limit", "dedupe_unknown", "preboot", "infra_hold"})
DEFAULT_COST_PER_MTOK_USD: dict[str, float] = {
    "devin": 0.0,
    "codex": 0.0,
    "agy": 0.0,
    "local": 0.0,
    "ollama": 0.0,
    "jev": 0.50,
    "api": 1.50,
    "paid": 1.50,
}
DEFAULT_P50_SEC = 600.0
DEFAULT_P90_SEC = 1200.0
DEFAULT_TOKENS = 1_500_000.0


def _finite_float(value: Any, default: float | None = None) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _logit(prob: float) -> float:
    p = clamp(float(prob), PROB_EPS, 1.0 - PROB_EPS)
    return math.log(p / (1.0 - p))


def _sigmoid(logit_value: float) -> float:
    z = clamp(float(logit_value), -35.0, 35.0)
    return 1.0 / (1.0 + math.exp(-z))


def _beta_mean(alpha: float, beta: float) -> float:
    a = max(0.0, float(alpha))
    b = max(0.0, float(beta))
    denom = a + b
    return a / denom if denom > 0.0 else 0.5


def _bool_or_none(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "done", "success", "accepted", "pass", "passed"):
        return True
    if text in ("0", "false", "no", "failed", "failure", "rejected", "fail"):
        return False
    return None


def _field(row: Any, names: tuple[str, ...], default: Any = None) -> Any:
    if isinstance(row, Mapping):
        for name in names:
            if name in row and row[name] is not None:
                return row[name]
        return default
    for name in names:
        if hasattr(row, name):
            value = getattr(row, name)
            if value is not None:
                return value
    return default


def path_count_logit_penalty(n_paths: int, prior_support: bool = False, synergy_stat: float = 50.0) -> float:
    """Structural log-odds penalty for wide, undecomposed edit scopes.

    The coefficients encode the orchestration policy that broad multi-file work
    needs decomposition/support; they are penalties in the structural model,
    not probability priors.  Prior support reduces the penalty, with a further
    small offset when the agent's observed synergy stat is above neutral.
    """
    n = max(0, int(n_paths or 0))
    if n <= 1:
        return 0.0
    if n < 4:
        return 0.0 if prior_support else 0.10 * (n - 1)
    if prior_support:
        syn = clamp((float(synergy_stat) - 50.0) / 50.0, -1.0, 1.0)
        return max(0.0, 0.18 + 0.05 * (n - 4) - 0.15 * syn)
    return 0.90 + 0.25 * (n - 4)


def cost_rate_usd_per_mtok(
    profile: AgentCapabilityProfile | None = None,
    *,
    agent_family: str = "",
    model: str = "",
) -> float:
    """Return configured USD per million tokens; known OAuth/local lanes are zero-cost."""
    fam = str((profile.agent_family if profile is not None else agent_family) or "").strip().lower()
    mod = str((profile.model if profile is not None else model) or "").strip().lower()
    if any(token in mod for token in ("swe-2", "gpt-6.2-sol", "gpt-5.6-luna", "oauth", "ollama")):
        return 0.0
    if "jev" in mod or fam == "jev":
        return DEFAULT_COST_PER_MTOK_USD["jev"]
    if fam in DEFAULT_COST_PER_MTOK_USD:
        return DEFAULT_COST_PER_MTOK_USD[fam]
    return DEFAULT_COST_PER_MTOK_USD["api"] if ("api" in mod or "paid" in mod) else 0.0


def estimate_success_probability(
    profile: AgentCapabilityProfile | None = None,
    task: TaskDescriptor | None = None,
    *,
    estimator: EmpiricalBayesCalibrator | None = None,
    agent_id: str | None = None,
    agent: str | None = None,
    task_class: str | None = None,
    n_paths: int | None = None,
    cooldown_pressure: float = 0.0,
    prior_support: bool = False,
    prior_support_used: bool | None = None,
    jev_prob: float | None = None,
    jev_weight: float | None = None,
    temperature: float = 1.0,
    platt_scale: float = 1.0,
    platt_shift: float = 0.0,
    apply_scaling: bool = True,
) -> dict[str, Any]:
    """Estimate execution and effective acceptance probability.

    ``p_exec`` is the calibrated execution-acceptance probability before
    cooldown availability. ``p_effective``/``p_accept`` additionally multiplies
    by cooldown availability under ``cooldown_pressure``.
    """
    if prior_support_used is not None:
        prior_support = bool(prior_support_used)
    agent_name = str(agent_id or agent or (profile.agent_id if profile is not None else "unknown"))
    tclass = str(task_class or (task.task_class if task is not None else "all"))
    if n_paths is None:
        n_paths = len(task.allowed_paths) if task is not None else 1
    n_paths = max(0, int(n_paths or 0))

    if estimator is not None:
        snap = estimator.posterior_snapshot(agent_name, tclass)
        alpha = float(snap["alpha"])
        beta = float(snap["beta"])
        obs_n = float(snap["obs_count"])
        cd_mean = float(snap["cooldown_mean"])
    elif profile is not None:
        alpha = max(0.0, float(profile.alpha))
        beta = max(0.0, float(profile.beta))
        obs_n = max(0.0, float(profile.effective_n), alpha + beta - 2.0)
        cd_mean = profile.cooldown_survival_mean()
    else:
        alpha = beta = 1.0
        obs_n = 0.0
        cd_mean = 0.5

    p_beta = clamp(_beta_mean(alpha, beta), PROB_EPS, 1.0 - PROB_EPS)
    difficulty = str(task.difficulty if task is not None else "medium").lower()
    access = str(task.access if task is not None else "edit").lower()
    repeated_failures = int(task.repeated_failures if task is not None else 0)
    diff_adj = {"low": 0.15, "medium": 0.0, "high": -0.25}.get(difficulty, 0.0)
    stat_key = "attack" if access in ("edit", "write") else "support"
    synergy_stat = 50.0
    stat_adj = 0.0
    if profile is not None:
        stat_value = float(profile.stats.get(stat_key, 50.0))
        synergy_stat = float(profile.stats.get("synergy", 50.0))
        stat_adj = 0.25 * clamp((stat_value - 50.0) / 50.0, -1.0, 1.0)
    fail_pen = 0.35 * min(4, max(0, repeated_failures))
    path_pen = path_count_logit_penalty(n_paths, bool(prior_support), synergy_stat)
    base_logit = _logit(p_beta) + diff_adj + stat_adj - fail_pen - path_pen

    jev_p = _finite_float(jev_prob, None)
    if jev_p is not None and 0.0 <= jev_p <= 1.0:
        if jev_weight is None:
            weight = clamp(0.45 / (1.0 + obs_n / 10.0), 0.18, 0.45)
        else:
            weight = clamp(float(jev_weight), 0.0, 1.0)
        fused_logit = (1.0 - weight) * base_logit + weight * _logit(jev_p)
    else:
        weight = 0.0
        fused_logit = base_logit

    if apply_scaling:
        temp = clamp(_finite_float(temperature, 1.0) or 1.0, 0.1, 10.0)
        scale = clamp(_finite_float(platt_scale, 1.0) or 1.0, 0.05, 8.0)
        shift = clamp(_finite_float(platt_shift, 0.0) or 0.0, -12.0, 12.0)
    else:
        temp = scale = 1.0
        shift = 0.0
    calibrated_logit = scale * (fused_logit / temp) + shift
    p_exec = clamp(_sigmoid(calibrated_logit), 0.0, 1.0)

    pressure = clamp(_finite_float(cooldown_pressure, 0.0) or 0.0, 0.0, 1.0)
    availability = clamp(cd_mean * (1.0 - pressure), 0.0, 1.0)
    p_effective = clamp(p_exec * availability, 0.0, 1.0)
    support_density = clamp(obs_n / (obs_n + 5.0), 0.0, 1.0) if obs_n > 0.0 else 0.0
    if n_paths >= 4 and not prior_support:
        support_density *= 0.75

    return {
        "p_exec": round(p_exec, 6),
        "availability": round(availability, 6),
        "p_effective": round(p_effective, 6),
        "p_accept": round(p_effective, 6),
        "support_density": round(support_density, 6),
        "abstain_off_support": support_density < 0.20,
        "p_beta": round(p_beta, 6),
        "alpha": round(alpha, 6),
        "beta": round(beta, 6),
        "obs_count": round(obs_n, 6),
        "path_penalty_logit": round(path_pen, 6),
        "jev_weight": round(weight, 6),
        "base_logit": round(base_logit, 6),
        "calibrated_logit": round(calibrated_logit, 6),
        "temperature": round(temp, 6),
        "platt_scale": round(scale, 6),
        "platt_shift": round(shift, 6),
    }


def _quantile(values: list[float], q: float, default: float) -> float:
    clean = sorted(v for v in (_finite_float(x, None) for x in values) if v is not None and v >= 0.0)
    if not clean:
        return float(default)
    pos = clamp(float(q), 0.0, 1.0) * (len(clean) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(clean[lo])
    frac = pos - lo
    return float(clean[lo] * (1.0 - frac) + clean[hi] * frac)


def _mean(values: list[float], default: float) -> float:
    clean = [v for v in (_finite_float(x, None) for x in values) if v is not None and v >= 0.0]
    return sum(clean) / len(clean) if clean else float(default)


def estimate_duration_cost(
    profile: AgentCapabilityProfile | None = None,
    task: TaskDescriptor | None = None,
    *,
    estimator: EmpiricalBayesCalibrator | None = None,
    agent_id: str | None = None,
    agent: str | None = None,
    task_class: str | None = None,
    n_paths: int | None = None,
    queue_depth: int = 0,
    cooldown_remaining_sec: float = 0.0,
    queue_slot_sec: float = 30.0,
    cost_per_mtok_usd: float | None = None,
) -> dict[str, float]:
    """Estimate queue wait, duration quantiles, tokens, and cost.

    Empirical outcome samples win when present; otherwise the profile's stored
    quantiles/means are used, with the contracts defaults as explicit fallback.
    """
    agent_name = str(agent_id or agent or (profile.agent_id if profile is not None else "unknown"))
    tclass = str(task_class or (task.task_class if task is not None else "all"))
    if n_paths is None:
        n_paths = len(task.allowed_paths) if task is not None else 1
    n_paths = max(0, int(n_paths or 0))

    empirical: dict[str, float] = {}
    if estimator is not None:
        empirical = estimator.empirical_summary(agent_name, tclass)
    base_p50 = float(empirical.get("duration_p50_sec") or (profile.dur_p50_sec if profile is not None else DEFAULT_P50_SEC))
    base_p90 = float(empirical.get("duration_p90_sec") or (profile.dur_p90_sec if profile is not None else DEFAULT_P90_SEC))
    base_tokens = float(empirical.get("tokens_mean") or (profile.tokens_mean if profile is not None else DEFAULT_TOKENS))
    base_queue = float(empirical.get("queue_wait_mean_sec") or 0.0)
    cache_hit = float(profile.cache_hit_mean if profile is not None else 45.0)

    difficulty = str(task.difficulty if task is not None else "medium").lower()
    access = str(task.access if task is not None else "edit").lower()
    diff_scale = {"low": 0.65, "medium": 1.0, "high": 1.45}.get(difficulty, 1.0)
    access_scale = 0.65 if access.startswith("read") else 1.0
    path_scale = 1.0 + 0.12 * max(0, n_paths - 1)
    speed = float(profile.stats.get("attack_speed", 50.0)) if profile is not None else 50.0
    speed_scale = clamp(1.0 - 0.25 * ((speed - 50.0) / 50.0), 0.65, 1.35)
    mult = diff_scale * access_scale * path_scale * speed_scale

    p50 = max(5.0, base_p50 * mult)
    p90 = max(p50 * 1.15, base_p90 * mult)
    queue_wait = max(0.0, float(cooldown_remaining_sec or 0.0)) + max(0, int(queue_depth)) * max(0.0, float(queue_slot_sec)) + base_queue
    cache_factor = clamp(1.15 - 0.003 * cache_hit, 0.70, 1.15)
    tokens = max(500.0, base_tokens * mult * cache_factor)
    rate = float(cost_per_mtok_usd) if cost_per_mtok_usd is not None else cost_rate_usd_per_mtok(profile)
    cost = (tokens / 1_000_000.0) * rate
    result = {
        "est_queue_wait_sec": round(queue_wait, 3),
        "est_exec_p50_sec": round(p50, 3),
        "est_exec_p90_sec": round(p90, 3),
        "est_total_sec": round(queue_wait + p50, 3),
        "est_tokens": round(tokens, 2),
        "est_cost_usd": round(cost, 6),
        "queue_wait_sec": round(queue_wait, 3),
        "duration_p50_sec": round(p50, 3),
        "duration_p90_sec": round(p90, 3),
        "tokens": round(tokens, 2),
        "cost_usd": round(cost, 6),
        "empirical_duration_n": float(empirical.get("duration_n") or 0.0),
        "empirical_queue_n": float(empirical.get("queue_n") or 0.0),
        "empirical_tokens_n": float(empirical.get("tokens_n") or 0.0),
    }
    return result


estimate_time_and_cost = estimate_duration_cost


def brier_score(preds: list[float], actuals: list[int]) -> float:
    """Mean squared probability error for binary outcomes."""
    if len(preds) != len(actuals):
        raise ValueError("preds and actuals must have identical length")
    if not preds:
        return 0.0
    return round(sum((clamp(float(p), 0.0, 1.0) - (1.0 if int(y) else 0.0)) ** 2 for p, y in zip(preds, actuals)) / len(preds), 6)


def expected_calibration_error(preds: list[float], actuals: list[int], bins: int = 10) -> float:
    """Expected Calibration Error over equal-width probability bins."""
    if len(preds) != len(actuals):
        raise ValueError("preds and actuals must have identical length")
    n = len(preds)
    if n == 0:
        return 0.0
    n_bins = max(1, int(bins))
    grouped: list[list[tuple[float, float]]] = [[] for _ in range(n_bins)]
    for raw_p, raw_y in zip(preds, actuals):
        p = clamp(float(raw_p), 0.0, 1.0)
        y = 1.0 if int(raw_y) else 0.0
        idx = min(n_bins - 1, int(p * n_bins))
        grouped[idx].append((p, y))
    ece = 0.0
    for rows in grouped:
        if rows:
            mean_p = sum(row[0] for row in rows) / len(rows)
            mean_y = sum(row[1] for row in rows) / len(rows)
            ece += (len(rows) / n) * abs(mean_y - mean_p)
    return round(ece, 6)


def compute_calibration_metrics(preds: list[float], actuals: list[int], bins: int = 10) -> dict[str, float]:
    """Compute Brier score, ECE, log-loss, means, and sample count."""
    if len(preds) != len(actuals):
        raise ValueError("preds and actuals must have identical length")
    n = len(preds)
    if n == 0:
        return {"brier_score": 0.0, "ece": 0.0, "log_loss": 0.0, "mean_pred": 0.0, "mean_actual": 0.0, "n": 0.0}
    loss = 0.0
    clean_preds: list[float] = []
    clean_actuals: list[int] = []
    for raw_p, raw_y in zip(preds, actuals):
        p = clamp(float(raw_p), PROB_EPS, 1.0 - PROB_EPS)
        y = 1 if int(raw_y) else 0
        clean_preds.append(p)
        clean_actuals.append(y)
        loss -= y * math.log(p) + (1.0 - y) * math.log(1.0 - p)
    return {
        "brier_score": brier_score(clean_preds, clean_actuals),
        "ece": expected_calibration_error(clean_preds, clean_actuals, bins=bins),
        "log_loss": round(loss / n, 6),
        "mean_pred": round(sum(clean_preds) / n, 6),
        "mean_actual": round(sum(clean_actuals) / n, 6),
        "n": float(n),
    }


evaluate_calibration = compute_calibration_metrics


def apply_temperature(prob: float, temperature: float = 1.0) -> float:
    """Temperature-scale a probability in logit space."""
    temp = clamp(_finite_float(temperature, 1.0) or 1.0, 0.1, 10.0)
    return clamp(_sigmoid(_logit(float(prob)) / temp), PROB_EPS, 1.0 - PROB_EPS)


def apply_platt(prob: float, scale: float = 1.0, shift: float = 0.0) -> float:
    """Apply Platt logistic scale and shift to a probability."""
    a = clamp(_finite_float(scale, 1.0) or 1.0, 0.05, 8.0)
    b = clamp(_finite_float(shift, 0.0) or 0.0, -12.0, 12.0)
    return clamp(_sigmoid(a * _logit(float(prob)) + b), PROB_EPS, 1.0 - PROB_EPS)


def fit_temperature(preds: list[float], actuals: list[int]) -> float:
    """Grid-search temperature minimizing log-loss plus a small Brier penalty."""
    if not preds or len(preds) != len(actuals) or len(set(int(y) for y in actuals)) < 2:
        return 1.0
    best_temp = 1.0
    best_obj = float("inf")
    for index in range(151):
        temp = round(0.5 + index * 0.02, 4)
        scaled = [apply_temperature(p, temp) for p in preds]
        metrics = compute_calibration_metrics(scaled, actuals)
        objective = metrics["log_loss"] + 0.5 * metrics["brier_score"]
        if objective < best_obj - 1e-12 or (abs(objective - best_obj) <= 1e-12 and abs(temp - 1.0) < abs(best_temp - 1.0)):
            best_obj = objective
            best_temp = temp
    return best_temp


def fit_platt(preds: list[float], actuals: list[int], max_iter: int = 80) -> tuple[float, float]:
    """Newton-fit Platt parameters ``(scale, shift)`` with mild L2 centering."""
    if not preds or len(preds) != len(actuals) or len(set(int(y) for y in actuals)) < 2:
        return 1.0, 0.0
    z_values = [_logit(float(p)) for p in preds]
    y_values = [1.0 if int(y) else 0.0 for y in actuals]
    n = float(len(z_values))
    mean_z = sum(z_values) / n
    mean_y = clamp(sum(y_values) / n, 0.02, 0.98)
    scale = 1.0
    shift = _logit(mean_y) - mean_z
    reg = max(1e-3, 1e-3 * n)

    def objective(a: float, b: float) -> float:
        total = 0.0
        for z, y in zip(z_values, y_values):
            p = clamp(_sigmoid(a * z + b), PROB_EPS, 1.0 - PROB_EPS)
            total -= y * math.log(p) + (1.0 - y) * math.log(1.0 - p)
        return total + 0.5 * reg * ((a - 1.0) ** 2 + b**2)

    current = objective(scale, shift)
    for _ in range(max(1, int(max_iter))):
        g_a = reg * (scale - 1.0)
        g_b = reg * shift
        h_aa = reg
        h_ab = 0.0
        h_bb = reg
        for z, y in zip(z_values, y_values):
            p = _sigmoid(scale * z + shift)
            resid = p - y
            w = max(1e-6, p * (1.0 - p))
            g_a += resid * z
            g_b += resid
            h_aa += w * z * z
            h_ab += w * z
            h_bb += w
        det = h_aa * h_bb - h_ab * h_ab
        if abs(det) < 1e-12:
            break
        step_a = (h_bb * g_a - h_ab * g_b) / det
        step_b = (-h_ab * g_a + h_aa * g_b) / det
        step_norm = max(abs(step_a), abs(step_b))
        if step_norm > 2.0:
            step_a *= 2.0 / step_norm
            step_b *= 2.0 / step_norm
        accepted_step = False
        damping = 1.0
        for _retry in range(12):
            cand_a = clamp(scale - damping * step_a, 0.05, 8.0)
            cand_b = clamp(shift - damping * step_b, -12.0, 12.0)
            cand_obj = objective(cand_a, cand_b)
            if cand_obj <= current + 1e-10:
                scale, shift, current = cand_a, cand_b, cand_obj
                accepted_step = True
                break
            damping *= 0.5
        if not accepted_step or step_norm < 1e-6:
            break
    return round(scale, 6), round(shift, 6)


def fit_calibration_parameters(preds: list[float], actuals: list[int]) -> dict[str, float]:
    """Fit temperature first, then Platt scaling on temperature-calibrated probabilities."""
    temp = fit_temperature(preds, actuals)
    temp_scaled = [apply_temperature(p, temp) for p in preds]
    scale, shift = fit_platt(temp_scaled, actuals)
    final = [apply_platt(p, scale, shift) for p in temp_scaled]
    metrics = compute_calibration_metrics(final, actuals)
    return {
        "temperature": temp,
        "platt_scale": scale,
        "platt_shift": shift,
        **metrics,
    }


class EmpiricalBayesCalibrator:
    """Online empirical-Bayes state for acceptance, cooldown, duration, and cost.

    Exact-cell counts are posterior evidence.  Their prior mean is empirical:
    same-agent/other-task and other-agent/same-task outcomes are pooled first,
    falling back to all non-exact outcomes; with no observations the prior is
    exactly Beta(1, 1).  ``eb_prior_strength`` defaults to 2 so that this empty
    prior remains the uninformative Beta(1, 1).
    """

    def __init__(
        self,
        *,
        eb_prior_strength: float = 2.0,
        max_samples_per_cell: int = 512,
        max_calibration_samples: int = 4096,
    ) -> None:
        self.eb_prior_strength = max(2.0, float(eb_prior_strength))
        self.max_samples_per_cell = max(8, int(max_samples_per_cell))
        self.max_calibration_samples = max(16, int(max_calibration_samples))
        self.cell_counts: dict[tuple[str, str], list[float]] = {}
        self.cooldown_counts: dict[str, list[float]] = {}
        self.duration_samples: dict[tuple[str, str], list[float]] = {}
        self.queue_samples: dict[tuple[str, str], list[float]] = {}
        self.token_samples: dict[tuple[str, str], list[float]] = {}
        self.calibration_rows: list[tuple[float, int]] = []
        self.temperature = 1.0
        self.platt_scale = 1.0
        self.platt_shift = 0.0
        self.last_metrics = compute_calibration_metrics([], [])
        self.outcome_count = 0

    def _prior_mean(self, agent_id: str, task_class: str) -> tuple[float, float, float, str]:
        exact = (agent_id, task_class)
        close_s = close_f = other_s = other_f = 0.0
        for key, counts in self.cell_counts.items():
            if key == exact:
                continue
            same_agent = key[0] == agent_id
            same_task = key[1] == task_class
            if same_agent != same_task:
                close_s += counts[0]
                close_f += counts[1]
            else:
                other_s += counts[0]
                other_f += counts[1]
        if close_s + close_f > 0.0:
            s, f, source = close_s, close_f, "same_agent_or_task"
        elif other_s + other_f > 0.0:
            s, f, source = other_s, other_f, "global_nonexact"
        else:
            return 0.5, 0.0, 0.0, "uninformative"
        n = s + f
        return clamp((s + 1.0) / (n + 2.0), PROB_EPS, 1.0 - PROB_EPS), s, f, source

    def posterior_params(self, agent_id: str, task_class: str = "all") -> tuple[float, float]:
        """Return empirical-Bayes posterior Beta parameters for one cell."""
        agent_name = str(agent_id or "unknown")
        tclass = str(task_class or "all")
        mean, _, _, _ = self._prior_mean(agent_name, tclass)
        strength = self.eb_prior_strength
        s, f = self.cell_counts.get((agent_name, tclass), [0.0, 0.0])
        return strength * mean + s, strength * (1.0 - mean) + f

    def posterior_snapshot(self, agent_id: str, task_class: str = "all") -> dict[str, Any]:
        """Return alpha/beta, empirical prior provenance, and cooldown posterior."""
        agent_name = str(agent_id or "unknown")
        tclass = str(task_class or "all")
        alpha, beta = self.posterior_params(agent_name, tclass)
        mean, pool_s, pool_f, source = self._prior_mean(agent_name, tclass)
        s, f = self.cell_counts.get((agent_name, tclass), [0.0, 0.0])
        cd_alpha, cd_beta = self.cooldown_posterior_params(agent_name)
        return {
            "agent_id": agent_name,
            "task_class": tclass,
            "alpha": alpha,
            "beta": beta,
            "mean": _beta_mean(alpha, beta),
            "prior_mean": mean,
            "prior_source": source,
            "prior_pool_successes": pool_s,
            "prior_pool_failures": pool_f,
            "obs_count": s + f,
            "successes": s,
            "failures": f,
            "cooldown_alpha": cd_alpha,
            "cooldown_beta": cd_beta,
            "cooldown_mean": _beta_mean(cd_alpha, cd_beta),
        }

    def cooldown_posterior_params(self, agent_id: str) -> tuple[float, float]:
        """Return cooldown-availability posterior Beta parameters for an agent."""
        agent_name = str(agent_id or "unknown")
        pool_s = pool_f = 0.0
        for other, counts in self.cooldown_counts.items():
            if other != agent_name:
                pool_s += counts[0]
                pool_f += counts[1]
        if pool_s + pool_f > 0.0:
            mean = clamp((pool_s + 1.0) / (pool_s + pool_f + 2.0), PROB_EPS, 1.0 - PROB_EPS)
        else:
            mean = 0.5
        strength = self.eb_prior_strength
        s, f = self.cooldown_counts.get(agent_name, [0.0, 0.0])
        return strength * mean + s, strength * (1.0 - mean) + f

    def support_density(self, agent_id: str, task_class: str = "all") -> float:
        """Observed exact-cell support density in [0, 1]."""
        s, f = self.cell_counts.get((str(agent_id or "unknown"), str(task_class or "all")), [0.0, 0.0])
        obs = s + f
        return clamp(obs / (obs + 5.0), 0.0, 1.0) if obs > 0.0 else 0.0

    def predict_success(
        self,
        *,
        agent_id: str,
        task_class: str = "all",
        n_paths: int = 1,
        cooldown_pressure: float = 0.0,
        prior_support: bool = False,
        jev_prob: float | None = None,
        jev_weight: float | None = None,
        apply_calibration: bool = True,
    ) -> dict[str, Any]:
        """Predict using current online posterior and, by default, fitted scaling."""
        return estimate_success_probability(
            None,
            None,
            estimator=self,
            agent_id=agent_id,
            task_class=task_class,
            n_paths=n_paths,
            cooldown_pressure=cooldown_pressure,
            prior_support=prior_support,
            jev_prob=jev_prob,
            jev_weight=jev_weight,
            temperature=self.temperature if apply_calibration else 1.0,
            platt_scale=self.platt_scale if apply_calibration else 1.0,
            platt_shift=self.platt_shift if apply_calibration else 0.0,
            apply_scaling=apply_calibration,
        )

    def empirical_summary(self, agent_id: str, task_class: str = "all") -> dict[str, float]:
        """Return duration/queue/token summaries, exact-cell first then agent-pooled."""
        agent_name = str(agent_id or "unknown")
        tclass = str(task_class or "all")
        exact_key = (agent_name, tclass)

        def pooled(mapping: dict[tuple[str, str], list[float]]) -> list[float]:
            exact = list(mapping.get(exact_key, []))
            if len(exact) >= 2:
                return exact
            rows: list[float] = []
            for (aid, _tclass), values in mapping.items():
                if aid == agent_name:
                    rows.extend(values)
            return rows or exact

        durations = pooled(self.duration_samples)
        queues = pooled(self.queue_samples)
        tokens = pooled(self.token_samples)
        return {
            "duration_p50_sec": _quantile(durations, 0.5, 0.0),
            "duration_p90_sec": _quantile(durations, 0.9, 0.0),
            "duration_n": float(len(durations)),
            "queue_wait_mean_sec": _mean(queues, 0.0),
            "queue_n": float(len(queues)),
            "tokens_mean": _mean(tokens, 0.0),
            "tokens_n": float(len(tokens)),
        }

    def estimate_duration_cost(
        self,
        *,
        agent_id: str,
        task_class: str = "all",
        n_paths: int = 1,
        queue_depth: int = 0,
        cooldown_remaining_sec: float = 0.0,
        queue_slot_sec: float = 30.0,
        cost_per_mtok_usd: float | None = None,
    ) -> dict[str, float]:
        """Estimate duration/cost from this estimator's empirical samples."""
        return estimate_duration_cost(
            None,
            None,
            estimator=self,
            agent_id=agent_id,
            task_class=task_class,
            n_paths=n_paths,
            queue_depth=queue_depth,
            cooldown_remaining_sec=cooldown_remaining_sec,
            queue_slot_sec=queue_slot_sec,
            cost_per_mtok_usd=cost_per_mtok_usd,
        )

    def _append_sample(self, mapping: dict[tuple[str, str], list[float]], key: tuple[str, str], value: Any) -> None:
        parsed = _finite_float(value, None)
        if parsed is None or parsed < 0.0:
            return
        rows = mapping.setdefault(key, [])
        rows.append(float(parsed))
        del rows[:-self.max_samples_per_cell]

    def _normalize_outcome(self, row: Any) -> dict[str, Any]:
        agent_id = str(_field(row, ("agent_id", "agent", "worker"), "unknown") or "unknown")
        task_class = str(_field(row, ("task_class", "taskClass"), "all") or "all")
        accepted = _bool_or_none(_field(row, ("accepted", "success", "outcome"), None))
        censor_kind = str(_field(row, ("censor_kind", "censorKind"), "none") or "none").strip().lower()
        censored = bool(_bool_or_none(_field(row, ("censored",), False))) or censor_kind != "none"
        raw_paths = _field(row, ("n_paths", "n_allowed_paths"), None)
        if raw_paths is None:
            allowed = _field(row, ("allowed_paths", "paths"), ())
            if isinstance(allowed, str):
                n_paths = 1 if allowed else 0
            else:
                try:
                    n_paths = len(allowed)
                except TypeError:
                    n_paths = 1
        else:
            n_paths = int(_finite_float(raw_paths, 1.0) or 1.0)
        prior_support = _bool_or_none(_field(row, ("prior_support", "prior_support_used"), False))
        predicted = _finite_float(_field(row, ("predicted_p", "prediction", "p_pred", "raw_p"), None), None)
        return {
            "agent_id": agent_id,
            "task_class": task_class,
            "accepted": accepted,
            "censor_kind": censor_kind,
            "censored": censored,
            "n_paths": max(0, int(n_paths)),
            "prior_support": bool(prior_support),
            "cooldown_pressure": clamp(_finite_float(_field(row, ("cooldown_pressure",), 0.0), 0.0) or 0.0, 0.0, 1.0),
            "jev_prob": _finite_float(_field(row, ("jev_prob", "jev_probability"), None), None),
            "predicted_p": predicted,
            "exec_sec": _finite_float(_field(row, ("exec_sec", "duration_sec", "duration"), None), None),
            "queue_wait_sec": _finite_float(_field(row, ("queue_wait_sec", "queue_sec"), None), None),
            "total_tokens": _finite_float(_field(row, ("total_tokens", "tokens"), None), None),
        }

    def update_calibration(self, outcomes: Any) -> dict[str, float]:
        """Apply one outcome or an iterable of outcomes online, then refit scaling.

        Calibration pairs use either an explicit row ``predicted_p`` or the
        current pre-update raw structural prediction.  Thus posterior evidence
        and scaling are updated without peeking at the row's realized outcome.
        """
        if outcomes is None:
            rows: list[Any] = []
        elif isinstance(outcomes, Mapping) or not isinstance(outcomes, Iterable):
            rows = [outcomes]
        else:
            rows = list(outcomes)

        for raw_row in rows:
            row = self._normalize_outcome(raw_row)
            key = (row["agent_id"], row["task_class"])
            accepted = row["accepted"]
            executable = not row["censored"] and accepted is not None
            if executable:
                pred = row["predicted_p"]
                if pred is None:
                    pred = float(self.predict_success(
                        agent_id=row["agent_id"],
                        task_class=row["task_class"],
                        n_paths=row["n_paths"],
                        cooldown_pressure=row["cooldown_pressure"],
                        prior_support=row["prior_support"],
                        jev_prob=row["jev_prob"],
                        apply_calibration=False,
                    )["p_exec"])
                y = 1 if accepted else 0
                self.calibration_rows.append((clamp(float(pred), PROB_EPS, 1.0 - PROB_EPS), y))
                del self.calibration_rows[:-self.max_calibration_samples]
                counts = self.cell_counts.setdefault(key, [0.0, 0.0])
                if accepted:
                    counts[0] += 1.0
                else:
                    counts[1] += 1.0

            cd = self.cooldown_counts.setdefault(row["agent_id"], [0.0, 0.0])
            if row["censored"]:
                cd[1] += 1.0
            else:
                cd[0] += 1.0

            if not row["censored"]:
                self._append_sample(self.duration_samples, key, row["exec_sec"])
                self._append_sample(self.queue_samples, key, row["queue_wait_sec"])
                self._append_sample(self.token_samples, key, row["total_tokens"])
            self.outcome_count += 1

        self._refit_scaling()
        return self.calibration_state()

    def _refit_scaling(self) -> None:
        if len(self.calibration_rows) < 4 or len({y for _, y in self.calibration_rows}) < 2:
            if self.calibration_rows:
                preds = [p for p, _ in self.calibration_rows]
                actuals = [y for _, y in self.calibration_rows]
                self.last_metrics = compute_calibration_metrics(preds, actuals)
            return
        preds = [p for p, _ in self.calibration_rows]
        actuals = [y for _, y in self.calibration_rows]
        fitted = fit_calibration_parameters(preds, actuals)
        self.temperature = float(fitted["temperature"])
        self.platt_scale = float(fitted["platt_scale"])
        self.platt_shift = float(fitted["platt_shift"])
        self.last_metrics = compute_calibration_metrics(
            [apply_platt(apply_temperature(p, self.temperature), self.platt_scale, self.platt_shift) for p in preds],
            actuals,
        )

    def calibration_state(self) -> dict[str, float]:
        """Return current online scaling parameters and validation metrics."""
        return {
            "temperature": round(self.temperature, 6),
            "platt_scale": round(self.platt_scale, 6),
            "platt_shift": round(self.platt_shift, 6),
            "brier_score": float(self.last_metrics.get("brier_score", 0.0)),
            "ece": float(self.last_metrics.get("ece", 0.0)),
            "log_loss": float(self.last_metrics.get("log_loss", 0.0)),
            "calibration_n": float(len(self.calibration_rows)),
            "outcome_count": float(self.outcome_count),
            "cells": float(len(self.cell_counts)),
        }


def calibration_fit(outcomes: Any, **kwargs: Any) -> EmpiricalBayesCalibrator:
    """Construct an :class:`EmpiricalBayesCalibrator` and fit it on outcomes."""
    estimator = EmpiricalBayesCalibrator(**kwargs)
    estimator.update_calibration(outcomes)
    return estimator


__all__ = [
    "EmpiricalBayesCalibrator",
    "apply_platt",
    "apply_temperature",
    "brier_score",
    "calibration_fit",
    "compute_calibration_metrics",
    "cost_rate_usd_per_mtok",
    "estimate_duration_cost",
    "estimate_success_probability",
    "estimate_time_and_cost",
    "evaluate_calibration",
    "expected_calibration_error",
    "fit_calibration_parameters",
    "fit_platt",
    "fit_temperature",
    "path_count_logit_penalty",
]
