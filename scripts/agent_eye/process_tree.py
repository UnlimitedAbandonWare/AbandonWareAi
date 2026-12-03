#!/usr/bin/env python3
"""Creation-time-aware process tree reconstruction and logical runtime collapsing."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import sys
from typing import Any

try:
    from scripts.agent_eye.contracts import epoch_sec_to_filetime_ticks, filetime_ticks_to_epoch_ms, redact_cmdline
except ImportError:  # direct script execution: python -B scripts/agent_eye/process_tree.py
    from contracts import epoch_sec_to_filetime_ticks, filetime_ticks_to_epoch_ms, redact_cmdline  # type: ignore

AGENT_AND_SERVICE_NAMES: frozenset[str] = frozenset({
    "antigravity", "chatgpt", "chatgpt classic", "grok bot", "grokbot", "codex", "devin", "java", "javaw",
    "caddy", "ollama", "ollama_llama_server", "python", "pythonw", "py", "node", "pwsh", "powershell", "cmd",
    "language_server", "language_server_windows_x64", "gradle",
})
OS_BACKGROUND_NAMES: frozenset[str] = frozenset({
    "system idle process", "system", "registry", "memcompression", "msmpeng", "searchindexer", "dwm",
    "svchost", "explorer", "msedge", "chrome", "audiodg", "csrss", "lsass",
})
COLLAPSIBLE_RUNTIME_KINDS: frozenset[str] = frozenset({
    "antigravity-ide", "chatgpt-desktop", "grok-bot", "codex-app-server", "codex-exec-worker",
    "devin-desktop-or-daemon", "devin-cli-wrapper", "demo1-spring-rag", "gradle-daemon", "java-foreign",
})
JAVA_KINDS: frozenset[str] = frozenset({"demo1-spring-rag", "gradle-daemon", "java-foreign"})
TRACKED_CATEGORIES: frozenset[str] = frozenset({
    "agent_runtime", "agent_worker", "supervisor_daemon", "mcp_server", "service_runtime", "build_worker",
})
_RUN_ID_RE = re.compile(r"\b(\d{8}-\d{6}-[a-z0-9_-]{2,48}|brief-[0-9a-f]{24}|dispatch-\d{8}-\d{6}_\S+)\b", re.I)
_JAVA_PORT_RE = re.compile(r"(?:--server\.port=|-Dserver\.port=|server\.port[=:])(\d{2,5})", re.I)
_JAVA_JAR_RE = re.compile(r"(?:^|\s)-jar\s+(\S+)", re.I)
_TICK_NAMES = ("startTicks", "start_ticks", "filetimeTicks", "filetime_ticks")

def _norm_exe(name: Any) -> str:
    text = str(name or "").strip().lower()
    return text[:-4] if text.endswith(".exe") else text

def _path_basename(value: Any) -> str:
    text = str(value or "").strip().replace("/", "\\")
    return text.rsplit("\\", 1)[-1] if text else ""

def _first(row: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if row.get(name) is not None:
            return row.get(name)
    return None

def _num(value: Any, cast: Any, default: Any = None) -> Any:
    try:
        return cast(value)
    except (TypeError, ValueError, OverflowError):
        return default

def _as_int(value: Any, default: int | None = None) -> int | None:
    return _num(value, int, default)

def _as_float(value: Any, default: float | None = None) -> float | None:
    return _num(value, float, default)

def _time_fields(row: Mapping[str, Any]) -> tuple[float | None, int | None, int | None]:
    sec = _as_float(_first(row, "createTimeSec", "create_time_sec", "create_time"))
    millis = _as_int(_first(row, "createTimeMs", "create_time_ms"))
    ticks = _as_int(_first(row, *_TICK_NAMES))
    tick_ms = filetime_ticks_to_epoch_ms(ticks)
    if sec is None or sec <= 0:
        sec = (millis / 1000.0) if millis is not None and millis > 0 else ((tick_ms / 1000.0) if tick_ms is not None else None)
    if millis is None or millis <= 0:
        millis = tick_ms if tick_ms is not None else (int(round(sec * 1000.0)) if sec is not None and sec > 0 else None)
    if ticks is None or ticks <= 0:
        ticks = epoch_sec_to_filetime_ticks(sec)
    return sec, millis, ticks

def _rss_mb(row: Mapping[str, Any]) -> float:
    direct = _as_float(_first(row, "rssMb", "rss_mb", "memoryMb", "memory_mb"))
    if direct is not None:
        return round(max(0.0, direct), 2)
    mem = row.get("memory_info") or row.get("memoryInfo")
    rss_bytes = _as_float(mem.get("rss") if isinstance(mem, Mapping) else None, 0.0) or 0.0
    return round(max(0.0, rss_bytes / (1024.0 * 1024.0)), 2)

def normalize_process_row(key: Any, row: Mapping[str, Any]) -> dict[str, Any] | None:
    """Normalize camelCase/snake_case process rows without mutating the caller's row."""
    if not isinstance(row, Mapping):
        return None
    pid = _as_int(row.get("pid"), _as_int(key, 0))
    if pid is None or pid <= 0:
        return None
    exe = str(_first(row, "exe", "exePath", "exe_path") or "")
    name = str(_first(row, "name", "exeName", "exe_name") or _path_basename(exe) or "")
    cmdline = redact_cmdline(_first(row, "cmdline", "commandLine", "command_line", "argv"), max_len=240)
    sec, millis, ticks = _time_fields(row)
    uid = str(row.get("uid") or row.get("instanceUid") or "")
    if not uid:
        uid = f"{pid}:{ticks}" if ticks is not None else f"{pid}:unverified"
    cpu = _as_float(_first(row, "cpuPct", "cpu_pct", "cpuPercent"), 0.0) or 0.0
    io_bytes = _as_int(_first(row, "ioBytes", "io_bytes"), 0) or 0
    return {
        "pid": pid, "ppid": _as_int(_first(row, "ppid", "parentPid", "parent_pid"), 0) or 0,
        "name": name, "exe": exe, "cmdline": cmdline,
        "createTimeSec": round(sec, 4) if sec is not None else None, "createTimeMs": millis, "startTicks": ticks,
        "uid": uid, "rssMb": _rss_mb(row), "cpuPct": round(max(0.0, cpu), 2), "ioBytes": max(0, io_bytes),
        "accessDenied": bool(_first(row, "accessDenied", "access_denied") or False),
    }

