#!/usr/bin/env python3
"""Separate Devin CLI wrapper liveness from remote run/session and ATIF progress.

The local ``devin`` CLI wrapper is only a transport process.  Its PID, CPU use,
or exit is never sufficient evidence that the remote Devin execution is dead.
Remote lifecycle comes from exact run/session state, while ATIF telemetry is a
progress/health dimension.  This module keeps those dimensions independent and
then applies a conservative reconciliation that protects active remote runs.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Callable, Mapping

try:
    from scripts.agent_eye.contracts import (
        PROCESS_STATUS_ACCESS_DENIED_ALIVE,
        PROCESS_STATUS_ALIVE,
        PROCESS_STATUS_EXITED,
        VERIFY_STATUS_ALIVE_UNBOUND,
        VERIFY_STATUS_ALIVE_VERIFIED,
        VERIFY_STATUS_PID_REUSED,
        ProcessInstanceKey,
    )
    from scripts.agent_eye.win32_proc import probe_process, verify_process_identity
except ImportError:  # direct script execution: python -B scripts/agent_eye/devin_lifecycle.py
    from contracts import (  # type: ignore
        PROCESS_STATUS_ACCESS_DENIED_ALIVE,
        PROCESS_STATUS_ALIVE,
        PROCESS_STATUS_EXITED,
        VERIFY_STATUS_ALIVE_UNBOUND,
        VERIFY_STATUS_ALIVE_VERIFIED,
        VERIFY_STATUS_PID_REUSED,
        ProcessInstanceKey,
    )
    from win32_proc import probe_process, verify_process_identity  # type: ignore

SCHEMA = "awx.agent-eye-devin-lifecycle.v1"

ACTIVE_REMOTE_STATES = frozenset({"PENDING", "QUEUED", "DISPATCHING", "RUNNING", "SUBMITTING"})
TERMINAL_REMOTE_STATES = frozenset({
    "DONE", "FAILED", "CANCELLED", "CANCELED", "STOPPED", "BLOCKED",
    "NEEDS_CONFIRM", "EXITED_UNVERIFIED", "COMPLETED", "COMPLETE", "PASSED",
    "PASS", "PARTIAL", "TIMEOUT",
})
DELIVERY_UNKNOWN_STATES = frozenset({"DELIVERY_UNKNOWN", "UNOBSERVED", "NATIVE_WAIT"})
ACTIVE_STAGES = frozenset({"ACTIVE", "SUBMITTING"})
TERMINAL_STAGES = frozenset({"PASS", "FAIL", "DONE", "STOPPED"})

LOCAL_INACTIVE_STATES = frozenset({"exited", "pid_reused", "invalid"})
ATIF_PROGRESSING = "progressing"
ATIF_STALLED = "stalled"
ATIF_TERMINAL = "terminal"
ATIF_DEFERRED = "deferred_export"
ATIF_PARSE_ERROR = "parse_error"
ATIF_UNOBSERVED = "unobserved"

ProbeFn = Callable[[int], Any]


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _upper(value: Any) -> str:
    return _text(value).upper()


def _first_text(row: Mapping[str, Any], names: tuple[str, ...]) -> str:
    for name in names:
        value = _text(row.get(name))
        if value:
            return value
    return ""


def _pid_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        pid = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return pid if pid > 0 else None


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number == number and abs(number) < 1e15 else None


def _coerce_probe(probe_fn: ProbeFn, pid: int) -> dict[str, Any]:
    try:
        observed = probe_fn(pid)
    except Exception as exc:
        return {"pid": pid, "status": "unknown", "alive": None, "probeError": type(exc).__name__}
    if isinstance(observed, bool):
        return {"pid": pid, "status": PROCESS_STATUS_ALIVE if observed else PROCESS_STATUS_EXITED, "alive": observed}
    if isinstance(observed, Mapping):
        row = dict(observed)
        row.setdefault("pid", pid)
        return row
    return {"pid": pid, "status": "unknown", "alive": None}


def _base_local(pid: int | None, state: str, alive: bool | None, cpu_pct: float | None) -> dict[str, Any]:
    return {
        "pid": pid or 0,
        "state": state,
        "alive": alive,
        "cpuPct": cpu_pct,
        "zeroCpu": cpu_pct == 0.0,
        "sameInstance": None,
        "createTimeMs": None,
        "reason": "no_pid_bound" if pid is None else state,
    }


def _identity_expected(
    pid: int,
    expected_key: ProcessInstanceKey | None,
    expected_create_time_ms: int | None,
) -> ProcessInstanceKey | None:
    if isinstance(expected_key, ProcessInstanceKey):
        return expected_key
    if expected_create_time_ms is not None:
        try:
            return ProcessInstanceKey(pid, int(expected_create_time_ms))
        except (TypeError, ValueError):
            return None
    return None


def _normalize_local_identity(identity: Mapping[str, Any], probe: Mapping[str, Any]) -> dict[str, Any]:
    status = _text(identity.get("status") or probe.get("status") or "unknown").lower()
    alive_raw = identity.get("alive", probe.get("alive"))
    create_ms = identity.get("createTimeMs") or identity.get("create_time_ms") or probe.get("createTimeMs") or probe.get("create_time_ms")
    if status in (PROCESS_STATUS_ALIVE, VERIFY_STATUS_ALIVE_VERIFIED, VERIFY_STATUS_ALIVE_UNBOUND, "alive_unverified_start"):
        state, alive = PROCESS_STATUS_ALIVE, True
    elif status == PROCESS_STATUS_ACCESS_DENIED_ALIVE:
        state, alive = PROCESS_STATUS_ACCESS_DENIED_ALIVE, True
    elif status == VERIFY_STATUS_PID_REUSED:
        state, alive = VERIFY_STATUS_PID_REUSED, False
    elif status == PROCESS_STATUS_EXITED:
        state, alive = PROCESS_STATUS_EXITED, False
    else:
        state = "unknown"
        alive = alive_raw if isinstance(alive_raw, bool) else None
    return {
        "state": state,
        "alive": alive,
        "sameInstance": identity.get("sameInstance", identity.get("same_instance")),
        "createTimeMs": create_ms if isinstance(create_ms, int) else None,
        "probeStatus": status,
    }


def probe_local_wrapper(
    pid: Any = None,
    *,
    expected_key: ProcessInstanceKey | None = None,
    expected_create_time_ms: int | None = None,
    cpu_pct: Any = None,
    probe_fn: ProbeFn | None = None,
) -> dict[str, Any]:
    """Probe local wrapper liveness without using CPU as a death signal."""
    pid_num = _pid_or_none(pid)
    cpu_num = _float_or_none(cpu_pct)
    if pid is not None and pid_num is None:
        out = _base_local(None, "invalid", None, cpu_num)
        out["reason"] = "invalid_or_missing_pid"
        return out
    if pid_num is None:
        return _base_local(None, "unbound", None, cpu_num)

    probe_call = probe_fn or probe_process

    def wrapped_probe(num: int) -> dict[str, Any]:
        return _coerce_probe(probe_call, num)

    try:
        expected = _identity_expected(pid_num, expected_key, expected_create_time_ms)
        if expected is not None:
            identity = verify_process_identity(expected, probe_fn=wrapped_probe)
            probe = dict(identity.get("probe") or {})
        else:
            probe = wrapped_probe(pid_num)
            identity = {"status": probe.get("status"), "alive": probe.get("alive")}
    except Exception as exc:
        probe = {"pid": pid_num, "status": "unknown", "alive": None, "probeError": type(exc).__name__}
        identity = probe

    normalized = _normalize_local_identity(identity, probe)
    out = _base_local(pid_num, normalized["state"], normalized["alive"], cpu_num)
    out.update(normalized)
    if probe.get("probeError"):
        out["probeError"] = probe.get("probeError")
    if normalized["state"] == PROCESS_STATUS_ALIVE and cpu_num == 0.0:
        out["reason"] = "alive_zero_cpu_is_not_death"
    elif normalized["state"] == PROCESS_STATUS_ACCESS_DENIED_ALIVE:
        out["reason"] = "access_denied_is_not_death"
    return out


def classify_atif_progress(telemetry: Mapping[str, Any] | None, *, stall_sec: float = 300.0) -> dict[str, Any]:
    """Classify ATIF progress as telemetry, never as process-liveness evidence."""
    base = {
        "state": ATIF_UNOBSERVED,
        "observed": False,
        "hasAtifEvidence": False,
        "liveEvidence": False,
        "terminal": False,
        "stalled": False,
        "hotLoop": False,
        "sessionId": "",
        "source": "none",
        "totalSteps": 0,
        "idleSeconds": None,
        "reason": "atif_unobserved",
    }
    if not isinstance(telemetry, Mapping):
        return base

    source = _text(telemetry.get("source")) or "conversation.export"
    total_steps = int(_float_or_none(telemetry.get("total_steps") or telemetry.get("totalSteps")) or 0)
    export_present_raw = telemetry.get("export_present", telemetry.get("exportPresent"))
    if export_present_raw is None:
        export_present = bool(total_steps or telemetry.get("ok") is True or telemetry.get("metrics"))
    else:
        export_present = bool(export_present_raw)
    local_log_only = source == "live_log_mtime" or bool(telemetry.get("deferred_export")) and not export_present
    terminal = bool(telemetry.get("terminal") or telemetry.get("terminal_detected") or telemetry.get("terminalDetected"))
    idle = _float_or_none(telemetry.get("idle_seconds") if "idle_seconds" in telemetry else telemetry.get("idleSeconds"))
    explicit_stall = bool(telemetry.get("stalled") or telemetry.get("live_stalled") or telemetry.get("liveStalled"))
    stalled = bool(explicit_stall or (idle is not None and idle > stall_sec)) and not terminal
    hot_loop = bool(telemetry.get("hot_loop_detected") or telemetry.get("hotLoopDetected"))
    parse_ok = telemetry.get("ok") is not False
    atif_evidence = bool(export_present and not local_log_only and parse_ok)

    if terminal:
        state, reason = ATIF_TERMINAL, "atif_terminal_evidence"
    elif stalled:
        state, reason = ATIF_STALLED, "atif_progress_stalled_not_death"
    elif local_log_only:
        state, reason = ATIF_DEFERRED, "local_log_only_not_atif"
    elif atif_evidence:
        state, reason = ATIF_PROGRESSING, "atif_progress_observed"
    elif not parse_ok:
        state, reason = ATIF_PARSE_ERROR, "atif_unparseable_not_death"
    else:
        state, reason = ATIF_UNOBSERVED, "atif_no_export"

    live_evidence = bool(atif_evidence and state in (ATIF_PROGRESSING, ATIF_STALLED))
    return {
        **base,
        "state": state,
        "observed": True,
        "hasAtifEvidence": atif_evidence,
        "liveEvidence": live_evidence,
        "terminal": terminal,
        "stalled": stalled,
        "hotLoop": hot_loop,
        "sessionId": _first_text(telemetry, ("session_id", "sessionId", "session")),
        "source": source,
        "totalSteps": total_steps,
        "idleSeconds": idle,
        "reason": reason,
    }


def normalize_remote_execution(record: Mapping[str, Any] | None, atif: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Normalize exact remote run/session state without consulting local PID state."""
    row = record if isinstance(record, Mapping) else {}
    run_id = _first_text(row, ("run_id", "runId", "nativeRunId", "native_run_id"))
    session_id = _first_text(row, ("sessionId", "session_id", "remoteSessionId", "remote_session_id"))
    if not session_id and isinstance(atif, Mapping):
        session_id = _text(atif.get("sessionId"))
    state = _upper(row.get("state") or row.get("status"))
    stage = _upper(row.get("stage"))
    started = bool(row.get("started"))
    linked = bool(run_id or session_id)

    if state in ACTIVE_REMOTE_STATES or (not state and stage in ACTIVE_STAGES and started):
        phase, reason = "active", "explicit_remote_active_state"
    elif state in TERMINAL_REMOTE_STATES or stage in TERMINAL_STAGES:
        phase, reason = "terminal", "explicit_remote_terminal_state"
    elif state in DELIVERY_UNKNOWN_STATES:
        phase, reason = "unknown", "remote_delivery_unconfirmed"
    elif not linked and not state and not stage:
        phase, reason = "unbound", "no_remote_identity"
    else:
        phase, reason = "unknown", "remote_state_missing_or_unconfirmed"

    return {
        "runId": run_id,
        "sessionId": session_id,
        "linked": linked,
        "rawState": state,
        "rawStage": stage,
        "phase": phase,
        "terminal": phase == "terminal",
        "active": phase == "active",
        "reason": reason,
    }


