# -*- coding: utf-8 -*-
"""proctree impl-4: PID/PPID tree, priority, thread count, per-name residual
counts, and parent-child loop detection (incl. PID reuse). Fixture-only,
read-only; never kills or suspends processes.
"""
from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path

ERROR_CLASSES = ("crash", "zombie", "timeout", "permission", "schema")


def _err(errors: list, klass: str, message: str, pid=None, port=None, uid=None) -> None:
    item = {"error_class": klass, "message": message}
    if pid is not None:
        item["pid"] = pid
    if port is not None:
        item["port"] = port
    if uid is not None:
        item["uid"] = uid
    errors.append(item)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _collect_records(fixture: dict, errors: list) -> list[tuple[dict, bool]]:
    """Return [(record, alive)] for structurally valid process/orphan rows."""
    out: list[tuple[dict, bool]] = []
    procs = fixture.get("processes")
    if not isinstance(procs, list):
        _err(errors, "schema", "fixture.processes is not a list")
        procs = []
    for rec in procs:
        if not isinstance(rec, dict):
            _err(errors, "schema", f"process record not an object: {type(rec).__name__}")
            continue
        pid = rec.get("pid")
        if pid is None:
            _err(errors, "crash", "process record with null/missing pid", uid=rec.get("uid"))
            continue
        if not _is_int(pid):
            _err(errors, "schema", f"pid not an int: {pid!r}")
            continue
        name = rec.get("name")
        if name is not None and not isinstance(name, str):
            _err(errors, "schema", f"name not a string: {name!r}", pid=pid)
            continue
        ppid = rec.get("ppid")
        if ppid is not None and not _is_int(ppid):
            _err(errors, "schema", f"ppid not an int: {ppid!r}", pid=pid)
            continue
        out.append((rec, bool(rec.get("alive", True))))
    orphans = fixture.get("orphans")
    if isinstance(orphans, list):
        for rec in orphans:
            if not isinstance(rec, dict) or not _is_int(rec.get("pid")):
                _err(errors, "schema", "orphan record invalid (missing int pid)")
                continue
            out.append((rec, False))
    elif orphans is not None:
        _err(errors, "schema", "fixture.orphans is not a list")
    return out


def _check_connections(fixture: dict, errors: list) -> list[int]:
    """Validate connection records; return pids referenced by connections."""
    conn_pids: list[int] = []
    conns = fixture.get("connections")
    if conns is None:
        return conn_pids
    if not isinstance(conns, list):
        _err(errors, "schema", "fixture.connections is not a list")
        return conn_pids
    for conn in conns:
        if not isinstance(conn, dict):
            _err(errors, "schema", "connection record not an object")
            continue
        lp = conn.get("local_port")
        if lp is not None and not _is_int(lp):
            _err(errors, "schema", f"local_port not an int: {lp!r}")
        cpid = conn.get("pid")
        if cpid is None:
            continue
        if not _is_int(cpid):
            _err(errors, "schema", f"connection pid not an int: {cpid!r}")
            continue
        conn_pids.append(cpid)
    return conn_pids


def _map_raw_errors(fixture: dict, errors: list) -> None:
    for raw in fixture.get("raw_errors") or []:
        if not isinstance(raw, dict):
            _err(errors, "schema", "raw_errors item not an object")
            continue
        text = raw.get("text")
        pid = raw.get("pid") if _is_int(raw.get("pid")) else None
        port = raw.get("port") if _is_int(raw.get("port")) else None
        if not isinstance(text, str) or not text.strip():
            _err(errors, "schema", "raw_errors item missing text", pid=pid, port=port)
            continue
        low = text.lower()
        if "denied" in low or "winerror 5" in low:
            _err(errors, "permission", text, pid=pid, port=port)
        elif "zombie" in low or "orphan" in low or "not running" in low:
            _err(errors, "zombie", text, pid=pid, port=port)
        elif "deadline" in low or "timeout" in low or "timed out" in low:
            _err(errors, "timeout", text, pid=pid, port=port)
        elif "exception" in low or "null pid" in low or "crash" in low:
            _err(errors, "crash", text, pid=pid, port=port)


def _find_cycles(parent: dict[int, int | None]) -> set[int]:
    """Mark pids that sit on a parent-child loop. A chain that revisits a pid
    marks every node from the first revisit onward (covers PID-reuse loops)."""
    in_cycle: set[int] = set()
    for start in parent:
        seen: dict[int, int] = {}
        cur = start
        order = 0
        while cur is not None and cur in parent:
            if cur in seen:
                chain = list(seen.keys())
                in_cycle.update(chain[seen[cur]:])
                break
            seen[cur] = order
            order += 1
            cur = parent.get(cur)
    return in_cycle


