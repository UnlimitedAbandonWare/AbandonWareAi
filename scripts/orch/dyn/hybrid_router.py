#!/usr/bin/env python3
"""8-factor hybrid Devin (10..20) + SOL 6.2 (2..5) router, pool planner, and task bundler."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import sys
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
for _p in (str(_REPO_ROOT), str(_SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
from scripts.agy_native_policy import native_model_excluded  # noqa: E402
from scripts.orch.contracts import TaskDescriptor  # noqa: E402
from scripts.orch.dyn import adaptive_allocator as alloc  # noqa: E402

DEFAULT_HYBRID_PROFILE: dict[str, Any] = {
    "initialDevin": 20,
    "devinRange": (10, 20),
    "initialSol": 2,
    "standingSolTotal": 2,
    "solRange": (2, 5),
    "reserveVerifierSlots": 1,
}


def build_campaign_hybrid_profile(
    *,
    sol_total: int = 5,
    devin_max: int = 20,
    reserve_verifier_slots: int = 1,
    allow_expanded_sol_pool: bool = False,
) -> dict[str, Any]:
    """Build an explicit campaign profile enabling SOL 6.2 x 5 (or <=20 when allow_expanded_sol_pool=True) & Devin."""
    sol_ceiling = 20 if allow_expanded_sol_pool else 5
    s_cap = max(2, min(sol_ceiling, int(sol_total)))
    d_cap = max(1, min(20, int(devin_max)))
    return {
        **DEFAULT_HYBRID_PROFILE,
        "campaignSolOverride": True,
        "allowExpandedSolPool": bool(allow_expanded_sol_pool),
        "solRange": (2, s_cap),
        "devinRange": (min(10, d_cap), d_cap),
        "reserveVerifierSlots": max(1, min(s_cap - 1, int(reserve_verifier_slots))),
    }


def build_codex_sol20_hybrid_profile(
    *,
    sol_total: int = 20,
    devin_max: int = 5,
    reserve_verifier_slots: int = 2,
) -> dict[str, Any]:
    """Build explicit Codex Desktop SOL 6.2 <=20 + Devin <=5 dynamic orchestration profile."""
    return build_campaign_hybrid_profile(
        sol_total=sol_total,
        devin_max=devin_max,
        reserve_verifier_slots=reserve_verifier_slots,
        allow_expanded_sol_pool=True,
    )
_PROTECTED_RE = re.compile(
    r"(?:safe_service_port_ctl|central_exec_coordinator|chat_patch_verify_cycle|"
    r"var/central-coord|run/g2-runtime|chatservice\.java|chatapicontroller\.java)",
    re.I,
)
_VERIFY_RE = re.compile(r"\b(?:verify|verifier|verification|acceptance|cross-verify|adversarial)\b", re.I)


def _pool_mode_and_demand(
    c_state: str, devin_cap: int, devin_admit: int, n_fb: int, n_crit: int,
    sol_min: int, reserve: int, max_sol_workers: int, devin_min: int,
    ext_cap: Any = None, devin_circuit: dict[str, Any] | None = None,
) -> tuple[int, str]:
    if n_fb == 0:
        demand_workers = 0
    elif devin_admit >= devin_min and c_state == "CLOSED":
        demand_workers = min(max(1, sol_min - reserve), max(1, n_fb)) if n_crit <= 1 else min(2, max_sol_workers)
    elif devin_admit > 0 or c_state == "HALF_OPEN":
        demand_workers = max_sol_workers if (n_fb >= 4 and n_crit >= 2) else min(3, max(1, n_fb))
    else:
        demand_workers = max_sol_workers if (n_fb >= 3 or n_crit >= 2) else min(3, max(1, n_fb))
    ramp_stage = int((devin_circuit or {}).get("rampStage") or 20)
    if devin_cap == 0 or c_state == "OPEN":
        mode = "SOL_TAKEOVER"
    elif c_state == "HALF_OPEN" or (ext_cap is not None and int(ext_cap) < devin_min) or ramp_stage < devin_min:
        mode = "RECOVERY_RAMP"
    elif n_fb > 0:
        mode = "DEGRADED_ASSIST"
    else:
        mode = "HYBRID_NORMAL"
    return demand_workers, mode


def compute_hybrid_pool_plan(
    *, devin_circuit: dict[str, Any], live_capacity: dict[str, Any] | None = None,
    host_resources: dict[str, Any] | None = None, ready_tasks: list[dict[str, Any]] | None = None,
    fallback_candidates: list[dict[str, Any]] | None = None, in_flight_devin: int = 0,
    in_flight_sol: int = 0, active_codex: int = 0, global_codex_cap: int = 20,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute fluid Devin (10..20) and SOL 6.2 (2..5) capacity allocation."""
    prof = {**DEFAULT_HYBRID_PROFILE, **(profile or {})}
    raw_smin, raw_smax = prof["solRange"]
    sol_ceiling = 20 if prof.get("allowExpandedSolPool") is True else 5
    sol_min = max(1, min(sol_ceiling, int(raw_smin)))
    sol_max = max(sol_min, min(sol_ceiling, int(raw_smax)))
    standing_cap = max(1, min(2, int(prof.get("standingSolTotal") or 2)))
    eff_sol_max = sol_max if prof.get("campaignSolOverride") is True else min(sol_max, standing_cap)
    reserve = max(1, min(max(2, eff_sol_max) - 1, int(prof["reserveVerifierSlots"])))
    max_sol_workers = max(1, eff_sol_max - reserve)
    c_state = str(devin_circuit.get("circuitState") or "CLOSED").upper()
    ext_cap = (live_capacity or {}).get("effectiveModelCap")
    raw_cap = int(devin_circuit.get("admitCap") if devin_circuit.get("admitCap") is not None else (20 if ext_cap is None else ext_cap))
    devin_max_cap = min(20, max(1, int(prof["devinRange"][1])))
    devin_cap = min(devin_max_cap, max(0, raw_cap))
    if ext_cap is not None:
        devin_cap = min(devin_cap, max(0, int(ext_cap)))
    if c_state == "OPEN" or devin_circuit.get("authHold") or devin_cap <= 0:
        devin_admit = 0
    elif c_state == "HALF_OPEN":
        devin_admit = 1 if (devin_circuit.get("probeAllowed", True) and int(in_flight_devin) == 0) else 0
    else:
        devin_admit = max(0, devin_cap - int(in_flight_devin or 0))
    fb_list = list(fallback_candidates or [])
    n_crit = sum(1 for c in fb_list if int(c.get("priority") if c.get("priority") is not None else 2) == 0)
    demand_workers, mode = _pool_mode_and_demand(c_state, devin_cap, devin_admit, len(fb_list), n_crit, sol_min, reserve, max_sol_workers, prof["devinRange"][0], ext_cap, devin_circuit)
    host = dict(host_resources or {})
    ram, cpu = host.get("freeRamGB"), host.get("cpuPercent")
    ram_slots = max_sol_workers if ram is None else max(0, int(float(ram) // 4.0))
    cpu_cap = 1 if (cpu is not None and float(cpu) >= 92.0) else (2 if (cpu is not None and float(cpu) >= 87.0) else max_sol_workers)
    gate_headroom = max(0, int(global_codex_cap) - int(active_codex or 0) - reserve)
    sol_worker_limit = max(0, min(max_sol_workers, demand_workers, ram_slots, cpu_cap, gate_headroom))
    return {
        "schema": "awx.orch.hybrid-pool-plan.v1", "mode": mode,
        "devinTargetBand": list(prof["devinRange"]), "solTargetBand": [sol_min, sol_max],
        "devinCircuitState": c_state, "devinEffectiveCap": devin_cap,
        "devinInFlight": int(in_flight_devin or 0), "devinAdmitSlots": devin_admit,
        "solWorkerLimit": sol_worker_limit, "solInFlight": int(in_flight_sol or 0),
        "solAvailableWorkerSlots": max(0, sol_worker_limit - int(in_flight_sol or 0)),
        "reservedVerifierSlots": reserve, "solTotalTarget": (sol_worker_limit + reserve) if sol_worker_limit > 0 else 0,
        "standingDefault": {
            "sol62": standing_cap,
            "solWorkerDefault": max(1, standing_cap - 1),
            "reservedVerifierSlots": reserve,
            "devinMax": devin_max_cap,
        },
        "readyCount": len(ready_tasks or []), "fallbackCandidateCount": len(fb_list),
    }


def _has_scope_conflict(worker: str, paths: list[str], access: str, active_claims: list[dict[str, Any]] | None) -> tuple[bool, str]:
    if str(access).lower() != "edit" or not paths or not active_claims:
        return False, ""
    mine = [coord.canon(p) for p in paths]
    w_norm = str(worker or "").strip()
    for cl in active_claims:
        if not isinstance(cl, dict):
            continue
        owner = str(cl.get("worker") or "").strip()
        if owner in (w_norm, f"sol62-fb-{w_norm}"[:80]):
            continue
        for op in cl.get("paths") or []:
            try:
                co = coord.canon(str(op))
            except coord.CoordError:
                continue
            if any(coord.overlap(m, co) for m in mine):
                return True, f"claim_overlap:{owner}"
    return False, ""


def _deps_pending(task: dict[str, Any], dependencies: dict[str, Any] | None) -> bool:
    if not dependencies:
        return False
    wid = str(task.get("worker") or "")
    for ref in task.get("after") or task.get("depends_on") or ():
        st = str((dependencies.get(ref) or {}).get("stage") if isinstance(dependencies.get(ref), dict) else dependencies.get(ref) or "").upper()
        if st and st != "PASS":
            return True
        if not st and wid and ref in dependencies:
            return True
    return False


def _build_factor_map(
    d_slots: int, s_slots: int, c_state: str, fclass: str, devin_circuit: dict[str, Any],
    desc: TaskDescriptor, is_prot: bool, is_arch: bool, is_ver: bool, unblock: int,
    prior_exec: str, has_ckpt: bool, handoff_cost: float, rep: int, tc_row: dict[str, Any],
) -> dict[str, Any]:
    return {
        "availability": {"devinAdmitSlots": d_slots, "solAvailableSlots": s_slots},
        "healthAndRateLimit": {"circuitState": c_state, "failureClass": fclass, "cooldownSec": devin_circuit.get("cooldownRemainingSec")},
        "difficultyAndPriority": {"difficulty": desc.difficulty, "priority": desc.priority, "protected": is_prot, "architectOrVerify": is_arch or is_ver},
        "dependencies": {"dependsOn": list(desc.depends_on), "downstreamUnblockCount": unblock},
        "contextContinuity": {"priorExecutor": prior_exec or "none", "hasCheckpoint": has_ckpt},
        "timeAndHandoffCost": {"handoffCost": round(handoff_cost, 2), "nPaths": len(desc.allowed_paths)},
        "conflictRisk": {"conflictBlocked": False},
        "reworkAndRetryCost": {"repeatedFailures": rep, "learnedPrimary": tc_row.get("recommendedPrimary")},
    }


def _score_factors(
    desc: TaskDescriptor, task: dict[str, Any], pool_plan: dict[str, Any],
    devin_circuit: dict[str, Any], job_state: dict[str, Any], strategy: dict[str, Any] | None,
) -> tuple[float, float, dict[str, Any], bool, str]:
    d_slots, s_slots = int(pool_plan.get("devinAdmitSlots") or 0), int(pool_plan.get("solAvailableWorkerSlots") or 0)
    c_state = str(devin_circuit.get("circuitState") or "CLOSED").upper()
    fclass = str(job_state.get("failureClass") or task.get("failureClass") or "NONE").upper()
    rep = max(int(desc.repeated_failures or 0), int(job_state.get("replaceCount") or 0))
    prior_exec = str(job_state.get("executor") or task.get("priorExecutor") or "")
    has_ckpt = bool(job_state.get("contextCheckpoint") or job_state.get("continuityHandoffId"))
    unblock = int(task.get("downstreamUnblockCount") or 0)
    is_prot = any(_PROTECTED_RE.search(p) for p in desc.allowed_paths)
    is_ver = bool(_VERIFY_RE.search(f"{task.get('role') or ''} {desc.goal}")) and desc.access.startswith("read")
    is_arch = bool(alloc._ARCH_HINT_RE.search(f"{desc.title} {desc.goal}"))
    d_score = 70.0 + (15.0 if d_slots >= 5 else (5.0 if d_slots > 0 else -120.0))
    s_score = 55.0 + (12.0 if s_slots > 0 else -120.0)
    if c_state == "OPEN" or fclass in ("RATE_LIMIT", "AUTH_ERROR"):
        d_score, s_score = d_score - 100.0, s_score + 35.0
    elif c_state == "HALF_OPEN":
        d_score, s_score = d_score - 15.0, s_score + 15.0
    if is_prot or is_ver or is_arch or desc.task_class in ("java_core_edit", "orch_core_edit"):
        s_score += 28.0
    if desc.difficulty == "low" and len(desc.allowed_paths) <= 3 and not is_prot:
        d_score += 22.0
    elif desc.difficulty == "high" and desc.priority == 0:
        s_score += 18.0
    s_score += 10.0 if unblock >= 2 else 0.0
    handoff_cost = 6.0 + 2.5 * len(desc.allowed_paths)
    if prior_exec == "sol62_fallback":
        s_score, d_score = s_score + 25.0, d_score - handoff_cost
    elif prior_exec in ("devin", "devin-worker") and fclass not in ("RATE_LIMIT", "AUTH_ERROR") and rep == 0:
        d_score, s_score = d_score + 20.0, s_score - handoff_cost
    s_score += 5.0 if has_ckpt else 0.0
    if rep >= 2:
        d_score, s_score = d_score - 45.0, s_score + 30.0
    elif rep == 1:
        d_score, s_score = d_score - 12.0, s_score + 14.0
    tc_row = ((strategy or {}).get("taskClasses") or {}).get(desc.task_class) or {}
    if tc_row.get("recommendedPrimary") == "sol-6.2" and desc.difficulty == "high":
        s_score += 16.0
    factors = _build_factor_map(d_slots, s_slots, c_state, fclass, devin_circuit, desc, is_prot, is_arch, is_ver, unblock, prior_exec, has_ckpt, handoff_cost, rep, tc_row)
    reason = "protected_or_architecture_sol" if (is_prot or is_arch) else ("repeated_failure_sol" if rep >= 2 else ("devin_unavailable_sol" if d_slots == 0 and s_slots > 0 else "balanced_fitness"))
    return round(d_score, 2), round(s_score, 2), factors, (bool(prior_exec) or has_ckpt), reason


def evaluate_hybrid_route(
    task: dict[str, Any], *, pool_plan: dict[str, Any], devin_circuit: dict[str, Any],
    active_claims: list[dict[str, Any]] | None = None, dependencies: dict[str, Any] | None = None,
    job_state: dict[str, Any] | None = None, strategy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Select optimal executor using all 8 routing factors and safety guards."""
    js = dict(job_state or {})
    desc = TaskDescriptor.normalize(task)
    stg = str(js.get("stage") or "").upper()
    st_str = str(js.get("state") or "").upper()

    if js.get("executor") == "sol62_fallback" and stg in ("ACTIVE", "REVIEW"):
        return {"executor": "keep_sol62", "role": "sol-architect", "model": alloc.SOL62_MODEL, "reasoningEffort": "high", "reason": "preserve_active_sol62", "conflictBlocked": False, "handoffRequired": False, "handoffDirection": "", "factors": {"contextContinuity": {"priorExecutor": "sol62_fallback"}}}
    if stg in ("SUBMITTING", "UNOBSERVED") or st_str in ("DELIVERY_UNKNOWN", "DISPATCHING"):
        return {"executor": "reconcile", "role": "coordinator", "model": "", "reasoningEffort": "", "reason": "reconcile_ambiguous_delivery", "conflictBlocked": False, "handoffRequired": False, "handoffDirection": "", "factors": {"healthAndRateLimit": {"state": st_str or stg}}}

    conflict, c_reason = _has_scope_conflict(desc.worker, list(desc.allowed_paths), desc.access, active_claims)
    if conflict:
        return {"executor": "defer", "role": "none", "model": "", "reasoningEffort": "", "reason": f"scope_edit_conflict:{c_reason}", "conflictBlocked": True, "handoffRequired": False, "handoffDirection": "", "factors": {"conflictRisk": {"conflictBlocked": True, "detail": c_reason}}}
    if _deps_pending(task, dependencies):
        return {"executor": "defer", "role": "none", "model": "", "reasoningEffort": "", "reason": "awaiting_dependencies", "conflictBlocked": False, "handoffRequired": False, "handoffDirection": "", "factors": {"dependencies": {"waiting": True}}}

    d_score, s_score, factors, has_ctx, reason = _score_factors(desc, task, pool_plan, devin_circuit, js, strategy)
    d_slots = int(pool_plan.get("devinAdmitSlots") or 0)
    s_slots = int(pool_plan.get("solAvailableWorkerSlots") or 0)
    if d_slots <= 0 and s_slots <= 0:
        return {"executor": "defer", "role": "none", "model": "", "reasoningEffort": "", "devinScore": d_score, "solScore": s_score, "reason": "both_pools_saturated_or_open", "conflictBlocked": False, "handoffRequired": False, "handoffDirection": "", "factors": factors}

    choose_sol = (d_slots <= 0 and s_slots > 0) or (s_slots > 0 and s_score > d_score)
    if choose_sol:
        role = "sol-verifier" if (desc.access.startswith("read") and _VERIFY_RE.search(desc.goal)) else ("sol-architect" if desc.access == "edit" else "general")
        eff = alloc.select_sol62_reasoning_effort(desc, role=role, strategy=strategy)["effort"]
        prior = str(js.get("executor") or "")
        return {"executor": "sol-6.2", "role": role, "model": alloc.SOL62_MODEL, "reasoningEffort": eff, "devinScore": d_score, "solScore": s_score, "reason": reason, "conflictBlocked": False, "handoffRequired": has_ctx and prior != "sol62_fallback", "handoffDirection": "devin_to_sol62" if prior != "sol62_fallback" else "", "factors": factors}

    prior = str(js.get("executor") or "")
    return {"executor": "devin", "role": "devin-worker", "model": "swe-2-1-max", "reasoningEffort": "max", "devinScore": d_score, "solScore": s_score, "reason": reason, "conflictBlocked": False, "handoffRequired": prior == "sol62_fallback", "handoffDirection": "sol62_to_devin" if prior == "sol62_fallback" else "", "factors": factors}


def _module_prefix(paths: list[str]) -> str:
    if not paths:
        return "readonly"
    parts = str(paths[0]).replace("\\", "/").strip("/").split("/")
    parent = parts[:-1]
    return "/".join(parent[:2]) if parent else parts[0]


def _pair_dependent(a: str, b: str, deps: dict[str, dict[str, str]]) -> bool:
    return (b in (deps.get(a) or {})) or (a in (deps.get(b) or {}))


def _can_merge_into(group: list[dict[str, Any]], cand: dict[str, Any], deps: dict[str, dict[str, str]], max_tasks: int, max_paths: int, max_checks: int) -> bool:
    if len(group) >= max_tasks:
        return False
    cid = str(cand.get("jobId") or cand.get("worker") or "")
    if any(_pair_dependent(str(m.get("jobId") or m.get("worker") or ""), cid, deps) for m in group):
        return False
    all_paths = {p for m in [*group, cand] for p in ((m.get("spec") or m).get("allowed_paths") or [])}
    all_checks = sum(len((m.get("spec") or m).get("acceptance") or [1]) for m in [*group, cand])
    return len(all_paths) <= max_paths and all_checks <= max_checks


def consolidate_sol62_tasks(
    candidates: list[dict[str, Any]], *, dependencies: dict[str, dict[str, str]] | None = None,
    max_bundle_tasks: int = 3, max_bundle_paths: int = 6, max_bundle_checks: int = 8,
) -> list[dict[str, Any]]:
    """Bundle compatible low/medium SOL fallback candidates instead of 1:1 mechanical spawns."""
    from scripts.fleet_acceptance import expanded
    deps = dependencies or {}
    singles: list[dict[str, Any]] = []
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for c in candidates or []:
        spec = c.get("spec") or c.get("pw") or c
        elig = c.get("eligibility") or {}
        pri = int(c.get("priority") if c.get("priority") is not None else spec.get("priority", 2))
        paths = list(spec.get("allowed_paths") or [])
        diff = str(spec.get("difficulty") or c.get("difficulty") or ("low" if not paths else "medium")).lower()
        unblock = int(c.get("downstreamUnblockCount") or 0)
        if (pri == 0 or diff == "high" or len(paths) > 3 or unblock >= 2
                or elig.get("decision") == "VERIFY_ONLY_SOL2" or c.get("noBundle")
                or expanded(spec) or expanded(c.get("job") or c.get("w") or {})):
            singles.append({"kind": "single", **c})
        else:
            acc = str(spec.get("access") or ("edit" if paths else "read-only"))
            buckets.setdefault((acc, _module_prefix(paths)), []).append(c)

    bundles: list[dict[str, Any]] = []
    for (acc, prefix), items in buckets.items():
        groups: list[list[dict[str, Any]]] = []
        for item in items:
            placed = False
            for grp in groups:
                if _can_merge_into(grp, item, deps, max_bundle_tasks, max_bundle_paths, max_bundle_checks):
                    grp.append(item)
                    placed = True
                    break
            if not placed:
                groups.append([item])
        for grp in groups:
            if len(grp) == 1:
                singles.append({"kind": "single", **grp[0]})
                continue
            jids = [str(m.get("jobId") or m.get("worker") or "") for m in grp]
            bid = "bundle-" + hashlib.sha256("|".join(sorted(jids)).encode("utf-8")).hexdigest()[:10]
            merged_paths = list(dict.fromkeys(p for m in grp for p in ((m.get("spec") or m).get("allowed_paths") or [])))
            merged_acc = [f"[{m.get('jobId') or m.get('worker')}] {chk}" for m in grp for chk in ((m.get("spec") or m).get("acceptance") or ["verify -> exit 0"])]
            bundles.append({
                "kind": "bundle", "bundleId": bid, "access": acc, "modulePrefix": prefix,
                "jobIds": jids, "members": grp, "mergedAllowedPaths": merged_paths,
                "mergedAcceptance": merged_acc[:max_bundle_checks],
                "priority": min(int(m.get("priority") if m.get("priority") is not None else 2) for m in grp),
                "downstreamUnblockCount": sum(int(m.get("downstreamUnblockCount") or 0) for m in grp),
                "eligibility": {"decision": "EXECUTE_SOL62_FALLBACK", "failureClass": "BUNDLED_FALLBACK"},
                "worker": bid, "jobId": bid,
            })
    return sorted([*singles, *bundles], key=lambda u: (int(u.get("priority", 2)), -int(u.get("downstreamUnblockCount", 0)), str(u.get("jobId") or u.get("worker") or "")))
