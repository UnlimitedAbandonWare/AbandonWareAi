# -*- coding: utf-8 -*-
"""proctree impl-2 core: fixture parsing, DFS cycle detection, error classes."""
from __future__ import annotations

import json
import time
from pathlib import Path

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")


def _int_or_none(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _classify_raw_error(item):
    """Map a raw_errors record onto one of the five classes."""
    if not isinstance(item, dict):
        return "schema", "malformed raw_errors record (not an object)", None
    text = item.get("text")
    pid = _int_or_none(item.get("pid"))
    if not isinstance(text, str) or not text.strip():
        return "schema", "raw_errors record without text", pid
    low = text.lower()
    if "denied" in low or "winerror 5" in low:
        return "permission", text, pid
    if "zombie" in low or "orphan" in low or "not running" in low:
        return "zombie", text, pid
    if "deadline" in low or "timeout" in low or "exceeded" in low or "hang" in low:
        return "timeout", text, pid
    if "exception" in low or "crash" in low or "null pid" in low or "unhandled" in low:
        return "crash", text, pid
    return "schema", "unclassifiable raw_errors text: " + text[:80], pid


def _parse_process_record(rec, errors):
    """Validate one fixture process record. Returns (pid, clean_dict) or (None, None)."""
    if not isinstance(rec, dict):
        errors.append({
            "error_class": "schema",
            "message": "process record is not an object: %r" % (rec,)[:120],
        })
        return None, None
    pid_raw = rec.get("pid", None)
    if pid_raw is None:
        errors.append({
            "error_class": "crash",
            "message": "process record with null/missing pid would raise on naive indexing",
        })
        return None, None
    pid = _int_or_none(pid_raw)
    if pid is None:
        errors.append({
            "error_class": "schema",
            "message": "process record pid not an int: %r" % (pid_raw,)[:120],
        })
        return None, None
    name = rec.get("name")
    if name is not None and not isinstance(name, str):
        errors.append({
            "error_class": "schema",
            "message": "process record name not a string: %r" % (name,)[:120],
            "pid": pid,
        })
        name = None
    clean = {
        "pid": pid,
        "ppid": _int_or_none(rec.get("ppid")),
        "name": name if isinstance(name, str) else None,
        "priority": _int_or_none(rec.get("priority")),
        "thread_count": _int_or_none(rec.get("thread_count")),
        "uid": rec.get("uid") if isinstance(rec.get("uid"), str) else None,
        "alive": bool(rec.get("alive", True)),
    }
    return pid, clean


def find_cycle_pids(parent):
    """DFS with an explicit recursion stack over pid -> ppid edges.

    Marks every pid that sits on a parent-child loop, including
    PID-reuse loops (a pid that is its own ancestor).
    """
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {pid: WHITE for pid in parent}
    in_cycle = set()
    for start in parent:
        if color[start] != WHITE:
            continue
        stack = []
        node = start
        while node is not None and color.get(node, BLACK) == WHITE:
            color[node] = GRAY
            stack.append(node)
            node = parent.get(node)
        if node is not None and color.get(node) == GRAY and node in stack:
            in_cycle.update(stack[stack.index(node):])
        for n in stack:
            color[n] = BLACK
    return in_cycle


def analyze(fixture, timeout_ms):
    """Run the proctree analysis over a loaded fixture dict.

    Returns (findings, errors) where findings rows carry
    pid/ppid/name/priority/thread_count/uid/residual_count/in_cycle.
    """
    errors = []
    findings = []
    records = {}
    dead = []

    if not isinstance(fixture, dict):
        errors.append({"error_class": "schema", "message": "fixture is not an object"})
        return findings, errors

    hang_ms = fixture.get("hang_ms") or 0
    try:
        hang_ms = float(hang_ms)
    except (TypeError, ValueError):
        hang_ms = 0.0
    if hang_ms > float(timeout_ms):
        errors.append({
            "error_class": "timeout",
            "message": "fixture hang_ms %.0f exceeds --timeout-ms %d; not sleeping" % (hang_ms, timeout_ms),
        })

    for pid in fixture.get("access_denied_pids") or []:
        pid_int = _int_or_none(pid)
        err = {
            "error_class": "permission",
            "message": "access denied opening process %r" % (pid,),
        }
        if pid_int is not None:
            err["pid"] = pid_int
        errors.append(err)

    processes = fixture.get("processes") or []
    if not isinstance(processes, list):
        errors.append({"error_class": "schema", "message": "processes is not a list"})
        processes = []
    for rec in processes:
        pid, clean = _parse_process_record(rec, errors)
        if pid is None:
            continue
        records[pid] = clean
        if not clean["alive"]:
            dead.append(clean)

    orphans = fixture.get("orphans") or []
    if not isinstance(orphans, list):
        errors.append({"error_class": "schema", "message": "orphans is not a list"})
        orphans = []
    for rec in orphans:
        pid, clean = _parse_process_record(rec, errors)
        if pid is None:
            continue
        clean["alive"] = False
        if pid not in records:
            records[pid] = clean
            dead.append(clean)

    alive_pids = {pid for pid, r in records.items() if r["alive"]}
    dead_pids = set(records) - alive_pids

    conns = fixture.get("connections") or []
    if not isinstance(conns, list):
        errors.append({"error_class": "schema", "message": "connections is not a list"})
        conns = []
    for conn in conns:
        if not isinstance(conn, dict):
            errors.append({"error_class": "schema", "message": "connection record is not an object"})
            continue
        cpid = _int_or_none(conn.get("pid"))
        cport = conn.get("local_port")
        if cpid is None:
            klass = "crash" if conn.get("pid") is None else "schema"
            errors.append({
                "error_class": klass,
                "message": "connection record pid null/invalid: %r" % (conn.get("pid"),)[:120],
            })
            continue
        if cport is not None and _int_or_none(cport) is None:
            errors.append({
                "error_class": "schema",
                "message": "connection local_port not an int: %r" % (cport,)[:120],
                "pid": cpid,
            })
        if cpid in dead_pids or (cpid not in records and cpid not in alive_pids):
            errors.append({
                "error_class": "zombie",
                "message": "pid %d still holds port %r but is not alive" % (cpid, cport),
                "pid": cpid,
            })

    for d in dead:
        errors.append({
            "error_class": "zombie",
            "message": "leftover/orphan process pid %d (%s) not alive" % (d["pid"], d["name"]),
            "pid": d["pid"],
        })

    for item in fixture.get("raw_errors") or []:
        klass, msg, pid = _classify_raw_error(item)
        err = {"error_class": klass, "message": msg}
        if pid is not None:
            err["pid"] = pid
        errors.append(err)

    parent = {pid: r["ppid"] for pid, r in records.items() if r["ppid"] is not None}
    in_cycle = find_cycle_pids(parent)

    name_dead = {}
    for d in dead:
        if d["name"]:
            name_dead[d["name"]] = name_dead.get(d["name"], 0) + 1

    for pid in sorted(records):
        r = records[pid]
        findings.append({
            "pid": pid,
            "ppid": r["ppid"],
            "name": r["name"],
            "priority": r["priority"],
            "thread_count": r["thread_count"],
            "uid": r["uid"],
            "residual_count": name_dead.get(r["name"], 0) if r["name"] else 0,
            "in_cycle": pid in in_cycle,
        })
    return findings, errors


def build_result(case, impl, findings, errors, elapsed_ms):
    error_class = errors[0]["error_class"] if errors else None
    return {
        "tool": "proctree",
        "impl": impl,
        "case": case,
        "ok": True,
        "error_class": error_class,
        "message": errors[0]["message"] if errors else "",
        "pid": None,
        "port": None,
        "uid": None,
        "findings": findings,
        "errors": errors,
        "meta": {"elapsed_ms": elapsed_ms, "strategy": "dfs-recursion-stack"},
    }


def run_fixture_case(case, fixture_path, out_dir, timeout_ms, impl):
    t0 = time.perf_counter()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    except Exception as exc:
        fixture = {}
        errors = [{"error_class": "schema", "message": "fixture unreadable: %s" % type(exc).__name__}]
        findings = []
    else:
        findings, errors = analyze(fixture, timeout_ms)
    elapsed = int((time.perf_counter() - t0) * 1000)
    doc = build_result(case, impl, findings, errors, elapsed)
    (out / "result.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return doc


def run_live(out_dir, impl):
    """Optional live snapshot via psutil (not part of Acceptance)."""
    t0 = time.perf_counter()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    findings, errors = [], []
    try:
        import psutil
    except Exception:
        psutil = None
    if psutil is None:
        errors.append({"error_class": "schema", "message": "psutil unavailable for --live"})
    else:
        records = {}
        for p in psutil.process_iter(["pid", "ppid", "name", "num_threads"]):
            try:
                info = p.info
                pid = info.get("pid")
                if pid is None:
                    continue
                records[pid] = {
                    "pid": pid,
                    "ppid": info.get("ppid"),
                    "name": info.get("name"),
                    "priority": None,
                    "thread_count": info.get("num_threads"),
                    "uid": None,
                    "alive": True,
                }
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        parent = {pid: r["ppid"] for pid, r in records.items() if r["ppid"] is not None}
        in_cycle = find_cycle_pids(parent)
        for pid in sorted(records):
            r = records[pid]
            findings.append({
                "pid": pid,
                "ppid": r["ppid"],
                "name": r["name"],
                "priority": r["priority"],
                "thread_count": r["thread_count"],
                "uid": r["uid"],
                "residual_count": 0,
                "in_cycle": pid in in_cycle,
            })
    elapsed = int((time.perf_counter() - t0) * 1000)
    doc = build_result("schema", impl, findings, errors, elapsed)
    doc["case"] = "schema"
    (out / "result.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return doc
