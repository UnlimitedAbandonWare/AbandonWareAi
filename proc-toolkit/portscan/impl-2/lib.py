# -*- coding: utf-8 -*-
"""portscan impl-2: normalize netstat-style connection rows + process records.

Fixture mode reads _shared fixture JSON (processes/connections/orphans/
raw_errors). Live mode (--live, optional) parses `netstat -ano` and
`tasklist /fo csv` output directly. Never kills processes, never prints
secrets, never sleeps past --timeout-ms.
"""
from __future__ import annotations

import csv
import io
import json
import subprocess
from pathlib import Path

TOOL = "portscan"
IMPL = "impl-2"
STRATEGY = "netstat-ano+tasklist-csv"
_SENT = 2 ** 31  # sort sentinel for missing port/pid


def base_result(case: str = "") -> dict:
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


def _err(klass: str, message: str, pid=None, port=None, uid=None) -> dict:
    return {"error_class": klass, "message": message,
            "pid": pid, "port": port, "uid": uid}


def _to_int(v):
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _classify_text(text: str) -> str:
    t = (text or "").lower()
    if "denied" in t or "winerror 5" in t or "permission" in t:
        return "permission"
    if "deadline" in t or "timeout" in t or "timed out" in t or "hang" in t:
        return "timeout"
    if "zombie" in t or "orphan" in t or "not running" in t or "dead holder" in t:
        return "zombie"
    if "exception" in t or "crash" in t or "unhandled" in t or "null pid" in t:
        return "crash"
    return "schema"


def normalize_processes(fx: dict, errors: list) -> tuple:
    """Return (alive_pids, proc_records incl. orphans for uid/name join)."""
    alive, records = set(), {}
    raw = fx.get("processes")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        errors.append(_err("schema", "processes is not a list"))
        raw = []
    for i, rec in enumerate(raw + list(fx.get("orphans") or [])):
        orphan = i >= len(raw)
        if not isinstance(rec, dict):
            errors.append(_err("schema",
                               f"processes[{i}] is {type(rec).__name__}, expected object"))
            continue
        pid_raw = rec.get("pid")
        pid = _to_int(pid_raw)
        if pid_raw is None:
            errors.append(_err("crash",
                               f"processes[{i}] has null pid; naive indexing would raise"))
            continue
        if pid is None:
            errors.append(_err("schema",
                               f"processes[{i}].pid not an int: {pid_raw!r}"))
            continue
        name = rec.get("name")
        if name is not None and not isinstance(name, str):
            errors.append(_err("schema",
                               f"processes[{i}].name not a string: {name!r}",
                               pid=pid))
            name = str(name)
        records[pid] = {"name": name, "uid": rec.get("uid")}
        if rec.get("alive") is not False and not orphan:
            alive.add(pid)
    return alive, records


def normalize_connections(fx: dict, alive: set, records: dict,
                          denied: set, errors: list) -> list:
    findings = []
    raw = fx.get("connections")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        errors.append(_err("schema", "connections is not a list"))
        return findings
    for i, rec in enumerate(raw):
        if not isinstance(rec, dict):
            errors.append(_err("schema",
                               f"connections[{i}] is {type(rec).__name__}, expected object"))
            continue
        port = _to_int(rec.get("local_port"))
        if port is None:
            errors.append(_err("schema",
                               f"connections[{i}].local_port not an int: {rec.get('local_port')!r}"))
            continue
        pid_raw = rec.get("pid")
        pid = _to_int(pid_raw)
        if pid_raw is not None and pid is None:
            errors.append(_err("schema",
                               f"connections[{i}].pid not an int: {pid_raw!r}",
                               port=port))
            continue
        if pid is None:
            errors.append(_err("crash",
                               f"connections[{i}] has null pid", port=port))
        leftover = bool(pid is not None and pid not in alive)
        info = records.get(pid, {})
        uid = info.get("uid")
        pname = info.get("name")
        if pid in denied:
            uid = None
            pname = None
        findings.append({
            "proto": rec.get("proto") or "tcp",
            "local_addr": rec.get("local_addr") or "",
            "local_port": port,
            "remote_addr": rec.get("remote_addr") or "",
            "remote_port": _to_int(rec.get("remote_port")) or 0,
            "state": rec.get("state") or "",
            "pid": pid,
            "process_name": pname,
            "uid": uid,
            "leftover": leftover,
        })
        if leftover:
            errors.append(_err(
                "zombie",
                f"port {port} held by dead/orphan pid {pid}",
                pid=pid, port=port, uid=uid))
        if pid in denied:
            errors.append(_err(
                "permission",
                f"access denied opening pid {pid} (WinError 5)",
                pid=pid, port=port))
    findings.sort(key=lambda f: (
        f["local_port"] if isinstance(f["local_port"], int) else _SENT,
        f["pid"] if isinstance(f["pid"], int) else _SENT))
    return findings


