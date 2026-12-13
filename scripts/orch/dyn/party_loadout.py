#!/usr/bin/env python3
"""Weapon/artifact loadout selector and multi-stage agent party composer.

Stdlib-only, Python 3.11 `-B` safe, UTF-8 safe, zero fake random priors.
"""
from __future__ import annotations

from typing import Any

from scripts.orch.contracts import (
    AgentCapabilityProfile,
    PartyComposition,
    PartyStagePlan,
    TaskDescriptor,
    WeaponArtifactLoadout,
    clamp,
)
from scripts.orch.dyn.calib_bandit import (
    compute_expected_utility,
    estimate_success_probability,
    estimate_time_and_cost,
)
from scripts.agy_native_policy import native_model_excluded
from scripts.orch.dyn.pacing_hazard import compare_execution_modes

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


def _safe_registry(registry: Any | None) -> Any | None:
    if registry is not None:
        return registry
    try:
        from scripts import tool_capability_registry as mod
        return mod
    except Exception:
        return None


def _registry_pick(reg: Any | None, capability: str, scope: str | None) -> str | None:
    if reg is None or not hasattr(reg, "select_best"):
        return None
    try:
        row = reg.select_best(capability, scope, live=False)
        if isinstance(row, dict) and row.get("id"):
            return str(row["id"])
    except Exception:
        return None
    return None


def score_loadout_roi(
    skills: tuple[str, ...],
    mcp_tools: tuple[str, ...],
    cli_tools: tuple[str, ...],
    history_entry: dict[str, float] | None = None,
) -> tuple[int, float, float, float]:
    """Compute prompt overhead, observed stats, and ROI with SKILL_SCATTER (>=5 skills) penalty."""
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


def _stage_tools(
    task: TaskDescriptor,
    stage: str,
    reg: Any | None,
) -> tuple[tuple[str, ...], tuple[str, ...], str | None, tuple[str, ...], str]:
    tclass = task.task_class
    mcp: list[str] = []
    cli: list[str] = []
    search_bridge: str | None = None
    mem: tuple[str, ...] = ()
    verify = ""
    if stage == "pre_support" or tclass == "research_web":
        doc_tool = _registry_pick(reg, "search_docs", "read-only")
        local_tool = _registry_pick(reg, "search_local", "read-only")
        if doc_tool and tclass == "research_web":
            mcp.append(doc_tool)
        if local_tool:
            cli.append(local_tool)
        search_bridge = "scripts/devin_search_plugin.py" if tclass == "research_web" else "scripts/codex_safe_search.py"
        mem = ("scripts/memsync.py",)
    elif stage == "burst_attack":
        if tclass in ("java_core_edit", "orch_core_edit", "python_script_edit"):
            cli.append(_registry_pick(reg, "script_exec", "edit") or "python")
    elif stage == "defense_verify":
        cli.append(_registry_pick(reg, "script_exec", "edit") or "python")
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


def select_loadout(
    task: TaskDescriptor,
    agent_family: str,
    stage: str,
    *,
    history_roi: dict[str, dict[str, float]] | None = None,
    registry: Any | None = None,
) -> WeaponArtifactLoadout:
    """Assign tailored <=3 skills + stage-specific minimal tools avoiding SKILL_SCATTER bloat."""
    reg = _safe_registry(registry)
    tclass = task.task_class
    base_skills = _TASK_SKILLS.get(tclass, ("demo1-staged-method",)) if stage == "burst_attack" else _STAGE_SKILLS.get(stage, ("demo1-staged-method",))
    skills = tuple(dict.fromkeys(str(s).strip() for s in base_skills if str(s).strip()))[:3]
    mcp_tools, cli_tools, search_bridge, mem_bridges, verify_cmd = _stage_tools(task, stage, reg)

    loadout_id = f"{agent_family}:{stage}:{tclass}"
    hist = None
    if isinstance(history_roi, dict):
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


def _is_burst_profile(key: str, prof: AgentCapabilityProfile) -> bool:
    lk = key.lower()
    lm = prof.model.lower()
    return (
        prof.role_archetype in ("burst", "burst_attack", "executor")
        or "gpt-6.2-sol" in lm
        or "swe-2-1-max" in lm
        or "codex" in lk
        or "devin" in lk
    )


