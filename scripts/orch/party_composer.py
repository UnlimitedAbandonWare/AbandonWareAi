#!/usr/bin/env python3
"""Dynamic agent party composer and multi-stage execution planner.

This is the stable orchestration-level API for decomposing a task into a
SINGLE_AGENT plan or a MULTI_STAGE_PARTY cycle.  It is intentionally
stdlib-only and imports only the shared contracts module: capability profiles,
probability/time/utility calibration, execution-mode selection, and
weapon/artifact loadouts can all be dependency-injected by callers.  When a
caller does not provide a dependency, explicit local contract builders supply
neutral defaults; no optional orchestration implementation is imported here,
so importing this module cannot create a circular-import failure.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import inspect
import math
from typing import Any

from scripts.orch.contracts import (
    EXECUTION_MODES,
    PARTY_STAGES,
    STAT_NAMES,
    AgentCapabilityProfile,
    PartyComposition,
    PartyStagePlan,
    TaskDescriptor,
    WeaponArtifactLoadout,
    clamp,
)

_PROB_EPS = 1e-5
_BURST_MODEL_MARKERS = (
    "gpt-6.2-sol",
    "swe-2-1-max",
    "swe-2-max",
    "swe-2-flash-max",
)
_SUPPORT_ROLE_MARKERS = ("support", "scout", "pre_support", "research")
_VERIFY_ROLE_MARKERS = ("verify", "defense", "judge", "harness")

_STAGE_SKILLS: dict[str, tuple[str, ...]] = {
    "pre_support": ("demo1-safe-search-triage", "demo1-session-preflight-cockpit"),
    "parallel_linkage": ("demo1-devin-source-orchestrator", "demo1-staged-method"),
    "defense_verify": ("demo1-agy-report-review", "awx-cooperative-verification"),
    "recovery_swap": ("scoped-blocker-recovery",),
    "recirculate": ("demo1-work-ledger",),
}

_TASK_SKILLS: dict[str, tuple[str, ...]] = {
    "research_web": ("demo1-safe-search-triage",),
    "analysis_readonly": ("demo1-safe-search-triage", "demo1-session-preflight-cockpit"),
    "java_core_edit": ("demo1-source-edit-three-way-preflight", "demo1-staged-method"),
    "orch_core_edit": ("demo1-devin-source-orchestrator", "demo1-source-edit-three-way-preflight"),
    "python_script_edit": ("demo1-staged-method", "demo1-evidence-debugging"),
    "doc_config_edit": ("agy-light-work",),
    "multi_file_edit": ("demo1-devin-source-orchestrator", "demo1-staged-method"),
    "general_edit": ("demo1-staged-method", "demo1-evidence-debugging"),
}

_STAGE_STAT_WEIGHTS: dict[str, dict[str, float]] = {
    "pre_support": {
        "support": 0.35,
        "synergy": 0.20,
        "recovery": 0.15,
        "attack_speed": 0.10,
        "defense": 0.10,
        "sustain": 0.10,
    },
    "burst_attack": {
        "attack": 0.30,
        "burst": 0.25,
        "attack_speed": 0.20,
        "defense": 0.10,
        "sustain": 0.10,
        "synergy": 0.05,
    },
    "parallel_linkage": {
        "synergy": 0.30,
        "support": 0.20,
        "attack": 0.15,
        "defense": 0.15,
        "attack_speed": 0.10,
        "sustain": 0.10,
    },
    "defense_verify": {
        "defense": 0.35,
        "support": 0.15,
        "recovery": 0.15,
        "sustain": 0.15,
        "attack": 0.10,
        "synergy": 0.10,
    },
    "recovery_swap": {
        "recovery": 0.35,
        "sustain": 0.25,
        "defense": 0.15,
        "attack_speed": 0.10,
        "synergy": 0.10,
        "support": 0.05,
    },
    "recirculate": {
        "support": 0.25,
        "recovery": 0.25,
        "synergy": 0.20,
        "sustain": 0.20,
        "defense": 0.10,
    },
}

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


def _finite_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _logit(p: float) -> float:
    pc = clamp(p, _PROB_EPS, 1.0 - _PROB_EPS)
    return math.log(pc / (1.0 - pc))


def _sigmoid(z: float) -> float:
    zc = clamp(z, -30.0, 30.0)
    return 1.0 / (1.0 + math.exp(-zc))


def _stats(profile: Any) -> dict[str, float]:
    raw = getattr(profile, "stats", None)
    raw_map = raw if isinstance(raw, Mapping) else {}
    return {
        name: clamp(_finite_float(raw_map.get(name), 50.0), 0.0, 100.0)
        for name in STAT_NAMES
    }


def _posterior_accept_mean(profile: Any) -> float:
    method = getattr(profile, "posterior_accept_mean", None)
    if callable(method):
        try:
            return clamp(_finite_float(method(), 0.5), 0.0, 1.0)
        except Exception:
            pass
    alpha = _finite_float(getattr(profile, "alpha", 1.0), 1.0)
    beta = _finite_float(getattr(profile, "beta", 1.0), 1.0)
    return clamp(alpha / max(alpha + beta, 1e-9), 0.0, 1.0)


def _cooldown_survival_mean(profile: Any) -> float:
    method = getattr(profile, "cooldown_survival_mean", None)
    if callable(method):
        try:
            return clamp(_finite_float(method(), 0.5), 0.0, 1.0)
        except Exception:
            pass
    alpha = _finite_float(getattr(profile, "cooldown_alpha", 1.0), 1.0)
    beta = _finite_float(getattr(profile, "cooldown_beta", 1.0), 1.0)
    return clamp(alpha / max(alpha + beta, 1e-9), 0.0, 1.0)


def _observed_count(profile: Any) -> float:
    beta_obs = max(
        0.0,
        _finite_float(getattr(profile, "alpha", 1.0), 1.0)
        + _finite_float(getattr(profile, "beta", 1.0), 1.0)
        - 2.0,
    )
    return max(0.0, _finite_float(getattr(profile, "effective_n", 0.0), 0.0), beta_obs)


def _call_compatible(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call an injected callable with the subset of keyword arguments it accepts."""
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    params = signature.parameters
    if not any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values()):
        kwargs = {key: value for key, value in kwargs.items() if key in params}
    return fn(*args, **kwargs)


