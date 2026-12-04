#!/usr/bin/env python3
"""Unified read-only passive capacity snapshot across Devin, Commander, OS, and Alternates.

Zero side effects: never invokes devin_sub.tick(), never starts processes, and
reconciles ratelimit-cooldown.json, recovery-drain.json, devin-circuit-breaker.json,
devin-sub ledger/runs, commander-runs.json, and Win32 headless processes consistently.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DISPATCH_DIR_DEFAULT = Path.home() / "grokbot-tools" / "devin-dispatch"
DEVIN_SUB_DIR_DEFAULT = Path.home() / "grokbot-tools" / "devin-sub"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _parse_iso(raw: Any) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _count_devin_sub_passive(sub_dir: Path) -> dict[str, Any]:
    counts = {
        "activeDevin": 0,
        "pendingDevin": 0,
        "deliveryUnknownDevin": 0,
        "activeAlternates": 0,
    }
    if sub_dir.resolve() == DEVIN_SUB_DIR_DEFAULT.resolve():
        try:
            import sys
            if str(sub_dir.parent) not in sys.path:
                sys.path.insert(0, str(sub_dir.parent))
            import devin_sub  # type: ignore
            pool = devin_sub.managed_pool_status()
            if isinstance(pool, dict) and pool.get("ok"):
                active_by = pool.get("activeByProvider") or {}
                unk_by = pool.get("deliveryUnknownByProvider") or {}
                states = pool.get("states") or {}
                act_devin = int(active_by.get("devin") or 0)
                act_total = sum(int(v or 0) for v in active_by.values())
                return {
                    "activeDevin": act_devin,
                    "pendingDevin": int(states.get("PENDING") or 0),
                    "deliveryUnknownDevin": int(unk_by.get("devin") or 0),
                    "activeAlternates": max(0, act_total - act_devin),
                }
        except Exception:
            pass
    runs_dir = sub_dir / "runs"
    if not runs_dir.is_dir():
        return counts
    try:
        entries = sorted(
            (d for d in runs_dir.iterdir() if d.is_dir()),
            key=lambda p: p.name,
            reverse=True,
        )[:250]
        for entry in entries:
            rec = _read_json(entry / "sub-run.json")
            if not rec:
                continue
            state = str(rec.get("state") or "").upper()
            provider = str((rec.get("fallback") or {}).get("provider") or "devin").lower()
            is_devin = provider in ("", "devin")
            if state == "RUNNING":
                if is_devin:
                    counts["activeDevin"] += 1
                else:
                    counts["activeAlternates"] += 1
            elif state in ("PENDING", "DISPATCHING") and is_devin:
                counts["pendingDevin"] += 1
            elif state == "DELIVERY_UNKNOWN" and is_devin:
                counts["deliveryUnknownDevin"] += 1
    except OSError:
        pass
    return counts


def _count_headless_devin_processes() -> int:
    try:
        from scripts.orch.eye.tree_collapser import collect_raw_process_table  # type: ignore
        raw = collect_raw_process_table()
        procs = raw.get("processes") if isinstance(raw, dict) else {}
        if not isinstance(procs, dict):
            return 0
        count = 0
        for row in procs.values():
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").casefold()
            cmd = str(row.get("cmdline") or "").casefold()
            if name == "devin.exe" and ("--prompt-file" in cmd or " -p " in f" {cmd} " or "--print" in cmd):
                count += 1
        return count
    except Exception:
        return 0


def _evaluate_circuit_breaker(cb_path: Path, now_epoch: float) -> dict[str, Any]:
    doc = _read_json(cb_path)
    if not doc:
        return {"circuitState": "CLOSED", "openActive": False, "cooldownUntilEpoch": 0.0, "reason": ""}
    state = str(doc.get("circuitState") or doc.get("state") or "CLOSED").upper()
    until = float(doc.get("cooldownUntilEpoch") or 0.0)
    if state == "OPEN":
        if until > now_epoch:
            return {
                "circuitState": "OPEN",
                "openActive": True,
                "cooldownUntilEpoch": until,
                "reason": str(doc.get("lastReason") or "circuit_breaker_open"),
            }
        return {
            "circuitState": "HALF_OPEN",
            "openActive": False,
            "cooldownUntilEpoch": until,
            "reason": str(doc.get("lastReason") or "circuit_breaker_half_open"),
        }
    return {
        "circuitState": state,
        "openActive": False,
        "cooldownUntilEpoch": until,
        "reason": str(doc.get("lastReason") or ""),
    }


def _count_commander_candidates(root: Path, coord_dir: Path) -> dict[str, int]:
    open_candidates = 0
    reserved_runs = 0
    cmdr_state = _read_json(root / "var" / "shared-vision" / "commanders" / "state.json")
    for task in (cmdr_state.get("tasks") or {}).values():
        if isinstance(task, dict) and str(task.get("state") or "").upper() not in ("COMPLETED", "RELEASED", "ACCEPTED", "CANCELLED"):
            provider = str((task.get("provider") or {}).get("selected") or task.get("provider") or "devin").lower()
            if "devin" in provider or provider == "":
                open_candidates += 1
    cmdr_runs = _read_json(coord_dir / "commander-runs.json")
    for row in (cmdr_runs.get("runs") or {}).values():
        if not isinstance(row, dict):
            continue
        if str(row.get("provider") or "").lower() == "devin" and str(row.get("state") or "").upper() in {
            "PENDING", "DISPATCHING", "RESERVED", "RUNNING", "DELIVERY_UNKNOWN", "REMOTE_STATE_UNKNOWN",
        }:
            reserved_runs += 1
    return {"openCandidates": open_candidates, "reservedRuns": reserved_runs}


def _import_supervisor_helper() -> Any:
    """Import the flat scripts helper reliably when this module is used as scripts.orch.*."""
    scripts_dir = str((REPO_ROOT / "scripts").resolve())
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from scripts import devin_fleet_supervisor_helper as sup  # noqa: E402
    return sup


def read_unified_devin_capacity(
    repo_root: Path | None = None,
    *,
    dispatch_dir: Path | None = None,
    store_dir: Path | None = None,
    sub_dir: Path | None = None,
    count_os_processes: bool = True,
) -> dict[str, Any]:
    """Assemble one consistent passive readiness & headroom report for Devin without side effects."""
    root = (repo_root or REPO_ROOT).resolve()
    d_dir = Path(dispatch_dir) if dispatch_dir else Path(os.environ.get("DEVIN_DISPATCH_HOME") or DISPATCH_DIR_DEFAULT)
    c_dir = Path(store_dir) if store_dir else (root / "var" / "central-coord")
    s_dir = Path(sub_dir) if sub_dir else Path(os.environ.get("DEVIN_SUB_ROOT") or DEVIN_SUB_DIR_DEFAULT)

    sup = _import_supervisor_helper()
    base = sup.read_live_dispatcher_capacity(dispatch_dir=d_dir)
    cd = _read_json(d_dir / "ratelimit-cooldown.json")
    drain = _read_json(d_dir / "recovery-drain.json")
    sub_counts = _count_devin_sub_passive(s_dir)
    cmdr_counts = _count_commander_candidates(root, c_dir)
    cb = _evaluate_circuit_breaker(c_dir / "devin-circuit-breaker.json", time.time())
    os_headless = _count_headless_devin_processes() if count_os_processes else 0

    eff_cap = int(base.get("effectiveModelCap") or 0)
    ceiling = int(base.get("configuredCap") or base.get("ceiling") or 20)
    reason = str(base.get("reason") or "configured_ceiling")
    capacity_confirmed = not bool(base.get("stateUnconfirmed")) and reason not in {
        "state_unconfirmed", "snapshot_unavailable", "unsupported_snapshot",
    }
    auth_blocked = bool(base.get("admission", {}).get("authHold") or reason == "auth_hold")
    recovery = base.get("recovery") if isinstance(base.get("recovery"), dict) else {}
    probe_pending = bool(recovery.get("probePending")) or bool(drain.get("probe"))

    now = datetime.now(timezone.utc)
    cooldown_scope = "none"
    cooldown_until = ""
    if reason in ("account_cooldown_wait", "free_recovery_wait"):
        cooldown_scope = "account"
        acct_until = (cd.get("account") or {}).get("cooldownUntilUtc")
        cooldown_until = str(acct_until or recovery.get("deadline") or base.get("cooldownUntilUtc") or "")
    elif reason == "model_cooldown_wait":
        cooldown_scope = "model"
        cooldown_until = str(base.get("cooldownUntilUtc") or "")
    elif cb["openActive"]:
        cooldown_scope = "circuit_breaker"
        eff_cap = 0
        reason = cb["reason"] or "circuit_breaker_open"

    # Reconcile stale circuit-breaker OPEN against newer confirmed dispatcher recovery if epoch has passed
    cd_acct_rec = _parse_iso((cd.get("account") or {}).get("recoveredUntilUtc"))
    cd_acct_due = _parse_iso((cd.get("account") or {}).get("cooldownUntilUtc"))
    cooldown_active = bool(eff_cap == 0 and reason in (
        "account_cooldown_wait", "model_cooldown_wait", "free_recovery_wait", "circuit_breaker_open",
    ))
    if cb["openActive"] and cd_acct_rec and cd_acct_due and cd_acct_rec == cd_acct_due and cd_acct_rec.timestamp() > cb["cooldownUntilEpoch"]:
        cb["circuitState"] = "HALF_OPEN_SUPERSEDED"

    occupied = max(os_headless, sub_counts["activeDevin"], cmdr_counts["reservedRuns"])
    if eff_cap <= 0 or auth_blocked or cooldown_active or probe_pending or reason in ("state_unconfirmed", "free_window_expired_recheck_required"):
        headroom = 0
    else:
        headroom = max(0, eff_cap - occupied)

    return {
        "schema": "awx.passive-capacity.v1",
        "ok": True,
        "model": str(base.get("model") or "swe-2-1-max"),
        "configuredCeiling": ceiling,
        "effectiveCap": eff_cap,
        "capacityConfirmed": capacity_confirmed,
        "occupied": occupied,
        "osHeadlessCount": os_headless,
        "actionableHeadroom": headroom,
        "inCooldown": cooldown_active or probe_pending,
        "cooldownScope": cooldown_scope,
        "cooldownUntilUtc": cooldown_until,
        "probePending": probe_pending,
        "authBlocked": auth_blocked,
        "stateUnconfirmed": bool(base.get("stateUnconfirmed")),
        "blockerReason": reason,
        "circuitBreakerState": cb["circuitState"],
        "devinSub": sub_counts,
        "commanderCandidatesOpen": cmdr_counts["openCandidates"],
        "observedAtUtc": now.isoformat(),
    }