def normalize_process_table(raw_table: Any) -> dict[int, dict[str, Any]]:
    """Return a PID-keyed normalized table; malformed rows are dropped fail-soft."""
    if isinstance(raw_table, Mapping):
        iterable = raw_table.items()
    elif isinstance(raw_table, (list, tuple)):
        iterable = enumerate(raw_table)
    else:
        return {}
    rows: dict[int, dict[str, Any]] = {}
    for key, row in iterable:
        normalized = normalize_process_row(key, row)
        if normalized is not None:
            rows[int(normalized["pid"])] = normalized
    return rows

def check_parent_child_edge(
    parent_create_sec: float | int | None,
    child_create_sec: float | int | None,
    *,
    parent_ticks: int | None = None,
    child_ticks: int | None = None,
    parent_create_ms: int | None = None,
    child_create_ms: int | None = None,
) -> str:
    """Validate parent->child identity: parent creation must be no later than child creation."""
    try:
        if parent_ticks is not None and child_ticks is not None:
            return "valid" if int(parent_ticks) <= int(child_ticks) else "recycled_ppid"
        if parent_create_ms is not None and child_create_ms is not None:
            return "valid" if int(parent_create_ms) <= int(child_create_ms) else "recycled_ppid"
    except (TypeError, ValueError, OverflowError):
        return "unknown"
    p_sec, c_sec = _as_float(parent_create_sec), _as_float(child_create_sec)
    if p_sec is None or c_sec is None or p_sec <= 0 or c_sec <= 0:
        return "unknown"
    return "valid" if p_sec <= c_sec else "recycled_ppid"

def validate_parent_edge(parent_row: Mapping[str, Any], child_row: Mapping[str, Any]) -> str:
    """Validate one edge using the strongest creation-time fields available."""
    p_sec, p_ms, p_ticks = _time_fields(parent_row)
    c_sec, c_ms, c_ticks = _time_fields(child_row)
    return check_parent_child_edge(
        p_sec, c_sec, parent_ticks=p_ticks, child_ticks=c_ticks, parent_create_ms=p_ms, child_create_ms=c_ms,
    )

def _recycled_record(child: Mapping[str, Any], parent: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "childPid": child.get("pid"), "childName": child.get("name"), "childUid": child.get("uid"),
        "recycledPpid": child.get("ppid"), "newHolderName": parent.get("name"), "newHolderUid": parent.get("uid"),
    }

