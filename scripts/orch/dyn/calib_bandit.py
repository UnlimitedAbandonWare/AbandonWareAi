#!/usr/bin/env python3
"""Calibrated Bayesian probability, latency/cost, utility, and MAB selection.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe, zero fake random priors.
"""
from __future__ import annotations

import math
import random
from typing import Any

from scripts.orch.contracts import AgentCapabilityProfile, TaskDescriptor, clamp

_PROB_EPS = 1e-5
_COST_PER_MTOK_USD: dict[str, float] = {
    "devin": 0.0,
    "codex": 0.0,
    "agy": 0.0,
    "local": 0.0,
    "ollama": 0.0,
    "jev": 0.50,
    "api": 1.50,
    "paid": 1.50,
}


def _logit(p: float) -> float:
    pc = clamp(p, _PROB_EPS, 1.0 - _PROB_EPS)
    return math.log(pc / (1.0 - pc))


def _sigmoid(z: float) -> float:
    zc = clamp(z, -30.0, 30.0)
    return 1.0 / (1.0 + math.exp(-zc))


def _observed_count(profile: AgentCapabilityProfile) -> float:
    beta_obs = max(0.0, float(profile.alpha) + float(profile.beta) - 2.0)
    return max(0.0, float(profile.effective_n), beta_obs)


def _path_penalty_logit(profile: AgentCapabilityProfile, n_paths: int, prior_support_used: bool) -> float:
    if n_paths <= 1:
        return 0.0
    if n_paths < 4:
        return 0.0 if prior_support_used else 0.10 * (n_paths - 1)
    if prior_support_used:
        syn = clamp((float(profile.stats.get("synergy", 50.0)) - 50.0) / 50.0, -1.0, 1.0)
        return max(0.0, 0.18 + 0.05 * (n_paths - 4) - 0.15 * syn)
    return 0.90 + 0.25 * (n_paths - 4)


def estimate_success_probability(
    profile: AgentCapabilityProfile,
    task: TaskDescriptor,
    *,
    cooldown_pressure: float = 0.0,
    prior_support_used: bool = False,
    jev_prob: float | None = None,
    temperature: float = 1.0,
) -> dict[str, Any]:
    """Compute calibrated execution probability, availability, and support density."""
    p_beta = clamp(profile.posterior_accept_mean(), _PROB_EPS, 1.0 - _PROB_EPS)
    obs_n = _observed_count(profile)
    n_paths = len(task.allowed_paths)
    diff_adj = {"low": 0.15, "medium": 0.0, "high": -0.25}.get(task.difficulty, 0.0)
    stat_key = "attack" if task.access in ("edit", "write") else "support"
    stat_adj = 0.25 * clamp((float(profile.stats.get(stat_key, 50.0)) - 50.0) / 50.0, -1.0, 1.0)
    fail_pen = 0.35 * min(4, max(0, int(task.repeated_failures)))
    path_pen = _path_penalty_logit(profile, n_paths, prior_support_used)
    logit_exec = _logit(p_beta) + diff_adj + stat_adj - path_pen - fail_pen

    temp = clamp(float(temperature), 0.1, 10.0)
    if jev_prob is not None:
        w_jev = clamp(0.45 / (1.0 + obs_n / 10.0), 0.18, 0.45)
        blended_logit = ((1.0 - w_jev) * logit_exec + w_jev * _logit(float(jev_prob))) / temp
    else:
        blended_logit = logit_exec / temp
    p_exec = clamp(_sigmoid(blended_logit), 0.0, 1.0)

    cd_obs = max(0.0, float(profile.cooldown_alpha) + float(profile.cooldown_beta) - 2.0)
    cd_base = profile.cooldown_survival_mean() if cd_obs > 1e-6 else 0.95
    cp = clamp(float(cooldown_pressure), 0.0, 1.0)
    availability = clamp(cd_base * (1.0 - 0.65 * cp), 0.02, 1.0)
    p_effective = clamp(p_exec * availability, 0.0, 1.0)

    raw_density = clamp(obs_n / (obs_n + 5.0), 0.0, 1.0)
    if n_paths >= 4 and not prior_support_used:
        raw_density *= 0.75
    abstain = raw_density < 0.20
    return {
        "p_exec": round(p_exec, 6),
        "availability": round(availability, 6),
        "p_effective": round(p_effective, 6),
        "support_density": round(raw_density, 6),
        "abstain_off_support": abstain,
    }