def _pick_stage_profile(
    stage: str,
    task: TaskDescriptor,
    profiles: dict[str, AgentCapabilityProfile],
    queue_state: dict[str, Any],
    jev_probs: dict[str, float],
    exclude_key: str | None = None,
) -> tuple[str, AgentCapabilityProfile]:
    items = [(k, p) for k, p in profiles.items() if k != exclude_key] or list(profiles.items())
    cd_press = float(queue_state.get("cooldown_pressure") or 0.0)
    q_depth = int(queue_state.get("queue_depth") or 0)
    cd_rem = float(queue_state.get("cooldown_remaining_sec") or 0.0)

    def _rank(item: tuple[str, AgentCapabilityProfile]) -> tuple[float, float]:
        k, p = item
        lk = k.lower()
        lm = p.model.lower()
        prior_used = stage != "pre_support"
        prob = estimate_success_probability(
            p, task, cooldown_pressure=cd_press, prior_support_used=prior_used, jev_prob=jev_probs.get(k)
        )
        tc = estimate_time_and_cost(p, task, queue_depth=q_depth, cooldown_remaining_sec=cd_rem)
        ev = compute_expected_utility(task, prob["p_effective"], tc["est_total_sec"], tc["est_tokens"], p.rework_rate, cd_press)
        bonus = 0.0
        if stage == "pre_support":
            if "gpt-6.2-sol" in lm or "swe-2-1-max" in lm:
                bonus -= 35.0
            if p.role_archetype in ("support", "scout", "pre_support", "research") or "agy" in lk or "local" in lk or "flash" in lm:
                bonus += 25.0
        elif stage == "burst_attack" and _is_burst_profile(k, p):
            bonus += 15.0 if task.task_class in ("java_core_edit", "orch_core_edit") and "gpt-6.2-sol" in lm else 10.0
        elif stage == "defense_verify" and p.role_archetype in ("verify", "defense", "judge", "harness"):
            bonus += 20.0
        return ev + bonus, prob["p_effective"]

    return max(items, key=_rank)


def _estimate_observed_synergy_lift(
    task: TaskDescriptor,
    profiles: dict[str, AgentCapabilityProfile],
    burst_key: str,
    burst_prof: AgentCapabilityProfile,
    cd_press: float,
) -> float:
    for suffix in (":prior_support", "+support"):
        supp_prof = profiles.get(f"{burst_key}{suffix}")
        if supp_prof is not None:
            obs_pair = min(supp_prof.effective_n, burst_prof.effective_n)
            if obs_pair > 0.0 or (supp_prof.alpha + supp_prof.beta > 2.0 and burst_prof.alpha + burst_prof.beta > 2.0):
                return round(supp_prof.posterior_accept_mean() - burst_prof.posterior_accept_mean(), 4)
    obs = max(float(burst_prof.effective_n), max(0.0, burst_prof.alpha + burst_prof.beta - 2.0))
    if obs <= 0.0:
        return 0.0
    p_with = estimate_success_probability(burst_prof, task, cooldown_pressure=cd_press, prior_support_used=True)["p_effective"]
    p_raw = estimate_success_probability(burst_prof, task, cooldown_pressure=cd_press, prior_support_used=False)["p_effective"]
    syn_obs = clamp((float(burst_prof.stats.get("synergy", 50.0)) - 50.0) / 200.0, -0.15, 0.25)
    weight = clamp(obs / (obs + 6.0), 0.0, 1.0)
    return round(weight * ((p_with - p_raw) + syn_obs), 4)


def _build_stage_plan(
    stage: str,
    key: str,
    prof: AgentCapabilityProfile,
    task: TaskDescriptor,
    exec_mode: str,
    queue_state: dict[str, Any],
    jev_probs: dict[str, float],
    history_roi: dict[str, dict[str, float]] | None,
) -> PartyStagePlan:
    cd_press = float(queue_state.get("cooldown_pressure") or 0.0)
    q_depth = int(queue_state.get("queue_depth") or 0)
    cd_rem = float(queue_state.get("cooldown_remaining_sec") or 0.0)
    stage_task = (
        TaskDescriptor(
            worker=task.worker, title=task.title, goal=task.goal, access="read-only",
            priority=task.priority, difficulty="low", task_class="analysis_readonly",
            allowed_paths=task.allowed_paths[:2],
            metadata=dict(task.metadata),
        )
        if stage in ("pre_support", "recirculate")
        else task
    )
    prior_used = stage != "pre_support"
    prob = estimate_success_probability(
        prof, stage_task, cooldown_pressure=cd_press, prior_support_used=prior_used, jev_prob=jev_probs.get(key)
    )
    tc = estimate_time_and_cost(prof, stage_task, queue_depth=q_depth, cooldown_remaining_sec=cd_rem)
    ev = compute_expected_utility(stage_task, prob["p_effective"], tc["est_total_sec"], tc["est_tokens"], prof.rework_rate, cd_press)
    loadout = select_loadout(stage_task, prof.agent_family, stage, history_roi=history_roi)
    return PartyStagePlan(
        stage=stage,
        assigned_agent_id=prof.agent_id,
        model=prof.model,
        loadout=loadout,
        execution_mode=exec_mode,
        est_p_success=round(prob["p_effective"], 4),
        est_duration_sec=round(tc["est_exec_p50_sec"], 2),
        est_queue_wait_sec=round(tc["est_queue_wait_sec"], 2),
        est_tokens=int(round(tc["est_tokens"])),
        expected_utility=ev,
    )


