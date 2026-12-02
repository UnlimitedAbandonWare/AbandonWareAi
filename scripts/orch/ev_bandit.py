#!/usr/bin/env python3
"""Expected-utility scoring, contextual Thompson sampling, and EV task prioritization.

Stdlib-only orchestration helpers. Posteriors are empirical Beta posteriors keyed by
(task_class, agent_id, loadout_id); no numpy or network access is required.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import math
import random
from typing import Any

from scripts.orch.contracts import TaskDescriptor, clamp

DEFAULT_LOADOUT_ID = "default"


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    return float(value)


def _profile_stats(profile: Any) -> Mapping[str, Any]:
    stats = _field(profile, "stats", {})
    return stats if isinstance(stats, Mapping) else {}


def _profile_posterior_mean(profile: Any) -> float:
    posterior_fn = getattr(profile, "posterior_accept_mean", None)
    if callable(posterior_fn):
        return clamp(float(posterior_fn()), 0.0, 1.0)
    alpha = _float(_field(profile, "alpha", 1.0), 1.0)
    beta = _float(_field(profile, "beta", 1.0), 1.0)
    return clamp(alpha / (alpha + beta), 0.0, 1.0) if alpha + beta > 0.0 else 0.5


def _profile_observations(profile: Any) -> float:
    alpha = _float(_field(profile, "alpha", 1.0), 1.0)
    beta = _float(_field(profile, "beta", 1.0), 1.0)
    effective_n = _float(_field(profile, "effective_n", 0.0), 0.0)
    return max(0.0, effective_n, alpha + beta - 2.0)


def _profile_stat(profile: Any, name: str, default: float = 50.0) -> float:
    return clamp(_float(_profile_stats(profile).get(name, default), default), 0.0, 100.0)


def _token_cost_multiplier(profile: Any) -> float:
    """Relative scarcity multiplier for token burn; subscription/OAuth lanes are not zero-cost."""
    text = " ".join(
        str(_field(profile, key, "") or "").lower()
        for key in ("agent_family", "model", "agent_id")
    )
    freeish = any(k in text for k in ("oauth", "luna", "gpt-6.2-sol", "swe-2", "codex", "devin"))
    paidish = any(k in text for k in ("paid", "remote_api", "openai", "anthropic", "gemini", "api"))
    if paidish and not freeish:
        return 1.30
    if any(k in text for k in ("ollama", "local")):
        return 0.80
    return 1.0


def expected_utility_components(
    task: TaskDescriptor,
    profile: Any,
    est_p: float,
    est_dur_s: float,
    est_wait_s: float,
    est_tokens: float,
    rework_p: float,
    cooldown_risk: float,
) -> dict[str, float]:
    """Return the additive multi-objective utility breakdown for one task/agent estimate.

    Objectives are successful completion value, active duration cost, queue wait cost,
    token scarcity cost, expected rework cost, cooldown risk, and deadline overrun risk.
    The external success estimate is lightly regularized toward the profile's empirical
    posterior only in proportion to that profile's observation count.
    """
    priority = int(_field(task, "priority", 2) or 2)
    base_value = {0: 100.0, 1: 70.0, 2: 45.0, 3: 30.0}.get(
        priority, max(15.0, 45.0 - 5.0 * priority)
    )
    difficulty = str(_field(task, "difficulty", "medium") or "medium").lower()
    difficulty_mult = {"low": 0.85, "medium": 1.0, "high": 1.2}.get(difficulty, 1.0)
    value = base_value * difficulty_mult

    p_raw = clamp(float(est_p), 0.0, 1.0)
    obs_n = _profile_observations(profile)
    evidence = clamp(obs_n / (obs_n + 8.0), 0.0, 1.0) if obs_n > 0.0 else 0.0
    posterior_mean = _profile_posterior_mean(profile)
    p_eff = clamp(p_raw + 0.25 * evidence * (posterior_mean - p_raw), 0.0, 1.0)

    defense_rel = clamp((_profile_stat(profile, "defense") - 50.0) / 50.0, -1.0, 1.0)
    sustain_rel = clamp((_profile_stat(profile, "sustain") - 50.0) / 50.0, -1.0, 1.0)
    rework_eff = clamp(float(rework_p), 0.0, 1.0) * clamp(1.0 - 0.25 * defense_rel, 0.75, 1.25)
    cooldown_eff = clamp(float(cooldown_risk), 0.0, 1.0) * clamp(1.0 - 0.25 * sustain_rel, 0.75, 1.25)
    rework_eff = clamp(rework_eff, 0.0, 1.0)
    cooldown_eff = clamp(cooldown_eff, 0.0, 1.0)

    dur_s = max(0.0, float(est_dur_s))
    wait_s = max(0.0, float(est_wait_s))
    total_s = dur_s + wait_s
    tokens = max(0.0, float(est_tokens))

    success_gain = value * p_eff
    rework_cost = (0.35 * value) * rework_eff * (1.0 - 0.5 * p_eff)
    duration_cost = 8.0 * (dur_s / 600.0)
    wait_cost = 3.0 * (wait_s / 600.0)
    token_cost = 4.0 * (tokens / 1_500_000.0) * _token_cost_multiplier(profile)
    cooldown_cost = 20.0 * cooldown_eff

    deadline_penalty = 0.0
    deadline = _field(task, "deadline_sec", None)
    if deadline is not None and float(deadline) > 0.0 and total_s > float(deadline):
        overrun = (total_s - float(deadline)) / float(deadline)
        deadline_penalty = 25.0 * min(2.0, max(0.0, overrun))

    utility = (
        success_gain
        - rework_cost
        - duration_cost
        - wait_cost
        - token_cost
        - cooldown_cost
        - deadline_penalty
    )
    return {
        "value": value,
        "p_input": p_raw,
        "p_effective": p_eff,
        "profile_evidence": evidence,
        "profile_posterior_mean": posterior_mean,
        "success_gain": success_gain,
        "rework_cost": rework_cost,
        "duration_cost": duration_cost,
        "wait_cost": wait_cost,
        "token_cost": token_cost,
        "cooldown_cost": cooldown_cost,
        "deadline_penalty": deadline_penalty,
        "rework_effective": rework_eff,
        "cooldown_effective": cooldown_eff,
        "utility": utility,
    }


def compute_expected_utility(
    task: TaskDescriptor,
    profile: Any,
    est_p: float,
    est_dur_s: float,
    est_wait_s: float,
    est_tokens: float,
    rework_p: float,
    cooldown_risk: float,
) -> float:
    """Compute scalar expected utility for a task/profile estimate.

    Higher is better. The same additive components are exposed by
    expected_utility_components for auditability.
    """
    return round(
        expected_utility_components(
            task, profile, est_p, est_dur_s, est_wait_s, est_tokens, rework_p, cooldown_risk
        )["utility"],
        4,
    )


@dataclass(frozen=True)
class ArmRef:
    """A contextual bandit arm: an agent paired with a concrete loadout."""

    agent_id: str
    loadout_id: str = DEFAULT_LOADOUT_ID
    cost_penalty: float = 0.0


@dataclass
class BetaArmState:
    """Mutable empirical Beta posterior with an observation-count surrogate."""

    alpha: float
    beta: float
    observations: float = 0.0

    @property
    def mean(self) -> float:
        return self.alpha / (self.alpha + self.beta) if self.alpha + self.beta > 0.0 else 0.5

    def to_dict(self) -> dict[str, float]:
        return {
            "alpha": round(self.alpha, 6),
            "beta": round(self.beta, 6),
            "mean": round(self.mean, 6),
            "obs_count": round(self.observations, 6),
        }


def arm_key(agent_id: str, loadout_id: str = DEFAULT_LOADOUT_ID) -> str:
    return f"{agent_id}::{loadout_id or DEFAULT_LOADOUT_ID}"


def _normalize_arm(raw: Any) -> ArmRef:
    if isinstance(raw, ArmRef):
        return raw
    if isinstance(raw, Mapping):
        agent = raw.get("agent_id") or raw.get("agent") or raw.get("arm") or raw.get("arm_id")
        loadout = raw.get("loadout_id") or raw.get("loadout") or DEFAULT_LOADOUT_ID
        return ArmRef(str(agent), str(loadout or DEFAULT_LOADOUT_ID), _float(raw.get("cost_penalty", 0.0), 0.0))
    if isinstance(raw, (tuple, list)) and len(raw) >= 2:
        cost = _float(raw[2], 0.0) if len(raw) >= 3 else 0.0
        return ArmRef(str(raw[0]), str(raw[1] or DEFAULT_LOADOUT_ID), cost)
    return ArmRef(str(raw), DEFAULT_LOADOUT_ID, 0.0)


class ContextualThompsonMAB:
    """Contextual Thompson sampler over empirical Beta posteriors.

    Posterior keys are exactly (task_class, agent_id, loadout_id). ``seed`` makes the
    sampling sequence deterministic. ``cold_start_floor`` is a temporary minimum sample
    value for arms with less than ``cold_start_observations`` observations, preventing a
    first unlucky draw from starving a new loadout. ``forgetting_factor`` discounts old
    evidence toward the prior before each uncensored reward; 1.0 is stationary Beta
    updating, while lower values adapt faster to non-stationary reward distributions.
    """

    def __init__(
        self,
        *,
        seed: int | None = None,
        prior_alpha: float = 1.0,
        prior_beta: float = 1.0,
        cold_start_floor: float = 0.20,
        cold_start_observations: float = 1.0,
        forgetting_factor: float = 0.98,
    ) -> None:
        self._rng = random.Random(seed)
        self.prior_alpha = max(1e-3, float(prior_alpha))
        self.prior_beta = max(1e-3, float(prior_beta))
        self.cold_start_floor = clamp(float(cold_start_floor), 0.0, 0.95)
        self.cold_start_observations = max(0.0, float(cold_start_observations))
        self.forgetting_factor = clamp(float(forgetting_factor), 0.50, 1.0)
        self._arms: dict[tuple[str, str, str], BetaArmState] = {}
        self.history: list[dict[str, Any]] = []

    @staticmethod
    def key(task_class: str, agent_id: str, loadout_id: str = DEFAULT_LOADOUT_ID) -> tuple[str, str, str]:
        return (str(task_class), str(agent_id), str(loadout_id or DEFAULT_LOADOUT_ID))

    def ensure_arm(
        self,
        task_class: str,
        agent_id: str,
        loadout_id: str = DEFAULT_LOADOUT_ID,
        *,
        alpha: float | None = None,
        beta: float | None = None,
        observations: float = 0.0,
    ) -> BetaArmState:
        key = self.key(task_class, agent_id, loadout_id)
        if key not in self._arms:
            self._arms[key] = BetaArmState(
                max(1e-3, float(alpha if alpha is not None else self.prior_alpha)),
                max(1e-3, float(beta if beta is not None else self.prior_beta)),
                max(0.0, float(observations)),
            )
        return self._arms[key]

    def get_arm_state(
        self, task_class: str, agent_id: str, loadout_id: str = DEFAULT_LOADOUT_ID
    ) -> dict[str, float]:
        return self.ensure_arm(task_class, agent_id, loadout_id).to_dict()

    def record_reward(
        self,
        task_class: str,
        agent_id: str,
        loadout_id: str = DEFAULT_LOADOUT_ID,
        reward: float = 0.0,
        *,
        weight: float = 1.0,
        censored: bool = False,
    ) -> dict[str, float]:
        """Record a fractional or binary reward in [0, 1] for one contextual arm."""
        state = self.ensure_arm(task_class, agent_id, loadout_id)
        if censored:
            out = state.to_dict()
            out["censored"] = 1.0
            return out
        w = max(0.0, float(weight))
        if self.forgetting_factor < 1.0:
            ff = self.forgetting_factor
            state.alpha = self.prior_alpha + (state.alpha - self.prior_alpha) * ff
            state.beta = self.prior_beta + (state.beta - self.prior_beta) * ff
            state.observations *= ff
        r = clamp(float(reward), 0.0, 1.0)
        state.alpha += r * w
        state.beta += (1.0 - r) * w
        state.observations += w
        out = state.to_dict()
        out["censored"] = 0.0
        return out

    @staticmethod
    def _penalty_for(cost_penalties: Mapping[Any, float] | None, arm: ArmRef) -> float:
        if not cost_penalties:
            return arm.cost_penalty
        tuple_key = (arm.agent_id, arm.loadout_id)
        joined_key = arm_key(arm.agent_id, arm.loadout_id)
        for key in (tuple_key, joined_key, arm.agent_id):
            if key in cost_penalties:
                return arm.cost_penalty + _float(cost_penalties[key], 0.0)
        return arm.cost_penalty

    def select_arm_thompson(
        self,
        task_class: str,
        arms: Sequence[Any],
        *,
        cost_penalties: Mapping[Any, float] | None = None,
        rng: random.Random | None = None,
    ) -> dict[str, Any]:
        """Sample each arm's Beta posterior and return the highest-scoring contextual arm."""
        normalized: dict[tuple[str, str], ArmRef] = {}
        for raw in arms:
            arm = _normalize_arm(raw)
            normalized.setdefault((arm.agent_id, arm.loadout_id), arm)
        candidates = [normalized[key] for key in sorted(normalized)]
        if not candidates:
            return {
                "task_class": str(task_class),
                "arm_id": None,
                "agent_id": None,
                "loadout_id": None,
                "abstained": True,
                "reason": "no_arms",
            }

        sampler = rng if rng is not None else self._rng
        rows: list[dict[str, Any]] = []
        for arm in candidates:
            state = self.ensure_arm(task_class, arm.agent_id, arm.loadout_id)
            sample = sampler.betavariate(max(1e-3, state.alpha), max(1e-3, state.beta))
            floor_applied = False
            if state.observations < self.cold_start_observations and self.cold_start_observations > 0.0:
                remaining = 1.0 - clamp(state.observations / self.cold_start_observations, 0.0, 1.0)
                floor = self.cold_start_floor * remaining
                if sample < floor:
                    sample = floor
                    floor_applied = True
            penalty = self._penalty_for(cost_penalties, arm)
            rows.append(
                {
                    "arm": arm,
                    "state": state,
                    "sample": sample,
                    "penalty": penalty,
                    "score": sample - penalty,
                    "cold_start_floor_applied": floor_applied,
                }
            )

        best = max(rows, key=lambda row: (row["score"], row["arm"].agent_id, row["arm"].loadout_id))
        best_arm: ArmRef = best["arm"]
        best_state: BetaArmState = best["state"]
        sampled_values = {
            arm_key(row["arm"].agent_id, row["arm"].loadout_id): round(row["sample"], 6)
            for row in rows
        }
        rec = {
            "task_class": str(task_class),
            "arm_id": arm_key(best_arm.agent_id, best_arm.loadout_id),
            "agent_id": best_arm.agent_id,
            "loadout_id": best_arm.loadout_id,
            "abstained": False,
            "sample": round(best["sample"], 6),
            "cost_penalty": round(best["penalty"], 6),
            "score": round(best["score"], 6),
            "posterior": best_state.to_dict(),
            "sampled_values": sampled_values,
            "cold_start_floor_applied": bool(best["cold_start_floor_applied"]),
            "reason": "thompson_sample",
        }
        self.history.append({k: v for k, v in rec.items() if k != "posterior"})
        return rec

    select = select_arm_thompson


