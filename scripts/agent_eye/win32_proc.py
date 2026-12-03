#!/usr/bin/env python3
"""Win32 process identity, liveness, PID-reuse detection, and redacted cmdline helpers."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
import sys
from typing import Any, Callable

try:
    import psutil  # type: ignore
except Exception:  # optional dependency only
    psutil = None  # type: ignore

try:
    from scripts.agent_eye.contracts import (
        PROCESS_STATUS_ACCESS_DENIED_ALIVE,
        PROCESS_STATUS_ALIVE,
        PROCESS_STATUS_EXITED,
        PROCESS_STATUS_UNKNOWN,
        VERIFY_STATUS_ALIVE_UNBOUND,
        VERIFY_STATUS_ALIVE_VERIFIED,
        VERIFY_STATUS_PID_REUSED,
        ProcessInstanceKey,
        epoch_sec_to_epoch_ms,
        filetime_ticks_to_epoch_ms,
        redact_cmdline,
    )
except ImportError:  # direct script execution: python -B scripts/agent_eye/win32_proc.py
    from contracts import (  # type: ignore
        PROCESS_STATUS_ACCESS_DENIED_ALIVE,
        PROCESS_STATUS_ALIVE,
        PROCESS_STATUS_EXITED,
        PROCESS_STATUS_UNKNOWN,
        VERIFY_STATUS_ALIVE_UNBOUND,
        VERIFY_STATUS_ALIVE_VERIFIED,
        VERIFY_STATUS_PID_REUSED,
        ProcessInstanceKey,
        epoch_sec_to_epoch_ms,
        filetime_ticks_to_epoch_ms,
        redact_cmdline,
    )

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
PROCESS_COMMAND_LINE_INFORMATION = 60


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


def _configure_kernel32() -> Any:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    filetime_ptr = ctypes.POINTER(FILETIME)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p, filetime_ptr, filetime_ptr, filetime_ptr, filetime_ptr]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel


def _base_probe(pid: int, status: str, alive: bool | None) -> dict[str, Any]:
    return {
        "pid": pid,
        "status": status,
        "alive": alive,
        "create_time_ms": None,
        "createTimeMs": None,
        "start_ticks": None,
        "startTicks": None,
        "accessDenied": False,
        "access_denied": False,
    }


def _with_create_time(probe: dict[str, Any], start_ticks: int | None) -> dict[str, Any]:
    create_time_ms = filetime_ticks_to_epoch_ms(start_ticks)
    probe["start_ticks"] = start_ticks
    probe["startTicks"] = start_ticks
    probe["create_time_ms"] = create_time_ms
    probe["createTimeMs"] = create_time_ms
    return probe


def _filetime_int(value: FILETIME) -> int:
    return (int(value.dwHighDateTime) << 32) | int(value.dwLowDateTime)


def _read_process_times(kernel: Any, handle: int) -> tuple[int, int] | None:
    creation = FILETIME()
    exit_time = FILETIME()
    kernel_time = FILETIME()
    user_time = FILETIME()
    ok = kernel.GetProcessTimes(
        handle,
        ctypes.byref(creation),
        ctypes.byref(exit_time),
        ctypes.byref(kernel_time),
        ctypes.byref(user_time),
    )
    if not ok:
        return None
    return _filetime_int(creation), _filetime_int(exit_time)


def _access_denied_fallback(kernel: Any, pid: int) -> dict[str, Any]:
    probe = _base_probe(pid, PROCESS_STATUS_ACCESS_DENIED_ALIVE, True)
    probe["accessDenied"] = True
    probe["access_denied"] = True
    limited = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not limited:
        err = ctypes.get_last_error()
        if err == ERROR_INVALID_PARAMETER:
            return _base_probe(pid, PROCESS_STATUS_EXITED, False)
        probe["winError"] = err
        return probe
    try:
        times = _read_process_times(kernel, limited)
    finally:
        kernel.CloseHandle(limited)
    if times is None:
        return probe
    start_ticks, exit_ticks = times
    probe = _with_create_time(probe, start_ticks if start_ticks > 0 else None)
    if exit_ticks > 0:
        exited = _base_probe(pid, PROCESS_STATUS_EXITED, False)
        return _with_create_time(exited, start_ticks if start_ticks > 0 else None)
    return probe


def _probe_windows(pid: int) -> dict[str, Any]:
    kernel = _configure_kernel32()
    access = PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    handle = kernel.OpenProcess(access, False, pid)
    if not handle:
        err = ctypes.get_last_error()
        if err == ERROR_INVALID_PARAMETER:
            return _base_probe(pid, PROCESS_STATUS_EXITED, False)
        if err == ERROR_ACCESS_DENIED:
            return _access_denied_fallback(kernel, pid)
        probe = _base_probe(pid, PROCESS_STATUS_UNKNOWN, None)
        probe["winError"] = err
        return probe
    try:
        wait_rc = int(kernel.WaitForSingleObject(handle, 0))
        times = _read_process_times(kernel, handle)
        start_ticks = times[0] if times and times[0] > 0 else None
        if wait_rc == WAIT_TIMEOUT:
            probe = _base_probe(pid, PROCESS_STATUS_ALIVE, True)
        elif wait_rc == WAIT_OBJECT_0:
            probe = _base_probe(pid, PROCESS_STATUS_EXITED, False)
        else:
            probe = _base_probe(pid, PROCESS_STATUS_UNKNOWN, None)
            probe["waitResult"] = wait_rc
        return _with_create_time(probe, start_ticks)
    finally:
        kernel.CloseHandle(handle)


def _probe_non_windows(pid: int) -> dict[str, Any]:
    create_time_ms = None
    if psutil is not None:
        try:
            create_time_ms = epoch_sec_to_epoch_ms(psutil.Process(pid).create_time())
        except Exception:
            create_time_ms = None
    try:
        os.kill(pid, 0)
        probe = _base_probe(pid, PROCESS_STATUS_ALIVE, True)
    except ProcessLookupError:
        probe = _base_probe(pid, PROCESS_STATUS_EXITED, False)
    except PermissionError:
        probe = _base_probe(pid, PROCESS_STATUS_ACCESS_DENIED_ALIVE, True)
        probe["accessDenied"] = True
        probe["access_denied"] = True
    except OSError:
        probe = _base_probe(pid, PROCESS_STATUS_UNKNOWN, None)
    probe["create_time_ms"] = create_time_ms
    probe["createTimeMs"] = create_time_ms
    return probe


def probe_process(pid: Any) -> dict[str, Any]:
    """Probe liveness with GetProcessTimes plus WaitForSingleObject on Windows."""
    try:
        num = int(pid)
    except (TypeError, ValueError):
        return _base_probe(0, PROCESS_STATUS_UNKNOWN, None)
    if num <= 0:
        return _base_probe(num, PROCESS_STATUS_UNKNOWN, None)
    if os.name == "nt":
        return _probe_windows(num)
    return _probe_non_windows(num)


probe_win32_pid = probe_process


def get_process_key(pid: Any) -> ProcessInstanceKey | None:
    """Return the exact ProcessInstanceKey when creation time is observable."""
    try:
        return ProcessInstanceKey.from_mapping(probe_process(pid))
    except (TypeError, ValueError, KeyError):
        return None


get_process_instance_key = get_process_key


def _observed_key(pid: int, probe: dict[str, Any]) -> ProcessInstanceKey | None:
    try:
        row = dict(probe)
        row["pid"] = pid
        return ProcessInstanceKey.from_mapping(row)
    except (TypeError, ValueError, KeyError):
        return None


def _identity_result(
    status: str,
    probe: dict[str, Any],
    *,
    same_instance: bool | None,
    alive: bool | None,
    reused: bool,
    observed_key: ProcessInstanceKey | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": status,
        "same_instance": same_instance,
        "sameInstance": same_instance,
        "alive": alive,
        "reused": reused,
        "probe": probe,
    }
    if observed_key is not None:
        result["key"] = observed_key
        result["create_time_ms"] = observed_key.create_time_ms
        result["createTimeMs"] = observed_key.create_time_ms
    return result


def verify_process_identity(
    pid_or_key: Any,
    *,
    expected_key: ProcessInstanceKey | None = None,
    expected_create_time_ms: int | None = None,
    expected_create_time_sec: float | int | None = None,
    tolerance_ms: int = 0,
    probe_fn: Callable[[int], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify that a live PID is still the same process instance, detecting PID reuse."""
    if isinstance(pid_or_key, ProcessInstanceKey):
        pid = pid_or_key.pid
        if expected_key is None:
            expected_key = pid_or_key
    else:
        try:
            pid = int(pid_or_key)
        except (TypeError, ValueError):
            pid = 0
    if expected_key is None and expected_create_time_ms is not None:
        expected_key = ProcessInstanceKey(pid, int(expected_create_time_ms))
    if expected_key is None and expected_create_time_sec is not None:
        sec_ms = epoch_sec_to_epoch_ms(expected_create_time_sec)
        if sec_ms is not None:
            expected_key = ProcessInstanceKey(pid, sec_ms)
    probe = (probe_fn or probe_process)(pid)
    status = str(probe.get("status") or PROCESS_STATUS_UNKNOWN)
    observed = _observed_key(pid, probe)
    if status == PROCESS_STATUS_EXITED:
        return _identity_result(PROCESS_STATUS_EXITED, probe, same_instance=False, alive=False, reused=False, observed_key=observed)
    if status == PROCESS_STATUS_ACCESS_DENIED_ALIVE:
        if expected_key is not None and observed is not None and not expected_key.matches(observed, tolerance_ms=tolerance_ms):
            return _identity_result(VERIFY_STATUS_PID_REUSED, probe, same_instance=False, alive=False, reused=True, observed_key=observed)
        return _identity_result(PROCESS_STATUS_ACCESS_DENIED_ALIVE, probe, same_instance=None, alive=True, reused=False, observed_key=observed)
    if status != PROCESS_STATUS_ALIVE:
        return _identity_result(PROCESS_STATUS_UNKNOWN, probe, same_instance=None, alive=None, reused=False, observed_key=observed)
    if expected_key is not None and observed is not None:
        if not expected_key.matches(observed, tolerance_ms=tolerance_ms):
            return _identity_result(VERIFY_STATUS_PID_REUSED, probe, same_instance=False, alive=False, reused=True, observed_key=observed)
        return _identity_result(VERIFY_STATUS_ALIVE_VERIFIED, probe, same_instance=True, alive=True, reused=False, observed_key=observed)
    if expected_key is not None:
        return _identity_result("alive_unverified_start", probe, same_instance=None, alive=True, reused=False, observed_key=observed)
    return _identity_result(VERIFY_STATUS_ALIVE_UNBOUND, probe, same_instance=None, alive=True, reused=False, observed_key=observed)