def _select_party_stages(task: TaskDescriptor, cd_press: float) -> list[str]:
    stages = ["pre_support", "burst_attack"]
    if len(task.allowed_paths) >= 4 or task.depends_on:
        stages.append("parallel_linkage")
    if not str(task.access).startswith("read") or task.priority == 0:
        stages.append("defense_verify")
    if task.repeated_failures >= 1 or cd_press >= 0.40:
        stages.append("recovery_swap")
    if task.priority == 0 or task.repeated_failures >= 1:
        stages.append("recirculate")
    return stages


def compose_party(
    task: TaskDescriptor,
    profiles: dict[str, AgentCapabilityProfile],
    *,
    queue_state: dict[str, Any] | None = None,
    jev_probs: dict[str, float] | None = None,
    history_roi: dict[str, dict[str, float]] | None = None,
) -> PartyComposition:
    """Compose SINGLE_AGENT vs MULTI_STAGE_PARTY protecting burst agents from raw exploration."""
    profiles = {
        k: p for k, p in (profiles or {}).items()
        if not native_model_excluded(k, p.agent_id, p.model, f"agy:{p.model}", f"{p.agent_family}:{p.model}")
    }
    if not profiles:
        return PartyComposition(worker=task.worker, decision_mode="SINGLE_AGENT", rationale="no_profiles_available")
    qs, jprobs = queue_state or {}, jev_probs or {}
    cd_press = float(qs.get("cooldown_pressure") or 0.0)
    exec_mode = compare_execution_modes(
        [task], free_ram_gb=float(qs.get("free_ram_gb") or 16.0),
        queue_depth=int(qs.get("queue_depth") or 0),
        cooldown_hits_lookback=int(qs.get("cooldown_hits_lookback") or 0),
    )["recommended_mode"]
    burst_key, burst_prof = _pick_stage_profile("burst_attack", task, profiles, qs, jprobs)

    needs_party = len(task.allowed_paths) >= 4 or (task.priority == 0 and task.difficulty == "high") or task.repeated_failures >= 1
    if not needs_party:
        single_plan = _build_stage_plan("burst_attack", burst_key, burst_prof, task, "SINGLE_AGENT", qs, jprobs, history_roi)
        return PartyComposition(
            worker=task.worker, decision_mode="SINGLE_AGENT", stages=[single_plan],
            total_ev=single_plan.expected_utility, party_synergy_lift=0.0, rationale="narrow_scope_single_agent_optimal",
        )

    stage_names = _select_party_stages(task, cd_press)
    plans: list[PartyStagePlan] = []
    for st in stage_names:
        excl = burst_key if st in ("pre_support", "defense_verify") and len(profiles) > 1 else None
        sk, sp = (burst_key, burst_prof) if st == "burst_attack" else _pick_stage_profile(st, task, profiles, qs, jprobs, exclude_key=excl)
        plans.append(_build_stage_plan(st, sk, sp, task, exec_mode, qs, jprobs, history_roi))

    lift = _estimate_observed_synergy_lift(task, profiles, burst_key, burst_prof, cd_press)
    burst_ev = next(p.expected_utility for p in plans if p.stage == "burst_attack")
    total_ev = round(burst_ev + (lift * 40.0) - 4.0 * max(0, len(plans) - 1), 4)
    return PartyComposition(
        worker=task.worker, decision_mode="MULTI_STAGE_PARTY", stages=plans,
        total_ev=total_ev, party_synergy_lift=lift, rationale=f"decomposed_party_stages={','.join(stage_names)}",
    )