def select_arm_thompson(
    task_class: str,
    arms: Sequence[Any],
    *,
    bandit: ContextualThompsonMAB | None = None,
    seed: int | None = None,
    prior_alpha: float = 1.0,
    prior_beta: float = 1.0,
    cold_start_floor: float = 0.20,
    cold_start_observations: float = 1.0,
    forgetting_factor: float = 0.98,
    posteriors: Mapping[tuple[str, str, str], Mapping[str, float]] | None = None,
    cost_penalties: Mapping[Any, float] | None = None,
) -> dict[str, Any]:
    """Functional convenience wrapper around ContextualThompsonMAB.select_arm_thompson."""
    local = bandit or ContextualThompsonMAB(
        seed=seed,
        prior_alpha=prior_alpha,
        prior_beta=prior_beta,
        cold_start_floor=cold_start_floor,
        cold_start_observations=cold_start_observations,
        forgetting_factor=forgetting_factor,
    )
    if posteriors:
        for key, state in posteriors.items():
            if len(key) != 3:
                continue
            local.ensure_arm(
                key[0],
                key[1],
                key[2],
                alpha=_float(state.get("alpha"), prior_alpha),
                beta=_float(state.get("beta"), prior_beta),
                observations=_float(state.get("observations", state.get("obs_count", 0.0)), 0.0),
            )
    return local.select_arm_thompson(task_class, arms, cost_penalties=cost_penalties)


