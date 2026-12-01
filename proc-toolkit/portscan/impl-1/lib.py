# -*- coding: utf-8 -*-
"""portscan impl-1: join port rows to live process records, flag leftovers.

Fixture mode normalizes _shared fixture JSON (processes / connections /
orphans / raw_errors / access_denied_pids / hang_ms). Live mode (--live,
optional) prefers psutil, then Get-NetTCPConnection + Win32_Process via
PowerShell. Read-only: never kills processes, never prints secrets, never
sleeps past --timeout-ms.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

TOOL = "portscan"
IMPL = "impl-1"
STRATEGY = "psutil|Get-NetTCPConnection+Win32_Process"
_SORT_MAX = 1 << 62

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")


def new_result(case: str) -> dict:
    return {
        "tool": TOOL,
        "impl": IMPL,
        "case": case,
        "ok": True,
        "error_class": None,
        "message": "",
        "pid": None,
        "port": None,
        "uid": None,
        "findings": [],
        "errors": [],
        "meta": {"elapsed_ms": 0, "strategy": STRATEGY},
    }


def issue(klass: str, message: str, pid=None, port=None, uid=None) -> dict:
    return {"error_class": klass, "message": message,
            "pid": pid, "port": port, "uid": uid}


def as_int(value):
    """Strict int coercion; bools and non-numeric text yield None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def classify_text(text: str) -> str:
    t = (text or "").lower()
    if any(k in t for k in ("denied", "winerror 5", "permission", "unauthorized")):
        return "permission"
    if any(k in t for k in ("deadline", "timed out", "timeout", "hang", "exceeded")):
        return "timeout"
    if any(k in t for k in ("zombie", "orphan", "not running", "dead holder", "dead/orphan")):
        return "zombie"
    if any(k in t for k in ("exception", "crash", "unhandled", "null pid", "traceback")):
        return "crash"
    return "schema"


def build_process_index(fx: dict, errors: list) -> tuple[set, dict]:
    """Split fixture processes into live pids and a pid -> {name, uid} index.

    Orphan records are indexed for name/uid joins but never marked alive.
    """
    live: set = set()
    index: dict = {}
    procs = fx.get("processes")
    if procs is None:
        procs = []
    if not isinstance(procs, list):
        errors.append(issue("schema", f"processes is {type(procs).__name__}, expected list"))
        procs = []
    rows = [(rec, False) for rec in procs]
    orphans = fx.get("orphans")
    if isinstance(orphans, list):
        rows += [(rec, True) for rec in orphans]
    elif orphans is not None:
        errors.append(issue("schema", f"orphans is {type(orphans).__name__}, expected list"))
    for i, (rec, is_orphan) in enumerate(rows):
        tag = "orphans" if is_orphan else "processes"
        if not isinstance(rec, dict):
            errors.append(issue("schema", f"{tag}[{i}] is {type(rec).__name__}, expected object"))
            continue
        raw_pid = rec.get("pid")
        pid = as_int(raw_pid)
        if raw_pid is None:
            errors.append(issue("crash", f"{tag}[{i}] has null pid; direct indexing would raise"))
            continue
        if pid is None:
            errors.append(issue("schema", f"{tag}[{i}].pid not an int: {raw_pid!r}"))
            continue
        name = rec.get("name")
        if name is not None and not isinstance(name, str):
            errors.append(issue("schema", f"{tag}[{i}].name not a string: {name!r}", pid=pid))
            name = str(name)
        index[pid] = {"name": name, "uid": rec.get("uid")}
        if not is_orphan and rec.get("alive", True) is not False:
            live.add(pid)
    return live, index