def normalize_capability_profiles(
    profiles: Mapping[str, Any] | Iterable[Any] | None,
) -> dict[str, Any]:
    """Normalize injected profile mappings/iterables without requiring concrete classes.

    Values may be ``AgentCapabilityProfile`` instances, dictionaries matching that
    contract, or duck-typed objects exposing the same attributes.  Dictionary input
    is converted through the contract builder; other objects are left untouched so
    callers can supply lightweight test doubles.
    """
    if profiles is None:
        return {}
    if isinstance(profiles, Mapping):
        items = list(profiles.items())
    else:
        items = [(str(index), value) for index, value in enumerate(profiles or [])]
    normalized: dict[str, Any] = {}
    for fallback_key, raw in items:
        if isinstance(raw, AgentCapabilityProfile):
            profile = raw
        elif isinstance(raw, Mapping):
            profile = AgentCapabilityProfile.from_dict(dict(raw))
        elif hasattr(raw, "agent_id") and hasattr(raw, "stats"):
            profile = raw
        else:
            raise TypeError(f"unsupported_capability_profile:{type(raw).__name__}")
        key = str(fallback_key or getattr(profile, "agent_id", "") or len(normalized))
        normalized[key] = profile
    return normalized


def build_default_capability_profiles() -> dict[str, AgentCapabilityProfile]:
    """Build neutral contract profiles used only when no profile mapping is injected.

    These rows carry no empirical evidence (``effective_n=0`` and Beta(1,1)
    posteriors).  They are structural defaults rather than measured priors.
    """
    neutral_stats = {name: 50.0 for name in STAT_NAMES}
    rows = (
        ("local:harness", "local-harness", "local", "local-harness", "support"),
        ("devin:swe-2-1-max", "devin-default", "devin", "swe-2-1-max", "burst"),
        ("codex:gpt-6.2-sol", "codex-sol-default", "codex", "gpt-6.2-sol", "judge"),
    )
    return {
        key: AgentCapabilityProfile(
            agent_id=agent_id,
            agent_family=family,
            model=model,
            role_archetype=role,
            stats=dict(neutral_stats),
        )
        for key, agent_id, family, model, role in rows
    }


def path_count_penalty(
    profile: Any,
    path_count: int,
    *,
    prior_support_used: bool = False,
) -> float:
    """Return the logit penalty caused by wide path count.

    The wide-scope penalty is deliberately severe without decomposition or
    pre-support at four or more paths.  Prior support leaves a smaller residual
    penalty that can be further reduced by the observed synergy stat.
    """
    n_paths = max(0, int(path_count))
    if n_paths <= 1:
        return 0.0
    if n_paths < 4:
        return 0.0 if prior_support_used else 0.10 * (n_paths - 1)
    if prior_support_used:
        syn = clamp((_stats(profile).get("synergy", 50.0) - 50.0) / 50.0, -1.0, 1.0)
        return max(0.0, 0.18 + 0.05 * (n_paths - 4) - 0.15 * syn)
    return 0.90 + 0.25 * (n_paths - 4)


def _path_penalty_logit(profile: Any, n_paths: int, prior_support_used: bool) -> float:
    return path_count_penalty(profile, n_paths, prior_support_used=prior_support_used)


