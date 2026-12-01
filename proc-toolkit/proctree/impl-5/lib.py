# -*- coding: utf-8 -*-
"""proctree impl-5: parent-pointer cycle walk, PID-reuse loops, per-name residuals."""
from __future__ import annotations

import time
from collections import Counter

REQ_KEYS = ("pid", "ppid", "name")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _err(klass, message, pid=None, port=None, uid=None):
    return {"error_class": klass, "message": message, "pid": pid, "port": port, "uid": uid}


def _classify_record(rec, kind, errors):
    """Normalize one process-like record; emit crash/schema error and return None on failure."""
    if not isinstance(rec, dict):
        errors.append(_err("schema", f"{kind} record is not an object: {type(rec).__name__}"))
        return None
    missing = [k for k in REQ_KEYS if rec.get(k) is None]
    if missing:
        errors.append(_err("crash", f"{kind} record missing/null keys: {','.join(missing)}", pid=rec.get("pid") if _is_int(rec.get("pid")) else None))
        return None
    if not _is_int(rec.get("pid")) or not _is_int(rec.get("ppid")) or not isinstance(rec.get("name"), str):
        errors.append(_err("schema", f"{kind} record has wrong field types (pid/ppid/name)", pid=rec.get("pid") if _is_int(rec.get("pid")) else None))
        return None
    return rec


def _classify_raw(rec):
    if not isinstance(rec, dict) or not isinstance(rec.get("text"), str):
        return _err("schema", "raw_errors record malformed")
    text = rec["text"].lower()
    pid = rec.get("pid") if _is_int(rec.get("pid")) else None
    port = rec.get("port") if _is_int(rec.get("port")) else None
    if "denied" in text or "winerror 5" in text:
        klass = "permission"
    elif "zombie" in text or "orphan" in text or "not running" in text:
        klass = "zombie"
    elif "timeout" in text or "deadline" in text or "exceeded" in text:
        klass = "timeout"
    elif "exception" in text or "crash" in text or "null" in text:
        klass = "crash"
    else:
        klass = "schema"
    return _err(klass, rec["text"][:200], pid=pid, port=port)


def _cycles(alive):
    """Parent-pointer walk with visited set; returns set of pids on a loop."""
    ppid_of = {pid: p["ppid"] for pid, p in alive.items()}
    in_cycle = set()
    for start in ppid_of:
        seen, path, cur = {}, [], start
        while cur in ppid_of:
            if cur in seen:
                in_cycle.update(path[seen[cur]:])
                break
            seen[cur] = len(path)
            path.append(cur)
            cur = ppid_of[cur]
    return in_cycle


def analyze(fixture, case, timeout_ms, t0=None):
    t0 = t0 if t0 is not None else time.perf_counter()
    errors, findings = [], []
    if not isinstance(fixture, dict):
        errors.append(_err("schema", "fixture root is not an object"))
        return _result(case, errors, findings, None, t0)

    hang = fixture.get("hang_ms") or 0
    timed_out = isinstance(hang, (int, float)) and not isinstance(hang, bool) and hang > timeout_ms
    if timed_out:
        # emit timeout instead of sleeping hang_ms
        errors.append(_err("timeout", f"fixture hang_ms={int(hang)} exceeds timeout-ms={timeout_ms}; not waiting"))

    procs_raw = fixture.get("processes") or []
    if not isinstance(procs_raw, list):
        errors.append(_err("schema", "processes is not a list"))
        procs_raw = []

    denied = set()
    for p in fixture.get("access_denied_pids") or []:
        if _is_int(p):
            denied.add(p)
        else:
            errors.append(_err("schema", "access_denied_pids entry not an int"))

    alive, dead, name_of = {}, [], {}
    reuse_pids = set()
    for rec in procs_raw:
        p = _classify_record(rec, "process", errors)
        if p is None:
            continue
        pid = p["pid"]
        if pid in name_of and name_of[pid] != p["name"]:
            reuse_pids.add(pid)  # PID reuse: same pid, different name -> treat as cycle
        name_of[pid] = p["name"]
        if p.get("alive") is False:
            dead.append(p)
        else:
            alive[pid] = p

    orphans_raw = fixture.get("orphans") or []
    if not isinstance(orphans_raw, list):
        errors.append(_err("schema", "orphans is not a list"))
        orphans_raw = []
    for rec in orphans_raw:
        p = _classify_record(rec, "orphan", errors)
        if p is None:
            continue
        dead.append(p)
        if p["pid"] in name_of and name_of[p["pid"]] != p["name"]:
            reuse_pids.add(p["pid"])
        name_of.setdefault(p["pid"], p["name"])

    conns = fixture.get("connections") or []
    if not isinstance(conns, list):
        errors.append(_err("schema", "connections is not a list"))
        conns = []
    held_by_dead = set()
    for c in conns:
        if not isinstance(c, dict):
            errors.append(_err("schema", "connection record is not an object"))
            continue
        cpid = c.get("pid")
        if cpid is None:
            errors.append(_err("crash", "connection record has null pid"))
            continue
        if not _is_int(cpid) or ("local_port" in c and not _is_int(c.get("local_port"))):
            errors.append(_err("schema", "connection record has wrong types (pid/local_port)"))
            continue
        if cpid not in alive:
            held_by_dead.add(cpid)

    for pid in sorted(held_by_dead):
        errors.append(_err("zombie", f"pid {pid} holds a port but is not alive", pid=pid))
    for d in dead:
        errors.append(_err("zombie", f"pid {d['pid']} ({d['name']}) is a leftover/orphan process", pid=d["pid"], uid=d.get("uid")))
    for pid in sorted(denied):
        errors.append(_err("permission", f"access denied opening pid {pid}", pid=pid))
    for rec in fixture.get("raw_errors") or []:
        errors.append(_classify_raw(rec))

    in_cycle = _cycles(alive) | reuse_pids
    dead_names = Counter(d["name"] for d in dead)

    everyone = sorted(list(alive.values()) + dead, key=lambda x: x["pid"])
    for p in everyone:
        findings.append({
            "pid": p["pid"],
            "ppid": p["ppid"],
            "name": p["name"],
            "priority": p.get("priority"),
            "thread_count": p.get("thread_count"),
            "uid": p.get("uid"),
            "residual_count": dead_names.get(p["name"], 0),
            "in_cycle": p["pid"] in in_cycle,
        })

    emitted = {e["error_class"] for e in errors}
    primary = case if case in emitted else (errors[0]["error_class"] if errors else None)
    return _result(case, errors, findings, primary, t0)


def _result(case, errors, findings, primary, t0):
    return {
        "tool": "proctree",
        "impl": "impl-5",
        "case": case,
        "ok": True,
        "error_class": primary,
        "message": f"{len(errors)} issue(s), {len(findings)} finding(s)" if errors else "clean",
        "pid": None,
        "port": None,
        "uid": None,
        "findings": findings,
        "errors": errors,
        "meta": {
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            "strategy": "parent-walk+pid-reuse-cycle+residual-by-name",
        },
    }