@dataclass
class TaskEVEstimate:
    """One task/agent EV estimate used by prioritize_tasks."""

    task: TaskDescriptor
    profile: Any
    est_p: float
    est_dur_s: float
    est_wait_s: float = 0.0
    est_tokens: float = 0.0
    rework_p: float = 0.2
    cooldown_risk: float = 0.0
    agent_id: str | None = None
    loadout_id: str = DEFAULT_LOADOUT_ID


def _coerce_task(raw: Any) -> TaskDescriptor:
    if isinstance(raw, TaskDescriptor):
        return raw
    if isinstance(raw, Mapping):
        return TaskDescriptor.normalize(dict(raw))
    raise TypeError(f"task must be TaskDescriptor or mapping, got {type(raw).__name__}")


def _coerce_estimate(raw: Any) -> TaskEVEstimate:
    if isinstance(raw, TaskEVEstimate):
        return raw
    if isinstance(raw, Mapping):
        profile = raw.get("profile")
        return TaskEVEstimate(
            task=_coerce_task(raw.get("task")),
            profile=profile,
            est_p=_float(raw.get("est_p", raw.get("p", 0.5)), 0.5),
            est_dur_s=_float(raw.get("est_dur_s", raw.get("duration_s", 600.0)), 600.0),
            est_wait_s=_float(raw.get("est_wait_s", raw.get("wait_s", 0.0)), 0.0),
            est_tokens=_float(raw.get("est_tokens", raw.get("tokens", 0.0)), 0.0),
            rework_p=_float(raw.get("rework_p", 0.2), 0.2),
            cooldown_risk=_float(raw.get("cooldown_risk", 0.0), 0.0),
            agent_id=raw.get("agent_id") or _field(profile, "agent_id"),
            loadout_id=str(raw.get("loadout_id") or DEFAULT_LOADOUT_ID),
        )
    if isinstance(raw, (tuple, list)) and len(raw) >= 8:
        return TaskEVEstimate(
            task=_coerce_task(raw[0]),
            profile=raw[1],
            est_p=_float(raw[2], 0.5),
            est_dur_s=_float(raw[3], 600.0),
            est_wait_s=_float(raw[4], 0.0),
            est_tokens=_float(raw[5], 0.0),
            rework_p=_float(raw[6], 0.2),
            cooldown_risk=_float(raw[7], 0.0),
            agent_id=_field(raw[1], "agent_id"),
        )
    raise TypeError(f"unsupported task estimate type {type(raw).__name__}")


