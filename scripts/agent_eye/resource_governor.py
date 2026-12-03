#!/usr/bin/env python3
"""Rolling-window hysteresis resource admission governor for Agent Eye.

The governor separates local host pressure from remote provider capacity.  It
uses a bounded rolling sample window plus entry/exit streaks so one CPU, RAM,
or I/O spike does not oscillate the fleet between admission modes.  Thresholds
are pinned to the measured demo-1 Windows Desktop baseline (32+ GB RAM,
multi-core host) and are exposed in every decision for auditability.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import statistics
import sys
import tempfile
from typing import Any, Mapping

ADMISSION_SCHEMA = "awx.agent-eye.admission.v1"

WINDOW_MAX_SAMPLES = 12
ENTER_STREAK_REQUIRED = 3
EXIT_STREAK_REQUIRED = 2
MAX_ADMISSION_SLOTS = 20
RECOVERY_RAMP_STEP = 2

# Calibrated against the measured demo-1 Windows Desktop baseline.  The host
# normally has tens of GB free RAM; a free-RAM value below 4 GB is therefore
# already a hard local constraint, while CPU 78/71 and 89/81 form soft/hard
# hysteresis bands around observed worker load.
CPU_ENTER_SOFT = 78.0
CPU_RECOVER_SOFT = 71.0
CPU_ENTER_HARD = 89.0
CPU_RECOVER_HARD = 81.0
CPU_EMERGENCY_CEILING = 96.5

RAM_ENTER_MIN_GB = 4.0
RAM_RECOVER_MIN_GB = 4.8
RAM_EMERGENCY_FLOOR_GB = 2.0

IO_ENTER_HIGH = 85.0
IO_RECOVER_HIGH = 75.0
IO_ENTER_HARD = 94.0
IO_EMERGENCY_HIGH = 98.0

MEASURED_HOST_BASELINE: dict[str, Any] = {
    "profile": "demo1-windows-desktop-32gb-multi-core",
    "basis": "measured-demo1-windows-host-baseline",
    "totalRamClassGB": 32,
    "perWorkerRamBudgetGB": RAM_ENTER_MIN_GB,
    "cpuSoftBandPercent": [CPU_RECOVER_SOFT, CPU_ENTER_SOFT],
    "cpuHardBandPercent": [CPU_RECOVER_HARD, CPU_ENTER_HARD],
    "ioBusyBandPercent": [IO_RECOVER_HIGH, IO_ENTER_HIGH],
}

_VALID_MODES = {"NORMAL", "THROTTLED_LOCAL", "PAUSED_LOCAL"}


@dataclass(frozen=True, slots=True)
class GovernorThresholds:
    """Admission thresholds with enter/recover deadbands for each resource."""

    cpu_enter_soft: float = CPU_ENTER_SOFT
    cpu_recover_soft: float = CPU_RECOVER_SOFT
    cpu_enter_hard: float = CPU_ENTER_HARD
    cpu_recover_hard: float = CPU_RECOVER_HARD
    cpu_emergency_ceiling: float = CPU_EMERGENCY_CEILING
    ram_enter_min_gb: float = RAM_ENTER_MIN_GB
    ram_recover_min_gb: float = RAM_RECOVER_MIN_GB
    ram_emergency_floor_gb: float = RAM_EMERGENCY_FLOOR_GB
    io_enter_high: float = IO_ENTER_HIGH
    io_recover_high: float = IO_RECOVER_HIGH
    io_enter_hard: float = IO_ENTER_HARD
    io_emergency_high: float = IO_EMERGENCY_HIGH

    def as_wire_dict(self) -> dict[str, float]:
        raw = asdict(self)
        return {
            "cpuEnterSoft": raw["cpu_enter_soft"],
            "cpuRecoverSoft": raw["cpu_recover_soft"],
            "cpuEnterHard": raw["cpu_enter_hard"],
            "cpuRecoverHard": raw["cpu_recover_hard"],
            "cpuEmergencyCeiling": raw["cpu_emergency_ceiling"],
            "ramEnterMinGB": raw["ram_enter_min_gb"],
            "ramRecoverMinGB": raw["ram_recover_min_gb"],
            "ramEmergencyFloorGB": raw["ram_emergency_floor_gb"],
            "ioEnterHigh": raw["io_enter_high"],
            "ioRecoverHigh": raw["io_recover_high"],
            "ioEnterHard": raw["io_enter_hard"],
            "ioEmergencyHigh": raw["io_emergency_high"],
        }


def utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 form."""
    return datetime.now(timezone.utc).isoformat()


