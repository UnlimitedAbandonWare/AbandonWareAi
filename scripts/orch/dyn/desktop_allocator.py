#!/usr/bin/env python3
"""Adaptive cross-desktop (Antigravity / Codex) & shared SOL 6.2 / Devin pool allocator.

Stdlib-only, Python 3.11 `-B` safe, UTF-8/cp949 safe. Treats desktop ratios
(initial 6 AGY : 3 Codex) and agent pools (SOL 6.2 <= 5, Devin <= 20) as fluid
shared resources that rebalance dynamically without dropping in-flight work.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import central_exec_coordinator as coord  # noqa: E402
from scripts.orch import commander_state as proto_db  # noqa: E402
from scripts.orch.contracts import now_utc_iso  # noqa: E402
from scripts.orch.dyn.adaptive_allocator import (  # noqa: E402
    compute_sol62_pool_budget,
    load_allocation_strategy,
)

ALLOCATION_SCHEMA = "awx.orch.adaptive-desktop-allocation.v1"
INITIAL_BASELINE = {"agySessions": 6, "codexSessions": 3, "sol62Pool": 5, "devinPool": 20}
ACTIVE_SLOT_STATES = frozenset({"READY", "CLAIMED", "WORKING", "WAITING", "RUNNING", "HEARTBEAT"})


def _safe_eye_summary(repo_root: Path) -> dict[str, Any]:
    try:
        from scripts.orch.eye import query_eye

        return query_eye("summary", repo_root=repo_root, ttl_ms=30000, cap_bytes=2400)
    except Exception:
        return {"ok": False, "admission": {"cpuPct": 0.0, "freeRamGB": 16.0, "mode": "UNKNOWN"}}


def _safe_devin_capacity(repo_root: Path) -> dict[str, Any]:
    try:
        from scripts.orch.passive_capacity import read_unified_devin_capacity

        return read_unified_devin_capacity(repo_root, count_os_processes=False)
    except Exception:
        return {"effectiveCap": 0, "effectiveModelCap": 0, "actionableHeadroom": 0, "inCooldown": False, "blockerReason": "capacity_unobserved"}


def _count_trace_index_entries(repo_root: Path) -> int:
    idx_path = repo_root / "var" / "central-coord" / "verified_trace_index.jsonl"
    if not idx_path.is_file():
        return 0
    try:
        with idx_path.open("r", encoding="utf-8", errors="replace") as fh:
            return sum(1 for line in fh if line.strip())
    except OSError:
        return 0


def disaggregate_coordinator_claims(
    repo_root: Path,
    target_paths: list[str] | None = None,
    coord_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Disaggregate coordinator claims without mutating foreign holds or queue entries."""
    targets = [coord.canon(p) for p in (target_paths or []) if str(p or "").strip()]
    store = coord.Store(Path(repo_root) / "var" / "central-coord")
    if coord_doc is None:
        try:
            doc = coord.read_status(store, read_only=True)
        except Exception:
            doc = {"claims": [], "verifyQueue": [], "portAuth": None}
        try:
            liveness = coord.inspect_and_reap_stale(store, verify_runs=False, dry_run=True)
        except Exception:
            liveness = {"live": [], "heldAmbiguous": [], "reaped": []}
    else:
        doc = coord_doc
        now = coord.utc_now()
        live_rows, held_rows, reaped_rows = [], [], []
        for entry in doc.get("claims") or []:
            disp, reason = coord.inspect_claim_liveness(entry, now=now)
            item = {**entry, "reason": reason}
            if disp == "live":
                live_rows.append(item)
            elif disp == "reclaimable":
                reaped_rows.append(item)
            else:
                held_rows.append(item)
        liveness = {"live": live_rows, "heldAmbiguous": held_rows, "reaped": reaped_rows}

    claims = doc.get("claims") or []
    vqueue = doc.get("verifyQueue") or []
    live_pid = sum(1 for c in liveness.get("live", []) if c.get("reason") == "live_pid")
    queued_run = sum(1 for c in liveness.get("live", []) if c.get("reason") == "active_run")
    ambiguous = len(liveness.get("heldAmbiguous", []))
    reclaimable = len(liveness.get("reaped", []))
    verify_pending = sum(1 for t in vqueue if isinstance(t, dict) and t.get("state") == "pending")

    blocking_workers: list[str] = []
    if targets:
        for claim in claims:
            c_paths = [str(p) for p in (claim.get("paths") or [])]
            if any(coord.overlap(t, cp) for t in targets for cp in c_paths):
                w = str(claim.get("worker") or "")
                if w and w not in blocking_workers:
                    blocking_workers.append(w)

    return {
        "totalClaims": len(claims),
        "livePidWriters": live_pid,
        "queuedOrActiveRunClaims": queued_run,
        "ambiguousHoldClaims": ambiguous,
        "reclaimableDeadClaims": reclaimable,
        "verifyPendingCount": verify_pending,
        "portAuthHeld": bool(doc.get("portAuth")),
        "targetConflictCount": len(blocking_workers),
        "targetBlockingWorkers": blocking_workers[:8],
    }