def prioritize_tasks(
    estimates: Sequence[Any],
    *,
    bandit: ContextualThompsonMAB | None = None,
    posterior_blend: float = 0.50,
) -> list[dict[str, Any]]:
    """Rank task/agent estimates by expected utility, optionally adapting to bandit evidence.

    When a bandit is supplied and an estimate names agent_id/loadout_id, the empirical
    posterior mean for (task_class, agent_id, loadout_id) is blended into est_p in
    proportion to posterior observations. Re-running this function after new rewards is
    the intended dynamic reprioritization loop.
    """
    blend = clamp(float(posterior_blend), 0.0, 1.0)
    rows: list[dict[str, Any]] = []
    for index, raw in enumerate(estimates):
        est = _coerce_estimate(raw)
        task = est.task
        agent_id = est.agent_id or _field(est.profile, "agent_id")
        loadout_id = est.loadout_id or DEFAULT_LOADOUT_ID
        adjusted_p = clamp(float(est.est_p), 0.0, 1.0)
        posterior_mean = None
        posterior_obs = 0.0
        posterior_weight = 0.0
        if bandit is not None and agent_id:
            state = bandit.get_arm_state(task.task_class, str(agent_id), loadout_id)
            posterior_mean = float(state["mean"])
            posterior_obs = float(state["obs_count"])
            posterior_weight = blend * clamp(posterior_obs / (posterior_obs + 5.0), 0.0, 1.0)
            adjusted_p = clamp(
                adjusted_p + posterior_weight * (posterior_mean - adjusted_p), 0.0, 1.0
            )
        components = expected_utility_components(
            task,
            est.profile,
            adjusted_p,
            est.est_dur_s,
            est.est_wait_s,
            est.est_tokens,
            est.rework_p,
            est.cooldown_risk,
        )
        rows.append(
            {
                "input_index": index,
                "rank": 0,
                "worker": task.worker,
                "task": task,
                "task_class": task.task_class,
                "agent_id": str(agent_id) if agent_id else None,
                "loadout_id": loadout_id,
                "est_p_input": round(float(est.est_p), 6),
                "est_p_adjusted": round(adjusted_p, 6),
                "bandit_posterior_mean": posterior_mean,
                "bandit_posterior_obs": posterior_obs,
                "bandit_posterior_weight": round(posterior_weight, 6),
                "expected_utility": round(components["utility"], 4),
                "utility_components": {k: round(v, 6) for k, v in components.items()},
                "est_dur_s": float(est.est_dur_s),
                "est_wait_s": float(est.est_wait_s),
                "est_tokens": float(est.est_tokens),
            }
        )

    def _sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
        task = row["task"]
        deadline = task.deadline_sec if task.deadline_sec is not None else math.inf
        return (
            -float(row["expected_utility"]),
            int(task.priority),
            float(deadline),
            float(row["est_wait_s"]) + float(row["est_dur_s"]),
            str(row["worker"]),
            str(row["agent_id"] or ""),
        )

    rows.sort(key=_sort_key)
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


prioritize_tasks_by_ev = prioritize_tasks