def reconstruct_process_trees(raw_table: Any) -> dict[str, Any]:
    """Reconstruct a creation-time-verified parent/child forest from one process snapshot."""
    rows = normalize_process_table(raw_table)
    children: dict[int, list[int]] = {pid: [] for pid in rows}
    parent_of: dict[int, int] = {}
    edge_status: dict[int, str] = {}
    recycled_ppids: list[dict[str, Any]] = []
    for pid, row in rows.items():
        ppid = int(row.get("ppid") or 0)
        if ppid <= 0 or ppid == pid or ppid not in rows:
            edge_status[pid] = "orphan_or_root" if ppid > 4 else "system_root"
            continue
        verdict = validate_parent_edge(rows[ppid], row)
        edge_status[pid] = verdict
        if verdict == "valid":
            parent_of[pid] = ppid
            children[ppid].append(pid)
        elif verdict == "recycled_ppid":
            recycled_ppids.append(_recycled_record(row, rows[ppid]))
    for pid in children:
        children[pid].sort()
    return {
        "processes": rows, "children": children, "parentOf": parent_of, "edgeStatus": edge_status,
        "roots": sorted(pid for pid in rows if pid not in parent_of), "recycledPpids": recycled_ppids,
    }

reconstruct_parent_child_trees = reconstruct_process_trees
build_process_trees = reconstruct_process_trees

def _compact_exe(base: str) -> str:
    return re.sub(r"[\s_\-.]+", "", base)

def _classify_java(cmd: str) -> tuple[str, str]:
    if "lmsapplication" in cmd or "src111_merge" in cmd or "g2-runtime" in cmd or "18180" in cmd or "18190" in cmd:
        return "service_runtime", "demo1-spring-rag"
    return ("build_worker", "gradle-daemon") if "gradle" in cmd else ("service_runtime", "java-foreign")

def _classify_python(cmd: str) -> tuple[str, str] | None:
    if "devin_sub.py" in cmd and "tick" in cmd:
        return "supervisor_daemon", "devin-sub-ticker"
    if "devin_fleet_orchestrate.py" in cmd and "advance" in cmd:
        return "supervisor_daemon", "fleet-progress-supervisor"
    if "agy_fleet_mcp.py" in cmd or "devin_sub_mcp.py" in cmd:
        return "mcp_server", "fleet-mcp-server"
    return ("agent_worker", "sol-cli-bridge") if "agy_codex_sol.py" in cmd else None

def _classify_shell(base: str, cmd: str) -> tuple[str, str] | None:
    if base in ("powershell", "pwsh") and "devin_dispatch.ps1" in cmd:
        return "supervisor_daemon", "devin-dispatcher"
    if base in ("powershell", "pwsh") and "codex_dispatch.ps1" in cmd:
        return "agent_worker", "codex-dispatcher"
    return None

def classify_root_kind(proc_row: Mapping[str, Any]) -> tuple[str, str]:
    """Classify a process into (entityCategory, logicalKind) using exe plus redacted cmdline."""
    base = _norm_exe(proc_row.get("name") or _path_basename(proc_row.get("exe")))
    compact, cmd = _compact_exe(base), str(proc_row.get("cmdline") or "").lower()
    if compact.startswith("antigravity"):
        return "agent_runtime", "antigravity-ide"
    if compact.startswith("chatgpt"):
        return "agent_runtime", "chatgpt-desktop"
    if compact.startswith("grokbot") or compact == "grok":
        return "agent_runtime", "grok-bot"
    if base == "codex":
        return ("agent_worker", "codex-exec-worker") if re.search(r"(?:^|\s)exec(?:\s|$)", cmd) else ("agent_runtime", "codex-app-server")
    if compact == "devin" or compact.startswith("devindesktop"):
        worker = any(k in cmd for k in ("--headless", "-p ", "prompt", "runs\\", "devin_runner", "swe-2"))
        return ("agent_worker", "devin-cli-wrapper") if worker else ("agent_runtime", "devin-desktop-or-daemon")
    if base in ("java", "javaw"):
        return _classify_java(cmd)
    if base == "caddy":
        return "service_runtime", "caddy-proxy"
    if base in ("ollama", "ollama_llama_server"):
        return "service_runtime", "ollama-runtime"
    special = _classify_python(cmd) if base in ("python", "pythonw", "py") else _classify_shell(base, cmd)
    if special is not None:
        return special
    return ("os_background", base) if base in OS_BACKGROUND_NAMES else ("helper_or_shell", base or "unknown")