def estimate_trace_reuse_savings(
    repo_root: Path,
    tasks: list[dict[str, Any]] | None = None,
    focus: str = "",
    target_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Check verified trace index and counterexample guards before dispatching new workers."""
    indexed = _count_trace_index_entries(repo_root)
    probes = list(tasks or [])
    if not probes and (focus.strip() or target_paths):
        probes = [{"goal": focus.strip(), "allowed_paths": list(target_paths or []), "access": "read-only"}]
    direct_hits = 0
    pattern_hits = 0
    guards: list[str] = []
    top_verdict = "UNCONFIRMED"
    try:
        from scripts.orch import trace_reuse_index as tri

        for i, spec in enumerate(probes[:20]):
            res = tri.lookup_reusable_trace(spec, repo_root=repo_root)
            cls = str(res.get("classification") or "UNCONFIRMED")
            if i == 0:
                top_verdict = cls
            if cls == "DIRECT_REUSE":
                direct_hits += 1
            elif cls in {"CONDITIONAL_REUSE", "ADAPTABLE_PATTERN"}:
                pattern_hits += 1
            for g in res.get("counterexampleGuards") or []:
                gid = str(g.get("id") or "") if isinstance(g, dict) else str(g)
                if gid and gid not in guards:
                    guards.append(gid)
    except Exception:
        pass
    net_new = max(0, len(probes) - direct_hits) if tasks else None
    return {
        "indexedVerifiedTraces": indexed,
        "probedTasks": len(probes),
        "directReuseHits": direct_hits,
        "conditionalOrPatternHits": pattern_hits,
        "topReuseVerdict": top_verdict,
        "counterexampleGuards": guards[:8],
        "netNewTasks": net_new,
    }


def _select_desktop_ratio(
    *,
    active_agy: list[str],
    active_codex: list[str],
    eff_units: int,
    difficulty: str,
    repeated_failures: int,
    core_rework: float,
    agy_quota_pct: float | None,
    carbon_available: bool | None,
) -> dict[str, Any]:
    agy_floor = max(1, len(active_agy))
    codex_floor = max(1, len(active_codex))
    if (agy_quota_pct is not None and agy_quota_pct < 30.0) or carbon_available is False:
        return {
            "centerOfGravity": "codex-focused",
            "agySessions": max(2, agy_floor),
            "codexSessions": max(6, codex_floor),
            "reason": "agy_quota_below_30pct_or_carbon_unavailable_shift_to_codex",
        }
    if repeated_failures >= 2 or core_rework >= 0.35:
        return {
            "centerOfGravity": "codex-focused",
            "agySessions": max(3, agy_floor),
            "codexSessions": max(5, codex_floor),
            "reason": "repeated_failure_or_high_rework_reinforce_codex_precision",
        }
    if eff_units <= 2 and difficulty == "high":
        return {
            "centerOfGravity": "balanced",
            "agySessions": max(4, agy_floor),
            "codexSessions": max(4, codex_floor),
            "reason": "narrow_high_difficulty_balanced_dual_review",
        }
    if eff_units <= 2 and difficulty == "low":
        return {
            "centerOfGravity": "demand-scaled",
            "agySessions": max(1, len(active_agy) or 2),
            "codexSessions": max(1, len(active_codex) or 1),
            "reason": "low_complexity_demand_scaled_avoid_idle_overhead",
        }
    if eff_units >= 12 and (agy_quota_pct is None or agy_quota_pct >= 60.0):
        return {
            "centerOfGravity": "agy-focused",
            "agySessions": max(7, agy_floor),
            "codexSessions": max(3, codex_floor),
            "reason": "large_disjoint_wave_expand_agy_orchestration",
        }
    return {
        "centerOfGravity": "agy-focused",
        "agySessions": max(INITIAL_BASELINE["agySessions"], agy_floor),
        "codexSessions": max(INITIAL_BASELINE["codexSessions"], codex_floor),
        "reason": "initial_6_3_agy_focused_baseline_with_codex_reinforcement",
    }


def _build_fluid_role_assignments(
    *,
    agy_count: int,
    codex_count: int,
    center: str,
    difficulty: str,
) -> dict[str, str]:
    roles: dict[str, str] = {}
    agy_cycle = ["analysis-architecture", "multi-wave-orchestration", "source-implementation", "trace-and-knowledge-reuse", "integration-canary", "cross-surface-verify"]
    codex_cycle = ["precision-core-design", "surgical-harness-fix", "independent-verification"]
    if center == "codex-focused":
        codex_cycle = ["primary-architecture-command", "core-implementation", "regression-harness", "bottleneck-optimization", "independent-acceptance", "browser-e2e-verify"]
    for i in range(1, agy_count + 1):
        roles[f"agy-{i:02d}"] = agy_cycle[(i - 1) % len(agy_cycle)]
    for i in range(1, codex_count + 1):
        label = codex_cycle[(i - 1) % len(codex_cycle)]
        if difficulty == "high" and i == 1:
            label = f"{label}+root-cause"
        roles[f"codex-{i:02d}"] = label
    return roles


def _size_shared_pools(
    *,
    net_units: int,
    difficulty: str,
    repeated_failures: int,
    eye: dict[str, Any],
    devin_cap: dict[str, Any],
    candidate_tasks: list[dict[str, Any]] | None,
    sol_pool_max: int = 5,
    devin_pool_max: int = 20,
) -> dict[str, Any]:
    adm = eye.get("admission") if isinstance(eye.get("admission"), dict) else {}
    cpu_pct = float(adm.get("cpuPct") or 0.0)
    free_ram = float(adm.get("freeRamGB") or 16.0)
    sol_cap = max(2, min(20, int(sol_pool_max or 5)))
    devin_cap_bound = max(0, min(20, int(devin_pool_max if devin_pool_max is not None else 20)))
    devin_headroom = max(0, min(devin_cap_bound, int(devin_cap.get("actionableHeadroom") or 0)))
    probes = list(candidate_tasks or []) or [
        {"priority": 0 if difficulty == "high" else 1, "repeatedFailures": repeated_failures}
        for _ in range(max(0, net_units))
    ]
    sol_budget = compute_sol62_pool_budget(
        probes,
        devin_capacity={**devin_cap, "effectiveModelCap": devin_headroom},
        free_ram_gb=free_ram,
        cpu_percent=cpu_pct,
        max_sol_total=sol_cap,
    )
    if net_units <= 1 and difficulty != "high" and repeated_failures == 0:
        intensity = "DIRECT_DESKTOP"
        sol_workers, verifiers, devin_workers = 0, 0, 0
    elif net_units <= 2 and (difficulty == "high" or repeated_failures >= 1):
        intensity = "SURGICAL_HYBRID"
        sol_workers = min(1, max(1, int(sol_budget.get("workerLimit") or 1)))
        verifiers = 1
        devin_workers = min(devin_headroom, net_units)
    elif net_units <= 6:
        intensity = "SLIM_WAVE"
        sol_workers = min(2, max(1, int(sol_budget.get("workerLimit") or 1)))
        verifiers = 1
        devin_workers = min(devin_headroom, net_units)
    else:
        intensity = "FULL_ADAPTIVE_FLEET"
        max_w = max(4, sol_cap - 2) if sol_cap > 5 else 4
        sol_workers = min(max_w, max(1, int(sol_budget.get("workerLimit") or 2)))
        verifiers = 2 if sol_cap >= 10 else 1
        devin_workers = min(devin_cap_bound, devin_headroom, net_units)

    return {
        "commandIntensity": intensity,
        "desktopBoundAgents": False,
        "sharedAcrossBothDesktops": True,
        "sol62": {
            "activeTotal": min(sol_cap, sol_workers + verifiers),
            "workerSlots": sol_workers,
            "independentVerifierSlots": verifiers,
            "maxPool": sol_cap,
            "effortHint": "ultra" if repeated_failures >= 2 else ("high" if difficulty == "high" else "medium"),
        },
        "devin": {
            "activeWorkers": devin_workers,
            "actionableHeadroom": devin_headroom,
            "maxPool": devin_cap_bound,
            "inCooldown": bool(devin_cap.get("inCooldown")),
            "blockerReason": str(devin_cap.get("blockerReason") or "ready"),
        },
    }


def recommend_dynamic_allocation(
    repo_root: Path = ROOT,
    *,
    focus: str = "",
    target_paths: list[str] | None = None,
    candidate_tasks: list[dict[str, Any]] | None = None,
    disjoint_units: int | None = None,
    difficulty: str = "medium",
    repeated_failures: int = 0,
    agy_quota_pct: float | None = None,
    carbon_available: bool | None = None,
    active_codex_model: str | None = None,
    sol_pool_max: int = 5,
    devin_pool_max: int = 20,
    eye_override: dict[str, Any] | None = None,
    devin_cap_override: dict[str, Any] | None = None,
    strategy_override: dict[str, Any] | None = None,
    proto_override: dict[str, Any] | None = None,
    coord_doc_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Recommend adaptive Desktop session ratios & desktop-agnostic SOL 6.2 / Devin counts."""
    root = Path(repo_root)
    store_dir = root / "var" / "shared-vision" / "commanders"
    proto = proto_override if proto_override is not None else proto_db.get_symmetric_protocol_status(store_dir)
    eye = eye_override if eye_override is not None else _safe_eye_summary(root)
    devin_cap = devin_cap_override if devin_cap_override is not None else _safe_devin_capacity(root)
    strategy = strategy_override if strategy_override is not None else load_allocation_strategy(root)
    coord_diag = disaggregate_coordinator_claims(root, target_paths=target_paths, coord_doc=coord_doc_override)
    trace_info = estimate_trace_reuse_savings(root, tasks=candidate_tasks, focus=focus, target_paths=target_paths)

    commanders = proto.get("commanders") if isinstance(proto.get("commanders"), dict) else {}
    active_agy = [s for s, r in commanders.items() if s.startswith("agy-") and str(r.get("status") or "").upper() in ACTIVE_SLOT_STATES]
    active_codex = [s for s, r in commanders.items() if s.startswith("codex-") and str(r.get("status") or "").upper() in ACTIVE_SLOT_STATES]

    eff_units = int(disjoint_units) if disjoint_units is not None else (
        len(candidate_tasks) if candidate_tasks is not None else max(1, len(target_paths or []))
    )
    tclasses = strategy.get("taskClasses") if isinstance(strategy.get("taskClasses"), dict) else {}
    core_rework = max(
        (float((tclasses.get(k) or {}).get("devin", {}).get("reworkRate") or 0.0) for k in ("java_core_edit", "orch_core_edit")),
        default=0.0,
    )
    desktop = _select_desktop_ratio(
        active_agy=active_agy,
        active_codex=active_codex,
        eff_units=eff_units,
        difficulty=str(difficulty or "medium").lower(),
        repeated_failures=int(repeated_failures or 0),
        core_rework=core_rework,
        agy_quota_pct=agy_quota_pct,
        carbon_available=carbon_available,
    )
    net_units = max(0, eff_units - int(trace_info.get("directReuseHits") or 0))
    pools = _size_shared_pools(
        net_units=net_units,
        difficulty=str(difficulty or "medium").lower(),
        repeated_failures=int(repeated_failures or 0),
        eye=eye,
        devin_cap=devin_cap,
        candidate_tasks=candidate_tasks,
        sol_pool_max=sol_pool_max,
        devin_pool_max=devin_pool_max,
    )
    fluid_roles = _build_fluid_role_assignments(
        agy_count=desktop["agySessions"],
        codex_count=desktop["codexSessions"],
        center=desktop["centerOfGravity"],
        difficulty=str(difficulty or "medium").lower(),
    )
    codex_strategy = None
    if active_codex_model:
        try:
            from scripts import codex_model_stamina_policy as stamina_pol
            det = stamina_pol.identify_active_codex_model(explicit_model=active_codex_model, model_source="runtime-verified")
            prof = stamina_pol.resolve_stamina_profile(det)
            codex_strategy = {
                "activeModel": prof.get("activeModel"),
                "strategyId": prof.get("strategyId"),
                "operatingDirection": prof.get("operatingDirection"),
                "astraConservationIsolated": prof.get("astraConservationIsolated"),
            }
        except Exception:
            codex_strategy = None
    return {
        "ok": True,
        "schema": ALLOCATION_SCHEMA,
        "generatedAtUtc": now_utc_iso(),
        "initialBaseline": dict(INITIAL_BASELINE),
        "preserveInFlightSessions": True,
        "roleLock": False,
        "desktopBalance": {
            **desktop,
            "activeAgySlots": active_agy,
            "activeCodexSlots": active_codex,
        },
        "sharedPools": pools,
        **({"codexModelStrategy": codex_strategy} if codex_strategy is not None else {}),
        "fluidRoles": fluid_roles,
        "traceReuseSavings": trace_info,
        "coordinatorHealth": coord_diag,
    }


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description="Adaptive cross-desktop & shared SOL 6.2 / Devin allocator")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_rec = sub.add_parser("recommend")
    p_rec.add_argument("--root", default=str(ROOT))
    p_rec.add_argument("--focus", default="")
    p_rec.add_argument("--target", action="append", default=[])
    p_rec.add_argument("--disjoint-units", type=int, default=None)
    p_rec.add_argument("--difficulty", choices=("low", "medium", "high"), default="medium")
    p_rec.add_argument("--repeated-failures", type=int, default=0)
    p_rec.add_argument("--agy-quota-pct", type=float, default=None)
    p_rec.add_argument("--apply-topology", action="store_true")
    p_rec.add_argument("--json", action="store_true")
    p_st = sub.add_parser("status")
    p_st.add_argument("--root", default=str(ROOT))
    p_st.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    if args.cmd == "status":
        out = {"ok": True, "topology": proto_db.get_commander_topology(root / "var/shared-vision/commanders")}
    else:
        targets = [t.strip() for raw in args.target for t in str(raw).split(",") if t.strip()]
        out = recommend_dynamic_allocation(
            root,
            focus=args.focus,
            target_paths=targets,
            disjoint_units=args.disjoint_units,
            difficulty=args.difficulty,
            repeated_failures=args.repeated_failures,
            agy_quota_pct=args.agy_quota_pct,
        )
        if args.apply_topology:
            bal = out["desktopBalance"]
            out["appliedTopology"] = proto_db.configure_commander_topology(
                root / "var/shared-vision/commanders",
                agy_sessions=bal["agySessions"],
                codex_sessions=bal["codexSessions"],
                center_of_gravity=bal["centerOfGravity"],
                role_hints=out["fluidRoles"],
                reason=bal["reason"],
            )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