def build_findings(fx: dict, live: set, index: dict, denied: set, errors: list) -> list:
    findings = []
    conns = fx.get("connections")
    if conns is None:
        conns = []
    if not isinstance(conns, list):
        errors.append(issue("schema", f"connections is {type(conns).__name__}, expected list"))
        conns = []
    for i, rec in enumerate(conns):
        if not isinstance(rec, dict):
            errors.append(issue("schema", f"connections[{i}] is {type(rec).__name__}, expected object"))
            continue
        port = as_int(rec.get("local_port"))
        if port is None:
            errors.append(issue("schema", f"connections[{i}].local_port not an int: {rec.get('local_port')!r}"))
            continue
        raw_pid = rec.get("pid")
        pid = as_int(raw_pid)
        if raw_pid is not None and pid is None:
            errors.append(issue("schema", f"connections[{i}].pid not an int: {raw_pid!r}", port=port))
            continue
        if pid is None:
            errors.append(issue("crash", f"connections[{i}] has null pid", port=port))
        leftover = pid is not None and pid not in live
        proc = index.get(pid) or {}
        uid, pname = proc.get("uid"), proc.get("name")
        if pid in denied:
            uid, pname = None, None  # access denied: owner fields unreadable
        findings.append({
            "proto": rec.get("proto") if isinstance(rec.get("proto"), str) else "tcp",
            "local_addr": rec.get("local_addr") or "",
            "local_port": port,
            "remote_addr": rec.get("remote_addr") or "",
            "remote_port": as_int(rec.get("remote_port")) or 0,
            "state": rec.get("state") or "",
            "pid": pid,
            "process_name": pname,
            "uid": uid,
            "leftover": leftover,
        })
        if leftover:
            errors.append(issue("zombie", f"port {port} bound by dead pid {pid} (leftover)",
                                pid=pid, port=port, uid=uid))
        if pid in denied:
            errors.append(issue("permission", f"access denied opening pid {pid}",
                                pid=pid, port=port))
    findings.sort(key=lambda f: (
        f["local_port"] if isinstance(f["local_port"], int) else _SORT_MAX,
        f["pid"] if isinstance(f["pid"], int) else _SORT_MAX))
    return findings


def normalize_raw_errors(fx: dict, errors: list) -> None:
    raw = fx.get("raw_errors")
    if raw is None:
        return
    if not isinstance(raw, list):
        errors.append(issue("schema", f"raw_errors is {type(raw).__name__}, expected list"))
        return
    for i, rec in enumerate(raw):
        if not isinstance(rec, dict):
            errors.append(issue("schema", f"raw_errors[{i}] is {type(rec).__name__}, expected object"))
            continue
        text = rec.get("text")
        pid, port = as_int(rec.get("pid")), as_int(rec.get("port"))
        uid = rec.get("uid") if isinstance(rec.get("uid"), str) else None
        if not isinstance(text, str) or not text:
            errors.append(issue("schema", f"raw_errors[{i}] missing text field",
                                pid=pid, port=port, uid=uid))
            continue
        errors.append(issue(classify_text(text), text, pid=pid, port=port, uid=uid))


def seal(doc: dict) -> dict:
    if doc["errors"]:
        head = doc["errors"][0]
        doc["error_class"] = head["error_class"]
        doc["message"] = head["message"]
        doc["pid"], doc["port"], doc["uid"] = head.get("pid"), head.get("port"), head.get("uid")
    return doc


def run_fixture_mode(args) -> dict:
    doc = new_result(args.case or "")
    errors = doc["errors"]
    try:
        fx = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(issue("schema", f"fixture unreadable: {type(exc).__name__}"))
        return seal(doc)
    if not isinstance(fx, dict):
        errors.append(issue("schema", f"fixture root is {type(fx).__name__}, expected object"))
        return seal(doc)
    if not doc["case"]:
        doc["case"] = fx.get("case") or ""
    hang = as_int(fx.get("hang_ms")) or 0
    if hang > args.timeout_ms:
        errors.append(issue("timeout",
                            f"hang_ms {hang} exceeds --timeout-ms {args.timeout_ms}; wait skipped"))
    denied = {p for p in (as_int(v) for v in (fx.get("access_denied_pids") or [])) if p is not None}
    for pid in sorted(denied):
        errors.append(issue("permission", f"access denied opening pid {pid}", pid=pid))
    live, index = build_process_index(fx, errors)
    doc["findings"] = build_findings(fx, live, index, denied, errors)
    normalize_raw_errors(fx, errors)
    return seal(doc)