def _extract_run_hint(cmdline: str) -> str:
    match = _RUN_ID_RE.search(cmdline or "")
    return match.group(1) if match else ""

def _java_instance_token(row: Mapping[str, Any]) -> str:
    cmd = str(row.get("cmdline") or "").lower()
    port = _JAVA_PORT_RE.search(cmd)
    if port:
        return "port:" + port.group(1)
    jar = _JAVA_JAR_RE.search(cmd)
    if jar:
        return "jar:" + _path_basename(jar.group(1)).lower()
    return "main:lmsapplication" if "lmsapplication" in cmd else ""

def _same_family_instance(child: Mapping[str, Any], parent: Mapping[str, Any], kind: str) -> bool:
    if kind not in JAVA_KINDS:
        return True
    child_token, parent_token = _java_instance_token(child), _java_instance_token(parent)
    return not (child_token and parent_token and child_token != parent_token)

def _should_collapse_into_parent(child: Mapping[str, Any], parent: Mapping[str, Any]) -> bool:
    """Return True when child is a helper/renderer/shell member of parent's logical runtime."""
    c_cat, c_kind = classify_root_kind(child)
    p_cat, p_kind = classify_root_kind(parent)
    if c_kind == p_kind and _same_family_instance(child, parent, c_kind):
        return True
    if c_cat != "helper_or_shell":
        return False
    return p_kind in COLLAPSIBLE_RUNTIME_KINDS or p_cat == "helper_or_shell"

def _find_logical_root(pid: int, rows: Mapping[int, dict[str, Any]], parent_of: Mapping[int, int], edge_status: Mapping[int, str]) -> int:
    cur, visited = int(pid), {int(pid)}
    while edge_status.get(cur) == "valid":
        ppid = int(parent_of.get(cur) or 0)
        if ppid <= 0 or ppid in visited or ppid not in rows or not _should_collapse_into_parent(rows[cur], rows[ppid]):
            break
        visited.add(ppid)
        cur = ppid
    return cur

def _repo_token(repo_root: Path | None) -> str:
    if repo_root is None:
        return ""
    try:
        return str(repo_root.resolve()).lower().replace("/", "\\")
    except (OSError, RuntimeError):
        return str(repo_root).lower().replace("/", "\\")

def _touches_repo(rows: Mapping[int, dict[str, Any]], members: list[int], repo_root: Path | None) -> bool:
    root_norm = _repo_token(repo_root)
    for pid in members:
        cmd = str(rows[pid].get("cmdline") or "").lower().replace("/", "\\")
        if "demo-1" in cmd or (root_norm and root_norm in cmd):
            return True
    return False

def _entity_run_hint(rows: Mapping[int, dict[str, Any]], members: list[int]) -> str:
    for pid in members:
        hint = _extract_run_hint(str(rows[pid].get("cmdline") or ""))
        if hint:
            return hint
    return ""

def _entity_from_group(
    root_pid: int,
    members: list[int],
    rows: Mapping[int, dict[str, Any]],
    edge_status: Mapping[int, str],
    repo_root: Path | None,
) -> dict[str, Any]:
    root = rows[root_pid]
    cat, kind = classify_root_kind(root)
    ordered = sorted(members)
    return {
        "rootPid": root_pid, "rootUid": root.get("uid"), "startTicks": root.get("startTicks"),
        "createTimeMs": root.get("createTimeMs"), "category": cat, "kind": kind, "name": root.get("name"),
        "memberCount": len(members), "memberPids": ordered[:16],
        "treeCpuPct": round(sum(float(rows[m].get("cpuPct") or 0.0) for m in members), 2),
        "treeRssMb": round(sum(float(rows[m].get("rssMb") or 0.0) for m in members), 2),
        "treeIoBytes": sum(int(rows[m].get("ioBytes") or 0) for m in members),
        "touchesRepo": _touches_repo(rows, ordered, repo_root), "runHint": _entity_run_hint(rows, ordered),
        "edgeStatus": edge_status.get(root_pid, "unknown"), "cmdlineSnippet": redact_cmdline(root.get("cmdline") or "", max_len=160),
    }

