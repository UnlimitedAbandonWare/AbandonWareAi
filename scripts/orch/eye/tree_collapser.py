#!/usr/bin/env python3
"""Selective process-tree reconstruction, logical agent collapsing, and load attribution."""
from __future__ import annotations

from pathlib import Path
import re
import time
from typing import Any

try:
    import psutil
except Exception:
    psutil = None

from scripts.orch.eye.schema import redact_argv, redact_sol_process_argv, redact_text, utc_now_iso
from scripts.orch.eye.win32_identity import (
    check_parent_child_edge,
    current_host_hash,
    epoch_sec_to_filetime_ticks,
    filetime_ticks_to_epoch_ms,
    make_instance_uid,
    probe_win32_pid,
)

AGENT_AND_SERVICE_NAMES: frozenset[str] = frozenset({
    "antigravity", "chatgpt", "grok bot", "grokbot", "codex", "devin",
    "java", "javaw", "caddy", "ollama", "ollama_llama_server",
    "python", "pythonw", "py", "node", "pwsh", "powershell", "cmd",
    "language_server", "language_server_windows_x64", "gradle",
})

OS_BACKGROUND_NAMES: frozenset[str] = frozenset({
    "system idle process", "system", "registry", "memcompression",
    "msmpeng", "searchindexer", "dwm", "svchost", "explorer",
    "msedge", "chrome", "audiodg", "csrss", "lsass",
})

_RUN_ID_RE = re.compile(
    r"\b(\d{8}-\d{6}-[a-z0-9_-]{2,48}|brief-[0-9a-f]{24}|dispatch-\d{8}-\d{6}_\S+)\b",
    re.I,
)


def _norm_exe(name: Any) -> str:
    s = str(name or "").strip().lower()
    return s[:-4] if s.endswith(".exe") else s


def classify_root_kind(proc_row: dict[str, Any]) -> tuple[str, str]:
    """Classify a root process into (entityCategory, logicalKind) using exe + redacted cmdline."""
    base = _norm_exe(proc_row.get("name"))
    cmd = str(proc_row.get("cmdline") or "").lower()
    if base == "antigravity":
        return "agent_runtime", "antigravity-ide"
    if base == "chatgpt":
        return "agent_runtime", "chatgpt-desktop"
    if base in ("grok bot", "grokbot"):
        return "agent_runtime", "grok-bot"
    if base == "codex":
        if re.search(r"(?:^|\s)exec(?:\s|$)", cmd):
            return "agent_worker", "codex-exec-worker"
        return "agent_runtime", "codex-app-server"
    if base == "devin":
        if any(k in cmd for k in ("--headless", "-p ", "prompt", "runs\\", "devin_runner", "swe-2")):
            return "agent_worker", "devin-cli-wrapper"
        return "agent_runtime", "devin-desktop-or-daemon"
    if base in ("java", "javaw"):
        if proc_row.get("demo1Owned") or "lmsapplication" in cmd or "src111_merge" in cmd or "g2-runtime" in cmd or "18180" in cmd or "18190" in cmd:
            return "service_runtime", "demo1-spring-rag"
        if "gradle" in cmd:
            return "build_worker", "gradle-daemon"
        return "service_runtime", "java-foreign"
    if base == "caddy":
        return "service_runtime", "caddy-proxy"
    if base in ("ollama", "ollama_llama_server"):
        return "service_runtime", "ollama-runtime"
    if base in ("python", "pythonw", "py"):
        if "devin_sub.py" in cmd and "tick" in cmd:
            return "supervisor_daemon", "devin-sub-ticker"
        if "devin_fleet_orchestrate.py" in cmd and "advance" in cmd:
            return "supervisor_daemon", "fleet-progress-supervisor"
        if "agy_fleet_mcp.py" in cmd or "devin_sub_mcp.py" in cmd:
            return "mcp_server", "fleet-mcp-server"
        if "agy_codex_sol.py" in cmd:
            return "agent_worker", "sol-cli-bridge"
    if base in ("powershell", "pwsh"):
        if "devin_dispatch.ps1" in cmd:
            return "supervisor_daemon", "devin-dispatcher"
        if "codex_dispatch.ps1" in cmd:
            return "agent_worker", "codex-dispatcher"
    if base in OS_BACKGROUND_NAMES:
        return "os_background", base
    return "helper_or_shell", base or "unknown"


