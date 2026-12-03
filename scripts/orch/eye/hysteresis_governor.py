#!/usr/bin/env python3
"""Rolling-window hysteresis resource admission governor and model-fidelity router."""
from __future__ import annotations

import json
import os
from pathlib import Path
import statistics
import tempfile
from typing import Any

from scripts.orch.eye.schema import ADMISSION_SCHEMA, utc_now_iso

WINDOW_MAX_SAMPLES = 12
ENTER_STREAK_REQUIRED = 3
EXIT_STREAK_REQUIRED = 2

# Calibrated against measured demo-1 Windows host baseline (32+ GB RAM, multi-core Desktop)
CPU_ENTER_SOFT = 78.0
CPU_RECOVER_SOFT = 71.0
CPU_ENTER_HARD = 89.0
CPU_RECOVER_HARD = 81.0
CPU_EMERGENCY_CEILING = 96.5

RAM_ENTER_MIN_GB = 4.0
RAM_RECOVER_MIN_GB = 4.8
RAM_EMERGENCY_FLOOR_GB = 2.0

DISK_ENTER_HIGH = 85.0
DISK_RECOVER_HIGH = 75.0


def _atomic_write(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=True, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def load_hysteresis_window(state_path: Path) -> dict[str, Any]:
    """Load persisted rolling resource observation window."""
    default = {
        "mode": "NORMAL",
        "pressureStreak": 0,
        "hardStreak": 0,
        "recoveryStreak": 0,
        "effectiveSlots": 20,
        "samples": [],
    }
    if not state_path.is_file():
        return default
    try:
        doc = json.loads(state_path.read_text(encoding="utf-8-sig"))
        if isinstance(doc, dict) and isinstance(doc.get("samples"), list):
            return {**default, **doc}
    except (OSError, ValueError):
        pass
    return default


def inspect_registered_sol_models(codex_home: Path | None = None) -> dict[str, Any]:
    """Verify actual registered SOL models (SOL 6.2 & SOL 6.1) from ~/.codex/models_cache.json."""
    home = codex_home or Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    cache_file = home / "models_cache.json"
    found: dict[str, dict[str, Any]] = {}
    fetched_at = ""
    if cache_file.is_file() and not cache_file.is_symlink():
        try:
            doc = json.loads(cache_file.read_text(encoding="utf-8-sig"))
            fetched_at = str(doc.get("fetched_at") or "")
            for row in (doc.get("models") or []):
                if not isinstance(row, dict):
                    continue
                slug = str(row.get("slug") or "").strip()
                if slug in ("gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-sol", "gpt-5.6-sol"):
                    levels = [
                        str(x.get("effort") if isinstance(x, dict) else x)
                        for x in (row.get("supported_reasoning_levels") or [])
                    ]
                    found[slug] = {
                        "registered": row.get("visibility") == "list",
                        "visibility": row.get("visibility"),
                        "efforts": levels,
                    }
        except (OSError, ValueError):
            pass
    return {
        "fetchedAt": fetched_at,
        "models": found,
        "sol62Available": bool((found.get("gpt-6.2-sol") or {}).get("registered")),
        "sol61Available": bool((found.get("gpt-6.1-sol") or {}).get("registered")),
    }


def resolve_model_without_mutation(
    requested_model: str | None,
    *,
    executor: str = "sol",
    sol_catalog: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Honor explicit model designation strictly without silent cross-version mutation."""
    req = str(requested_model or "").strip()
    if executor == "sol":
        cat = sol_catalog or inspect_registered_sol_models()
        models = cat.get("models") or {}
        if not req or req.lower() in ("auto", "default"):
            chosen = "gpt-6.2-sol"
            avail = bool((models.get(chosen) or {}).get("registered", True))
            return {
                "requestedModel": req or "default",
                "selectedModel": chosen,
                "modelPreserved": True,
                "available": avail,
                "reason": "default_sol62_role_model",
            }
        avail = bool((models.get(req) or {}).get("registered")) if models else True
        return {
            "requestedModel": req,
            "selectedModel": req,
            "modelPreserved": True,
            "available": avail,
            "reason": "explicit_model_preserved" if avail else "explicit_model_unconfirmed_in_catalog",
        }

    # Devin Free policy guard
    low = req.lower()
    if any(bad in low for bad in ("lightning", "ultrafast", "--cloud", "paid")):
        return {
            "requestedModel": req,
            "selectedModel": "",
            "modelPreserved": False,
            "available": False,
            "reason": "blocked_paid_or_lightning_policy",
        }
    chosen = req if req in ("swe-2-1-max", "swe-2-max", "swe-2-flash-max") else "swe-2-1-max"
    return {
        "requestedModel": req or "default",
        "selectedModel": chosen,
        "modelPreserved": (not req or req == chosen),
        "available": True,
        "reason": "explicit_devin_free_preserved" if req == chosen else "default_swe21_free_promo",
    }


def evaluate_hysteresis_admission(
    host_metrics: dict[str, Any] | None,
    provider_capacity: dict[str, Any] | None = None,
    *,
    state_path: Path | None = None,
    requested_slots: int = 20,
    pending_p0_or_verifying: int = 0,
    peer_occupied: int = 0,
    persist: bool = True,
) -> dict[str, Any]:
    """Evaluate admission slots using multi-sample hysteresis and separated local/remote constraints."""
    host = dict(host_metrics or {})
    prov = dict(provider_capacity or {})
    req = max(1, min(20, int(requested_slots or 20)))

    win = load_hysteresis_window(state_path) if state_path else {
        "mode": "NORMAL", "pressureStreak": 0, "hardStreak": 0,
        "recoveryStreak": 0, "effectiveSlots": req, "samples": [],
    }

    cpu = host.get("cpuPercent")
    ram = host.get("freeRamGB")
    disk = host.get("diskBusyPercent")

    samples: list[dict[str, Any]] = list(win.get("samples") or [])
    if cpu is not None and ram is not None:
        samples.append({
            "cpu": round(float(cpu), 2),
            "ram": round(float(ram), 2),
            "disk": round(float(disk or 0.0), 2),
            "at": utc_now_iso(),
        })
        samples = samples[-WINDOW_MAX_SAMPLES:]

    recent_cpus = [float(s["cpu"]) for s in samples[-3:]] if samples else []
    median_cpu = round(float(statistics.median(recent_cpus)), 2) if recent_cpus else (float(cpu) if cpu is not None else None)
    cur_ram = float(ram) if ram is not None else None
    cur_disk = float(disk or 0.0) if disk is not None else 0.0

    mode = str(win.get("mode") or "NORMAL")
    p_streak = int(win.get("pressureStreak") or 0)
    h_streak = int(win.get("hardStreak") or 0)
    r_streak = int(win.get("recoveryStreak") or 0)
    prev_slots = int(win.get("effectiveSlots") if win.get("effectiveSlots") is not None else req)

    # 1. Evaluate local host hysteresis state transitions
    if cpu is None or cur_ram is None:
        local_state = "METRICS_UNOBSERVED"
    else:
        c_val = float(cpu)
        is_hard = c_val >= CPU_ENTER_HARD or cur_ram < RAM_ENTER_MIN_GB
        is_soft = is_hard or c_val >= CPU_ENTER_SOFT or cur_disk >= DISK_ENTER_HIGH
        is_emergency = cur_ram < RAM_EMERGENCY_FLOOR_GB or (c_val >= CPU_EMERGENCY_CEILING and h_streak >= 1)

        if is_hard:
            h_streak += 1
        else:
            h_streak = 0

        if is_soft:
            p_streak += 1
            r_streak = 0
        elif c_val <= CPU_RECOVER_SOFT and cur_ram >= RAM_RECOVER_MIN_GB and cur_disk <= DISK_RECOVER_HIGH:
            r_streak += 1
            p_streak = 0
        elif mode == "PAUSED_LOCAL" and c_val <= CPU_RECOVER_HARD and cur_ram >= RAM_RECOVER_MIN_GB:
            r_streak += 1
            p_streak = 0
        else:
            # Inside deadband: hold current mode steady without oscillating!
            p_streak = max(0, p_streak - 1)

        if is_emergency or h_streak >= ENTER_STREAK_REQUIRED:
            mode = "PAUSED_LOCAL"
        elif mode == "PAUSED_LOCAL":
            if r_streak >= EXIT_STREAK_REQUIRED:
                mode = "THROTTLED_LOCAL"
                r_streak = 0
        elif mode == "THROTTLED_LOCAL":
            if r_streak >= EXIT_STREAK_REQUIRED:
                mode = "NORMAL"
                r_streak = 0
        else:
            if p_streak >= ENTER_STREAK_REQUIRED:
                mode = "THROTTLED_LOCAL"
        local_state = mode

    # 2. Separate remote provider constraints from local host constraints
    prov_cap = int(prov.get("effectiveModelCap") if prov.get("effectiveModelCap") is not None else req)
    prov_reason = str(prov.get("reason") or "configured_ceiling")
    prov_headroom = max(0, min(20, prov_cap) - max(0, int(peer_occupied or 0)))

    ram_slots = req if cur_ram is None else max(0, int(cur_ram // RAM_ENTER_MIN_GB))
    priority_reserve = 1 if (cur_ram is None or cur_ram >= RAM_EMERGENCY_FLOOR_GB + 1.0) else 0

    constraint_source = "NONE"
    action = "ADMIT_NORMAL"
    if prov_cap == 0:
        if "auth" in prov_reason.lower() or "401" in prov_reason or "403" in prov_reason:
            constraint_source = "REMOTE_PROVIDER_AUTH"
            action = "BLOCK_PROVIDER_AUTH"
        elif prov_reason == "state_unconfirmed":
            constraint_source = "REMOTE_CAPACITY_UNCONFIRMED"
            action = "HOLD_UNCONFIRMED_CAPACITY_NO_LAUNCH"
        else:
            constraint_source = "REMOTE_PROVIDER_RATE_LIMIT"
            action = "REROUTE_ALTERNATE_SOL_NO_RETRY"
        eff_slots = 0
    elif prov_headroom == 0:
        constraint_source = "REMOTE_SLOT_CEILING"
        action = "QUEUE_WAIT_REMOTE_SLOT"
        eff_slots = 0
    elif local_state == "METRICS_UNOBSERVED":
        constraint_source = "LOCAL_METRICS_UNOBSERVED"
        action = "CONSERVATIVE_ADMIT"
        eff_slots = min(req, prov_headroom, 2)
    elif local_state == "PAUSED_LOCAL":
        constraint_source = "LOCAL_HOST_PRESSURE"
        action = "PAUSE_NONCRITICAL_RESERVE_P0_VERIFY"
        eff_slots = min(prov_headroom, priority_reserve) if pending_p0_or_verifying > 0 else 0
    elif local_state == "THROTTLED_LOCAL":
        constraint_source = "LOCAL_HOST_PRESSURE"
        action = "THROTTLE_BURST_CONCURRENCY"
        bound = min(req, prov_headroom, max(1, ram_slots))
        eff_slots = max(priority_reserve if pending_p0_or_verifying > 0 else 1, bound // 2)
    else:
        bound = min(req, prov_headroom, ram_slots)
        if bound > prev_slots:
            eff_slots = min(bound, max(2, prev_slots + 2))
            if eff_slots < bound:
                action = "GRADUAL_RECOVERY_RAMP"
        else:
            eff_slots = bound

    next_win = {
        "mode": mode,
        "pressureStreak": p_streak,
        "hardStreak": h_streak,
        "recoveryStreak": r_streak,
        "effectiveSlots": eff_slots,
        "samples": samples,
        "updatedAtUtc": utc_now_iso(),
    }
    if state_path and persist:
        try:
            _atomic_write(state_path, next_win)
        except OSError:
            pass

    if local_state == "PAUSED_LOCAL":
        general_slots = 0
    elif pending_p0_or_verifying > 0:
        general_slots = max(0, eff_slots - priority_reserve)
    else:
        general_slots = eff_slots

    return {
        "schema": ADMISSION_SCHEMA,
        "ok": True,
        "mode": mode,
        "constraintSource": constraint_source,
        "recommendedAction": action,
        "requestedSlots": req,
        "effectiveSlots": eff_slots,
        "priorityReservedSlots": priority_reserve,
        "generalWorkerSlots": general_slots,
        "providerCap": prov_cap,
        "providerHeadroom": prov_headroom,
        "providerReason": prov_reason,
        "hysteresis": {
            "pressureStreak": p_streak,
            "hardStreak": h_streak,
            "recoveryStreak": r_streak,
            "enterStreakRequired": ENTER_STREAK_REQUIRED,
            "exitStreakRequired": EXIT_STREAK_REQUIRED,
            "sampleCount": len(samples),
            "medianCpu3": median_cpu,
        },
        "hostMetrics": {
            "cpuPercent": cpu,
            "freeRamGB": cur_ram,
            "diskBusyPercent": cur_disk,
        },
        "evaluatedAtUtc": utc_now_iso(),
    }