def _psutil_rows(timeout_ms: int) -> tuple[list, dict]:
    import psutil  # already installed on the demo-1 PC
    rows = []
    names_uids: dict = {}
    for conn in psutil.net_connections(kind="inet"):
        rows.append({
            "proto": "tcp" if conn.type.name == "SOCK_STREAM" else "udp",
            "local_addr": conn.laddr.ip if conn.laddr else "",
            "local_port": conn.laddr.port if conn.laddr else 0,
            "remote_addr": conn.raddr.ip if conn.raddr else "",
            "remote_port": conn.raddr.port if conn.raddr else 0,
            "state": conn.status or "",
            "pid": conn.pid,
        })
    for p in psutil.process_iter(["name"]):
        try:
            names_uids[p.pid] = {"name": p.info["name"], "uid": None}
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return rows, names_uids


def _powershell_rows(timeout_ms: int) -> tuple[list, dict]:
    script = (
        "$c = Get-NetTCPConnection -ErrorAction SilentlyContinue | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess; "
        "$p = Get-CimInstance Win32_Process | Select-Object ProcessId,Name; "
        "@{conns=$c; procs=$p} | ConvertTo-Json -Depth 3 -Compress"
    )
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True, text=True, timeout=max(1, timeout_ms / 1000.0),
        encoding="utf-8", errors="replace").stdout
    blob = json.loads(out) if out.strip() else {}
    rows = [{
        "proto": "tcp",
        "local_addr": c.get("LocalAddress") or "",
        "local_port": as_int(c.get("LocalPort")),
        "remote_addr": c.get("RemoteAddress") or "",
        "remote_port": as_int(c.get("RemotePort")) or 0,
        "state": str(c.get("State") or ""),
        "pid": as_int(c.get("OwningProcess")),
    } for c in (blob.get("conns") or []) if isinstance(c, dict)]
    procs_raw = blob.get("procs") or []
    if isinstance(procs_raw, dict):
        procs_raw = [procs_raw]
    names = {as_int(p.get("ProcessId")): {"name": p.get("Name"), "uid": None}
             for p in procs_raw if isinstance(p, dict) and as_int(p.get("ProcessId")) is not None}
    return rows, names


def run_live_mode(args) -> dict:
    doc = new_result("live")
    errors = doc["errors"]
    rows, index = [], {}
    try:
        rows, index = _psutil_rows(args.timeout_ms)
        doc["meta"]["strategy"] = "psutil"
    except Exception as exc:
        errors.append(issue("crash", f"psutil scan failed: {type(exc).__name__}"))
    if not rows:
        try:
            rows, index = _powershell_rows(args.timeout_ms)
            doc["meta"]["strategy"] = "Get-NetTCPConnection+Win32_Process"
        except subprocess.TimeoutExpired:
            errors.append(issue("timeout", "powershell scan exceeded --timeout-ms"))
        except Exception as exc:
            errors.append(issue("crash", f"powershell scan failed: {type(exc).__name__}"))
    findings = []
    for r in rows:
        if not isinstance(r.get("local_port"), int):
            continue
        pid = r.get("pid")
        leftover = pid is not None and pid not in index
        proc = index.get(pid) or {}
        r.update({"process_name": proc.get("name"), "uid": proc.get("uid"),
                  "leftover": leftover})
        if leftover:
            errors.append(issue("zombie", f"port {r['local_port']} held by dead pid {pid}",
                                pid=pid, port=r["local_port"]))
        findings.append(r)
    findings.sort(key=lambda f: (
        f["local_port"] if isinstance(f["local_port"], int) else _SORT_MAX,
        f["pid"] if isinstance(f["pid"], int) else _SORT_MAX))
    doc["findings"] = findings
    return seal(doc)