def _cost_rate_usd_per_mtok(profile: AgentCapabilityProfile) -> float:
    fam = str(profile.agent_family or "").strip().lower()
    mod = str(profile.model or "").strip().lower()
    if any(k in mod for k in ("swe-2", "gpt-6.2-sol", "luna", "oauth", "ollama")):
        return 0.0
    if "jev" in mod or fam == "jev":
        return _COST_PER_MTOK_USD["jev"]
    if fam in _COST_PER_MTOK_USD:
        return _COST_PER_MTOK_USD[fam]
    return _COST_PER_MTOK_USD["api"] if "api" in mod else 0.0


def estimate_time_and_cost(
    profile: AgentCapabilityProfile,
    task: TaskDescriptor,
    *,
    queue_depth: int = 0,
    cooldown_remaining_sec: float = 0.0,
) -> dict[str, float]:
    """Estimate queue wait, p50/p90 execution duration, tokens, and USD cost."""
    wait_sec = max(0.0, float(cooldown_remaining_sec)) + max(0, int(queue_depth)) * 30.0
    diff_scale = {"low": 0.65, "medium": 1.0, "high": 1.45}.get(task.difficulty, 1.0)
    access_scale = 0.65 if str(task.access).startswith("read") else 1.0
    path_scale = 1.0 + 0.12 * max(0, len(task.allowed_paths) - 1)
    spd = float(profile.stats.get("attack_speed", 50.0))
    speed_scale = clamp(1.0 - 0.25 * ((spd - 50.0) / 50.0), 0.65, 1.35)
    mult = diff_scale * access_scale * path_scale * speed_scale

    p50 = max(5.0, float(profile.dur_p50_sec) * mult)
    p90 = max(p50 * 1.15, float(profile.dur_p90_sec) * mult)
    cache_factor = clamp(1.15 - 0.003 * float(profile.cache_hit_mean), 0.70, 1.15)
    est_tokens = max(500.0, float(profile.tokens_mean) * mult * cache_factor)
    rate = _cost_rate_usd_per_mtok(profile)
    est_cost = (est_tokens / 1_000_000.0) * rate
    return {
        "est_queue_wait_sec": round(wait_sec, 3),
        "est_exec_p50_sec": round(p50, 3),
        "est_exec_p90_sec": round(p90, 3),
        "est_total_sec": round(wait_sec + p50, 3),
        "est_tokens": round(est_tokens, 2),
        "est_cost_usd": round(est_cost, 6),
    }


def compute_calibration_metrics(
    preds: list[float],
    actuals: list[int],
    bins: int = 10,
) -> dict[str, float]:
    """Compute Brier score, Expected Calibration Error (ECE), log-loss, and n."""
    if len(preds) != len(actuals):
        raise ValueError("preds and actuals must have identical length")
    n = len(preds)
    if n == 0:
        return {"brier_score": 0.0, "ece": 0.0, "log_loss": 0.0, "n": 0.0}
    n_bins = max(1, int(bins))
    brier_sum = 0.0
    loss_sum = 0.0
    bin_preds: list[list[float]] = [[] for _ in range(n_bins)]
    bin_acts: list[list[float]] = [[] for _ in range(n_bins)]

    for raw_p, raw_y in zip(preds, actuals):
        p = clamp(float(raw_p), _PROB_EPS, 1.0 - _PROB_EPS)
        y = 1.0 if int(raw_y) > 0 else 0.0
        brier_sum += (p - y) ** 2
        loss_sum -= y * math.log(p) + (1.0 - y) * math.log(1.0 - p)
        idx = min(n_bins - 1, int(p * n_bins))
        bin_preds[idx].append(p)
        bin_acts[idx].append(y)

    ece = 0.0
    for bp, ba in zip(bin_preds, bin_acts):
        if bp:
            ece += (len(bp) / n) * abs((sum(ba) / len(ba)) - (sum(bp) / len(bp)))
    return {
        "brier_score": round(brier_sum / n, 6),
        "ece": round(ece, 6),
        "log_loss": round(loss_sum / n, 6),
        "n": float(n),
    }


def fit_temperature(preds: list[float], actuals: list[int]) -> float:
    """Grid-search temperature in [0.5, 3.0] minimizing holdout LogLoss + Brier."""
    if not preds or len(preds) != len(actuals):
        return 1.0
    logits = [_logit(float(p)) for p in preds]
    best_t = 1.0
    best_obj = float("inf")
    candidates = [round(0.5 + 0.02 * i, 4) for i in range(126)]
    if 1.0 not in candidates:
        candidates.append(1.0)
    for temp in candidates:
        scaled = [_sigmoid(z / temp) for z in logits]
        m = compute_calibration_metrics(scaled, actuals)
        obj = m["log_loss"] + 0.5 * m["brier_score"]
        tie_cur = abs(temp - 1.0)
        tie_best = abs(best_t - 1.0)
        if obj < best_obj - 1e-12 or (abs(obj - best_obj) <= 1e-12 and tie_cur < tie_best):
            best_obj = obj
            best_t = temp
    return best_t