def _extract_run_hint(cmdline: str) -> str:
    m = _RUN_ID_RE.search(cmdline or "")
    return m.group(1) if m else ""


def collect_raw_process_table(*, include_cpu_sample_ms: int = 40) -> dict[str, Any]:
    """Collect selective process table via psutil.oneshot() with race/permission tracking."""
    t0 = time.perf_counter()
    host_hash = current_host_hash()
    rows: dict[int, dict[str, Any]] = {}
    unobserved: list[dict[str, Any]] = []
    if psutil is None:
        from scripts.orch.eye.win32_native_collect import collect_win32_process_table
        return collect_win32_process_table(AGENT_AND_SERVICE_NAMES, cpu_sample_ms=include_cpu_sample_ms)

    d0 = None
    try:
        d0 = psutil.disk_io_counters()
    except Exception:
        pass

    tracked_procs: list[Any] = []
    for proc in psutil.process_iter():
        try:
            with proc.oneshot():
                pid = int(proc.pid)
                if pid <= 0:
                    continue
                name = proc.name() or ""
                ppid = int(proc.ppid() or 0)
                ctime = proc.create_time()
                mem = proc.memory_info()
                rss_mb = round(float(mem.rss) / (1024 * 1024), 2) if mem else 0.0
                base = _norm_exe(name)
                need_detail = base in AGENT_AND_SERVICE_NAMES or rss_mb >= 120.0
                cmdline_str = ""
                sol_key = ""
                exe_path = ""
                io_bytes = 0
                demo1_owned = False
                if need_detail:
                    raw_cmd_join = ""
                    try:
                        raw_argv = proc.cmdline() or []
                        raw_cmd_join = " ".join(str(x) for x in raw_argv).lower()
                        if base == "codex":
                            sol_key, raw_argv = redact_sol_process_argv(raw_argv)
                        cmdline_str = redact_argv(raw_argv, max_len=240)
                    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
                        cmdline_str = ""
                    raw_cwd = ""
                    try:
                        raw_cwd = str(proc.cwd() or "").lower()
                    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
                        raw_cwd = ""
                    probe_blob = f"{raw_cmd_join} {raw_cwd}"
                    demo1_owned = any(tok in probe_blob for tok in ("abandonware\\demo-1", "abandonware/demo-1", "g2-runtime", "lmsapplication", "src111_merge"))
                    try:
                        exe_path = redact_text(proc.exe(), max_len=180)
                    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
                        exe_path = ""
                    try:
                        ioc = proc.io_counters()
                        io_bytes = int(getattr(ioc, "read_bytes", 0) + getattr(ioc, "write_bytes", 0))
                    except (psutil.AccessDenied, psutil.NoSuchProcess, OSError, AttributeError):
                        io_bytes = 0
                    proc.cpu_percent(None)
                    tracked_procs.append(proc)
                ticks = epoch_sec_to_filetime_ticks(ctime)
                rows[pid] = {
                    "pid": pid,
                    "ppid": ppid,
                    "name": name,
                    "exe": exe_path,
                    "cmdline": cmdline_str,
                    "solOutputKey": sol_key,
                    "demo1Owned": demo1_owned,
                    "createTimeSec": round(float(ctime), 4) if ctime else None,
                    "createTimeMs": filetime_ticks_to_epoch_ms(ticks),
                    "startTicks": ticks,
                    "uid": make_instance_uid(pid, ticks, ctime),
                    "rssMb": rss_mb,
                    "cpuPct": 0.0,
                    "ioBytes": io_bytes,
                    "accessDenied": False,
                }
        except psutil.NoSuchProcess:
            unobserved.append({"pid": getattr(proc, "pid", 0), "reason": "exited_during_scan"})
        except psutil.AccessDenied:
            pid_ad = int(getattr(proc, "pid", 0) or 0)
            if pid_ad > 0:
                w_probe = probe_win32_pid(pid_ad)
                rows[pid_ad] = {
                    "pid": pid_ad,
                    "ppid": 0,
                    "name": "ACCESS_DENIED_PROTECTED",
                    "exe": "",
                    "cmdline": "",
                    "createTimeSec": None,
                    "createTimeMs": filetime_ticks_to_epoch_ms(w_probe.get("startTicks")),
                    "startTicks": w_probe.get("startTicks"),
                    "uid": make_instance_uid(pid_ad, w_probe.get("startTicks")),
                    "rssMb": 0.0,
                    "cpuPct": 0.0,
                    "ioBytes": 0,
                    "accessDenied": True,
                }
            unobserved.append({"pid": pid_ad, "reason": "access_denied_protected"})
        except Exception as exc:
            unobserved.append({"pid": getattr(proc, "pid", 0), "reason": f"scan_error:{type(exc).__name__}"})

    sample_sec = max(0.0, min(0.15, float(include_cpu_sample_ms) / 1000.0))
    host_cpu = float(psutil.cpu_percent(interval=sample_sec if sample_sec > 0 else None))
    ncpu = max(1, int(psutil.cpu_count() or 1))
    for proc in tracked_procs:
        try:
            raw_cpu = float(proc.cpu_percent(None))
            if proc.pid in rows:
                rows[proc.pid]["cpuPct"] = round(raw_cpu / ncpu, 2)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue

    vm = psutil.virtual_memory()
    disk_busy = 0.0
    try:
        d1 = psutil.disk_io_counters()
        dt_ms = max(1.0, (time.perf_counter() - t0) * 1000.0)
        if d0 is not None and d1 is not None:
            if hasattr(d0, "busy_time") and hasattr(d1, "busy_time"):
                disk_busy = max(0.0, min(100.0, float(d1.busy_time - d0.busy_time) / dt_ms * 100.0))
            else:
                io_ms = max(0, (getattr(d1, "read_time", 0) - getattr(d0, "read_time", 0))
                           + (getattr(d1, "write_time", 0) - getattr(d0, "write_time", 0)))
                disk_busy = max(0.0, min(100.0, float(io_ms) / dt_ms * 100.0))
    except Exception:
        disk_busy = 0.0

    return {
        "ok": True,
        "hostHash": host_hash,
        "collectedAtUtc": utc_now_iso(),
        "elapsedMs": round((time.perf_counter() - t0) * 1000.0, 2),
        "processes": rows,
        "unobserved": unobserved[:32],
        "unobservedCount": len(unobserved),
        "hostMetrics": {
            "cpuPercent": round(host_cpu, 2),
            "freeRamGB": round(float(vm.available) / (1024 ** 3), 2),
            "totalRamGB": round(float(vm.total) / (1024 ** 3), 2),
            "diskBusyPercent": round(disk_busy, 2),
            "logicalCores": ncpu,
        },
    }