def is_pid_reused(key: ProcessInstanceKey, *, probe_fn: Callable[[int], dict[str, Any]] | None = None) -> bool:
    """Return True only when the current PID holder has a different creation identity."""
    return verify_process_identity(key, probe_fn=probe_fn).get("status") == VERIFY_STATUS_PID_REUSED


def _query_cmdline_nt(handle: int) -> str:
    ntdll = ctypes.WinDLL("ntdll")
    ret_len = wintypes.ULONG(0)
    ntdll.NtQueryInformationProcess(
        ctypes.c_void_p(handle), PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(ret_len)
    )
    size = int(ret_len.value)
    if size <= 0 or size > 262144:
        return ""
    buf = ctypes.create_string_buffer(size)
    status = ntdll.NtQueryInformationProcess(
        ctypes.c_void_p(handle), PROCESS_COMMAND_LINE_INFORMATION, buf, size, ctypes.byref(ret_len)
    )
    if status != 0:
        return ""
    ustr = UNICODE_STRING.from_buffer_copy(buf)
    if not ustr.Buffer or ustr.Length == 0:
        return ""
    return ctypes.wstring_at(ustr.Buffer, ustr.Length // 2)


def _cmdline_via_ctypes(pid: int) -> str:
    if os.name != "nt":
        return ""
    kernel = _configure_kernel32()
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        return _query_cmdline_nt(handle)
    except Exception:
        return ""
    finally:
        kernel.CloseHandle(handle)


def _cmdline_via_psutil(pid: int) -> Any:
    if psutil is None:
        return None
    try:
        return psutil.Process(pid).cmdline()
    except Exception:
        return None


def get_process_cmdline(pid: Any, *, max_len: int = 240) -> str:
    """Return a best-effort redacted command line; empty means unobserved or denied."""
    try:
        num = int(pid)
    except (TypeError, ValueError):
        return ""
    if num <= 0:
        return ""
    raw = _cmdline_via_psutil(num)
    if not raw:
        raw = _cmdline_via_ctypes(num)
    return redact_cmdline(raw, max_len=max_len)


def process_snapshot(pid: Any, *, include_cmdline: bool = False) -> dict[str, Any]:
    """Return probe data plus normalized ProcessInstanceKey fields and optional redacted cmdline."""
    probe = probe_process(pid)
    key = get_process_key(pid)
    snapshot = dict(probe)
    snapshot["key"] = str(key) if key is not None else None
    snapshot["sameInstanceKey"] = key.as_dict() if key is not None else None
    if include_cmdline:
        snapshot["cmdline"] = get_process_cmdline(pid)
    return snapshot


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _self_test_contracts() -> None:
    key = ProcessInstanceKey.from_epoch_sec(4321, 1700000000.123)
    _check(key.create_time_ms == 1700000000123, "epoch seconds conversion mismatch")
    _check(ProcessInstanceKey.parse(str(key)) == key, "parse/string roundtrip mismatch")
    row_key = ProcessInstanceKey.from_mapping({"pid": 4321, "createTimeMs": key.create_time_ms})
    _check(row_key == key, "mapping conversion mismatch")
    api_value = "abcdef" + "123456"
    token_value = "tok" + "123"
    url_password = "pa" + "ss"
    credentialed_url = "https" + "://" + "user" + ":" + url_password + "@" + "example.invalid"
    secret = " ".join(("curl", "--api-key", api_value, "--token=" + token_value, credentialed_url))
    redacted = redact_cmdline(secret)
    _check(api_value not in redacted and token_value not in redacted, "secret token survived redaction")
    _check(url_password + "@example" not in redacted and "***" in redacted, "URL credential or mask missing")


def _self_test_mocked_identity() -> None:
    key = ProcessInstanceKey(12345, 100000)
    reused_probe = lambda _pid: {"pid": 12345, "status": "alive", "alive": True, "create_time_ms": 100001}
    reused = verify_process_identity(key, probe_fn=reused_probe)
    _check(reused["status"] == VERIFY_STATUS_PID_REUSED and reused["reused"] is True, "PID reuse not detected")
    denied_probe = lambda _pid: {"pid": 12345, "status": "access_denied_alive", "alive": True}
    denied = verify_process_identity(key, probe_fn=denied_probe)
    _check(denied["status"] == PROCESS_STATUS_ACCESS_DENIED_ALIVE and denied["alive"] is True, "AccessDenied was not protected as alive")
    _check(denied["reused"] is False, "AccessDenied without times must not imply reuse")
    exited_probe = lambda _pid: {"pid": 12345, "status": "exited", "alive": False}
    exited = verify_process_identity(key, probe_fn=exited_probe)
    _check(exited["status"] == PROCESS_STATUS_EXITED and exited["alive"] is False, "exited state mismatch")


def _self_test_live_processes() -> None:
    own_probe = probe_process(os.getpid())
    _check(own_probe["status"] == PROCESS_STATUS_ALIVE and own_probe["alive"] is True, "current process not alive")
    _check(own_probe.get("create_time_ms") is not None, "current process creation time missing")
    own_key = ProcessInstanceKey.from_mapping(own_probe)
    verified = verify_process_identity(own_key)
    _check(verified["status"] == VERIFY_STATUS_ALIVE_VERIFIED, "current process identity not verified")
    child = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(30)"])
    try:
        child_probe = probe_process(child.pid)
        _check(child_probe["status"] == PROCESS_STATUS_ALIVE, "child process not alive")
        child_key = ProcessInstanceKey.from_mapping(child_probe)
        child_verified = verify_process_identity(child_key)
        _check(child_verified["status"] == VERIFY_STATUS_ALIVE_VERIFIED, "child identity not verified")
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
    dead_probe = probe_process(child.pid)
    _check(dead_probe["status"] == PROCESS_STATUS_EXITED and dead_probe["alive"] is False, "terminated child not reported exited")


def _self_test() -> None:
    _self_test_contracts()
    _self_test_mocked_identity()
    _self_test_live_processes()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" not in args:
        print("usage: python -B scripts/agent_eye/win32_proc.py --self-test")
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