def _record_pid(record: Mapping[str, Any]) -> Any:
    for key in ("pid", "wrapperPid", "localPid", "local_wrapper_pid"):
        if record.get(key) is not None:
            return record.get(key)
    return None


def _record_cpu(record: Mapping[str, Any]) -> Any:
    for key in ("cpuPct", "cpu_pct", "wrapperCpuPct"):
        if record.get(key) is not None:
            return record.get(key)
    return None


def _lifecycle_base() -> dict[str, Any]:
    return {
        "state": "unobserved",
        "executionActive": None,
        "remoteProtected": False,
        "holdAmbiguous": False,
        "reclaimable": False,
        "deathEvidence": [],
        "conflicts": [],
        "reasons": [],
    }


def _append_once(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _reconcile_lifecycle(
    local: Mapping[str, Any],
    remote: Mapping[str, Any],
    atif: Mapping[str, Any],
) -> dict[str, Any]:
    out = _lifecycle_base()
    execution_active: bool | None = None
    state = "unobserved"

    if remote.get("active") is True:
        execution_active, state = True, "active_remote"
        _append_once(out["reasons"], "remote_state_active")
    elif remote.get("terminal") is True:
        execution_active, state = False, "terminal_remote"
        _append_once(out["reasons"], "remote_state_terminal")
        _append_once(out["deathEvidence"], "remote_terminal_state")

    if atif.get("hasAtifEvidence") is True and atif.get("terminal") is True:
        if execution_active is True:
            _append_once(out["conflicts"], "atif_terminal_but_remote_active")
        elif execution_active is None:
            execution_active, state = False, "terminal_atif"
            _append_once(out["reasons"], "atif_terminal_without_remote_state")
            _append_once(out["deathEvidence"], "atif_terminal_evidence")
    elif atif.get("liveEvidence") is True:
        if execution_active is False:
            _append_once(out["conflicts"], "atif_live_progress_but_remote_terminal")
        elif execution_active is None and remote.get("linked") is True:
            execution_active, state = True, "active_atif_progress"
            _append_once(out["reasons"], "atif_progress_has_no_terminal_evidence")

    local_state = _text(local.get("state"))
    local_inactive = local_state in LOCAL_INACTIVE_STATES
    if execution_active is True and local_inactive:
        _append_once(out["conflicts"], "local_wrapper_inactive_but_remote_active")
        _append_once(out["reasons"], "local_wrapper_exit_or_missing_pid_is_not_remote_death")
    elif execution_active is True and local.get("zeroCpu") is True:
        _append_once(out["reasons"], "zero_local_cpu_is_not_remote_death")

    if execution_active is None:
        if local.get("alive") is True:
            state = "local_active_remote_unconfirmed"
            _append_once(out["reasons"], "local_wrapper_alive_remote_unconfirmed")
        elif local_inactive and remote.get("linked") is True:
            state = "remote_unconfirmed_local_inactive"
            _append_once(out["reasons"], "remote_unconfirmed_so_local_inactive_is_not_death_evidence")
        elif local_inactive:
            state = "local_inactive_no_remote_link"
            execution_active = False
            _append_once(out["deathEvidence"], "local_wrapper_inactive_without_remote_link")
        elif remote.get("linked") is True:
            state = "remote_unconfirmed"
            _append_once(out["reasons"], "remote_identity_present_but_state_unconfirmed")

    out["state"] = state
    out["executionActive"] = execution_active
    out["remoteProtected"] = execution_active is True and remote.get("linked") is True
    out["holdAmbiguous"] = execution_active is None and remote.get("linked") is True
    out["reclaimable"] = execution_active is False
    return out


def assess_devin_lifecycle(
    record: Mapping[str, Any] | None,
    *,
    atif: Mapping[str, Any] | None = None,
    probe_fn: ProbeFn | None = None,
    stall_sec: float = 300.0,
) -> dict[str, Any]:
    """Return independent local/remote/ATIF dimensions plus a conservative verdict."""
    row = record if isinstance(record, Mapping) else {}
    telemetry = atif
    if telemetry is None:
        for key in ("atif", "telemetry", "atifProgress"):
            if isinstance(row.get(key), Mapping):
                telemetry = row[key]
                break
    atif_out = classify_atif_progress(telemetry, stall_sec=stall_sec)
    remote = normalize_remote_execution(row, atif_out)
    local = probe_local_wrapper(
        _record_pid(row),
        expected_create_time_ms=row.get("createTimeMs") or row.get("create_time_ms"),
        cpu_pct=_record_cpu(row),
        probe_fn=probe_fn,
    )
    lifecycle = _reconcile_lifecycle(local, remote, atif_out)
    return {
        "schemaVersion": SCHEMA,
        "identifiers": {"runId": remote["runId"], "sessionId": remote["sessionId"]},
        "localWrapper": local,
        "remoteExecution": remote,
        "atifProgress": atif_out,
        "lifecycle": lifecycle,
    }


def _self_test_active_remote_protections() -> None:
    dead_probe = lambda _pid: {"status": "exited", "alive": False}
    res = assess_devin_lifecycle(
        {"run_id": "run-active", "sessionId": "sess-active", "state": "RUNNING", "pid": 4321},
        probe_fn=dead_probe,
    )
    life = res["lifecycle"]
    _check(life["executionActive"] is True and life["remoteProtected"] is True, "active remote run not protected")
    _check(life["reclaimable"] is False and not life["deathEvidence"], "dead wrapper became remote death evidence")
    _check("local_wrapper_inactive_but_remote_active" in life["conflicts"], "wrapper/remote conflict missing")

    live_probe = lambda _pid: {"status": "alive", "alive": True, "create_time_ms": 1000}
    zero_cpu = assess_devin_lifecycle(
        {"runId": "run-zero", "state": "RUNNING", "pid": 4322, "cpuPct": 0.0},
        probe_fn=live_probe,
    )
    local = zero_cpu["localWrapper"]
    _check(local["alive"] is True and local["zeroCpu"] is True, "zero CPU altered local liveness")
    _check(zero_cpu["lifecycle"]["executionActive"] is True, "zero CPU marked active remote run inactive")


def _self_test_missing_and_unconfirmed() -> None:
    dead_probe = lambda _pid: {"status": "exited", "alive": False}
    unconfirmed = assess_devin_lifecycle({"runId": "run-unconfirmed", "pid": 4999}, probe_fn=dead_probe)
    life = unconfirmed["lifecycle"]
    _check(life["state"] == "remote_unconfirmed_local_inactive", "unconfirmed remote was not held ambiguous")
    _check(life["executionActive"] is None and life["holdAmbiguous"] is True, "unconfirmed remote became terminal")
    _check(life["reclaimable"] is False and not life["deathEvidence"], "unconfirmed remote was reclaimable")

    for bad_pid in (None, 0, -2, "not-a-pid"):
        res = assess_devin_lifecycle({"runId": "run-active", "state": "RUNNING", "pid": bad_pid}, probe_fn=dead_probe)
        _check(res["lifecycle"]["executionActive"] is True, "missing or invalid PID overrode active remote state")
        _check(res["localWrapper"]["state"] in ("unbound", "invalid"), "missing or invalid PID not graceful")

    unlinked = assess_devin_lifecycle({"pid": 5555}, probe_fn=dead_probe)
    _check(unlinked["lifecycle"]["state"] == "local_inactive_no_remote_link", "unlinked local exit not separate")
    _check(unlinked["lifecycle"]["deathEvidence"] == ["local_wrapper_inactive_without_remote_link"], "unlinked death evidence mismatch")


def _self_test_terminal_and_atif() -> None:
    live_probe = lambda _pid: {"status": "alive", "alive": True, "create_time_ms": 1000}
    terminal = assess_devin_lifecycle({"runId": "run-done", "state": "DONE", "pid": 1234}, probe_fn=live_probe)
    _check(terminal["lifecycle"]["state"] == "terminal_remote", "terminal remote state mismatch")
    _check(terminal["lifecycle"]["executionActive"] is False, "terminal remote remained active")

    progress_atif = {"ok": True, "export_present": True, "total_steps": 4, "idle_seconds": 5, "session_id": "sess-atif"}
    progressed = assess_devin_lifecycle({"runId": "run-atif", "pid": 1235}, atif=progress_atif, probe_fn=lambda _p: False)
    _check(progressed["lifecycle"]["state"] == "active_atif_progress", "ATIF progress did not protect remote run")
    _check(progressed["lifecycle"]["executionActive"] is True, "ATIF progress run marked inactive")

    stalled_atif = {**progress_atif, "idle_seconds": 900.0, "stalled": True}
    stalled = assess_devin_lifecycle({"runId": "run-stalled", "pid": 1236}, atif=stalled_atif, probe_fn=lambda _p: False)
    _check(stalled["atifProgress"]["state"] == ATIF_STALLED, "ATIF stall classification mismatch")
    _check(stalled["lifecycle"]["executionActive"] is True, "ATIF stall became death evidence")

    terminal_atif = {**progress_atif, "terminal": True, "idle_seconds": 3600.0, "stalled": True}
    done = assess_devin_lifecycle({"runId": "run-atif-done", "pid": 1237}, atif=terminal_atif, probe_fn=lambda _p: False)
    _check(done["atifProgress"]["state"] == ATIF_TERMINAL, "terminal ATIF did not take precedence over stale idle")
    _check(done["lifecycle"]["executionActive"] is False, "terminal ATIF did not close unconfirmed execution")

    conflict = assess_devin_lifecycle(
        {"runId": "run-conflict", "state": "RUNNING", "pid": 1238},
        atif=terminal_atif,
        probe_fn=lambda _p: False,
    )
    _check(conflict["lifecycle"]["executionActive"] is True, "conflicting ATIF terminal overrode active remote")
    _check("atif_terminal_but_remote_active" in conflict["lifecycle"]["conflicts"], "ATIF conflict missing")


def _self_test_robustness_and_live_probe() -> None:
    malformed = assess_devin_lifecycle(
        {"pid": object(), "run_id": 123, "state": None, "cpuPct": "bad"},
        atif=[],
        probe_fn=lambda _p: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    json.dumps(malformed, ensure_ascii=True)
    _check(malformed["localWrapper"]["state"] in ("unbound", "invalid"), "malformed PID not contained")

    live = probe_local_wrapper(os.getpid())
    _check(live["state"] in (PROCESS_STATUS_ALIVE, PROCESS_STATUS_ACCESS_DENIED_ALIVE), "current process not alive")
    _check(live["alive"] is True, "current process alive flag mismatch")


def _self_test() -> None:
    _self_test_active_remote_protections()
    _self_test_missing_and_unconfirmed()
    _self_test_terminal_and_atif()
    _self_test_robustness_and_live_probe()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" not in args:
        print("usage: python -B scripts/agent_eye/devin_lifecycle.py --self-test")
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