def build_logical_trees(raw_table: dict[int, dict[str, Any]], repo_root: Path | None = None) -> dict[str, Any]:
    """Reconstruct creation-time-verified process trees and collapse multi-EXE families."""
    children: dict[int, list[int]] = {pid: [] for pid in raw_table}
    edge_status: dict[int, str] = {}
    recycled_ppids: list[dict[str, Any]] = []

    for pid, row in raw_table.items():
        ppid = int(row.get("ppid") or 0)
        if ppid <= 0 or ppid == pid or ppid not in raw_table:
            edge_status[pid] = "orphan_or_root" if ppid > 4 else "system_root"
            continue
        parent = raw_table[ppid]
        verdict = check_parent_child_edge(
            parent.get("createTimeSec"),
            row.get("createTimeSec"),
            parent_ticks=parent.get("startTicks"),
            child_ticks=row.get("startTicks"),
        )
        edge_status[pid] = verdict
        if verdict == "valid":
            children[ppid].append(pid)
        elif verdict == "recycled_ppid":
            recycled_ppids.append({
                "childPid": pid,
                "childName": row.get("name"),
                "recycledPpid": ppid,
                "newHolderName": parent.get("name"),
            })

    def find_logical_root(pid: int) -> int:
        cur = pid
        visited = {cur}
        while True:
            row = raw_table[cur]
            ppid = int(row.get("ppid") or 0)
            if edge_status.get(cur) != "valid" or ppid not in raw_table or ppid in visited:
                return cur
            p_cat, p_kind = classify_root_kind(raw_table[ppid])
            c_cat, c_kind = classify_root_kind(row)
            # Keep distinct codex-exec-worker or demo1-spring-rag separate from generic parent explorer/cmd,
            # while collapsing same-app Electron/Chromium/Tauri trees and worker shell children.
            if p_kind == c_kind:
                visited.add(ppid)
                cur = ppid
                continue
            if p_kind in ("antigravity-ide", "chatgpt-desktop", "grok-bot", "codex-exec-worker", "devin-cli-wrapper"):
                # Do NOT collapse an independent codex-exec-worker or sol-cli-bridge launched from Antigravity/Codex IDE
                if c_kind in ("codex-exec-worker", "devin-cli-wrapper", "demo1-spring-rag", "fleet-progress-supervisor", "devin-sub-ticker"):
                    return cur
                visited.add(ppid)
                cur = ppid
                continue
            return cur

    groups: dict[int, list[int]] = {}
    for pid in raw_table:
        root_pid = find_logical_root(pid)
        groups.setdefault(root_pid, []).append(pid)

    logical_entities: list[dict[str, Any]] = []
    agent_cpu = 0.0
    agent_ram_mb = 0.0
    bg_cpu = 0.0
    bg_ram_mb = 0.0
    root_norm = str(repo_root.resolve()).lower() if repo_root else "demo-1"

    for root_pid, member_pids in sorted(groups.items()):
        root_row = raw_table[root_pid]
        cat, kind = classify_root_kind(root_row)
        tree_cpu = round(sum(float(raw_table[m].get("cpuPct") or 0.0) for m in member_pids), 2)
        tree_ram = round(sum(float(raw_table[m].get("rssMb") or 0.0) for m in member_pids), 2)
        tree_io = sum(int(raw_table[m].get("ioBytes") or 0) for m in member_pids)

        if cat in ("agent_runtime", "agent_worker", "supervisor_daemon", "mcp_server", "service_runtime", "build_worker"):
            agent_cpu += tree_cpu
            agent_ram_mb += tree_ram
        else:
            bg_cpu += tree_cpu
            bg_ram_mb += tree_ram

        touches_repo = any(root_norm in str(raw_table[m].get("cmdline") or "").lower() or "demo-1" in str(raw_table[m].get("cmdline") or "").lower() for m in member_pids)
        if cat in ("os_background", "helper_or_shell") and not touches_repo:
            continue

        run_hint = _extract_run_hint(root_row.get("cmdline") or "")
        if not run_hint:
            for m in member_pids:
                run_hint = _extract_run_hint(raw_table[m].get("cmdline") or "")
                if run_hint:
                    break

        logical_entities.append({
            "rootPid": root_pid,
            "rootUid": root_row["uid"],
            "startTicks": root_row.get("startTicks"),
            "createTimeMs": root_row.get("createTimeMs"),
            "category": cat,
            "kind": kind,
            "name": root_row.get("name"),
            "memberCount": len(member_pids),
            "memberPids": sorted(member_pids)[:16],
            "treeCpuPct": tree_cpu,
            "treeRssMb": tree_ram,
            "treeIoBytes": tree_io,
            "touchesRepo": touches_repo,
            "runHint": run_hint,
            "edgeStatus": edge_status.get(root_pid, "unknown"),
            "cmdlineSnippet": redact_text(root_row.get("cmdline") or "", max_len=160),
        })

    return {
        "logicalEntities": logical_entities,
        "recycledPpids": recycled_ppids,
        "loadAttribution": {
            "agentAndServiceCpuPct": round(agent_cpu, 2),
            "agentAndServiceRamMb": round(agent_ram_mb, 1),
            "osBackgroundCpuPct": round(bg_cpu, 2),
            "osBackgroundRamMb": round(bg_ram_mb, 1),
            "rawProcessCount": len(raw_table),
            "logicalEntityCount": len(logical_entities),
        },
    }