def calibrated_thresholds(host_baseline: Mapping[str, Any] | None = None) -> GovernorThresholds:
    """Return the measured-baseline threshold profile.

    The defaults are the calibrated demo-1 Desktop profile.  A caller may pass
    a baseline containing an explicit ``thresholds`` mapping with snake_case
    GovernorThresholds field names; values outside safe ordering are ignored
    rather than silently weakening admission protection.
    """
    values = asdict(GovernorThresholds())
    baseline = dict(host_baseline or {})
    overrides = baseline.get("thresholds")
    if isinstance(overrides, Mapping):
        for key in values:
            candidate = _as_float(overrides.get(key))
            if candidate is not None and 0.0 <= candidate <= 1024.0:
                values[key] = candidate

    values["cpu_recover_soft"] = min(values["cpu_recover_soft"], values["cpu_enter_soft"] - 1.0)
    values["cpu_enter_soft"] = min(values["cpu_enter_soft"], values["cpu_recover_hard"] - 1.0)
    values["cpu_recover_hard"] = min(values["cpu_recover_hard"], values["cpu_enter_hard"] - 1.0)
    values["ram_recover_min_gb"] = max(values["ram_recover_min_gb"], values["ram_enter_min_gb"] + 0.2)
    values["ram_emergency_floor_gb"] = min(values["ram_emergency_floor_gb"], values["ram_enter_min_gb"])
    values["io_recover_high"] = min(values["io_recover_high"], values["io_enter_high"] - 1.0)
    values["io_enter_high"] = min(values["io_enter_high"], values["io_enter_hard"] - 1.0)
    return GovernorThresholds(**values)


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _as_int(value: Any, default: int = 0) -> int:
    number = _as_float(value)
    if number is None:
        return default
    return int(number)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _first_present(row: Mapping[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in row and row[name] is not None:
            return row[name]
    return None


def normalize_host_metrics(host_metrics: Mapping[str, Any] | None) -> dict[str, Any]:
    """Normalize common CPU/RAM/I-O aliases into the admission wire names."""
    row = dict(host_metrics or {})
    cpu = _as_float(_first_present(row, (
        "cpuPercent", "cpu", "cpuPercentTotal", "processorPercent", "cpu_percent",
    )))
    ram = _as_float(_first_present(row, (
        "freeRamGB", "freeRamGb", "free_ram_gb", "availableRamGB", "availableMemoryGB",
        "memFreeGB", "ramFreeGB", "freeMemoryGB",
    )))
    io_busy = _as_float(_first_present(row, (
        "diskBusyPercent", "ioBusyPercent", "diskPercent", "ioPercent", "disk_busy_percent",
        "io_busy_percent", "diskUtilizationPercent",
    )))
    if cpu is not None:
        cpu = round(_clamp(cpu, 0.0, 100.0), 2)
    if ram is not None:
        ram = round(max(0.0, ram), 2)
    if io_busy is not None:
        io_busy = round(_clamp(io_busy, 0.0, 100.0), 2)
    return {
        "cpuPercent": cpu,
        "freeRamGB": ram,
        "diskBusyPercent": io_busy,
        "cpuObserved": cpu is not None,
        "ramObserved": ram is not None,
        "ioObserved": io_busy is not None,
        "coreObserved": cpu is not None and ram is not None,
    }


def _sample_from_metrics(metrics: Mapping[str, Any]) -> dict[str, Any] | None:
    cpu = metrics.get("cpuPercent")
    ram = metrics.get("freeRamGB")
    io_busy = metrics.get("diskBusyPercent")
    if cpu is None and ram is None and io_busy is None:
        return None
    return {
        "cpu": cpu,
        "ram": ram,
        "disk": io_busy,
        "at": utc_now_iso(),
    }


def _sanitize_samples(raw_samples: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_samples, list):
        return []
    samples: list[dict[str, Any]] = []
    for row in raw_samples[-WINDOW_MAX_SAMPLES:]:
        if not isinstance(row, Mapping):
            continue
        cpu = _as_float(_first_present(row, ("cpu", "cpuPercent")))
        ram = _as_float(_first_present(row, ("ram", "freeRamGB", "freeRamGb")))
        disk = _as_float(_first_present(row, ("disk", "io", "diskBusyPercent", "ioBusyPercent")))
        if cpu is not None:
            cpu = round(_clamp(cpu, 0.0, 100.0), 2)
        if ram is not None:
            ram = round(max(0.0, ram), 2)
        if disk is not None:
            disk = round(_clamp(disk, 0.0, 100.0), 2)
        if cpu is None and ram is None and disk is None:
            continue
        samples.append({
            "cpu": cpu,
            "ram": ram,
            "disk": disk,
            "at": str(row.get("at") or ""),
        })
    return samples[-WINDOW_MAX_SAMPLES:]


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


def load_hysteresis_window(state_path: str | Path) -> dict[str, Any]:
    """Load and sanitize a persisted rolling resource observation window."""
    default = {
        "mode": "NORMAL",
        "pressureStreak": 0,
        "hardStreak": 0,
        "recoveryStreak": 0,
        "effectiveSlots": MAX_ADMISSION_SLOTS,
        "samples": [],
    }
    path = Path(state_path)
    if not path.is_file():
        return default
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default
    if not isinstance(doc, dict):
        return default
    merged = {**default, **doc}
    if str(merged.get("mode") or "") not in _VALID_MODES:
        merged["mode"] = "NORMAL"
    for key in ("pressureStreak", "hardStreak", "recoveryStreak", "effectiveSlots"):
        merged[key] = max(0, _as_int(merged.get(key), int(default[key])))
    merged["samples"] = _sanitize_samples(doc.get("samples"))
    return merged


def _series_stats(samples: list[dict[str, Any]], key: str) -> dict[str, Any]:
    values = [float(row[key]) for row in samples if row.get(key) is not None]
    recent = values[-3:]
    if not values:
        return {
            "count": 0,
            "latest": None,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
            "median3": None,
            "min3": None,
            "max3": None,
        }
    return {
        "count": len(values),
        "latest": round(values[-1], 2),
        "mean": round(float(statistics.fmean(values)), 2),
        "median": round(float(statistics.median(values)), 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
        "median3": round(float(statistics.median(recent)), 2),
        "min3": round(min(recent), 2),
        "max3": round(max(recent), 2),
    }


def rolling_window_stats(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Return rolling CPU/RAM/I-O statistics for the sanitized sample window."""
    return {
        "sampleCount": len(samples),
        "windowMaxSamples": WINDOW_MAX_SAMPLES,
        "cpu": _series_stats(samples, "cpu"),
        "ram": _series_stats(samples, "ram"),
        "io": _series_stats(samples, "disk"),
    }


def _pressure_votes(
    metrics: Mapping[str, Any],
    thresholds: GovernorThresholds,
) -> dict[str, list[str]]:
    """Classify current-resource threshold crossings before streak confirmation."""
    cpu = metrics.get("cpuPercent")
    ram = metrics.get("freeRamGB")
    io_busy = metrics.get("diskBusyPercent")
    soft: list[str] = []
    hard: list[str] = []
    emergency: list[str] = []

    if cpu is not None:
        # Entry votes use the current sample; the streak counters below are the
        # multi-sample confirmation.  Rolling medians are reported and used for
        # emergency corroboration, but are not allowed to delay hard-streak entry
        # after a boundary-chatter sequence.
        if float(cpu) >= thresholds.cpu_enter_hard:
            hard.append("cpu_hard_current")
        elif float(cpu) >= thresholds.cpu_enter_soft:
            soft.append("cpu_soft_current")

    if ram is not None:
        if float(ram) < thresholds.ram_emergency_floor_gb:
            emergency.append("ram_emergency_floor")
        elif float(ram) < thresholds.ram_enter_min_gb:
            hard.append("ram_low_current")

    if io_busy is not None:
        if float(io_busy) >= thresholds.io_enter_hard:
            hard.append("io_hard_current")
        elif float(io_busy) >= thresholds.io_enter_high:
            soft.append("io_soft_current")

    return {"soft": soft, "hard": hard, "emergency": emergency}


def _recovery_ready(metrics: Mapping[str, Any], mode: str, thresholds: GovernorThresholds) -> bool:
    cpu = metrics.get("cpuPercent")
    ram = metrics.get("freeRamGB")
    io_busy = metrics.get("diskBusyPercent")
    if cpu is None or ram is None:
        return False
    cpu_limit = thresholds.cpu_recover_hard if mode == "PAUSED_LOCAL" else thresholds.cpu_recover_soft
    io_ready = io_busy is None or float(io_busy) <= thresholds.io_recover_high
    return float(cpu) <= cpu_limit and float(ram) >= thresholds.ram_recover_min_gb and io_ready


def _provider_capacity(provider_capacity: Mapping[str, Any] | None, requested: int) -> tuple[int, str]:
    row = dict(provider_capacity or {})
    raw_cap = _first_present(row, ("effectiveModelCap", "effectiveCap", "cap", "maxSlots", "capacity"))
    cap = _as_int(raw_cap, requested)
    return max(0, cap), str(row.get("reason") or "configured_ceiling")


def _local_constraint(mode: str) -> str:
    if mode in ("PAUSED_LOCAL", "THROTTLED_LOCAL"):
        return "LOCAL_HOST_PRESSURE"
    if mode == "METRICS_UNOBSERVED":
        return "LOCAL_METRICS_UNOBSERVED"
    return "NONE"


def evaluate_hysteresis_admission(
    host_metrics: Mapping[str, Any] | None,
    provider_capacity: Mapping[str, Any] | None = None,
    *,
    state_path: str | Path | None = None,
    requested_slots: int = MAX_ADMISSION_SLOTS,
    pending_p0_or_verifying: int = 0,
    peer_occupied: int = 0,
    persist: bool = True,
    max_slots: int = MAX_ADMISSION_SLOTS,
    host_baseline: Mapping[str, Any] | None = None,
    priority_reserve_slots: int = 1,
    always_reserve_priority: bool = False,
    pending_p0: int = 0,
    pending_verifying: int = 0,
) -> dict[str, Any]:
    """Evaluate admission slots with rolling hysteresis and separated constraints.

    ``effectiveSlots`` is the total currently admissible slot count.  When one
    or more P0/VERIFYING tasks are pending, ``priorityReservedSlots`` is a
    subset of ``effectiveSlots`` held for that critical work; general workers
    must use ``generalWorkerSlots``.  Remote provider caps are evaluated before
    local host pressure so a 401/403/429-style provider constraint is never
    mislabeled as a local resource failure.
    """
    slot_ceiling = max(1, min(MAX_ADMISSION_SLOTS, _as_int(max_slots, MAX_ADMISSION_SLOTS)))
    req = max(1, min(slot_ceiling, _as_int(requested_slots, MAX_ADMISSION_SLOTS)))
    thresholds = calibrated_thresholds(host_baseline)

    if state_path:
        win = load_hysteresis_window(state_path)
    else:
        win = {
            "mode": "NORMAL",
            "pressureStreak": 0,
            "hardStreak": 0,
            "recoveryStreak": 0,
            "effectiveSlots": req,
            "samples": [],
        }

    mode = str(win.get("mode") or "NORMAL")
    if mode not in _VALID_MODES:
        mode = "NORMAL"
    p_streak = max(0, _as_int(win.get("pressureStreak"), 0))
    h_streak = max(0, _as_int(win.get("hardStreak"), 0))
    r_streak = max(0, _as_int(win.get("recoveryStreak"), 0))
    prev_slots = max(0, min(slot_ceiling, _as_int(win.get("effectiveSlots"), req)))

    metrics = normalize_host_metrics(host_metrics)
    samples = _sanitize_samples(win.get("samples"))
    sample = _sample_from_metrics(metrics)
    if sample is not None:
        samples.append(sample)
        samples = samples[-WINDOW_MAX_SAMPLES:]
    stats = rolling_window_stats(samples)

    cpu = metrics.get("cpuPercent")
    ram = metrics.get("freeRamGB")
    io_busy = metrics.get("diskBusyPercent")
    votes = {"soft": [], "hard": [], "emergency": []}
    local_state = "METRICS_UNOBSERVED"

    if metrics.get("coreObserved"):
        h_before = h_streak
        p_before = p_streak
        votes = _pressure_votes(metrics, thresholds)
        hard_now = bool(votes["hard"])
        soft_now = hard_now or bool(votes["soft"])

        if hard_now:
            h_streak += 1
        else:
            h_streak = 0

        if soft_now:
            p_streak += 1
            r_streak = 0
        elif _recovery_ready(metrics, mode, thresholds):
            r_streak += 1
            p_streak = 0
        else:
            # Deadband: hold the current mode and let entry pressure decay rather
            # than oscillate on one boundary-crossing sample.
            p_streak = max(0, p_streak - 1)

        cpu_stats = stats.get("cpu") or {}
        io_stats = stats.get("io") or {}
        cpu_median3 = cpu_stats.get("median3")
        io_median3 = io_stats.get("median3")
        cpu_emergency = (
            cpu is not None
            and float(cpu) >= thresholds.cpu_emergency_ceiling
            and (
                h_before >= 1
                or (
                    int(cpu_stats.get("count") or 0) >= 3
                    and cpu_median3 is not None
                    and float(cpu_median3) >= thresholds.cpu_emergency_ceiling
                )
            )
        )
        io_emergency = (
            io_busy is not None
            and float(io_busy) >= thresholds.io_emergency_high
            and (
                p_before >= 1
                or (
                    int(io_stats.get("count") or 0) >= 3
                    and io_median3 is not None
                    and float(io_median3) >= thresholds.io_emergency_high
                )
            )
        )
        emergency_now = bool(votes["emergency"]) or cpu_emergency or io_emergency
        if emergency_now:
            for reason in ("cpu_emergency_confirmed" if cpu_emergency else "", "io_emergency_confirmed" if io_emergency else ""):
                if reason and reason not in votes["emergency"]:
                    votes["emergency"].append(reason)

        if emergency_now or h_streak >= ENTER_STREAK_REQUIRED:
            if mode != "PAUSED_LOCAL":
                r_streak = 0
            mode = "PAUSED_LOCAL"
        elif mode == "PAUSED_LOCAL":
            if r_streak >= EXIT_STREAK_REQUIRED:
                mode = "THROTTLED_LOCAL"
                r_streak = 0
        elif mode == "THROTTLED_LOCAL":
            if r_streak >= EXIT_STREAK_REQUIRED:
                mode = "NORMAL"
                r_streak = 0
        elif p_streak >= ENTER_STREAK_REQUIRED:
            mode = "THROTTLED_LOCAL"
        local_state = mode

    prov_cap, prov_reason = _provider_capacity(provider_capacity, req)
    occupied = max(0, _as_int(peer_occupied, 0))
    prov_headroom = max(0, min(slot_ceiling, prov_cap) - occupied)

    critical_pending = max(
        0,
        _as_int(pending_p0_or_verifying, 0),
        max(0, _as_int(pending_p0, 0)) + max(0, _as_int(pending_verifying, 0)),
    )
    reserve_cap = max(0, min(req, slot_ceiling, _as_int(priority_reserve_slots, 1)))
    if critical_pending > 0:
        priority_reserve = min(reserve_cap, critical_pending)
    elif always_reserve_priority:
        priority_reserve = reserve_cap
    else:
        priority_reserve = 0

    ram_slots = req if ram is None else max(0, int(float(ram) // thresholds.ram_enter_min_gb))
    capacity_bound = min(req, prov_headroom, ram_slots)
    local_constraint = _local_constraint(local_state)
    constraint_source = "NONE"
    action = "ADMIT_NORMAL"
    ramp_active = False

    if prov_cap == 0:
        reason_lower = prov_reason.lower()
        if "auth" in reason_lower or "401" in reason_lower or "403" in reason_lower:
            constraint_source = "REMOTE_PROVIDER_AUTH"
            action = "BLOCK_PROVIDER_AUTH"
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
        eff_slots = min(prov_headroom, priority_reserve) if priority_reserve > 0 else 0
    elif local_state == "THROTTLED_LOCAL":
        constraint_source = "LOCAL_HOST_PRESSURE"
        action = "THROTTLE_BURST_CONCURRENCY"
        half_bound = max(1, capacity_bound // 2)
        critical_floor = priority_reserve if critical_pending > 0 else 1
        eff_slots = min(req, prov_headroom, max(critical_floor, half_bound))
    else:
        if capacity_bound > prev_slots:
            ramp_ceiling = max(RECOVERY_RAMP_STEP, prev_slots + RECOVERY_RAMP_STEP)
            eff_slots = min(capacity_bound, ramp_ceiling)
            ramp_active = eff_slots < capacity_bound
            if ramp_active:
                action = "GRADUAL_RECOVERY_RAMP"
        else:
            eff_slots = capacity_bound

    if local_state == "PAUSED_LOCAL":
        general_slots = 0
    else:
        general_slots = max(0, eff_slots - priority_reserve)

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
            _atomic_write(Path(state_path), next_win)
        except OSError:
            pass

    return {
        "schema": ADMISSION_SCHEMA,
        "ok": True,
        "mode": mode,
        "constraintSource": constraint_source,
        "recommendedAction": action,
        "requestedSlots": req,
        "effectiveSlots": eff_slots,
        "priorityReservedSlots": priority_reserve,
        "priorityPendingCount": critical_pending,
        "priorityPolicy": {
            "reserveSlots": reserve_cap,
            "alwaysReserve": bool(always_reserve_priority),
            "states": ["P0", "VERIFYING"],
        },
        "generalWorkerSlots": general_slots,
        "providerCap": prov_cap,
        "providerHeadroom": prov_headroom,
        "providerReason": prov_reason,
        "providerConstraint": constraint_source if constraint_source.startswith("REMOTE_") else "NONE",
        "localConstraint": local_constraint,
        "hostCapacity": {
            "ramSlots": ram_slots,
            "capacityBoundSlots": capacity_bound,
            "peerOccupiedSlots": occupied,
        },
        "hysteresis": {
            "pressureStreak": p_streak,
            "hardStreak": h_streak,
            "recoveryStreak": r_streak,
            "enterStreakRequired": ENTER_STREAK_REQUIRED,
            "exitStreakRequired": EXIT_STREAK_REQUIRED,
            "sampleCount": len(samples),
            "windowMaxSamples": WINDOW_MAX_SAMPLES,
            "medianCpu3": (stats.get("cpu") or {}).get("median3"),
            "medianIo3": (stats.get("io") or {}).get("median3"),
            "minFreeRam3": (stats.get("ram") or {}).get("min3"),
        },
        "rollingWindow": stats,
        "pressureVotes": votes,
        "recoveryRamp": {
            "active": ramp_active,
            "previousSlots": prev_slots,
            "step": RECOVERY_RAMP_STEP,
            "capacityBoundSlots": capacity_bound,
        },
        "thresholds": thresholds.as_wire_dict(),
        "calibration": {
            "basis": MEASURED_HOST_BASELINE["basis"],
            "profile": MEASURED_HOST_BASELINE["profile"],
            "totalRamClassGB": MEASURED_HOST_BASELINE["totalRamClassGB"],
            "perWorkerRamBudgetGB": MEASURED_HOST_BASELINE["perWorkerRamBudgetGB"],
        },
        "hostMetrics": {
            "cpuPercent": cpu,
            "freeRamGB": ram,
            "diskBusyPercent": io_busy if io_busy is not None else 0.0,
            "ioObserved": bool(metrics.get("ioObserved")),
        },
        "evaluatedAtUtc": utc_now_iso(),
    }


class ResourceGovernor:
    """Small stateful facade for callers that prefer an object interface."""

    def __init__(
        self,
        state_path: str | Path | None = None,
        *,
        requested_slots: int = MAX_ADMISSION_SLOTS,
        max_slots: int = MAX_ADMISSION_SLOTS,
        host_baseline: Mapping[str, Any] | None = None,
    ) -> None:
        self.state_path = state_path
        self.requested_slots = requested_slots
        self.max_slots = max_slots
        self.host_baseline = host_baseline

    def evaluate(
        self,
        host_metrics: Mapping[str, Any] | None,
        provider_capacity: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        options = {
            "state_path": self.state_path,
            "requested_slots": self.requested_slots,
            "max_slots": self.max_slots,
            "host_baseline": self.host_baseline,
        }
        options.update(kwargs)
        return evaluate_hysteresis_admission(host_metrics, provider_capacity, **options)


ResourceAdmissionGovernor = ResourceGovernor
evaluate_admission = evaluate_hysteresis_admission


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _self_test_hysteresis_and_recovery(tmp: Path) -> None:
    state = tmp / "hysteresis-main.json"
    cap = {"effectiveModelCap": 12, "reason": "configured_ceiling"}

    modes = [
        evaluate_hysteresis_admission(
            {"cpuPercent": cpu, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
            cap,
            state_path=state,
            requested_slots=12,
        )["mode"]
        for cpu in (77.8, 78.2, 77.7, 78.3, 77.6, 78.1)
    ]
    _check(all(mode == "NORMAL" for mode in modes), f"boundary chatter changed mode: {modes}")

    result = {}
    for cpu in (91.0, 92.0, 93.0):
        result = evaluate_hysteresis_admission(
            {"cpuPercent": cpu, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
            cap,
            state_path=state,
            requested_slots=12,
        )
    _check(result["mode"] == "PAUSED_LOCAL", "sustained hard CPU did not pause local admission")
    _check(result["constraintSource"] == "LOCAL_HOST_PRESSURE", "local CPU pressure was not attributed locally")
    _check(result["effectiveSlots"] == 0, "paused local mode admitted noncritical capacity")

    critical = evaluate_hysteresis_admission(
        {"cpuPercent": 94.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
        cap,
        state_path=state,
        requested_slots=12,
        pending_p0_or_verifying=1,
    )
    _check(critical["effectiveSlots"] == 1, "P0/VERIFYING reserve lane missing while paused")
    _check(critical["priorityReservedSlots"] == 1, "priority reservation count mismatch")
    _check(critical["generalWorkerSlots"] == 0, "general workers were not paused")

    evaluate_hysteresis_admission(
        {"cpuPercent": 55.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
        cap,
        state_path=state,
        requested_slots=12,
    )
    throttled = evaluate_hysteresis_admission(
        {"cpuPercent": 54.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
        cap,
        state_path=state,
        requested_slots=12,
    )
    _check(throttled["mode"] == "THROTTLED_LOCAL", "recovery did not sequentially enter throttled mode")
    _check(throttled["effectiveSlots"] > 0, "throttled recovery admitted zero slots")

    evaluate_hysteresis_admission(
        {"cpuPercent": 52.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
        cap,
        state_path=state,
        requested_slots=12,
    )
    normal = evaluate_hysteresis_admission(
        {"cpuPercent": 50.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
        cap,
        state_path=state,
        requested_slots=12,
    )
    _check(normal["mode"] == "NORMAL", "recovery did not return to NORMAL")
    _check(2 <= normal["effectiveSlots"] <= 6, "recovery ramp slot count outside expected bound")
    _check(normal["recoveryRamp"]["step"] == RECOVERY_RAMP_STEP, "recovery ramp step missing")
    _check(normal["hysteresis"]["sampleCount"] <= WINDOW_MAX_SAMPLES, "rolling window exceeded bound")
    _check(state.is_file(), "state file was not persisted")
    persisted = json.loads(state.read_text(encoding="utf-8"))
    _check(isinstance(persisted.get("samples"), list), "persisted samples missing")


def _self_test_io_ram_remote_and_api(tmp: Path) -> None:
    cap = {"effectiveModelCap": 12, "reason": "configured_ceiling"}
    io_state = tmp / "hysteresis-io.json"
    io_result = {}
    for _ in range(ENTER_STREAK_REQUIRED):
        io_result = evaluate_hysteresis_admission(
            {"cpuPercent": 40.0, "freeRamGB": 24.0, "diskBusyPercent": 90.0},
            cap,
            state_path=io_state,
            requested_slots=12,
        )
    _check(io_result["mode"] == "THROTTLED_LOCAL", "sustained high I/O did not throttle admission")
    _check(io_result["constraintSource"] == "LOCAL_HOST_PRESSURE", "I/O pressure was not attributed locally")
    _check(io_result["effectiveSlots"] < io_result["requestedSlots"], "I/O throttle did not reduce admission")

    ram_emergency = evaluate_hysteresis_admission(
        {"cpuPercent": 40.0, "freeRamGB": 1.5, "diskBusyPercent": 10.0},
        cap,
        requested_slots=12,
        persist=False,
    )
    _check(ram_emergency["mode"] == "PAUSED_LOCAL", "RAM emergency floor did not pause immediately")
    _check("ram_emergency_floor" in ram_emergency["pressureVotes"]["emergency"], "RAM emergency vote missing")

    single_cpu_spike = evaluate_hysteresis_admission(
        {"cpuPercent": 99.0, "freeRamGB": 24.0, "diskBusyPercent": 10.0},
        cap,
        requested_slots=12,
        persist=False,
    )
    _check(single_cpu_spike["mode"] == "NORMAL", "single CPU spike changed admission mode")
    _check(single_cpu_spike["effectiveSlots"] > 0, "single CPU spike thrashed admission slots")
    _check(single_cpu_spike["hysteresis"]["hardStreak"] == 1, "single CPU spike was not recorded as a hard sample")

    remote_rate = evaluate_hysteresis_admission(
        {"cpuPercent": 30.0, "freeRamGB": 24.0, "diskBusyPercent": 5.0},
        {"effectiveModelCap": 0, "reason": "account_cooldown_wait"},
        persist=False,
    )
    _check(remote_rate["constraintSource"] == "REMOTE_PROVIDER_RATE_LIMIT", "provider cooldown misclassified")
    _check(remote_rate["recommendedAction"] == "REROUTE_ALTERNATE_SOL_NO_RETRY", "provider cooldown action mismatch")

    remote_auth = evaluate_hysteresis_admission(
        {"cpuPercent": 30.0, "freeRamGB": 24.0, "diskBusyPercent": 5.0},
        {"effectiveModelCap": 0, "reason": "auth_401"},
        persist=False,
    )
    _check(remote_auth["constraintSource"] == "REMOTE_PROVIDER_AUTH", "provider auth failure misclassified")
    _check(remote_auth["recommendedAction"] == "BLOCK_PROVIDER_AUTH", "provider auth action mismatch")

    unobserved = evaluate_hysteresis_admission({}, cap, persist=False)
    _check(unobserved["constraintSource"] == "LOCAL_METRICS_UNOBSERVED", "missing metrics were not conservative")
    _check(0 < unobserved["effectiveSlots"] <= 2, "missing-metrics admission was not capped conservatively")

    governor = ResourceGovernor(tmp / "object-api.json", requested_slots=8)
    object_result = governor.evaluate(
        {"cpuPercent": 30.0, "freeRamGB": 24.0, "diskBusyPercent": 5.0},
        cap,
    )
    _check(object_result["requestedSlots"] == 8, "ResourceGovernor object API dropped requested slot count")
    _check(object_result["calibration"]["basis"] == "measured-demo1-windows-host-baseline", "calibration basis missing")
    thresholds = object_result["thresholds"]
    _check(thresholds["cpuRecoverSoft"] < thresholds["cpuEnterSoft"], "CPU soft hysteresis ordering invalid")
    _check(thresholds["cpuRecoverHard"] < thresholds["cpuEnterHard"], "CPU hard hysteresis ordering invalid")
    _check(thresholds["ramEmergencyFloorGB"] < thresholds["ramEnterMinGB"], "RAM hysteresis ordering invalid")
    _check(thresholds["ioRecoverHigh"] < thresholds["ioEnterHigh"], "I/O hysteresis ordering invalid")


def _self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="resource-governor-selftest-") as tmp_name:
        tmp = Path(tmp_name)
        _self_test_hysteresis_and_recovery(tmp)
        _self_test_io_ram_remote_and_api(tmp)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" not in args:
        print("usage: python -B scripts/agent_eye/resource_governor.py --self-test")
        return 2
    try:
        _self_test()
    except Exception as exc:
        print(f"FAIL {type(exc).__name__}: {exc}")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
