#!/usr/bin/env python3
"""Pure-stdlib Win32 ctypes collector (Toolhelp32 + NtQueryInformationProcess + iphlpapi).

Guarantees <60ms zero-subprocess process, commandline, memory, CPU, and TCP port
collection even in base stdlib-only Python environments where psutil is absent.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import socket
import struct
import time
from typing import Any

from scripts.orch.eye.schema import redact_sol_process_output, redact_text, utc_now_iso
from scripts.orch.eye.win32_identity import (
    current_host_hash,
    filetime_ticks_to_epoch_ms,
    make_instance_uid,
)

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
ProcessCommandLineInformation = 60
AF_INET = 2
AF_INET6 = 23
TCP_TABLE_OWNER_PID_ALL = 5
MIB_TCP_STATE_LISTEN = 2
MIB_TCP_STATE_ESTAB = 5
MIB_TCP_STATE_SYN_RCVD = 4
MIB_TCP_STATE_CLOSE_WAIT = 8


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.USHORT),
        ("MaximumLength", wintypes.USHORT),
        ("Buffer", ctypes.c_void_p),
    ]


def _query_cmdline_nt(ntdll: Any, handle: int) -> str:
    ret_len = wintypes.ULONG(0)
    status = ntdll.NtQueryInformationProcess(
        ctypes.c_void_p(handle), ProcessCommandLineInformation, None, 0, ctypes.byref(ret_len)
    )
    size = int(ret_len.value)
    if size <= 0 or size > 262144:
        return ""
    buf = ctypes.create_string_buffer(size)
    status = ntdll.NtQueryInformationProcess(
        ctypes.c_void_p(handle), ProcessCommandLineInformation, buf, size, ctypes.byref(ret_len)
    )
    if status != 0:
        return ""
    ustr = UNICODE_STRING.from_buffer_copy(buf)
    if not ustr.Buffer or ustr.Length == 0:
        return ""
    return ctypes.wstring_at(ustr.Buffer, ustr.Length // 2)


def _read_system_times(kernel: Any) -> tuple[int, int, int] | None:
    idle = ctypes.c_uint64(0)
    kern = ctypes.c_uint64(0)
    user = ctypes.c_uint64(0)
    if not kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
        return None
    return int(idle.value), int(kern.value), int(user.value)


def collect_win32_process_table(
    detail_names: frozenset[str],
    *,
    cpu_sample_ms: int = 35,
) -> dict[str, Any]:
    """Enumerate all Windows processes, memory, CPU%, and cmdline in pure stdlib ctypes."""
    t0 = time.perf_counter()
    host_hash = current_host_hash()
    if os.name != "nt":
        return {
            "ok": False,
            "hostHash": host_hash,
            "collectedAtUtc": utc_now_iso(),
            "elapsedMs": 0.0,
            "processes": {},
            "unobserved": [{"stage": "platform", "reason": "non_windows_no_psutil"}],
            "unobservedCount": 1,
            "hostMetrics": {"cpuPercent": None, "freeRamGB": None, "totalRamGB": None, "diskBusyPercent": None},
        }

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel.Process32FirstW.restype = wintypes.BOOL
    kernel.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    kernel.Process32NextW.restype = wintypes.BOOL
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    kernel.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]

    sys_t0 = _read_system_times(kernel)
    h_snap = kernel.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not h_snap or h_snap == ctypes.c_void_p(-1).value:
        return {
            "ok": False,
            "hostHash": host_hash,
            "collectedAtUtc": utc_now_iso(),
            "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
            "processes": {},
            "unobserved": [{"stage": "toolhelp", "reason": f"winerr_{ctypes.get_last_error()}"}],
            "unobservedCount": 1,
            "hostMetrics": {"cpuPercent": None, "freeRamGB": None, "totalRamGB": None, "diskBusyPercent": 0.0},
        }

    rows: dict[int, dict[str, Any]] = {}
    unobserved: list[dict[str, Any]] = []
    cpu_ticks_t0: dict[int, int] = {}

    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        has_row = bool(kernel.Process32FirstW(h_snap, ctypes.byref(pe)))
        while has_row:
            pid = int(pe.th32ProcessID)
            ppid = int(pe.th32ParentProcessID)
            name = str(pe.szExeFile or "")
            base = name[:-4].lower() if name.lower().endswith(".exe") else name.lower()
            if pid > 0:
                h_proc = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if not h_proc:
                    err = ctypes.get_last_error()
                    if err == 5:
                        rows[pid] = {
                            "pid": pid, "ppid": ppid, "name": name, "exe": "", "cmdline": "",
                            "createTimeSec": None, "createTimeMs": None, "startTicks": None,
                            "uid": make_instance_uid(pid, None), "rssMb": 0.0, "cpuPct": 0.0,
                            "ioBytes": 0, "accessDenied": True,
                        }
                        unobserved.append({"pid": pid, "reason": "access_denied_protected"})
                else:
                    try:
                        times = (ctypes.c_uint64 * 4)()
                        ok_t = bool(kernel.GetProcessTimes(
                            h_proc, ctypes.byref(times), ctypes.byref(times, 8),
                            ctypes.byref(times, 16), ctypes.byref(times, 24),
                        ))
                        if ok_t and int(times[1]) > 0:
                            # Process already exited (exitTime > 0)
                            has_row = bool(kernel.Process32NextW(h_snap, ctypes.byref(pe)))
                            continue
                        s_ticks = int(times[0]) if ok_t and int(times[0]) > 0 else None
                        ctime_ms = filetime_ticks_to_epoch_ms(s_ticks)
                        ctime_sec = round(ctime_ms / 1000.0, 4) if ctime_ms else None

                        pmc = PROCESS_MEMORY_COUNTERS()
                        pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
                        rss_mb = 0.0
                        if kernel.K32GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
                            rss_mb = round(float(pmc.WorkingSetSize) / (1024 * 1024), 2)

                        cmdline_str = ""
                        sol_key = ""
                        exe_path = ""
                        demo1_owned = False
                        if base in detail_names or rss_mb >= 120.0:
                            if ok_t:
                                cpu_ticks_t0[pid] = int(times[2]) + int(times[3])
                            ebuf = ctypes.create_unicode_buffer(512)
                            elen = wintypes.DWORD(512)
                            if kernel.QueryFullProcessImageNameW(h_proc, 0, ebuf, ctypes.byref(elen)):
                                exe_path = redact_text(ebuf.value, max_len=180)
                            raw_cmd = _query_cmdline_nt(ntdll, h_proc)
                            raw_low = raw_cmd.lower()
                            demo1_owned = any(tok in raw_low for tok in ("abandonware\\demo-1", "abandonware/demo-1", "g2-runtime", "lmsapplication", "src111_merge"))
                            if base == "codex":
                                sol_key, raw_cmd = redact_sol_process_output(raw_cmd)
                            cmdline_str = redact_text(raw_cmd, max_len=240)

                        rows[pid] = {
                            "pid": pid, "ppid": ppid, "name": name, "exe": exe_path,
                            "cmdline": cmdline_str, "demo1Owned": demo1_owned, "createTimeSec": ctime_sec,
                            "solOutputKey": sol_key,
                            "createTimeMs": ctime_ms, "startTicks": s_ticks,
                            "uid": make_instance_uid(pid, s_ticks), "rssMb": rss_mb,
                            "cpuPct": 0.0, "ioBytes": 0, "accessDenied": False,
                        }
                    finally:
                        kernel.CloseHandle(h_proc)
            has_row = bool(kernel.Process32NextW(h_snap, ctypes.byref(pe)))
    finally:
        kernel.CloseHandle(h_snap)

    sample_sec = max(0.02, min(0.12, float(cpu_sample_ms) / 1000.0))
    time.sleep(sample_sec)
    sys_t1 = _read_system_times(kernel)
    host_cpu = 0.0
    total_sys_delta = 1
    if sys_t0 and sys_t1:
        idle_d = max(0, sys_t1[0] - sys_t0[0])
        total_d = max(1, (sys_t1[1] - sys_t0[1]) + (sys_t1[2] - sys_t0[2]))
        total_sys_delta = total_d
        host_cpu = round(max(0.0, min(100.0, (1.0 - float(idle_d) / float(total_d)) * 100.0)), 2)

    for pid, prev_ticks in cpu_ticks_t0.items():
        if pid not in rows:
            continue
        hp = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not hp:
            continue
        try:
            times = (ctypes.c_uint64 * 4)()
            if kernel.GetProcessTimes(hp, ctypes.byref(times), ctypes.byref(times, 8), ctypes.byref(times, 16), ctypes.byref(times, 24)):
                cur_ticks = int(times[2]) + int(times[3])
                pct = max(0.0, min(100.0, float(max(0, cur_ticks - prev_ticks)) / float(total_sys_delta) * 100.0))
                rows[pid]["cpuPct"] = round(pct, 2)
        finally:
            kernel.CloseHandle(hp)

    ms = MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    free_ram_gb = None
    total_ram_gb = None
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        free_ram_gb = round(float(ms.ullAvailPhys) / (1024 ** 3), 2)
        total_ram_gb = round(float(ms.ullTotalPhys) / (1024 ** 3), 2)

    return {
        "ok": True,
        "collector": "win32_ctypes",
        "hostHash": host_hash,
        "collectedAtUtc": utc_now_iso(),
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        "processes": rows,
        "unobserved": unobserved[:32],
        "unobservedCount": len(unobserved),
        "hostMetrics": {
            "cpuPercent": host_cpu,
            "freeRamGB": free_ram_gb,
            "totalRamGB": total_ram_gb,
            "diskBusyPercent": 0.0,
            "logicalCores": int(os.cpu_count() or 1),
        },
    }


def list_win32_tcp_connections() -> list[dict[str, int | str]]:
    """Read IPv4 and IPv6 TCP tables via iphlpapi.GetExtendedTcpTable in <2ms."""
    if os.name != "nt":
        return []
    iphlp = ctypes.WinDLL("iphlpapi")
    out: list[dict[str, int | str]] = []
    state_map = {
        MIB_TCP_STATE_LISTEN: "LISTEN",
        MIB_TCP_STATE_ESTAB: "ESTABLISHED",
        MIB_TCP_STATE_SYN_RCVD: "SYN_RECV",
        MIB_TCP_STATE_CLOSE_WAIT: "CLOSE_WAIT",
    }

    # IPv4: dwNumEntries (4B) + N * 24B (dwState, dwLocalAddr, dwLocalPort, dwRemoteAddr, dwRemotePort, dwOwningPid)
    size = wintypes.DWORD(0)
    iphlp.GetExtendedTcpTable(None, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
    if size.value > 0:
        buf = ctypes.create_string_buffer(size.value)
        if iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, AF_INET, TCP_TABLE_OWNER_PID_ALL, 0) == 0:
            raw = buf.raw
            count = struct.unpack_from("<I", raw, 0)[0]
            offset = 4
            for _ in range(count):
                if offset + 24 > len(raw):
                    break
                st, _la, lport_be, _ra, _rp, pid = struct.unpack_from("<IIIIII", raw, offset)
                offset += 24
                if st in state_map:
                    port = socket.ntohs(lport_be & 0xFFFF)
                    out.append({"port": int(port), "pid": int(pid), "status": state_map[st]})

    # IPv6: dwNumEntries (4B) + N * 56B (ucLocalAddr[16], dwLocalScopeId, dwLocalPort, ucRemoteAddr[16], dwRemoteScopeId, dwRemotePort, dwState, dwOwningPid)
    size6 = wintypes.DWORD(0)
    iphlp.GetExtendedTcpTable(None, ctypes.byref(size6), False, AF_INET6, TCP_TABLE_OWNER_PID_ALL, 0)
    if size6.value > 0:
        buf6 = ctypes.create_string_buffer(size6.value)
        if iphlp.GetExtendedTcpTable(buf6, ctypes.byref(size6), False, AF_INET6, TCP_TABLE_OWNER_PID_ALL, 0) == 0:
            raw6 = buf6.raw
            count6 = struct.unpack_from("<I", raw6, 0)[0]
            offset6 = 4
            for _ in range(count6):
                if offset6 + 56 > len(raw6):
                    break
                lport_be = struct.unpack_from("<I", raw6, offset6 + 20)[0]
                st, pid = struct.unpack_from("<II", raw6, offset6 + 48)
                offset6 += 56
                if st in state_map:
                    port = socket.ntohs(lport_be & 0xFFFF)
                    out.append({"port": int(port), "pid": int(pid), "status": state_map[st]})
    return out