class LocalPartyCalibrator:
    """Self-contained calibrated probability, cost, utility, and pacing fallback."""

    def estimate_success_probability(
        self,
        profile: Any,
        task: TaskDescriptor,
        *,
        cooldown_pressure: float = 0.0,
        prior_support_used: bool = False,
        jev_prob: float | None = None,
        temperature: float = 1.0,
    ) -> dict[str, Any]:
        p_beta = clamp(_posterior_accept_mean(profile), _PROB_EPS, 1.0 - _PROB_EPS)
        obs_n = _observed_count(profile)
        n_paths = len(task.allowed_paths)
        diff_adj = {"low": 0.15, "medium": 0.0, "high": -0.25}.get(task.difficulty, 0.0)
        stat_key = "attack" if str(task.access).lower() in ("edit", "write") else "support"
        stat_adj = 0.25 * clamp((_stats(profile).get(stat_key, 50.0) - 50.0) / 50.0, -1.0, 1.0)
        fail_pen = 0.35 * min(4, max(0, int(task.repeated_failures)))
        path_pen = path_count_penalty(profile, n_paths, prior_support_used=prior_support_used)
        logit_exec = _logit(p_beta) + diff_adj + stat_adj - path_pen - fail_pen

        temp = clamp(float(temperature), 0.1, 10.0)
        if jev_prob is not None:
            w_jev = clamp(0.45 / (1.0 + obs_n / 10.0), 0.18, 0.45)
            blended_logit = ((1.0 - w_jev) * logit_exec + w_jev * _logit(float(jev_prob))) / temp
        else:
            blended_logit = logit_exec / temp
        p_exec = clamp(_sigmoid(blended_logit), 0.0, 1.0)

        cd_obs = max(
            0.0,
            _finite_float(getattr(profile, "cooldown_alpha", 1.0), 1.0)
            + _finite_float(getattr(profile, "cooldown_beta", 1.0), 1.0)
            - 2.0,
        )
        cd_base = _cooldown_survival_mean(profile) if cd_obs > 1e-6 else 0.95
        cp = clamp(float(cooldown_pressure), 0.0, 1.0)
        availability = clamp(cd_base * (1.0 - 0.65 * cp), 0.02, 1.0)
        p_effective = clamp(p_exec * availability, 0.0, 1.0)

        raw_density = clamp(obs_n / (obs_n + 5.0), 0.0, 1.0)
        if n_paths >= 4 and not prior_support_used:
            raw_density *= 0.75
        return {
            "p_exec": round(p_exec, 6),
            "availability": round(availability, 6),
            "p_effective": round(p_effective, 6),
            "support_density": round(raw_density, 6),
            "abstain_off_support": raw_density < 0.20,
            "path_penalty": round(path_pen, 6),
        }

    def estimate_time_and_cost(
        self,
        profile: Any,
        task: TaskDescriptor,
        *,
        queue_depth: int = 0,
        cooldown_remaining_sec: float = 0.0,
    ) -> dict[str, float]:
        wait_sec = max(0.0, float(cooldown_remaining_sec)) + max(0, int(queue_depth)) * 30.0
        diff_scale = {"low": 0.65, "medium": 1.0, "high": 1.45}.get(task.difficulty, 1.0)
        access_scale = 0.65 if str(task.access).startswith("read") else 1.0
        path_scale = 1.0 + 0.12 * max(0, len(task.allowed_paths) - 1)
        speed = _stats(profile).get("attack_speed", 50.0)
        speed_scale = clamp(1.0 - 0.25 * ((speed - 50.0) / 50.0), 0.65, 1.35)
        mult = diff_scale * access_scale * path_scale * speed_scale

        p50 = max(5.0, _finite_float(getattr(profile, "dur_p50_sec", 600.0), 600.0) * mult)
        p90 = max(p50 * 1.15, _finite_float(getattr(profile, "dur_p90_sec", 1200.0), 1200.0) * mult)
        cache_factor = clamp(1.15 - 0.003 * _finite_float(getattr(profile, "cache_hit_mean", 45.0), 45.0), 0.70, 1.15)
        est_tokens = max(500.0, _finite_float(getattr(profile, "tokens_mean", 1_500_000.0), 1_500_000.0) * mult * cache_factor)
        rate = self._cost_rate_usd_per_mtok(profile)
        return {
            "est_queue_wait_sec": round(wait_sec, 3),
            "est_exec_p50_sec": round(p50, 3),
            "est_exec_p90_sec": round(p90, 3),
            "est_total_sec": round(wait_sec + p50, 3),
            "est_tokens": round(est_tokens, 2),
            "est_cost_usd": round((est_tokens / 1_000_000.0) * rate, 6),
        }

    def compute_expected_utility(
        self,
        task: TaskDescriptor,
        p_effective: float,
        est_total_sec: float,
        est_tokens: float,
        rework_p: float,
        cooldown_risk: float,
    ) -> float:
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

    def compare_execution_modes(
        self,
        tasks: list[TaskDescriptor],
        *,
        free_ram_gb: float = 16.0,
        queue_depth: int = 0,
        cooldown_hits_lookback: int = 0,
        cooldown_pressure: float = 0.0,
        path_lane_count: int = 1,
        **_: Any,
    ) -> dict[str, Any]:
        del cooldown_hits_lookback
        if any(task.depends_on for task in tasks):
            mode = "SEQUENTIAL_CHAIN"
        elif path_lane_count >= 2 and free_ram_gb >= 4.0 * path_lane_count and cooldown_pressure < 0.45 and queue_depth < 4:
            mode = "PARALLEL_WAVE"
        elif len(tasks) > 1 and cooldown_pressure < 0.35 and queue_depth == 0:
            mode = "PARALLEL_WAVE"
        else:
            mode = "STAGGERED_BATCH"
        return {
            "recommended_mode": mode,
            "recommended_batch_size": max(1, min(len(tasks), int(max(1.0, free_ram_gb) // 4))),
            "recommended_stagger_sec": 30.0 if mode == "STAGGERED_BATCH" else 0.0,
        }

    @staticmethod
    def _cost_rate_usd_per_mtok(profile: Any) -> float:
        fam = str(getattr(profile, "agent_family", "") or "").strip().lower()
        mod = str(getattr(profile, "model", "") or "").strip().lower()
        if any(marker in mod for marker in ("swe-2", "gpt-6.2-sol", "luna", "oauth", "ollama")):
            return 0.0
        if "jev" in mod or fam == "jev":
            return _COST_PER_MTOK_USD["jev"]
        if fam in _COST_PER_MTOK_USD:
            return _COST_PER_MTOK_USD[fam]
        return _COST_PER_MTOK_USD["api"] if "api" in mod else 0.0


def score_loadout_roi(
    skills: tuple[str, ...],
    mcp_tools: tuple[str, ...],
    cli_tools: tuple[str, ...],
    history_entry: dict[str, float] | None = None,
) -> tuple[int, float, float, float]:
    """Compute prompt overhead, observed stats, and ROI with a skill-scatter penalty."""
    n_skills = len(skills)
    overhead = 180 + 140 * n_skills + 80 * len(mcp_tools) + 50 * len(cli_tools)
    scatter_pen = 0.0
    if n_skills >= 5:
        overhead += 600 * (n_skills - 3)
        scatter_pen = 0.30 + 0.08 * (n_skills - 5)
    runs = float((history_entry or {}).get("runs") or 0.0)
    succ = clamp(float((history_entry or {}).get("success_rate") if history_entry and "success_rate" in history_entry else 0.5), 0.0, 1.0)
    overhead_pen = 0.00012 * max(0, overhead - 600)
    roi = clamp(succ - overhead_pen - scatter_pen, 0.01, 1.0)
    return overhead, runs, succ, round(roi, 4)


def _registry_pick(registry: Any | None, capability: str, scope: str | None) -> str | None:
    if registry is None or not hasattr(registry, "select_best"):
        return None
    try:
        row = registry.select_best(capability, scope, live=False)
        if isinstance(row, Mapping) and row.get("id"):
            return str(row["id"])
    except Exception:
        return None
    return None


def _stage_tools(
    task: TaskDescriptor,
    stage: str,
    registry: Any | None,
) -> tuple[tuple[str, ...], tuple[str, ...], str | None, tuple[str, ...], str]:
    tclass = task.task_class
    mcp: list[str] = []
    cli: list[str] = []
    search_bridge: str | None = None
    mem: tuple[str, ...] = ()
    verify = ""
    if stage == "pre_support" or tclass == "research_web":
        doc_tool = _registry_pick(registry, "search_docs", "read-only")
        local_tool = _registry_pick(registry, "search_local", "read-only")
        if doc_tool and tclass == "research_web":
            mcp.append(doc_tool)
        if local_tool:
            cli.append(local_tool)
        search_bridge = "scripts/devin_search_plugin.py" if tclass == "research_web" else "scripts/codex_safe_search.py"
        mem = ("scripts/memsync.py",)
    elif stage == "burst_attack":
        if tclass in ("java_core_edit", "orch_core_edit", "python_script_edit"):
            cli.append(_registry_pick(registry, "script_exec", "edit") or "python")
    elif stage == "defense_verify":
        cli.append(_registry_pick(registry, "script_exec", "edit") or "python")
    elif stage == "recirculate":
        mem = ("scripts/memsync.py",)

    if stage in ("burst_attack", "defense_verify"):
        if tclass == "java_core_edit":
            verify = "gradlew.bat test"
        elif tclass in ("python_script_edit", "orch_core_edit", "multi_file_edit", "general_edit"):
            verify = "python -B -m unittest"
        elif tclass == "doc_config_edit":
            verify = "python -B scripts/doc_tier_check.py"
    return tuple(mcp[:2]), tuple(cli[:2]), search_bridge, mem, verify


def _normalize_loadout(raw: Any) -> WeaponArtifactLoadout:
    if isinstance(raw, WeaponArtifactLoadout):
        return raw
    if isinstance(raw, Mapping):
        return WeaponArtifactLoadout.from_dict(dict(raw))
    raise TypeError(f"unsupported_loadout:{type(raw).__name__}")


def _lookup_loadout(
    loadouts: Mapping[str, Any],
    task: TaskDescriptor,
    agent_family: str,
    stage: str,
) -> WeaponArtifactLoadout | None:
    keys = (
        f"{agent_family}:{stage}:{task.task_class}",
        f"{stage}:{task.task_class}",
        stage,
    )
    for key in keys:
        if key in loadouts:
            return _normalize_loadout(loadouts[key])
    return None


def select_loadout(
    task: TaskDescriptor,
    agent_family: str,
    stage: str,
    *,
    history_roi: dict[str, dict[str, float]] | None = None,
    registry: Any | None = None,
    loadouts: Mapping[str, Any] | None = None,
) -> WeaponArtifactLoadout:
    """Build or look up a minimal stage/task weapon-artifact loadout."""
    if loadouts is not None:
        injected = _lookup_loadout(loadouts, task, agent_family, stage)
        if injected is not None:
            return injected
    tclass = task.task_class
    base_skills = (
        _TASK_SKILLS.get(tclass, ("demo1-staged-method",))
        if stage == "burst_attack"
        else _STAGE_SKILLS.get(stage, ("demo1-staged-method",))
    )
    skills = tuple(base_skills[:3])
    mcp_tools, cli_tools, search_bridge, mem_bridges, verify_cmd = _stage_tools(task, stage, registry)

    loadout_id = f"{agent_family}:{stage}:{tclass}"
    hist = None
    if isinstance(history_roi, Mapping):
        hist = history_roi.get(loadout_id) or history_roi.get(f"{stage}:{tclass}") or history_roi.get(stage)
    if hist and float(hist.get("runs") or 0.0) >= 3.0 and float(hist.get("success_rate") or 0.5) < 0.35:
        skills = skills[:1]
        mcp_tools = ()

    overhead, runs, succ, roi = score_loadout_roi(skills, mcp_tools, cli_tools, hist)
    return WeaponArtifactLoadout(
        loadout_id=loadout_id,
        agent_family=agent_family,
        stage=stage,
        task_class=tclass,
        skills=skills,
        mcp_tools=mcp_tools,
        cli_tools=cli_tools,
        search_bridge=search_bridge,
        memory_bridges=mem_bridges,
        verify_cmd=verify_cmd,
        est_prompt_overhead_tokens=overhead,
        observed_runs=runs,
        observed_success_rate=succ,
        roi_score=roi,
    )


def split_path_lanes(paths: Iterable[str], *, max_lanes: int = 3) -> list[list[str]]:
    """Deterministically split four-or-more-path scopes into parallel lane slices."""
    clean = [str(path) for path in paths if str(path)]
    if len(clean) < 4:
        return [clean] if clean else []
    lane_count = min(max(1, int(max_lanes)), max(2, math.ceil(len(clean) / 3)))
    lanes: list[list[str]] = [[] for _ in range(lane_count)]
    for index, path in enumerate(clean):
        lanes[index % lane_count].append(path)
    return lanes


def requires_multi_stage_party(task: TaskDescriptor) -> bool:
    """Return True when the task needs decomposition instead of one burst lane."""
    return (
        len(task.allowed_paths) >= 4
        or (int(task.priority) == 0 and task.difficulty == "high")
        or int(task.repeated_failures) >= 1
    )


def select_party_stages(task: TaskDescriptor, *, cooldown_pressure: float = 0.0) -> list[str]:
    """Select canonical party stages in contract order."""
    selected = {"pre_support", "burst_attack"}
    if len(task.allowed_paths) >= 4 or task.depends_on:
        selected.add("parallel_linkage")
    if not str(task.access).startswith("read") or int(task.priority) == 0:
        selected.add("defense_verify")
    if int(task.repeated_failures) >= 1 or cooldown_pressure >= 0.40:
        selected.add("recovery_swap")
    if int(task.priority) == 0 or int(task.repeated_failures) >= 1:
        selected.add("recirculate")
    return [stage for stage in PARTY_STAGES if stage in selected]


def _is_burst_lane(key: str, profile: Any) -> bool:
    lk = str(key).lower()
    lm = str(getattr(profile, "model", "") or "").lower()
    role = str(getattr(profile, "role_archetype", "") or "").lower()
    return (
        role in ("burst", "burst_attack", "executor")
        or any(marker in lm for marker in _BURST_MODEL_MARKERS)
        or "codex" in lk
        or "devin" in lk
    )


def _stage_stat_score(stage: str, profile: Any) -> float:
    weights = _STAGE_STAT_WEIGHTS.get(stage, {})
    stats = _stats(profile)
    return sum((stats[name] / 100.0) * weights.get(name, 0.0) for name in STAT_NAMES)


def _probability_result(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        p_eff = clamp(_finite_float(raw.get("p_effective"), _finite_float(raw.get("p_exec"), 0.5)), 0.0, 1.0)
        return dict(raw, p_effective=p_eff)
    p_eff = clamp(_finite_float(raw, 0.5), 0.0, 1.0)
    return {"p_exec": p_eff, "availability": 1.0, "p_effective": p_eff, "support_density": 0.0, "abstain_off_support": False}


def _time_cost_result(raw: Any) -> dict[str, float]:
    if isinstance(raw, Mapping):
        total = _finite_float(raw.get("est_total_sec"), _finite_float(raw.get("est_exec_p50_sec"), 600.0))
        p50 = _finite_float(raw.get("est_exec_p50_sec"), total)
        return {
            "est_queue_wait_sec": _finite_float(raw.get("est_queue_wait_sec"), 0.0),
            "est_exec_p50_sec": p50,
            "est_exec_p90_sec": _finite_float(raw.get("est_exec_p90_sec"), max(p50 * 1.15, p50)),
            "est_total_sec": total,
            "est_tokens": max(0.0, _finite_float(raw.get("est_tokens"), 1_500_000.0)),
            "est_cost_usd": _finite_float(raw.get("est_cost_usd"), 0.0),
        }
    total = max(0.0, _finite_float(raw, 600.0))
    return {
        "est_queue_wait_sec": 0.0,
        "est_exec_p50_sec": total,
        "est_exec_p90_sec": total * 1.15,
        "est_total_sec": total,
        "est_tokens": 1_500_000.0,
        "est_cost_usd": 0.0,
    }


class PartyComposer:
    """Compose SINGLE_AGENT or ordered MULTI_STAGE_PARTY execution plans."""

    def __init__(
        self,
        profiles: Mapping[str, Any] | Iterable[Any] | None = None,
        *,
        calibrator: Any | None = None,
        loadout_selector: Callable[..., Any] | Mapping[str, Any] | None = None,
        loadouts: Mapping[str, Any] | None = None,
        execution_mode_selector: Callable[..., Any] | None = None,
        history_roi: dict[str, dict[str, float]] | None = None,
        tool_registry: Any | None = None,
    ) -> None:
        self._local_calibrator = LocalPartyCalibrator()
        self.calibrator = calibrator if calibrator is not None else self._local_calibrator
        self.profiles = normalize_capability_profiles(profiles) if profiles is not None else build_default_capability_profiles()
        self.loadout_selector = loadout_selector
        self.loadouts = loadouts
        self.execution_mode_selector = execution_mode_selector
        self.history_roi = history_roi
        self.tool_registry = tool_registry

    def _calibrator_call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        source = self.calibrator
        fn = None
        if isinstance(source, Mapping):
            candidate = source.get(name)
            fn = candidate if callable(candidate) else None
        else:
            candidate = getattr(source, name, None)
            fn = candidate if callable(candidate) else None
        if fn is None:
            fn = getattr(self._local_calibrator, name)
        return _call_compatible(fn, *args, **kwargs)

    def _choose_execution_mode(self, task: TaskDescriptor, queue_state: dict[str, Any], lane_count: int) -> str:
        selector = self.execution_mode_selector
        if selector is not None:
            raw = _call_compatible(
                selector,
                task,
                queue_state=queue_state,
                path_lane_count=lane_count,
                free_ram_gb=float(queue_state.get("free_ram_gb") or 16.0),
            )
        else:
            raw = self._calibrator_call(
                "compare_execution_modes",
                [task],
                free_ram_gb=float(queue_state.get("free_ram_gb") or 16.0),
                queue_depth=int(queue_state.get("queue_depth") or 0),
                cooldown_hits_lookback=int(queue_state.get("cooldown_hits_lookback") or 0),
                cooldown_pressure=float(queue_state.get("cooldown_pressure") or 0.0),
                path_lane_count=lane_count,
            )
        mode = raw.get("recommended_mode") if isinstance(raw, Mapping) else raw
        mode_text = str(mode or "STAGGERED_BATCH")
        return mode_text if mode_text in EXECUTION_MODES else "STAGGERED_BATCH"

    def _estimate_success(
        self,
        key: str,
        profile: Any,
        task: TaskDescriptor,
        queue_state: dict[str, Any],
        jev_probs: Mapping[str, float],
        *,
        prior_support_used: bool,
    ) -> dict[str, Any]:
        raw = self._calibrator_call(
            "estimate_success_probability",
            profile,
            task,
            cooldown_pressure=float(queue_state.get("cooldown_pressure") or 0.0),
            prior_support_used=prior_support_used,
            jev_prob=jev_probs.get(key),
        )
        return _probability_result(raw)

    def _estimate_time_cost(
        self,
        profile: Any,
        task: TaskDescriptor,
        queue_state: dict[str, Any],
    ) -> dict[str, float]:
        raw = self._calibrator_call(
            "estimate_time_and_cost",
            profile,
            task,
            queue_depth=int(queue_state.get("queue_depth") or 0),
            cooldown_remaining_sec=float(queue_state.get("cooldown_remaining_sec") or 0.0),
        )
        return _time_cost_result(raw)

    def _compute_utility(
        self,
        task: TaskDescriptor,
        prob: Mapping[str, Any],
        time_cost: Mapping[str, float],
        profile: Any,
        queue_state: dict[str, Any],
    ) -> float:
        raw = self._calibrator_call(
            "compute_expected_utility",
            task,
            float(prob.get("p_effective") or 0.0),
            float(time_cost.get("est_total_sec") or 0.0),
            float(time_cost.get("est_tokens") or 0.0),
            _finite_float(getattr(profile, "rework_rate", 0.2), 0.2),
            float(queue_state.get("cooldown_pressure") or 0.0),
        )
        return _finite_float(raw, 0.0)

    def _pick_stage_profile(
        self,
        stage: str,
        task: TaskDescriptor,
        queue_state: dict[str, Any],
        jev_probs: Mapping[str, float],
        *,
        exclude_key: str | None = None,
    ) -> tuple[str, Any]:
        items = [(key, profile) for key, profile in self.profiles.items() if key != exclude_key] or list(self.profiles.items())
        if not items:
            raise ValueError("no_capability_profiles")

        def rank(item: tuple[str, Any]) -> tuple[float, float, str]:
            key, profile = item
            prior_used = stage != "pre_support"
            prob = self._estimate_success(key, profile, task, queue_state, jev_probs, prior_support_used=prior_used)
            time_cost = self._estimate_time_cost(profile, task, queue_state)
            ev = self._compute_utility(task, prob, time_cost, profile, queue_state)
            bonus = 25.0 * _stage_stat_score(stage, profile)
            role = str(getattr(profile, "role_archetype", "") or "").lower()
            key_low = key.lower()
            model_low = str(getattr(profile, "model", "") or "").lower()
            burst_lane = _is_burst_lane(key, profile)
            if stage in ("pre_support", "parallel_linkage"):
                if burst_lane:
                    bonus -= 100.0 if stage == "pre_support" else 20.0
                if role in _SUPPORT_ROLE_MARKERS or any(marker in key_low for marker in ("agy", "local", "scout")) or "flash" in model_low:
                    bonus += 25.0
            elif stage == "burst_attack" and burst_lane:
                bonus += 15.0 if task.task_class in ("java_core_edit", "orch_core_edit") and "gpt-6.2-sol" in model_low else 10.0
            elif stage == "defense_verify" and role in _VERIFY_ROLE_MARKERS:
                bonus += 20.0
            elif stage == "recovery_swap":
                bonus += 15.0 * (_stats(profile).get("recovery", 50.0) / 100.0)
            return ev + bonus, float(prob.get("p_effective") or 0.0), key

        return max(items, key=rank)

    def _stage_task(self, task: TaskDescriptor, stage: str) -> TaskDescriptor:
        if stage not in ("pre_support", "recirculate"):
            return task
        return TaskDescriptor(
            worker=task.worker,
            title=task.title,
            goal=task.goal,
            access="read-only",
            priority=task.priority,
            difficulty="low",
            task_class="analysis_readonly" if stage == "pre_support" else "doc_config_edit",
            allowed_paths=tuple(task.allowed_paths[:2]),
            acceptance=tuple(task.acceptance),
            depends_on=tuple(task.depends_on),
            repeated_failures=task.repeated_failures,
            deadline_sec=task.deadline_sec,
        )

    def _select_stage_loadout(
        self,
        stage_task: TaskDescriptor,
        profile: Any,
        stage: str,
        history_roi: dict[str, dict[str, float]] | None,
    ) -> WeaponArtifactLoadout:
        family = str(getattr(profile, "agent_family", "") or "unknown")
        selector = self.loadout_selector
        if callable(selector):
            raw = _call_compatible(
                selector,
                stage_task,
                family,
                stage,
                history_roi=history_roi,
                registry=self.tool_registry,
                loadouts=self.loadouts,
            )
            return _normalize_loadout(raw)
        mapping = selector if isinstance(selector, Mapping) else self.loadouts
        return select_loadout(
            stage_task,
            family,
            stage,
            history_roi=history_roi,
            registry=self.tool_registry,
            loadouts=mapping,
        )

    def _build_stage_plan(
        self,
        stage: str,
        key: str,
        profile: Any,
        task: TaskDescriptor,
        exec_mode: str,
        queue_state: dict[str, Any],
        jev_probs: Mapping[str, float],
        history_roi: dict[str, dict[str, float]] | None,
    ) -> PartyStagePlan:
        stage_task = self._stage_task(task, stage)
        prob = self._estimate_success(
            key,
            profile,
            stage_task,
            queue_state,
            jev_probs,
            prior_support_used=stage != "pre_support",
        )
        time_cost = self._estimate_time_cost(profile, stage_task, queue_state)
        ev = self._compute_utility(stage_task, prob, time_cost, profile, queue_state)
        loadout = self._select_stage_loadout(stage_task, profile, stage, history_roi)
        return PartyStagePlan(
            stage=stage,
            assigned_agent_id=str(getattr(profile, "agent_id", key) or key),
            model=str(getattr(profile, "model", "") or "unknown"),
            loadout=loadout,
            execution_mode="SINGLE_AGENT" if exec_mode == "SINGLE_AGENT" else exec_mode,
            est_p_success=round(float(prob.get("p_effective") or 0.0), 4),
            est_duration_sec=round(float(time_cost.get("est_exec_p50_sec") or 0.0), 2),
            est_queue_wait_sec=round(float(time_cost.get("est_queue_wait_sec") or 0.0), 2),
            est_tokens=int(round(float(time_cost.get("est_tokens") or 0.0))),
            expected_utility=ev,
        )

    def estimate_synergy_lift(
        self,
        task: TaskDescriptor,
        burst_key: str,
        burst_profile: Any,
        queue_state: dict[str, Any],
    ) -> float:
        """Estimate observed/calibrated lift from pre-support around the burst lane."""
        for suffix in (":prior_support", "+support"):
            support_profile = self.profiles.get(f"{burst_key}{suffix}")
            if support_profile is not None:
                obs_pair = min(_observed_count(support_profile), _observed_count(burst_profile))
                if obs_pair > 0.0 or (
                    _finite_float(getattr(support_profile, "alpha", 1.0), 1.0) + _finite_float(getattr(support_profile, "beta", 1.0), 1.0) > 2.0
                    and _finite_float(getattr(burst_profile, "alpha", 1.0), 1.0) + _finite_float(getattr(burst_profile, "beta", 1.0), 1.0) > 2.0
                ):
                    return round(_posterior_accept_mean(support_profile) - _posterior_accept_mean(burst_profile), 4)
        obs = _observed_count(burst_profile)
        if obs <= 0.0:
            return 0.0
        cd_press = float(queue_state.get("cooldown_pressure") or 0.0)
        raw_with = self._calibrator_call(
            "estimate_success_probability",
            burst_profile,
            task,
            cooldown_pressure=cd_press,
            prior_support_used=True,
            jev_prob=None,
        )
        raw_without = self._calibrator_call(
            "estimate_success_probability",
            burst_profile,
            task,
            cooldown_pressure=cd_press,
            prior_support_used=False,
            jev_prob=None,
        )
        p_with = float(_probability_result(raw_with).get("p_effective") or 0.0)
        p_without = float(_probability_result(raw_without).get("p_effective") or 0.0)
        synergy_observed = clamp((_stats(burst_profile).get("synergy", 50.0) - 50.0) / 200.0, -0.15, 0.25)
        weight = clamp(obs / (obs + 6.0), 0.0, 1.0)
        return round(weight * ((p_with - p_without) + synergy_observed), 4)

    def compose(
        self,
        task: TaskDescriptor | Mapping[str, Any],
        *,
        queue_state: dict[str, Any] | None = None,
        jev_probs: dict[str, float] | None = None,
        history_roi: dict[str, dict[str, float]] | None = None,
    ) -> PartyComposition:
        """Compose one contract PartyComposition for ``task``."""
        normalized_task = TaskDescriptor.normalize(dict(task)) if isinstance(task, Mapping) else task
        if not self.profiles:
            return PartyComposition(
                worker=normalized_task.worker,
                decision_mode="SINGLE_AGENT",
                rationale="no_profiles_available",
            )
        qs = dict(queue_state or {})
        jprobs = dict(jev_probs or {})
        hist = history_roi if history_roi is not None else self.history_roi
        cd_press = clamp(float(qs.get("cooldown_pressure") or 0.0), 0.0, 1.0)
        path_lanes = split_path_lanes(normalized_task.allowed_paths)
        lane_count = len(path_lanes)
        exec_mode = self._choose_execution_mode(normalized_task, qs, lane_count)
        burst_key, burst_profile = self._pick_stage_profile("burst_attack", normalized_task, qs, jprobs)

        metrics = {
            "path_count": float(len(normalized_task.allowed_paths)),
            "path_lane_count": float(lane_count),
            "path_penalty_without_support": path_count_penalty(burst_profile, len(normalized_task.allowed_paths), prior_support_used=False),
            "path_penalty_with_support": path_count_penalty(burst_profile, len(normalized_task.allowed_paths), prior_support_used=True),
            "cooldown_pressure": cd_press,
            "profile_count": float(len(self.profiles)),
        }
        if not requires_multi_stage_party(normalized_task):
            single_plan = self._build_stage_plan(
                "burst_attack",
                burst_key,
                burst_profile,
                normalized_task,
                "SINGLE_AGENT",
                qs,
                jprobs,
                hist,
            )
            return PartyComposition(
                worker=normalized_task.worker,
                decision_mode="SINGLE_AGENT",
                stages=[single_plan],
                total_ev=single_plan.expected_utility,
                party_synergy_lift=0.0,
                calibration_metrics=metrics,
                rationale="narrow_scope_single_agent_optimal",
            )

        stage_names = select_party_stages(normalized_task, cooldown_pressure=cd_press)
        plans: list[PartyStagePlan] = []
        for stage in stage_names:
            exclude = burst_key if stage in ("pre_support", "defense_verify") and len(self.profiles) > 1 else None
            if stage == "burst_attack":
                stage_key, stage_profile = burst_key, burst_profile
            else:
                stage_key, stage_profile = self._pick_stage_profile(
                    stage,
                    normalized_task,
                    qs,
                    jprobs,
                    exclude_key=exclude,
                )
            plans.append(
                self._build_stage_plan(stage, stage_key, stage_profile, normalized_task, exec_mode, qs, jprobs, hist)
            )

        lift = self.estimate_synergy_lift(normalized_task, burst_key, burst_profile, qs)
        burst_ev = next(plan.expected_utility for plan in plans if plan.stage == "burst_attack")
        total_ev = round(burst_ev + (lift * 40.0) - 4.0 * max(0, len(plans) - 1), 4)
        split_note = f"path_split_lanes={lane_count}" if lane_count >= 2 else "path_split_lanes=0"
        return PartyComposition(
            worker=normalized_task.worker,
            decision_mode="MULTI_STAGE_PARTY",
            stages=plans,
            total_ev=total_ev,
            party_synergy_lift=lift,
            calibration_metrics=metrics,
            rationale=f"decomposed_party_stages={','.join(stage_names)};{split_note}",
        )


def compose_party(
    task: TaskDescriptor | Mapping[str, Any],
    profiles: Mapping[str, Any] | Iterable[Any] | None = None,
    *,
    calibrator: Any | None = None,
    loadout_selector: Callable[..., Any] | Mapping[str, Any] | None = None,
    loadouts: Mapping[str, Any] | None = None,
    execution_mode_selector: Callable[..., Any] | None = None,
    queue_state: dict[str, Any] | None = None,
    jev_probs: dict[str, float] | None = None,
    history_roi: dict[str, dict[str, float]] | None = None,
    tool_registry: Any | None = None,
) -> PartyComposition:
    """One-shot convenience wrapper around :class:`PartyComposer`.

    Passing ``profiles=None`` uses :func:`build_default_capability_profiles`;
    pass an empty mapping when an explicit no-evidence/empty roster is desired.
    """
    composer = PartyComposer(
        profiles,
        calibrator=calibrator,
        loadout_selector=loadout_selector,
        loadouts=loadouts,
        execution_mode_selector=execution_mode_selector,
        history_roi=history_roi,
        tool_registry=tool_registry,
    )
    return composer.compose(task, queue_state=queue_state, jev_probs=jev_probs, history_roi=history_roi)


__all__ = [
    "LocalPartyCalibrator",
    "PartyComposer",
    "build_default_capability_profiles",
    "compose_party",
    "normalize_capability_profiles",
    "path_count_penalty",
    "requires_multi_stage_party",
    "score_loadout_roi",
    "select_loadout",
    "select_party_stages",
    "split_path_lanes",
]
