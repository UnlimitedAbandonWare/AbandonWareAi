#!/usr/bin/env python3
"""Win32 (host, PID, FILETIME startTicks) process identity and parent-edge verification."""
from __future__ import annotations

import ctypes
import hashlib
import os
import platform
from typing import Any

EPOCH_AS_FILETIME = 116444736000000000  # 100ns ticks between 1601-01-01 and 1970-01-01
HUNDREDS_OF_NS_PER_SEC = 10_000_000
START_TICKS_TOLERANCE = 15_000_000  # 1.5s tolerance when comparing psutil float create_time vs FILETIME
PARENT_SKEW_TOLERANCE_SEC = 0.5

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87


def current_host_hash() -> str:
    """Return stable non-secret SHA-256 host identity."""
    raw = os.environ.get("COMPUTERNAME") or platform.node() or "local-host"
    return hashlib.sha256(raw.strip().lower().encode("utf-8")).hexdigest()


def epoch_sec_to_filetime_ticks(epoch_sec: float | int | None) -> int | None:
    """Convert Unix epoch seconds into 100ns Windows FILETIME ticks."""
    if epoch_sec is None:
        return None
    try:
        val = float(epoch_sec)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    return int(round(val * HUNDREDS_OF_NS_PER_SEC)) + EPOCH_AS_FILETIME


def filetime_ticks_to_epoch_ms(ticks: int | None) -> int | None:
    """Convert 100ns Windows FILETIME ticks into Unix epoch milliseconds."""
    if ticks is None:
        return None
    try:
        num = int(ticks)
    except (TypeError, ValueError):
        return None
    if num <= EPOCH_AS_FILETIME:
        return None
    return int((num - EPOCH_AS_FILETIME) // 10_000)


def probe_win32_pid(pid: Any) -> dict[str, Any]:
    """Inspect exact OS process state via OpenProcess + WaitForSingleObject + GetProcessTimes.

    Distinguishes:
      - 'alive': nonsignaled process handle (WAIT_TIMEOUT) with exact startTicks
      - 'exited': no such PID (error 87) OR signaled zombie handle (WAIT_OBJECT_0)
      - 'access_denied_alive': ERROR_ACCESS_DENIED (5) -> foreign/system live process (never dead!)
      - 'unknown': invalid PID or transient OS error
    """
    try:
        num = int(pid)
    except (TypeError, ValueError):
        return {"pid": 0, "status": "unknown", "alive": None, "startTicks": None, "accessDenied": False}
    if num <= 0:
        return {"pid": num, "status": "unknown", "alive": None, "startTicks": None, "accessDenied": False}
    if os.name != "nt":
        try:
            os.kill(num, 0)
            return {"pid": num, "status": "alive", "alive": True, "startTicks": None, "accessDenied": False}
        except ProcessLookupError:
            return {"pid": num, "status": "exited", "alive": False, "startTicks": None, "accessDenied": False}
        except PermissionError:
            return {"pid": num, "status": "access_denied_alive", "alive": True, "startTicks": None, "accessDenied": True}
        except OSError:
            return {"pid": num, "status": "unknown", "alive": None, "startTicks": None, "accessDenied": False}

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel.WaitForSingleObject.restype = ctypes.c_uint32
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.GetProcessTimes.restype = ctypes.c_int
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]

    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, num)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_ACCESS_DENIED:
            # Try limited query without SYNCHRONIZE before concluding access_denied_alive
            h_lim = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, num)
            if not h_lim:
                e2 = ctypes.get_last_error()
                if e2 == ERROR_INVALID_PARAMETER:
                    return {"pid": num, "status": "exited", "alive": False, "startTicks": None, "accessDenied": False}
                return {"pid": num, "status": "access_denied_alive", "alive": True, "startTicks": None, "accessDenied": True}
            try:
                times = (ctypes.c_uint64 * 4)()
                ok_t = kernel.GetProcessTimes(
                    h_lim, ctypes.byref(times), ctypes.byref(times, 8),
                    ctypes.byref(times, 16), ctypes.byref(times, 24),
                )
                exit_ticks = int(times[1]) if ok_t else 0
                if ok_t and exit_ticks > 0:
                    return {"pid": num, "status": "exited", "alive": False, "startTicks": int(times[0]), "accessDenied": False}
                return {
                    "pid": num,
                    "status": "access_denied_alive",
                    "alive": True,
                    "startTicks": int(times[0]) if ok_t else None,
                    "accessDenied": True,
                }
            finally:
                kernel.CloseHandle(h_lim)
        if err == ERROR_INVALID_PARAMETER:
            return {"pid": num, "status": "exited", "alive": False, "startTicks": None, "accessDenied": False}
        return {"pid": num, "status": "unknown", "alive": None, "startTicks": None, "accessDenied": False}

    try:
        wait_rc = kernel.WaitForSingleObject(handle, 0)
        times = (ctypes.c_uint64 * 4)()
        ok_t = kernel.GetProcessTimes(
            handle, ctypes.byref(times), ctypes.byref(times, 8),
            ctypes.byref(times, 16), ctypes.byref(times, 24),
        )
        start_ticks = int(times[0]) if ok_t and int(times[0]) > 0 else None
        if wait_rc == WAIT_OBJECT_0:
            return {"pid": num, "status": "exited", "alive": False, "startTicks": start_ticks, "accessDenied": False}
        if wait_rc != WAIT_TIMEOUT:
            return {"pid": num, "status": "unknown", "alive": None, "startTicks": start_ticks, "accessDenied": False}
        return {"pid": num, "status": "alive", "alive": True, "startTicks": start_ticks, "accessDenied": False}
    finally:
        kernel.CloseHandle(handle)