def _findings(records: list[tuple[dict, bool]]) -> list[dict]:
    # residual_count = count of not-alive records sharing the same name
    residuals: Counter = Counter()
    for rec, alive in records:
        name = rec.get("name")
        if not alive and name:
            residuals[name] += 1

    # pid -> record map; prefer alive records on pid reuse, keep every row in
    # findings so orphan pids stay visible.
    pmap: dict[int, dict] = {}
    for rec, alive in records:
        pid = rec["pid"]
        if pid not in pmap or alive:
            pmap[pid] = rec
    parent = {pid: rec.get("ppid") for pid, rec in pmap.items()}
    in_cycle = _find_cycles(parent)

    out = []
    for rec, alive in records:
        pid = rec["pid"]
        name = rec.get("name")
        out.append({
            "pid": pid,
            "ppid": rec.get("ppid"),
            "name": name,
            "priority": rec.get("priority"),
            "thread_count": rec.get("thread_count"),
            "uid": rec.get("uid"),
            "residual_count": residuals.get(name or "", 0),
            "in_cycle": pid in in_cycle,
            "alive": alive,
        })
    out.sort(key=lambda f: (f["pid"] is None, f["pid"] or 0))
    return out


def build_result(case: str, impl: str, findings: list, errors: list,
                 elapsed_ms: int, strategy: str) -> dict:
    classes = [e["error_class"] for e in errors if e.get("error_class") in ERROR_CLASSES]
    primary = case if case in classes else (classes[0] if classes else None)
    return {
        "tool": "proctree",
        "impl": impl,
        "case": case,
        "ok": True,
        "error_class": primary,
        "message": f"{len(errors)} detected issue(s); {len(findings)} finding(s)",
        "pid": None,
        "port": None,
        "uid": None,
        "findings": findings,
        "errors": errors,
        "meta": {"elapsed_ms": elapsed_ms, "strategy": strategy},
    }


def run_fixture_case(case: str, fixture_path: str, out_dir: str,
                     timeout_ms: int, impl: str) -> Path:
    t0 = time.perf_counter()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    errors: list = []
    findings: list = []

    try:
        fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    except Exception as exc:
        fixture = {}
        _err(errors, "schema", f"fixture unreadable/invalid JSON: {type(exc).__name__}")

    if not isinstance(fixture, dict):
        fixture = {}
        _err(errors, "schema", "fixture root is not an object")

    hang_ms = fixture.get("hang_ms") or 0
    if not isinstance(hang_ms, (int, float)) or isinstance(hang_ms, bool):
        _err(errors, "schema", f"hang_ms not numeric: {hang_ms!r}")
        hang_ms = 0

    denied = set()
    for p in fixture.get("access_denied_pids") or []:
        if _is_int(p):
            denied.add(p)
        else:
            _err(errors, "schema", f"access_denied_pids entry not an int: {p!r}")

    timed_out = hang_ms > timeout_ms
    if timed_out:
        # do not actually sleep hang_ms
        _err(errors, "timeout",
             f"hang_ms {hang_ms} exceeds --timeout-ms {timeout_ms}; aborted wait")

    records = _collect_records(fixture, errors)
    conn_pids = _check_connections(fixture, errors)
    findings = _findings(records)
    _map_raw_errors(fixture, errors)

    alive_pids = {rec["pid"] for rec, alive in records if alive}
    all_pids = {rec["pid"] for rec, _ in records}
    for rec, alive in records:
        if not alive:
            _err(errors, "zombie",
                 f"pid {rec['pid']} ({rec.get('name') or '?'}) not alive; residual record",
                 pid=rec["pid"], uid=rec.get("uid"))
    for cpid in conn_pids:
        if cpid not in alive_pids and cpid not in all_pids:
            _err(errors, "zombie",
                 f"connection held by pid {cpid} with no live process record",
                 pid=cpid)

    for p in sorted(denied):
        _err(errors, "permission",
             f"access denied opening pid {p} (still reporting allowed pids)", pid=p)

    elapsed = int((time.perf_counter() - t0) * 1000)
    doc = build_result(case, impl, findings, errors, elapsed,
                       "groupby-name-residuals+parent-walk-cycle")
    result_path = out / "result.json"
    result_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    return result_path


def run_live(out_dir: str, impl: str) -> Path:
    """Optional live read via psutil (read-only; no kill/suspend/nice)."""
    t0 = time.perf_counter()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    errors: list = []
    records: list[tuple[dict, bool]] = []
    try:
        import psutil
        for pr in psutil.process_iter(
                ["pid", "ppid", "name", "num_threads", "username"]):
            try:
                info = pr.info
                records.append(({
                    "pid": info.get("pid"),
                    "ppid": info.get("ppid"),
                    "name": info.get("name"),
                    "priority": None,
                    "thread_count": info.get("num_threads"),
                    "uid": info.get("username"),
                    "alive": True,
                }, True))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            except Exception:
                continue
    except Exception as exc:
        _err(errors, "crash", f"psutil snapshot failed: {type(exc).__name__}")

    findings = _findings(records)
    elapsed = int((time.perf_counter() - t0) * 1000)
    doc = build_result("schema", impl, findings, errors, elapsed, "live-psutil")
    doc["case"] = "schema"
    result_path = out / "result.json"
    result_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    return result_path