def apply_platt(prob: float, scale: float = 1.0, shift: float = 0.0) -> float:
    """Apply calibrated logistic scale and intercept shift to a probability."""
    return clamp(_sigmoid(scale * _logit(float(prob)) + shift), _PROB_EPS, 1.0 - _PROB_EPS)


def fit_platt(preds: list[float], actuals: list[int]) -> tuple[float, float]:
    """Grid-search logistic (scale, shift) minimizing holdout LogLoss + Brier."""
    if not preds or len(preds) != len(actuals) or len(set(actuals)) < 2:
        return 1.0, 0.0
    logits = [_logit(float(p)) for p in preds]
    base_rate = clamp(sum(actuals) / len(actuals), 0.02, 0.98)
    mean_logit = sum(logits) / len(logits)
    best_pair, best_obj = (1.0, 0.0), float("inf")
    for scale in (0.4, 0.65, 0.85, 1.0, 1.25):
        center_shift = _logit(base_rate) - scale * mean_logit
        for d_shift in (-0.4, -0.15, 0.0, 0.15, 0.4):
            shift = round(center_shift + d_shift, 4)
            probs = [_sigmoid(scale * z + shift) for z in logits]
            m = compute_calibration_metrics(probs, actuals)
            obj = m["log_loss"] + 0.5 * m["brier_score"]
            if obj < best_obj - 1e-12:
                best_obj, best_pair = obj, (scale, shift)
    return best_pair


def compute_expected_utility(
    task: TaskDescriptor,
    p_effective: float,
    est_total_sec: float,
    est_tokens: float,
    rework_p: float,
    cooldown_risk: float,
) -> float:
    """Compute scalar expected utility balancing success gain against time/token/cooldown costs."""
    prio_val = {0: 100.0, 1: 70.0, 2: 45.0, 3: 30.0}.get(
        int(task.priority), max(15.0, 45.0 - 5.0 * int(task.priority))
    )
    diff_mult = {"low": 0.85, "medium": 1.0, "high": 1.2}.get(task.difficulty, 1.0)
    value = prio_val * diff_mult
    p_eff = clamp(float(p_effective), 0.0, 1.0)
    rw_p = clamp(float(rework_p), 0.0, 1.0)
    cd_r = clamp(float(cooldown_risk), 0.0, 1.0)

    gain = value * p_eff
    rework_cost = (0.35 * value) * rw_p * (1.0 - 0.5 * p_eff)
    time_pen = 8.0 * (max(0.0, float(est_total_sec)) / 600.0)
    if task.deadline_sec and task.deadline_sec > 0.0 and est_total_sec > task.deadline_sec:
        overrun = (est_total_sec - task.deadline_sec) / task.deadline_sec
        time_pen += 25.0 * min(2.0, max(0.0, overrun))
    token_pen = 4.0 * (max(0.0, float(est_tokens)) / 1_500_000.0)
    cd_pen = 20.0 * cd_r
    return round(gain - rework_cost - time_pen - token_pen - cd_pen, 4)


