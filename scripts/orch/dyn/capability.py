#!/usr/bin/env python3
"""8-stat empirical Bayesian + time-decayed EWMA capability store and ranker.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe.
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

ROOT = Path(__file__).resolve().parents[3]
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


@dataclass
class _Acc:
    """Time-decayed Bayesian & EWMA accumulators for one (agent_id, task_class)."""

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
    last_utc: str = ""
    last_cd_utc: str = ""
    revision: int = 1

    def decay_exec(self, factor: float) -> None:
        if factor >= 0.999999:
            return
        for k in (
            "s", "f", "edit_s", "edit_f", "ro_s", "ro_f",
            "syn_s", "syn_f", "nosyn_s", "nosyn_f", "eff_n", "speed_sum", "speed_w",
            "burst_sum", "burst_w", "defect_sum", "rework_sum", "def_w",
            "rec_sum", "rec_w", "sus_sum", "sus_w", "tok_sum", "tok_w", "cache_sum", "cache_w",
        ):
            setattr(self, k, getattr(self, k) * factor)
        self.dur_samples = [(d, w * factor) for d, w in self.dur_samples if w * factor > 1e-4]

    def decay_cooldown(self, factor: float) -> None:
        if factor < 0.999999:
            self.cd_s *= factor
            self.cd_f *= factor


def _split_agent(agent_id: str, model_hint: str = "") -> tuple[str, str, str]:
    if ":" in agent_id:
        fam, mod = agent_id.split(":", 1)
    else:
        fam, mod = agent_id or "unknown", model_hint or "unknown"
    fam_low = fam.lower()
    role = "verifier" if "codex" in fam_low else ("conductor" if "agy" in fam_low else "worker")
    return fam, (model_hint or mod), role


def _shrink(obs_mean: float, w: float, prior: float = 50.0, prior_w: float = 2.0) -> float:
    return clamp((prior_w * prior + w * obs_mean) / (prior_w + w), 0.0, 100.0) if w > 0.0 else prior


def _weighted_quantile(samples: list[tuple[float, float]], q: float, default: float) -> float:
    if not samples:
        return default
    ordered = sorted(samples, key=lambda x: x[0])
    total_w = sum(w for _, w in ordered)
    if total_w <= 0.0:
        return default
    target = total_w * q
    cum = 0.0
    for val, w in ordered:
        cum += w
        if cum >= target:
            return round(val, 2)
    return round(ordered[-1][0], 2)


class CapabilityStore:
    """Empirical Bayes + time-decayed 8-stat capability store and task ranker."""

    def __init__(self, store_path: Path | None = None, half_life_days: float = 14.0, kappa: float = 6.0) -> None:
        self.store_path = Path(store_path) if store_path is not None else None
        self.half_life_days = max(0.1, float(half_life_days))
        self.kappa = max(0.5, float(kappa))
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
            drop = self._recorded_order.pop(0)
            self._recorded_keys.discard(drop)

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
        for key_str, araw in (raw.get("accumulators") or {}).items():
            if "::" in key_str and isinstance(araw, dict):
                aid, tc = key_str.split("::", 1)
                fields = {k: v for k, v in araw.items() if k in _Acc.__dataclass_fields__}
                if "dur_samples" in fields:
                    fields["dur_samples"] = [(float(d), float(w)) for d, w in fields["dur_samples"]]
                self._acc[(aid, tc)] = _Acc(**fields)
        for rkey in raw.get("recorded_receipts") or []:
            if isinstance(rkey, str) and rkey:
                self.mark_recorded_receipt(rkey)

    def save(self) -> None:
        if self.store_path is None:
            return
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "half_life_days": self.half_life_days,
            "kappa": self.kappa,
            "updated_at_utc": now_utc_iso(),
            "profiles": [p.to_dict() for p in self.all_profiles()],
            "accumulators": {f"{k[0]}::{k[1]}": asdict(v) for k, v in sorted(self._acc.items())},
            "recorded_receipts": list(self._recorded_order[-5000:]),
        }
        tmp = self.store_path.with_name(f"{self.store_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, self.store_path)
        finally:
            tmp.unlink(missing_ok=True)

    def _decay_factor(self, delta_sec: float) -> float:
        return 0.5 ** (max(0.0, delta_sec) / (86400.0 * self.half_life_days))

    def _apply_obs(
        self, key: tuple[str, str], obs: TelemetryObservation,
        exec_w: float, cd_w: float, obs_iso: str,
    ) -> None:
        acc = self._acc.setdefault(key, _Acc())
        if obs.censor_kind == "rate_limit":
            acc.cd_f += cd_w
            acc.last_cd_utc = obs_iso if not acc.last_cd_utc or obs_iso > acc.last_cd_utc else acc.last_cd_utc
        elif obs.censor_kind == "none":
            acc.cd_s += cd_w
            acc.last_cd_utc = obs_iso if not acc.last_cd_utc or obs_iso > acc.last_cd_utc else acc.last_cd_utc
            acc.eff_n += exec_w
            is_sup = obs.access.startswith("read") and not obs.task_class.endswith("_edit")
            if obs.accepted is True:
                acc.s += exec_w
                acc.edit_s += 0.0 if is_sup else exec_w
                acc.ro_s += exec_w if is_sup else 0.0
                acc.syn_s += exec_w if obs.prior_support_used else 0.0
                acc.nosyn_s += 0.0 if obs.prior_support_used else exec_w
            elif obs.accepted is False:
                acc.f += exec_w
                acc.edit_f += 0.0 if is_sup else exec_w
                acc.ro_f += exec_w if is_sup else 0.0
                acc.syn_f += exec_w if obs.prior_support_used else 0.0
                acc.nosyn_f += 0.0 if obs.prior_support_used else exec_w
            self._accum_metrics(acc, obs, exec_w)
            acc.last_utc = obs_iso if not acc.last_utc or obs_iso > acc.last_utc else acc.last_utc
        acc.revision += 1
        fam, mod, role = _split_agent(obs.agent_id, obs.model)
        self._profiles[key] = self._build_profile(obs.agent_id, fam, mod, role, key[1], acc)

    def _accum_metrics(self, acc: _Acc, obs: TelemetryObservation, w: float) -> None:
        if obs.exec_sec is not None and obs.exec_sec >= 0.0:
            dur = float(obs.exec_sec)
            acc.dur_samples = (acc.dur_samples + [(dur, w)])[-200:]
            log_span = math.log(2400.0) - math.log(15.0)
            dur_sc = 100.0 * (math.log(2400.0) - math.log(clamp(dur, 15.0, 2400.0))) / log_span
            if obs.steps is not None and obs.steps > 0:
                spm = obs.steps / max(dur / 60.0, 0.1)
                dur_sc = 0.7 * dur_sc + 0.3 * (100.0 * spm / (spm + 4.0))
            sp_val = dur_sc if obs.accepted is not False else dur_sc * 0.25
            acc.speed_sum += w * sp_val
            acc.speed_w += w
            scope_f = 1.0 if obs.n_allowed_paths <= 2 else (0.75 if obs.n_allowed_paths <= 4 else 0.5)
            rapid = (100.0 / (1.0 + dur / 240.0)) * (0.6 + 0.4 * scope_f) if obs.accepted is True else 15.0
            acc.burst_sum += w * rapid
            acc.burst_w += w
        rework = 1.0 if (obs.accepted is False or obs.verifier_passed is False) else 0.0
        drift = min(1.0, obs.scope_drift_count / 2.0)
        loop = 1.0 if (obs.error_loop or obs.hot_loop) else 0.0
        acc.defect_sum += w * clamp(0.55 * rework + 0.25 * drift + 0.20 * loop, 0.0, 1.0)
        acc.rework_sum += w * rework
        acc.def_w += w
        dup_sc = 100.0 * (1.0 - min(1.0, obs.duplicate_reads / 5.0))
        resil = 100.0 if (obs.accepted is True and not obs.hot_loop and not obs.error_loop) else (40.0 if obs.accepted is True else 15.0)
        if obs.cache_hit_pct is not None:
            cpct = clamp(obs.cache_hit_pct, 0.0, 100.0)
            acc.cache_sum += w * cpct
            acc.cache_w += w
            rec_i = 0.45 * cpct + 0.30 * dup_sc + 0.25 * resil
        else:
            rec_i = 0.50 * dup_sc + 0.50 * resil
        acc.rec_sum += w * rec_i
        acc.rec_w += w
        if obs.total_tokens is not None and obs.total_tokens >= 0:
            tok = float(obs.total_tokens)
            acc.tok_sum += w * tok
            acc.tok_w += w
            base_eff = 1.0 if obs.accepted is not False else 0.15
            tok_eff = (base_eff / (1.0 + tok / 1_500_000.0)) * (1.0 - 0.5 * min(1.0, obs.unread_token_burn / max(1.0, tok)))
            acc.sus_sum += w * (0.55 * tok_eff + 0.45 * (0.0 if (obs.hot_loop or obs.error_loop) else 1.0)) * 100.0
            acc.sus_w += w
        elif obs.hot_loop or obs.error_loop or obs.accepted is not None:
            acc.sus_sum += w * (0.0 if (obs.hot_loop or obs.error_loop) else (80.0 if obs.accepted else 35.0))
            acc.sus_w += w

    def _build_profile(self, agent_id: str, fam: str, mod: str, role: str, tclass: str, acc: _Acc) -> AgentCapabilityProfile:
        alpha, beta = 1.0 + acc.s, 1.0 + acc.f
        cd_a, cd_b = 1.0 + acc.cd_s, 1.0 + acc.cd_f
        a_h = cd_a / (cd_a + cd_b)
        attack = 100.0 * (1.0 + acc.edit_s) / (2.0 + acc.edit_s + acc.edit_f)
        support = 100.0 * (1.0 + acc.ro_s) / (2.0 + acc.ro_s + acc.ro_f)
        atk_spd = _shrink(acc.speed_sum / acc.speed_w, acc.speed_w) if acc.speed_w > 0 else 50.0
        burst = _shrink(acc.burst_sum / acc.burst_w, acc.burst_w) if acc.burst_w > 0 else 50.0
        defense = _shrink(100.0 * (1.0 - acc.defect_sum / acc.def_w), acc.def_w) if acc.def_w > 0 else 50.0
        recovery = _shrink(acc.rec_sum / acc.rec_w, acc.rec_w) if acc.rec_w > 0 else 50.0
        syn_w = acc.syn_s + acc.syn_f
        if syn_w > 0.0:
            p_syn = (1.0 + acc.syn_s) / (2.0 + syn_w)
            p_base = (1.0 + acc.nosyn_s) / (2.0 + acc.nosyn_s + acc.nosyn_f)
            synergy = _shrink(clamp(50.0 + 50.0 * (p_syn - p_base) + 25.0 * (p_syn - 0.5), 0.0, 100.0), syn_w)
        else:
            synergy = 50.0
        if acc.sus_w > 0.0:
            exec_sus = _shrink(acc.sus_sum / acc.sus_w, acc.sus_w)
            sustain = clamp(0.45 * (100.0 * a_h) + 0.55 * exec_sus, 0.0, 100.0)
        elif (acc.cd_s + acc.cd_f) > 0.0:
            sustain = clamp(100.0 * a_h, 0.0, 100.0)
        else:
            sustain = 50.0
        stats = {
            "attack": round(attack, 2), "attack_speed": round(atk_spd, 2),
            "burst": round(burst, 2), "support": round(support, 2),
            "defense": round(defense, 2), "recovery": round(recovery, 2),
            "synergy": round(synergy, 2), "sustain": round(sustain, 2),
        }
        return AgentCapabilityProfile(
            agent_id=agent_id, agent_family=fam, model=mod, role_archetype=role, task_class=tclass,
            stats=stats, alpha=round(alpha, 4), beta=round(beta, 4),
            cooldown_alpha=round(cd_a, 4), cooldown_beta=round(cd_b, 4),
            dur_p50_sec=_weighted_quantile(acc.dur_samples, 0.5, 600.0),
            dur_p90_sec=_weighted_quantile(acc.dur_samples, 0.9, 1200.0),
            tokens_mean=round(acc.tok_sum / acc.tok_w, 1) if acc.tok_w > 0 else 1_500_000.0,
            cache_hit_mean=round(acc.cache_sum / acc.cache_w, 2) if acc.cache_w > 0 else 45.0,
            rework_rate=round((0.4 + acc.rework_sum) / (2.0 + acc.def_w), 4),
            effective_n=round(acc.eff_n, 4), updated_at_utc=acc.last_utc or now_utc_iso(), revision=acc.revision,
        )

    def record_outcome(self, obs: TelemetryObservation, *, save: bool = True) -> AgentCapabilityProfile:
        obs_dt = parse_timestamp_utc(obs.observed_at_utc) or datetime.now(timezone.utc)
        obs_iso = obs_dt.isoformat()
        keys = [(obs.agent_id, obs.task_class)] + ([(obs.agent_id, "all")] if obs.task_class != "all" else [])
        for key in keys:
            acc = self._acc.get(key)
            exec_w, cd_w = 1.0, 1.0
            if acc is not None and obs.censor_kind == "none" and acc.last_utc:
                prev_dt = parse_timestamp_utc(acc.last_utc)
                if prev_dt is not None:
                    d_sec = (obs_dt - prev_dt).total_seconds()
                    if d_sec >= 0.0:
                        acc.decay_exec(self._decay_factor(d_sec))
                    else:
                        exec_w = self._decay_factor(-d_sec)
            if acc is not None and obs.censor_kind in ("none", "rate_limit") and acc.last_cd_utc:
                prev_cd = parse_timestamp_utc(acc.last_cd_utc)
                if prev_cd is not None:
                    d_cd = (obs_dt - prev_cd).total_seconds()
                    if d_cd >= 0.0:
                        acc.decay_cooldown(self._decay_factor(d_cd))
                    else:
                        cd_w = self._decay_factor(-d_cd)
            self._apply_obs(key, obs, exec_w, cd_w, obs_iso)
        if save:
            self.save()
        return self._profiles[(obs.agent_id, obs.task_class)]

    def fit_from_observations(
        self, obs: list[TelemetryObservation], now_utc: datetime | None = None
    ) -> dict[str, AgentCapabilityProfile]:
        self._profiles.clear()
        self._acc.clear()
        self._recorded_keys.clear()
        self._recorded_order.clear()
        if not obs:
            return {}
        parsed = [(parse_timestamp_utc(o.observed_at_utc), idx, o) for idx, o in enumerate(obs)]
        valid_dts = [dt for dt, _, _ in parsed if dt is not None]
        ref_dt = now_utc.astimezone(timezone.utc) if now_utc is not None else (max(valid_dts) if valid_dts else datetime.now(timezone.utc))
        for dt, _, item in sorted(parsed, key=lambda x: (x[0] or ref_dt, x[1])):
            w = self._decay_factor((ref_dt - dt).total_seconds()) if dt is not None and ref_dt >= dt else 1.0
            iso = dt.isoformat() if dt is not None else ref_dt.isoformat()
            self._apply_obs((item.agent_id, item.task_class), item, w, w, iso)
            if item.task_class != "all":
                self._apply_obs((item.agent_id, "all"), item, w, w, iso)
        return {aid: prof for (aid, tc), prof in self._profiles.items() if tc == "all"}

    def _pooled_prior(self, agent_id: str, fam_filter: str | None = None) -> AgentCapabilityProfile:
        fam, mod, role = _split_agent(agent_id)
        pool = [p for (aid, tc), p in self._profiles.items() if tc == "all" and (fam_filter is None or p.agent_family == fam_filter)]
        if not pool and fam_filter is not None:
            pool = [p for (_, tc), p in self._profiles.items() if tc == "all"]
        if not pool:
            return AgentCapabilityProfile(agent_id=agent_id, agent_family=fam, model=mod, role_archetype=role, task_class="all")
        n = float(len(pool))
        stats = {k: round(sum(p.stats[k] for p in pool) / n, 2) for k in STAT_NAMES}
        mu_acc = clamp(sum(p.posterior_accept_mean() for p in pool) / n, 0.05, 0.95)
        mu_cd = clamp(sum(p.cooldown_survival_mean() for p in pool) / n, 0.05, 0.95)
        return AgentCapabilityProfile(
            agent_id=agent_id, agent_family=fam, model=mod, role_archetype=role, task_class="all",
            stats=stats, alpha=round(self.kappa * mu_acc, 4), beta=round(self.kappa * (1.0 - mu_acc), 4),
            cooldown_alpha=round(self.kappa * mu_cd, 4), cooldown_beta=round(self.kappa * (1.0 - mu_cd), 4),
            dur_p50_sec=round(sum(p.dur_p50_sec for p in pool) / n, 2),
            dur_p90_sec=round(sum(p.dur_p90_sec for p in pool) / n, 2),
            tokens_mean=round(sum(p.tokens_mean for p in pool) / n, 1),
            cache_hit_mean=round(sum(p.cache_hit_mean for p in pool) / n, 2),
            rework_rate=round(sum(p.rework_rate for p in pool) / n, 4),
            effective_n=0.0,
        )

    def get_profile(self, agent_id: str, task_class: str = "all") -> AgentCapabilityProfile:
        exact = self._profiles.get((agent_id, task_class))
        if exact is not None:
            return exact
        global_prof = self._profiles.get((agent_id, "all"))
        if global_prof is not None:
            return global_prof
        fam, _, _ = _split_agent(agent_id)
        return self._pooled_prior(agent_id, fam_filter=fam)

    def all_profiles(self) -> list[AgentCapabilityProfile]:
        return [self._profiles[k] for k in sorted(self._profiles)]

    def _task_stat_weights(self, task: TaskDescriptor) -> dict[str, float]:
        if task.access.startswith("read") or task.task_class in ("analysis_readonly", "research_web"):
            w = {"support": 0.35, "recovery": 0.20, "defense": 0.20, "attack_speed": 0.15, "sustain": 0.10}
        elif task.difficulty == "high" or task.task_class in ("java_core_edit", "orch_core_edit", "multi_file_edit"):
            w = {"attack": 0.30, "defense": 0.25, "recovery": 0.15, "sustain": 0.15, "synergy": 0.15}
        elif task.priority == 0:
            w = {"burst": 0.30, "attack": 0.25, "attack_speed": 0.20, "defense": 0.15, "sustain": 0.10}
        else:
            w = {"attack": 0.30, "attack_speed": 0.20, "defense": 0.20, "sustain": 0.15, "burst": 0.15}
        return {k: w.get(k, 0.0) for k in STAT_NAMES}

    def rank_candidates(self, task: TaskDescriptor, agent_ids: list[str] | None = None) -> list[dict[str, Any]]:
        cands = list(dict.fromkeys(agent_ids)) if agent_ids is not None else sorted({aid for aid, _ in self._profiles})
        stat_w = self._task_stat_weights(task)
        diff_blend = {"low": 0.15, "medium": 0.25, "high": 0.35}.get(task.difficulty, 0.25)
        rows: list[dict[str, Any]] = []
        for aid in cands:
            fam, _, _ = _split_agent(aid)
            pool_p = self._pooled_prior(aid, fam_filter=fam)
            mu_pool = pool_p.posterior_accept_mean()
            acc_all = self._acc.get((aid, "all"))
            acc_tc = self._acc.get((aid, task.task_class)) if task.task_class != "all" else acc_all
            s_tc, f_tc = (acc_tc.s, acc_tc.f) if acc_tc is not None else (0.0, 0.0)
            s_other = max(0.0, (acc_all.s if acc_all else 0.0) - (s_tc if task.task_class != "all" else 0.0))
            f_other = max(0.0, (acc_all.f if acc_all else 0.0) - (f_tc if task.task_class != "all" else 0.0))
            mu_h = (self.kappa * mu_pool + s_other) / (self.kappa + s_other + f_other)
            post_a = self.kappa * mu_h + s_tc
            post_b = self.kappa * (1.0 - mu_h) + f_tc
            p_accept = post_a / (post_a + post_b)
            cd_prof = self._profiles.get((aid, "all")) or self.get_profile(aid, task.task_class)
            a_h = cd_prof.cooldown_survival_mean()
            prof = self.get_profile(aid, task.task_class)
            stat_sc = sum((prof.stats[k] / 100.0) * stat_w[k] for k in STAT_NAMES)
            score = ((1.0 - diff_blend) * p_accept + diff_blend * stat_sc) * a_h
            rows.append({
                "agent_id": aid, "agent_family": prof.agent_family, "model": prof.model,
                "task_class": prof.task_class, "score": round(score, 6), "p_accept": round(p_accept, 6),
                "availability": round(a_h, 6), "stat_score": round(stat_sc, 6), "mu_h": round(mu_h, 6),
                "post_alpha": round(post_a, 4), "post_beta": round(post_b, 4),
                "effective_n": prof.effective_n, "stats": dict(prof.stats), "profile": prof.to_dict(),
            })
        rows.sort(key=lambda r: (-r["score"], -r["p_accept"], r["agent_id"]))
        return rows
