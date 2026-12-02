#!/usr/bin/env python3
"""Progressive 8-stat empirical-Bayes capability store for orchestration agents.

The store consumes redacted TelemetryObservation rows, ages evidence with an
exponential half-life, keeps infrastructure censoring out of execution success
posteriors, and persists the resulting capability matrix as atomically replaced
UTF-8 JSON.  It is stdlib-only and Python 3.11 ``-B`` safe.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sys
from typing import Any
import uuid

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.orch.contracts import (  # noqa: E402
    AgentCapabilityProfile,
    SCHEMA_VERSION,
    STAT_NAMES,
    TaskDescriptor,
    TelemetryObservation,
    clamp,
    now_utc_iso,
)
from scripts.orch.dyn.telemetry import parse_timestamp_utc  # noqa: E402

INFRA_CENSOR_KINDS = frozenset({"rate_limit", "dedupe_unknown", "preboot", "infra_hold"})


@dataclass
class _Acc:
    """Decayed sufficient statistics for one (agent_id, task_class) cell."""

    s: float = 0.0
    f: float = 0.0
    edit_s: float = 0.0
    edit_f: float = 0.0
    ro_s: float = 0.0
    ro_f: float = 0.0
    cd_s: float = 0.0
    cd_f: float = 0.0
    syn_s: float = 0.0
    syn_f: float = 0.0
    nosyn_s: float = 0.0
    nosyn_f: float = 0.0
    eff_n: float = 0.0
    speed_sum: float = 0.0
    speed_w: float = 0.0
    burst_sum: float = 0.0
    burst_w: float = 0.0
    defect_sum: float = 0.0
    rework_sum: float = 0.0
    def_w: float = 0.0
    rec_sum: float = 0.0
    rec_w: float = 0.0
    sus_sum: float = 0.0
    sus_w: float = 0.0
    dur_samples: list[tuple[float, float]] = field(default_factory=list)
    tok_sum: float = 0.0
    tok_w: float = 0.0
    cache_sum: float = 0.0
    cache_w: float = 0.0
    last_exec_utc: str = ""
    last_cd_utc: str = ""
    revision: int = 1

    def decay_exec(self, factor: float) -> None:
        if factor >= 0.999999:
            return
        for name in (
            "s", "f", "edit_s", "edit_f", "ro_s", "ro_f",
            "syn_s", "syn_f", "nosyn_s", "nosyn_f", "eff_n",
            "speed_sum", "speed_w", "burst_sum", "burst_w",
            "defect_sum", "rework_sum", "def_w", "rec_sum", "rec_w",
            "sus_sum", "sus_w", "tok_sum", "tok_w", "cache_sum", "cache_w",
        ):
            setattr(self, name, getattr(self, name) * factor)
        self.dur_samples = [(dur, w * factor) for dur, w in self.dur_samples if w * factor > 1e-4]

    def decay_cooldown(self, factor: float) -> None:
        if factor < 0.999999:
            self.cd_s *= factor
            self.cd_f *= factor


def _split_agent(agent_id: str, model_hint: str = "") -> tuple[str, str, str]:
    if ":" in agent_id:
        family, model = agent_id.split(":", 1)
    else:
        family, model = agent_id or "unknown", model_hint or "unknown"
    fam_low = family.lower()
    role = "verifier" if "codex" in fam_low else ("conductor" if "agy" in fam_low else "worker")
    return family, (model_hint or model), role


def _shrink(obs_mean: float, weight: float, prior: float = 50.0, prior_weight: float = 2.0) -> float:
    if weight <= 0.0:
        return prior
    return clamp((prior_weight * prior + weight * obs_mean) / (prior_weight + weight), 0.0, 100.0)


def _weighted_quantile(samples: list[tuple[float, float]], q: float, default: float) -> float:
    if not samples:
        return default
    ordered = sorted(samples, key=lambda item: item[0])
    total = sum(max(0.0, w) for _, w in ordered)
    if total <= 0.0:
        return default
    target = total * clamp(q, 0.0, 1.0)
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += max(0.0, weight)
        if cumulative >= target:
            return round(value, 2)
    return round(ordered[-1][0], 2)


def _is_execution(obs: TelemetryObservation) -> bool:
    return str(obs.censor_kind or "none").strip().lower() == "none"


def _is_infra_censored(obs: TelemetryObservation) -> bool:
    kind = str(obs.censor_kind or "none").strip().lower()
    return kind in INFRA_CENSOR_KINDS or kind != "none"


def _is_support_run(obs: TelemetryObservation) -> bool:
    return str(obs.access or "").lower().startswith("read") and not str(obs.task_class or "").endswith("_edit")


def _collaborative_run(obs: TelemetryObservation) -> bool:
    return bool(obs.prior_support_used) or obs.verifier_passed is not None


class CapabilityStore:
    """Empirical-Bayes capability matrix with progressive half-life updates.

    ``alpha``/``beta`` describe executed-run acceptance only.  Infrastructure
    censoring (rate limits, dedupe uncertainty, preboot and holds) updates only
    ``cooldown_alpha``/``cooldown_beta`` and the sustain stat, so an agent is not
    falsely marked as an execution failure when it never received the run.
    """

    def __init__(
        self,
        store_path: Path | str | None = None,
        half_life_days: float = 14.0,
        kappa: float = 6.0,
        eb_prior_strength: float = 2.0,
    ) -> None:
        self.store_path = Path(store_path) if store_path is not None else None
        self.half_life_days = max(0.1, float(half_life_days))
        self.kappa = max(0.5, float(kappa))
        self.eb_prior_strength = max(0.1, float(eb_prior_strength))
        self._profiles: dict[tuple[str, str], AgentCapabilityProfile] = {}
        self._acc: dict[tuple[str, str], _Acc] = {}
        self._recorded_keys: set[str] = set()
        self._recorded_order: list[str] = []
        if self.store_path is not None and self.store_path.is_file():
            self.load()

    def has_recorded_receipt(self, key: str) -> bool:
        return bool(key) and key in self._recorded_keys

    def mark_recorded_receipt(self, key: str) -> None:
        if not key or key in self._recorded_keys:
            return
        self._recorded_keys.add(key)
        self._recorded_order.append(key)
        if len(self._recorded_order) > 5000:
            dropped = self._recorded_order.pop(0)
            self._recorded_keys.discard(dropped)

    def load(self) -> None:
        if self.store_path is None or not self.store_path.is_file():
            return
        raw = json.loads(self.store_path.read_text(encoding="utf-8-sig", errors="replace"))
        self._profiles.clear()
        self._acc.clear()
        self._recorded_keys.clear()
        self._recorded_order.clear()
        for row in raw.get("profiles") or []:
            prof = AgentCapabilityProfile.from_dict(row)
            self._profiles[(prof.agent_id, prof.task_class)] = prof
        for key_text, acc_raw in (raw.get("accumulators") or {}).items():
            if "::" not in key_text or not isinstance(acc_raw, dict):
                continue
            agent_id, task_class = key_text.split("::", 1)
            fields = {k: v for k, v in acc_raw.items() if k in _Acc.__dataclass_fields__}
            if "dur_samples" in fields:
                fields["dur_samples"] = [(float(d), float(w)) for d, w in fields["dur_samples"]]
            self._acc[(agent_id, task_class)] = _Acc(**fields)
        for receipt in raw.get("recorded_receipts") or []:
            if isinstance(receipt, str) and receipt:
                self.mark_recorded_receipt(receipt)

    def save(self) -> None:
        if self.store_path is None:
            return
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "half_life_days": self.half_life_days,
            "kappa": self.kappa,
            "eb_prior_strength": self.eb_prior_strength,
            "updated_at_utc": now_utc_iso(),
            "profiles": [p.to_dict() for p in self.all_profiles()],
            "accumulators": {f"{key[0]}::{key[1]}": asdict(acc) for key, acc in sorted(self._acc.items())},
            "recorded_receipts": list(self._recorded_order[-5000:]),
        }
        tmp = self.store_path.with_name(f"{self.store_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.store_path)
        finally:
            tmp.unlink(missing_ok=True)

    def _decay_factor(self, delta_sec: float) -> float:
        return 0.5 ** (max(0.0, float(delta_sec)) / (86400.0 * self.half_life_days))

    def _pooled_mean(
        self,
        task_class: str,
        agent_id: str,
        success_field: str,
        failure_field: str,
    ) -> float:
        def collect(any_task_class: bool) -> tuple[float, float]:
            total_s = 0.0
            total_f = 0.0
            for (other_agent, other_class), acc in self._acc.items():
                if other_agent == agent_id or other_class == "all":
                    continue
                if not any_task_class and other_class != task_class:
                    continue
                total_s += getattr(acc, success_field)
                total_f += getattr(acc, failure_field)
            return total_s, total_f

        pool_s, pool_f = collect(task_class == "all")
        if pool_s + pool_f <= 0.0 and task_class != "all":
            pool_s, pool_f = collect(True)
        if pool_s + pool_f <= 0.0:
            return 0.5
        return clamp((pool_s + 0.5) / (pool_s + pool_f + 1.0), 0.05, 0.95)

    def _eb_params(
        self,
        successes: float,
        failures: float,
        task_class: str,
        agent_id: str,
        success_field: str,
        failure_field: str,
    ) -> tuple[float, float]:
        mean = self._pooled_mean(task_class, agent_id, success_field, failure_field)
        strength = self.eb_prior_strength
        return strength * mean + successes, strength * (1.0 - mean) + failures

    def _accum_metrics(self, acc: _Acc, obs: TelemetryObservation, weight: float) -> None:
        if obs.exec_sec is not None and obs.exec_sec >= 0.0:
            duration = float(obs.exec_sec)
            acc.dur_samples = (acc.dur_samples + [(duration, weight)])[-200:]
            log_span = math.log(2400.0) - math.log(15.0)
            duration_score = 100.0 * (math.log(2400.0) - math.log(clamp(duration, 15.0, 2400.0))) / log_span
            if obs.steps is not None and obs.steps > 0:
                steps_per_min = obs.steps / max(duration / 60.0, 0.1)
                duration_score = 0.7 * duration_score + 0.3 * (100.0 * steps_per_min / (steps_per_min + 4.0))
            speed_value = duration_score if obs.accepted is not False else duration_score * 0.25
            acc.speed_sum += weight * speed_value
            acc.speed_w += weight
            scope_factor = 1.0 if obs.n_allowed_paths <= 2 else (0.75 if obs.n_allowed_paths <= 4 else 0.5)
            rapid = (100.0 / (1.0 + duration / 240.0)) * (0.6 + 0.4 * scope_factor) if obs.accepted is True else 15.0
            acc.burst_sum += weight * rapid
            acc.burst_w += weight

        rework = 1.0 if (obs.accepted is False or obs.verifier_passed is False) else 0.0
        drift = min(1.0, float(obs.scope_drift_count or 0) / 2.0)
        loop = 1.0 if (obs.error_loop or obs.hot_loop) else 0.0
        acc.defect_sum += weight * clamp(0.55 * rework + 0.25 * drift + 0.20 * loop, 0.0, 1.0)
        acc.rework_sum += weight * rework
        acc.def_w += weight

        duplicate_score = 100.0 * (1.0 - min(1.0, float(obs.duplicate_reads or 0) / 5.0))
        resilience = 100.0 if (obs.accepted is True and not obs.hot_loop and not obs.error_loop) else (40.0 if obs.accepted is True else 15.0)
        if obs.cache_hit_pct is not None:
            cache_pct = clamp(obs.cache_hit_pct, 0.0, 100.0)
            acc.cache_sum += weight * cache_pct
            acc.cache_w += weight
            recovery_value = 0.45 * cache_pct + 0.30 * duplicate_score + 0.25 * resilience
        else:
            recovery_value = 0.50 * duplicate_score + 0.50 * resilience
        acc.rec_sum += weight * recovery_value
        acc.rec_w += weight

        if obs.total_tokens is not None and obs.total_tokens >= 0:
            tokens = float(obs.total_tokens)
            acc.tok_sum += weight * tokens
            acc.tok_w += weight
            base_efficiency = 1.0 if obs.accepted is not False else 0.15
            unread_fraction = min(1.0, float(obs.unread_token_burn or 0) / max(1.0, tokens))
            token_efficiency = (base_efficiency / (1.0 + tokens / 1_500_000.0)) * (1.0 - 0.5 * unread_fraction)
            loop_free = 0.0 if (obs.hot_loop or obs.error_loop) else 1.0
            acc.sus_sum += weight * (0.55 * token_efficiency + 0.45 * loop_free) * 100.0
            acc.sus_w += weight
        elif obs.hot_loop or obs.error_loop or obs.accepted is not None:
            fallback = 0.0 if (obs.hot_loop or obs.error_loop) else (80.0 if obs.accepted else 35.0)
            acc.sus_sum += weight * fallback
            acc.sus_w += weight

    def _apply_obs(
        self,
        key: tuple[str, str],
        obs: TelemetryObservation,
        exec_weight: float,
        cooldown_weight: float,
        obs_iso: str,
    ) -> None:
        acc = self._acc.setdefault(key, _Acc())
        if _is_infra_censored(obs):
            acc.cd_f += cooldown_weight
            if not acc.last_cd_utc or obs_iso > acc.last_cd_utc:
                acc.last_cd_utc = obs_iso
        elif _is_execution(obs):
            acc.cd_s += cooldown_weight
            if not acc.last_cd_utc or obs_iso > acc.last_cd_utc:
                acc.last_cd_utc = obs_iso
            acc.eff_n += exec_weight
            support_run = _is_support_run(obs)
            collaborative = _collaborative_run(obs)
            if obs.accepted is True:
                acc.s += exec_weight
                acc.edit_s += 0.0 if support_run else exec_weight
                acc.ro_s += exec_weight if support_run else 0.0
                acc.syn_s += exec_weight if collaborative else 0.0
                acc.nosyn_s += 0.0 if collaborative else exec_weight
            elif obs.accepted is False:
                acc.f += exec_weight
                acc.edit_f += 0.0 if support_run else exec_weight
                acc.ro_f += exec_weight if support_run else 0.0
                acc.syn_f += exec_weight if collaborative else 0.0
                acc.nosyn_f += 0.0 if collaborative else exec_weight
            self._accum_metrics(acc, obs, exec_weight)
            if not acc.last_exec_utc or obs_iso > acc.last_exec_utc:
                acc.last_exec_utc = obs_iso
        acc.revision += 1
        family, model, role = _split_agent(obs.agent_id, obs.model)
        self._profiles[key] = self._build_profile(obs.agent_id, family, model, role, key[1], acc)

    def _build_profile(
        self,
        agent_id: str,
        family: str,
        model: str,
        role: str,
        task_class: str,
        acc: _Acc,
    ) -> AgentCapabilityProfile:
        alpha, beta = self._eb_params(acc.s, acc.f, task_class, agent_id, "s", "f")
        cd_alpha, cd_beta = self._eb_params(acc.cd_s, acc.cd_f, task_class, agent_id, "cd_s", "cd_f")
        edit_alpha, edit_beta = self._eb_params(acc.edit_s, acc.edit_f, task_class, agent_id, "edit_s", "edit_f")
        read_alpha, read_beta = self._eb_params(acc.ro_s, acc.ro_f, task_class, agent_id, "ro_s", "ro_f")

        attack = 100.0 * edit_alpha / max(edit_alpha + edit_beta, 1e-9)
        support = 100.0 * read_alpha / max(read_alpha + read_beta, 1e-9)
        attack_speed = _shrink(acc.speed_sum / acc.speed_w, acc.speed_w) if acc.speed_w > 0.0 else 50.0
        burst = _shrink(acc.burst_sum / acc.burst_w, acc.burst_w) if acc.burst_w > 0.0 else 50.0
        defense = _shrink(100.0 * (1.0 - acc.defect_sum / acc.def_w), acc.def_w) if acc.def_w > 0.0 else 50.0
        recovery = _shrink(acc.rec_sum / acc.rec_w, acc.rec_w) if acc.rec_w > 0.0 else 50.0

        syn_weight = acc.syn_s + acc.syn_f
        if syn_weight > 0.0:
            p_syn = (1.0 + acc.syn_s) / (2.0 + syn_weight)
            p_base = (1.0 + acc.nosyn_s) / (2.0 + acc.nosyn_s + acc.nosyn_f)
            synergy_raw = clamp(50.0 + 50.0 * (p_syn - p_base) + 25.0 * (p_syn - 0.5), 0.0, 100.0)
            synergy = _shrink(synergy_raw, syn_weight)
        else:
            synergy = 50.0

        cooldown_survival = cd_alpha / max(cd_alpha + cd_beta, 1e-9)
        if acc.sus_w > 0.0:
            execution_sustain = _shrink(acc.sus_sum / acc.sus_w, acc.sus_w)
            sustain = clamp(0.45 * (100.0 * cooldown_survival) + 0.55 * execution_sustain, 0.0, 100.0)
        elif (acc.cd_s + acc.cd_f) > 0.0:
            sustain = clamp(100.0 * cooldown_survival, 0.0, 100.0)
        else:
            sustain = 50.0

        stats = {
            "attack": round(clamp(attack, 0.0, 100.0), 2),
            "attack_speed": round(clamp(attack_speed, 0.0, 100.0), 2),
            "burst": round(clamp(burst, 0.0, 100.0), 2),
            "support": round(clamp(support, 0.0, 100.0), 2),
            "defense": round(clamp(defense, 0.0, 100.0), 2),
            "recovery": round(clamp(recovery, 0.0, 100.0), 2),
            "synergy": round(clamp(synergy, 0.0, 100.0), 2),
            "sustain": round(clamp(sustain, 0.0, 100.0), 2),
        }
        return AgentCapabilityProfile(
            agent_id=agent_id,
            agent_family=family,
            model=model,
            role_archetype=role,
            task_class=task_class,
            stats=stats,
            alpha=round(alpha, 4),
            beta=round(beta, 4),
            cooldown_alpha=round(cd_alpha, 4),
            cooldown_beta=round(cd_beta, 4),
            dur_p50_sec=_weighted_quantile(acc.dur_samples, 0.5, 600.0),
            dur_p90_sec=_weighted_quantile(acc.dur_samples, 0.9, 1200.0),
            tokens_mean=round(acc.tok_sum / acc.tok_w, 1) if acc.tok_w > 0.0 else 1_500_000.0,
            cache_hit_mean=round(acc.cache_sum / acc.cache_w, 2) if acc.cache_w > 0.0 else 45.0,
            rework_rate=round((0.4 + acc.rework_sum) / (2.0 + acc.def_w), 4),
            effective_n=round(acc.eff_n, 4),
            updated_at_utc=acc.last_exec_utc or acc.last_cd_utc or now_utc_iso(),
            revision=acc.revision,
        )

    def _decay_acc_for_observation(
        self,
        acc: _Acc | None,
        obs: TelemetryObservation,
        obs_dt: datetime,
    ) -> tuple[float, float]:
        exec_weight = 1.0
        cooldown_weight = 1.0
        if acc is None:
            return exec_weight, cooldown_weight
        if _is_execution(obs) and acc.last_exec_utc:
            previous = parse_timestamp_utc(acc.last_exec_utc)
            if previous is not None:
                delta = (obs_dt - previous).total_seconds()
                if delta >= 0.0:
                    acc.decay_exec(self._decay_factor(delta))
                else:
                    exec_weight = self._decay_factor(-delta)
        if (_is_execution(obs) or _is_infra_censored(obs)) and acc.last_cd_utc:
            previous_cd = parse_timestamp_utc(acc.last_cd_utc)
            if previous_cd is not None:
                delta_cd = (obs_dt - previous_cd).total_seconds()
                if delta_cd >= 0.0:
                    acc.decay_cooldown(self._decay_factor(delta_cd))
                else:
                    cooldown_weight = self._decay_factor(-delta_cd)
        return exec_weight, cooldown_weight

    def _rebuild_all_profiles(self) -> None:
        for key, acc in list(self._acc.items()):
            current = self._profiles.get(key)
            if current is not None:
                family, model, role = current.agent_family, current.model, current.role_archetype
            else:
                family, model, role = _split_agent(key[0])
            self._profiles[key] = self._build_profile(key[0], family, model, role, key[1], acc)

    def record_outcome(self, obs: TelemetryObservation, *, save: bool = True) -> AgentCapabilityProfile:
        """Progressively apply one telemetry row and optionally persist the store."""
        obs_dt = parse_timestamp_utc(obs.observed_at_utc) or datetime.now(timezone.utc)
        obs_iso = obs_dt.isoformat()
        keys = [(obs.agent_id, obs.task_class)]
        if obs.task_class != "all":
            keys.append((obs.agent_id, "all"))
        for key in keys:
            acc = self._acc.get(key)
            exec_weight, cooldown_weight = self._decay_acc_for_observation(acc, obs, obs_dt)
            self._apply_obs(key, obs, exec_weight, cooldown_weight, obs_iso)
        if save:
            self.save()
        return self._profiles[(obs.agent_id, obs.task_class)]

    def fit_from_observations(
        self,
        observations: list[TelemetryObservation],
        now_utc: datetime | None = None,
    ) -> dict[str, AgentCapabilityProfile]:
        """Rebuild the matrix from a sequence, weighting rows by age at ``now_utc``."""
        self._profiles.clear()
        self._acc.clear()
        if not observations:
            return {}
        parsed = [(parse_timestamp_utc(o.observed_at_utc), idx, o) for idx, o in enumerate(observations)]
        valid_dts = [dt for dt, _, _ in parsed if dt is not None]
        reference = now_utc.astimezone(timezone.utc) if now_utc is not None else (max(valid_dts) if valid_dts else datetime.now(timezone.utc))
        for dt, _, obs in sorted(parsed, key=lambda row: (row[0] or reference, row[1])):
            weight = self._decay_factor((reference - dt).total_seconds()) if dt is not None and reference >= dt else 1.0
            obs_iso = dt.isoformat() if dt is not None else reference.isoformat()
            self._apply_obs((obs.agent_id, obs.task_class), obs, weight, weight, obs_iso)
            if obs.task_class != "all":
                self._apply_obs((obs.agent_id, "all"), obs, weight, weight, obs_iso)
        self._rebuild_all_profiles()
        return {agent_id: prof for (agent_id, task_class), prof in self._profiles.items() if task_class == "all"}

    def _pooled_prior(self, agent_id: str, family_filter: str | None = None) -> AgentCapabilityProfile:
        family, model, role = _split_agent(agent_id)
        pool = [
            prof for (aid, task_class), prof in self._profiles.items()
            if task_class == "all" and (family_filter is None or prof.agent_family == family_filter)
        ]
        if not pool and family_filter is not None:
            pool = [prof for (_, task_class), prof in self._profiles.items() if task_class == "all"]
        if not pool:
            return AgentCapabilityProfile(agent_id=agent_id, agent_family=family, model=model, role_archetype=role, task_class="all")
        count = float(len(pool))
        stats = {name: round(sum(prof.stats[name] for prof in pool) / count, 2) for name in STAT_NAMES}
        accept_mean = clamp(sum(prof.posterior_accept_mean() for prof in pool) / count, 0.05, 0.95)
        cooldown_mean = clamp(sum(prof.cooldown_survival_mean() for prof in pool) / count, 0.05, 0.95)
        return AgentCapabilityProfile(
            agent_id=agent_id,
            agent_family=family,
            model=model,
            role_archetype=role,
            task_class="all",
            stats=stats,
            alpha=round(self.kappa * accept_mean, 4),
            beta=round(self.kappa * (1.0 - accept_mean), 4),
            cooldown_alpha=round(self.kappa * cooldown_mean, 4),
            cooldown_beta=round(self.kappa * (1.0 - cooldown_mean), 4),
            dur_p50_sec=round(sum(prof.dur_p50_sec for prof in pool) / count, 2),
            dur_p90_sec=round(sum(prof.dur_p90_sec for prof in pool) / count, 2),
            tokens_mean=round(sum(prof.tokens_mean for prof in pool) / count, 1),
            cache_hit_mean=round(sum(prof.cache_hit_mean for prof in pool) / count, 2),
            rework_rate=round(sum(prof.rework_rate for prof in pool) / count, 4),
            effective_n=0.0,
        )

    def get_profile(self, agent_id: str, task_class: str = "all") -> AgentCapabilityProfile:
        exact = self._profiles.get((agent_id, task_class))
        if exact is not None:
            return exact
        global_profile = self._profiles.get((agent_id, "all"))
        if global_profile is not None:
            return global_profile
        family, _, _ = _split_agent(agent_id)
        return self._pooled_prior(agent_id, family_filter=family)

    def all_profiles(self) -> list[AgentCapabilityProfile]:
        return [self._profiles[key] for key in sorted(self._profiles)]

    def _task_stat_weights(self, task: TaskDescriptor) -> dict[str, float]:
        if task.access.startswith("read") or task.task_class in ("analysis_readonly", "research_web"):
            weights = {"support": 0.35, "recovery": 0.20, "defense": 0.20, "attack_speed": 0.15, "sustain": 0.10}
        elif task.difficulty == "high" or task.task_class in ("java_core_edit", "orch_core_edit", "multi_file_edit"):
            weights = {"attack": 0.30, "defense": 0.25, "recovery": 0.15, "sustain": 0.15, "synergy": 0.15}
        elif task.priority == 0:
            weights = {"burst": 0.30, "attack": 0.25, "attack_speed": 0.20, "defense": 0.15, "sustain": 0.10}
        else:
            weights = {"attack": 0.30, "attack_speed": 0.20, "defense": 0.20, "sustain": 0.15, "burst": 0.15}
        return {name: weights.get(name, 0.0) for name in STAT_NAMES}

    def rank_candidates(self, task: TaskDescriptor, agent_ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Rank agents with an empirical-Bayes hierarchical acceptance posterior."""
        candidates = list(dict.fromkeys(agent_ids)) if agent_ids is not None else sorted({aid for aid, _ in self._profiles})
        stat_weights = self._task_stat_weights(task)
        difficulty_blend = {"low": 0.15, "medium": 0.25, "high": 0.35}.get(task.difficulty, 0.25)
        rows: list[dict[str, Any]] = []
        for agent_id in candidates:
            family, _, _ = _split_agent(agent_id)
            pooled = self._pooled_prior(agent_id, family_filter=family)
            pooled_mean = pooled.posterior_accept_mean()
            acc_all = self._acc.get((agent_id, "all"))
            acc_task = self._acc.get((agent_id, task.task_class)) if task.task_class != "all" else acc_all
            task_s, task_f = (acc_task.s, acc_task.f) if acc_task is not None else (0.0, 0.0)
            other_s = max(0.0, (acc_all.s if acc_all else 0.0) - (task_s if task.task_class != "all" else 0.0))
            other_f = max(0.0, (acc_all.f if acc_all else 0.0) - (task_f if task.task_class != "all" else 0.0))
            hierarchical_mean = (self.kappa * pooled_mean + other_s) / max(self.kappa + other_s + other_f, 1e-9)
            post_alpha = self.kappa * hierarchical_mean + task_s
            post_beta = self.kappa * (1.0 - hierarchical_mean) + task_f
            p_accept = post_alpha / max(post_alpha + post_beta, 1e-9)
            cooldown_profile = self._profiles.get((agent_id, "all")) or self.get_profile(agent_id, task.task_class)
            availability = cooldown_profile.cooldown_survival_mean()
            profile = self.get_profile(agent_id, task.task_class)
            stat_score = sum((profile.stats[name] / 100.0) * stat_weights[name] for name in STAT_NAMES)
            score = ((1.0 - difficulty_blend) * p_accept + difficulty_blend * stat_score) * availability
            rows.append({
                "agent_id": agent_id,
                "agent_family": profile.agent_family,
                "model": profile.model,
                "task_class": profile.task_class,
                "score": round(score, 6),
                "p_accept": round(p_accept, 6),
                "availability": round(availability, 6),
                "stat_score": round(stat_score, 6),
                "mu_h": round(hierarchical_mean, 6),
                "post_alpha": round(post_alpha, 4),
                "post_beta": round(post_beta, 4),
                "effective_n": profile.effective_n,
                "stats": dict(profile.stats),
                "profile": profile.to_dict(),
            })
        rows.sort(key=lambda row: (-row["score"], -row["p_accept"], row["agent_id"]))
        return rows


__all__ = ["CapabilityStore", "INFRA_CENSOR_KINDS"]