def build_logical_trees(raw_table: Any, repo_root: Path | None = None, *, include_forest: bool = False) -> dict[str, Any]:
    """Collapse verified process trees into logical agent/runtime entities."""
    forest = reconstruct_process_trees(raw_table)
    rows: dict[int, dict[str, Any]] = forest["processes"]
    parent_of: dict[int, int] = forest["parentOf"]
    edge_status: dict[int, str] = forest["edgeStatus"]
    groups: dict[int, list[int]] = {}
    for pid in rows:
        groups.setdefault(_find_logical_root(pid, rows, parent_of, edge_status), []).append(pid)
    logical_entities: list[dict[str, Any]] = []
    agent_cpu = agent_ram = bg_cpu = bg_ram = 0.0
    for root_pid, members in sorted(groups.items()):
        entity = _entity_from_group(root_pid, members, rows, edge_status, repo_root)
        if entity["category"] in TRACKED_CATEGORIES:
            agent_cpu += float(entity["treeCpuPct"])
            agent_ram += float(entity["treeRssMb"])
        else:
            bg_cpu += float(entity["treeCpuPct"])
            bg_ram += float(entity["treeRssMb"])
        if entity["category"] in ("os_background", "helper_or_shell") and not entity["touchesRepo"]:
            continue
        logical_entities.append(entity)
    result = {
        "logicalEntities": logical_entities,
        "recycledPpids": forest["recycledPpids"],
        "loadAttribution": {
            "agentAndServiceCpuPct": round(agent_cpu, 2), "agentAndServiceRamMb": round(agent_ram, 1),
            "osBackgroundCpuPct": round(bg_cpu, 2), "osBackgroundRamMb": round(bg_ram, 1),
            "rawProcessCount": len(rows), "logicalEntityCount": len(logical_entities),
        },
    }
    if include_forest:
        result["forest"] = forest
    return result

collapse_process_table = build_logical_trees

def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)

def _row(pid: int, ppid: int, name: str, cmdline: str, create_sec: float, *, rss: float = 10.0, cpu: float = 0.0) -> dict[str, Any]:
    return {
        "pid": pid, "ppid": ppid, "name": name, "cmdline": cmdline, "createTimeSec": create_sec,
        "startTicks": epoch_sec_to_filetime_ticks(create_sec), "rssMb": rss, "cpuPct": cpu, "ioBytes": 0,
    }

def _self_test_edge_guard() -> None:
    _check(check_parent_child_edge(100.0, 100.0) == "valid", "equal parent/child time must be valid")
    _check(check_parent_child_edge(100.0, 100.1) == "valid", "older parent must be valid")
    _check(check_parent_child_edge(100.1, 100.0) == "recycled_ppid", "newer parent must mean recycled PPID")
    _check(check_parent_child_edge(None, 100.0) == "unknown", "missing parent time must be unknown")
    p_ticks, c_ticks = epoch_sec_to_filetime_ticks(200.0), epoch_sec_to_filetime_ticks(150.0)
    _check(check_parent_child_edge(None, None, parent_ticks=p_ticks, child_ticks=c_ticks) == "recycled_ppid", "tick inversion not detected")