def verify_process_identity(
    pid: Any,
    *,
    expected_start_ticks: int | None = None,
    expected_create_time_sec: float | None = None,
    expected_host_hash: str | None = None,
    probe_fn: Any = None,
) -> dict[str, Any]:
    """Verify (host, PID, creation time) to detect PID reuse and zombie handles."""
    if expected_host_hash:
        local_hash = current_host_hash()
        if str(expected_host_hash).strip().lower() != local_hash:
            return {
                "status": "remote_host",
                "sameInstance": None,
                "alive": None,
                "reused": False,
                "reason": "host_hash_mismatch",
            }
    probe = (probe_fn or probe_win32_pid)(pid)
    st = probe["status"]
    obs_ticks = probe.get("startTicks")
    if st == "exited":
        return {"status": "exited", "sameInstance": False, "alive": False, "reused": False, "probe": probe}
    if st == "access_denied_alive":
        if expected_start_ticks and obs_ticks and int(expected_start_ticks) != int(obs_ticks):
            return {"status": "pid_reused", "sameInstance": False, "alive": False, "reused": True, "probe": probe}
        return {"status": "access_denied_alive", "sameInstance": None, "alive": True, "reused": False, "probe": probe}
    if st != "alive":
        return {"status": "unknown", "sameInstance": None, "alive": None, "reused": False, "probe": probe}

    if expected_start_ticks is not None and obs_ticks is not None:
        if int(expected_start_ticks) != int(obs_ticks):
            return {"status": "pid_reused", "sameInstance": False, "alive": False, "reused": True, "probe": probe}
        return {"status": "alive_verified", "sameInstance": True, "alive": True, "reused": False, "probe": probe}

    if expected_create_time_sec is not None and obs_ticks is not None:
        exp_ticks = epoch_sec_to_filetime_ticks(expected_create_time_sec)
        if exp_ticks is not None and abs(int(obs_ticks) - exp_ticks) > START_TICKS_TOLERANCE:
            return {"status": "pid_reused", "sameInstance": False, "alive": False, "reused": True, "probe": probe}
        return {"status": "alive_verified", "sameInstance": True, "alive": True, "reused": False, "probe": probe}

    if expected_start_ticks is not None or expected_create_time_sec is not None:
        return {"status": "alive_unverified_start", "sameInstance": None, "alive": True, "reused": False, "probe": probe}
    return {"status": "alive_unbound_start", "sameInstance": None, "alive": True, "reused": False, "probe": probe}


def check_parent_child_edge(
    parent_create_sec: float | None,
    child_create_sec: float | None,
    *,
    parent_ticks: int | None = None,
    child_ticks: int | None = None,
) -> str:
    """Validate parent->child edge: returns 'valid', 'recycled_ppid', or 'unknown'."""
    if parent_ticks is not None and child_ticks is not None:
        if int(parent_ticks) <= int(child_ticks) + 5_000_000:
            return "valid"
        return "recycled_ppid"
    if parent_create_sec is None or child_create_sec is None:
        return "unknown"
    try:
        p_t = float(parent_create_sec)
        c_t = float(child_create_sec)
    except (TypeError, ValueError):
        return "unknown"
    if p_t <= 0 or c_t <= 0:
        return "unknown"
    return "valid" if p_t <= c_t + PARENT_SKEW_TOLERANCE_SEC else "recycled_ppid"


def make_instance_uid(pid: int, start_ticks: int | None = None, create_time_sec: float | None = None) -> str:
    """Build sub-second collision-free process instance UID."""
    ticks = start_ticks if start_ticks is not None else epoch_sec_to_filetime_ticks(create_time_sec)
    if ticks is not None:
        return f"{int(pid)}:{int(ticks)}"
    return f"{int(pid)}:unverified"