def normalize_raw_errors(fx: dict, errors: list) -> None:
    raw = fx.get("raw_errors")
    if raw is None:
        return
    if not isinstance(raw, list):
        errors.append(_err("schema", "raw_errors is not a list"))
        return
    for i, rec in enumerate(raw):
        if not isinstance(rec, dict):
            errors.append(_err("schema",
                               f"raw_errors[{i}] is {type(rec).__name__}, expected object"))
            continue
        text = rec.get("text")
        pid = _to_int(rec.get("pid"))
        port = _to_int(rec.get("port"))
        uid = rec.get("uid") if isinstance(rec.get("uid"), str) else None
        if not isinstance(text, str):
            errors.append(_err("schema",
                               f"raw_errors[{i}] has no text field",
                               pid=pid, port=port, uid=uid))
            continue
        errors.append(_err(_classify_text(text), text,
                           pid=pid, port=port, uid=uid))


def _finish(doc: dict) -> dict:
    if doc["errors"]:
        first = doc["errors"][0]
        doc["error_class"] = first["error_class"]
        doc["message"] = first["message"]
        doc["pid"] = first.get("pid")
        doc["port"] = first.get("port")
        doc["uid"] = first.get("uid")
    return doc


def run_case(args) -> dict:
    case = args.case or ""
    doc = base_result(case)
    errors = doc["errors"]
    try:
        fx = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    except Exception as exc:
        errors.append(_err("schema", f"fixture unreadable: {type(exc).__name__}"))
        return _finish(doc)
    if not case:
        doc["case"] = fx.get("case") or ""
    hang = _to_int(fx.get("hang_ms")) or 0
    if hang > args.timeout_ms:
        errors.append(_err(
            "timeout",
            f"fixture hang_ms {hang} exceeds --timeout-ms {args.timeout_ms}; skipped wait"))
    denied = set()
    for p in fx.get("access_denied_pids") or []:
        ip = _to_int(p)
        if ip is not None:
            denied.add(ip)
    for pid in sorted(denied):
        errors.append(_err("permission",
                           f"access denied opening pid {pid}", pid=pid))
    alive, records = normalize_processes(fx, errors)
    doc["findings"] = normalize_connections(fx, alive, records, denied, errors)
    normalize_raw_errors(fx, errors)
    return _finish(doc)


def _netstat_rows(timeout_ms: int) -> list:
    out = subprocess.run(
        ["netstat", "-ano"], capture_output=True, text=True,
        timeout=max(1, timeout_ms / 1000.0), encoding="utf-8",
        errors="replace").stdout
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0].upper() not in ("TCP", "UDP"):
            continue
        proto = parts[0].lower()
        try:
            laddr, lport = parts[1].rsplit(":", 1)
            local_port = int(lport)
        except ValueError:
            continue
        if proto == "tcp" and len(parts) >= 5:
            raddr, rport = parts[2].rsplit(":", 1)
            state, pid_s = parts[3], parts[4]
        else:
            raddr, rport, state, pid_s = "", 0, "", parts[-1]
        try:
            remote_port = int(rport)
        except (ValueError, TypeError):
            remote_port = 0
        pid = _to_int(pid_s)
        rows.append({"proto": proto, "local_addr": laddr,
                     "local_port": local_port, "remote_addr": raddr,
                     "remote_port": remote_port, "state": state, "pid": pid})
    return rows


def _tasklist_map(timeout_ms: int) -> dict:
    out = subprocess.run(
        ["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
        timeout=max(1, timeout_ms / 1000.0), encoding="utf-8",
        errors="replace").stdout
    names = {}
    for row in csv.reader(io.StringIO(out)):
        if len(row) >= 2:
            pid = _to_int(row[1])
            if pid is not None:
                names[pid] = row[0]
    return names


def run_live(args) -> dict:
    doc = base_result("live")
    errors = doc["errors"]
    try:
        names = _tasklist_map(args.timeout_ms)
    except Exception as exc:
        names = {}
        errors.append(_err("permission",
                           f"tasklist failed: {type(exc).__name__}"))
    try:
        rows = _netstat_rows(args.timeout_ms)
    except subprocess.TimeoutExpired:
        errors.append(_err("timeout", "netstat -ano exceeded --timeout-ms"))
        rows = []
    except Exception as exc:
        errors.append(_err("crash", f"netstat failed: {type(exc).__name__}"))
        rows = []
    for r in rows:
        pid = r["pid"]
        r.update({"process_name": names.get(pid), "uid": None,
                  "leftover": bool(pid is not None and pid not in names)})
        if r["leftover"]:
            errors.append(_err("zombie",
                               f"port {r['local_port']} held by dead pid {pid}",
                               pid=pid, port=r["local_port"]))
    rows.sort(key=lambda f: (
        f["local_port"] if isinstance(f["local_port"], int) else _SENT,
        f["pid"] if isinstance(f["pid"], int) else _SENT))
    doc["findings"] = rows
    return _finish(doc)