class ContextualThompsonBandit:
    """Empirical Beta-Bernoulli Thompson Sampling bandit per (task_class, arm_id)."""

    def __init__(
        self,
        *,
        seed: int = 42,
        min_support_density: float = 0.15,
        prior_alpha: float = 1.0,
        prior_beta: float = 1.0,
        mc_propensity_samples: int = 64,
    ) -> None:
        self._rng = random.Random(seed)
        self.min_support_density = clamp(float(min_support_density), 0.0, 1.0)
        self.prior_alpha = max(1e-3, float(prior_alpha))
        self.prior_beta = max(1e-3, float(prior_beta))
        self.mc_propensity_samples = max(8, int(mc_propensity_samples))
        self._arms: dict[tuple[str, str], list[float]] = {}
        self.history: list[dict[str, Any]] = []

    def ensure_arm(
        self,
        task_class: str,
        arm_id: str,
        *,
        alpha: float | None = None,
        beta: float | None = None,
        effective_n: float = 0.0,
    ) -> list[float]:
        """Register (task_class, arm_id) using empirical profile priors if absent."""
        key = (str(task_class), str(arm_id))
        if key not in self._arms:
            a = max(1e-3, float(alpha if alpha is not None else self.prior_alpha))
            b = max(1e-3, float(beta if beta is not None else self.prior_beta))
            obs = max(0.0, float(effective_n), (a - self.prior_alpha) + (b - self.prior_beta))
            self._arms[key] = [a, b, obs]
        return self._arms[key]

    def support_density(self, task_class: str, arm_id: str) -> float:
        """Compute empirical support density in [0, 1] for an arm."""
        state = self._arms.get((str(task_class), str(arm_id)))
        if not state:
            return 0.0
        obs = max(0.0, state[2], (state[0] + state[1]) - (self.prior_alpha + self.prior_beta))
        return clamp(obs / (obs + 5.0), 0.0, 1.0)

    def _estimate_propensity(self, task_class: str, eligible: list[str], chosen: str) -> float:
        if len(eligible) <= 1:
            return 1.0
        local_rng = random.Random(self._rng.randrange(1 << 30))
        wins = 0
        for _ in range(self.mc_propensity_samples):
            best_arm = eligible[0]
            best_val = -1.0
            for arm in eligible:
                a, b, _ = self.ensure_arm(task_class, arm)
                val = local_rng.betavariate(a, b)
                if val > best_val:
                    best_val = val
                    best_arm = arm
            if best_arm == chosen:
                wins += 1
        return clamp((wins + 0.5) / (self.mc_propensity_samples + 1.0), 0.01, 1.0)

    def select(
        self,
        task_class: str,
        arm_ids: list[str],
        *,
        support_densities: dict[str, float] | None = None,
        cost_penalties: dict[str, float] | None = None,
        force_fallback: bool = False,
    ) -> dict[str, Any]:
        """Sample Beta posteriors per candidate arm (with optional cost penalty), logging propensity."""
        if not arm_ids:
            return {"task_class": task_class, "arm_id": None, "abstained": True, "fallback_used": False, "propensity": 0.0, "reason": "no_arms"}
        sd_map = {
            arm: clamp(float(support_densities[arm]), 0.0, 1.0)
            if support_densities and arm in support_densities
            else self.support_density(task_class, arm)
            for arm in arm_ids
        }
        eligible = [arm for arm in arm_ids if sd_map[arm] >= self.min_support_density]
        fallback_used = False
        if not eligible:
            if not force_fallback:
                rec = {"task_class": task_class, "arm_id": None, "abstained": True, "fallback_used": False, "propensity": 0.0, "support_densities": sd_map, "reason": "low_support_density"}
                self.history.append(rec)
                return rec
            eligible = list(arm_ids)
            fallback_used = True

        pens = cost_penalties or {}
        samples = {arm: self._rng.betavariate(*self.ensure_arm(task_class, arm)[:2]) for arm in eligible}
        chosen = max(eligible, key=lambda a: samples[a] - float(pens.get(a, 0.0)))
        propensity = self._estimate_propensity(task_class, eligible, chosen)
        rec = {
            "task_class": task_class,
            "arm_id": chosen,
            "abstained": False,
            "fallback_used": fallback_used,
            "propensity": round(propensity, 6),
            "sampled_values": {k: round(v, 6) for k, v in samples.items()},
            "support_densities": sd_map,
            "reason": "forced_fallback" if fallback_used else "thompson_sample",
        }
        self.history.append(rec)
        return rec

    select_arm = select

    def record_reward(
        self,
        task_class: str,
        arm_id: str,
        reward_01: float,
        censored: bool = False,
    ) -> dict[str, float]:
        """Update arm posterior; censored events skip failure penalties."""
        state = self.ensure_arm(task_class, arm_id)
        if not censored:
            r = clamp(float(reward_01), 0.0, 1.0)
            state[0] += r
            state[1] += 1.0 - r
            state[2] += 1.0
        mean = state[0] / (state[0] + state[1])
        return {"alpha": round(state[0], 6), "beta": round(state[1], 6), "mean": round(mean, 6), "obs_count": state[2], "censored": float(bool(censored))}

    def get_arm_state(self, task_class: str, arm_id: str) -> dict[str, float]:
        """Return current posterior parameters and mean for (task_class, arm_id)."""
        a, b, obs = self.ensure_arm(task_class, arm_id)
        return {"alpha": a, "beta": b, "mean": a / (a + b), "obs_count": obs}