def _entities_by_kind(result: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for entity in result["logicalEntities"]:
        grouped.setdefault(str(entity["kind"]), []).append(entity)
    return grouped

def _self_test_duplicate_exe_collapse() -> None:
    raw = {
        1000: _row(1000, 4, "Antigravity.exe", "Antigravity.exe", 100.0, rss=200.0),
        1001: _row(1001, 1000, "Antigravity.exe", "Antigravity.exe --type=renderer", 101.0, rss=300.0),
        1002: _row(1002, 1000, "Antigravity.exe", "Antigravity.exe --type=gpu-process", 101.2, rss=150.0),
        1003: _row(1003, 1000, "language_server.exe", "language_server.exe", 102.0, rss=400.0),
        2000: _row(2000, 1000, "codex.exe", "codex.exe exec -m gpt-6.2-sol -", 110.0, rss=180.0),
        2001: _row(2001, 2000, "pwsh.exe", "pwsh.exe -Command pytest", 112.0, rss=60.0),
        3000: _row(3000, 4, "java.exe", "java -jar app.jar --server.port=18180 LmsApplication", 90.0, rss=900.0),
        3001: _row(3001, 4, "java.exe", "java -jar app.jar --server.port=18190 LmsApplication", 95.0, rss=850.0),
    }
    grouped = _entities_by_kind(build_logical_trees(raw))
    _check(len(grouped["antigravity-ide"]) == 1, "Antigravity helpers were counted as independent agents")
    _check(grouped["antigravity-ide"][0]["memberCount"] == 4, "Antigravity member count mismatch")
    _check(grouped["antigravity-ide"][0]["treeRssMb"] == 1050.0, "Antigravity RSS aggregation mismatch")
    _check(grouped["codex-exec-worker"][0]["memberCount"] == 2, "codex shell child not collapsed")
    _check(len(grouped["demo1-spring-rag"]) == 2, "distinct Java services were merged")

def _self_test_multihop_shell_chain() -> None:
    raw = {
        6000: _row(6000, 4, "codex.exe", "codex.exe exec -m gpt-6.2-sol -", 100.0),
        6001: _row(6001, 6000, "pwsh.exe", "pwsh.exe -Command python worker.py", 101.0),
        6002: _row(6002, 6001, "python.exe", "python.exe worker.py", 102.0),
    }
    grouped = _entities_by_kind(build_logical_trees(raw))
    _check(grouped["codex-exec-worker"][0]["memberCount"] == 3, "multi-hop shell child escaped runtime collapse")
    _check(grouped["codex-exec-worker"][0]["memberPids"] == [6000, 6001, 6002], "member PID set mismatch")

def _self_test_runtime_boundaries() -> None:
    raw = {
        7000: _row(7000, 4, "codex.exe", "codex.exe exec -m gpt-6.2-sol -", 100.0),
        7001: _row(7001, 7000, "pwsh.exe", "pwsh.exe -Command java ...", 101.0),
        7002: _row(7002, 7001, "java.exe", "java -jar app.jar --server.port=18180 LmsApplication", 102.0),
        8000: _row(8000, 4, "java.exe", "java -jar app.jar --server.port=18180 LmsApplication", 100.0),
        8001: _row(8001, 8000, "java.exe", "java -jar app.jar --server.port=18190 LmsApplication", 101.0),
    }
    grouped = _entities_by_kind(build_logical_trees(raw))
    _check(grouped["codex-exec-worker"][0]["memberCount"] == 2, "independent Java service collapsed into codex")
    _check(len(grouped["demo1-spring-rag"]) == 3, "Java service boundary count mismatch")

def _self_test_recycled_ppid() -> None:
    raw = {
        500: _row(500, 4, "python.exe", "python.exe new_unrelated.py", 200.0),
        501: _row(501, 500, "python.exe", "python.exe demo-1 orphan_worker.py", 150.0),
    }
    result = build_logical_trees(raw)
    forest = reconstruct_process_trees(raw)
    _check(len(result["recycledPpids"]) == 1, "recycled PPID row missing")
    _check(result["recycledPpids"][0]["childPid"] == 501, "recycled child PID mismatch")
    _check(forest["children"][500] == [], "recycled PPID edge was attached")

def _self_test_family_classification_and_redaction() -> None:
    api_value = "abcdef" + "123456"
    rows = normalize_process_table([
        {"pid": 1, "ppid": 0, "name": "ChatGPT Classic.exe", "cmdline": "ChatGPT Classic.exe", "createTimeSec": 1.0},
        {"pid": 2, "ppid": 1, "name": "Grok Bot.exe", "cmdline": "Grok Bot.exe", "createTimeSec": 2.0},
        {"pid": 3, "ppid": 2, "name": "devin.exe", "cmdline": "devin.exe --api-key " + api_value, "createTimeSec": 3.0},
    ])
    _check(classify_root_kind(rows[1])[1] == "chatgpt-desktop", "ChatGPT Classic classification mismatch")
    _check(classify_root_kind(rows[2])[1] == "grok-bot", "Grok Bot classification mismatch")
    _check(api_value not in rows[3]["cmdline"], "secret survived process cmdline redaction")

def _self_test() -> None:
    _self_test_edge_guard()
    _self_test_duplicate_exe_collapse()
    _self_test_multihop_shell_chain()
    _self_test_runtime_boundaries()
    _self_test_recycled_ppid()
    _self_test_family_classification_and_redaction()

def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" not in args:
        print("usage: python -B scripts/agent_eye/process_tree.py --self-test")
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
