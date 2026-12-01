# -*- coding: utf-8 -*-
"""textparse impl-1: notepad-style TSV snapshot write/parse/grep/sort/diff.

No DB. Reads the case fixture (processes + connections + orphans), normalizes
rows, writes <out>/snapshot.tsv with the fixed header, applies the fixture
parse_query to findings, and diffs snapshot_a vs snapshot_b when present.
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

TSV_HEADER = ["pid", "ppid", "name", "port", "uid", "status", "leftover"]
IMPL_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = IMPL_DIR.parents[1] / "_shared" / "fixtures"


def issue(error_class, message, pid=None, port=None, uid=None):
    return {"error_class": error_class, "message": message,
            "pid": pid, "port": port, "uid": uid}


def new_result(case):
    return {"tool": "textparse", "impl": "impl-1", "case": case,
            "ok": True, "error_class": None, "message": "",
            "pid": None, "port": None, "uid": None,
            "findings": [], "errors": [],
            "meta": {"elapsed_ms": 0, "strategy": "csv-tsv"}}


def _is_int_like(v):
    try:
        int(v)
        return True
    except (TypeError, ValueError):
        return False


def _row(pid, ppid, name, port, uid, status, leftover):
    return {"pid": int(pid), "ppid": ppid, "name": name, "port": port,
            "uid": uid, "status": status, "leftover": int(leftover)}


def normalize_fixture(fixture: dict, doc: dict) -> list[dict]:
    """Build TSV rows from fixture records; emit typed errors, never raise."""
    rows = []
    procs = fixture.get("processes") or []
    conns = fixture.get("connections") or []
    orphans = fixture.get("orphans") or []
    denied = set()
    for p in fixture.get("access_denied_pids") or []:
        if _is_int_like(p):
            denied.add(int(p))

    port_by_pid = {}
    state_by_pid = {}
    for i, c in enumerate(conns):
        if not isinstance(c, dict):
            doc["errors"].append(issue("schema", f"connections[{i}] is not an object"))
            continue
        lp = c.get("local_port")
        if lp is not None and not _is_int_like(lp):
            doc["errors"].append(issue(
                "schema", f"connections[{i}].local_port not an int: {lp!r}",
                pid=c.get("pid") if _is_int_like(c.get("pid")) else None))
            continue
        cpid = c.get("pid")
        if cpid is None:
            doc["errors"].append(issue("crash", f"connections[{i}] has null pid"))
            continue
        if not _is_int_like(cpid):
            doc["errors"].append(issue("schema", f"connections[{i}].pid not an int: {cpid!r}"))
            continue
        port_by_pid[int(cpid)] = int(lp) if lp is not None else None
        state_by_pid[int(cpid)] = c.get("state") or ""

    live_pids = set()
    for i, p in enumerate(procs):
        if not isinstance(p, dict):
            doc["errors"].append(issue("schema", f"processes[{i}] is not an object: {p!r}"))
            continue
        pid = p.get("pid")
        if pid is None:
            doc["errors"].append(issue("crash", f"processes[{i}] has null pid"))
            continue
        if not _is_int_like(pid):
            doc["errors"].append(issue("schema", f"processes[{i}].pid not an int: {pid!r}"))
            continue
        name = p.get("name")
        if name is not None and not isinstance(name, str):
            doc["errors"].append(issue("schema", f"processes[{i}].name not a string: {name!r}",
                                       pid=int(pid)))
            continue
        pid = int(pid)
        live_pids.add(pid)
        status = "AccessDenied" if pid in denied else (state_by_pid.get(pid) or "Running")
        rows.append(_row(pid, p.get("ppid"), name or "", port_by_pid.get(pid),
                         p.get("uid"), status, 0))
        if pid in denied:
            doc["errors"].append(issue("permission", f"access denied for pid {pid}",
                                       pid=pid, uid=p.get("uid")))

    for i, o in enumerate(orphans):
        if not isinstance(o, dict) or not _is_int_like(o.get("pid")):
            doc["errors"].append(issue("schema", f"orphans[{i}] malformed"))
            continue
        opid = int(o["pid"])
        port = port_by_pid.get(opid)
        rows.append(_row(opid, o.get("ppid"), o.get("name") or "", port,
                         o.get("uid"), state_by_pid.get(opid) or "Listen", 1))
        doc["errors"].append(issue(
            "zombie", f"pid {opid} not alive but still holds port {port}",
            pid=opid, port=port, uid=o.get("uid")))

    # leftover holders: a connection pid with no live process and no orphan row
    have = {r["pid"] for r in rows}
    for cpid, port in sorted(port_by_pid.items()):
        if cpid not in live_pids and cpid not in have:
            rows.append(_row(cpid, None, "", port, None,
                             state_by_pid.get(cpid) or "Listen", 1))
            doc["errors"].append(issue(
                "zombie", f"pid {cpid} holds port {port} but is not alive",
                pid=cpid, port=port))

    for re_ in fixture.get("raw_errors") or []:
        if not isinstance(re_, dict):
            doc["errors"].append(issue("schema", "raw_errors entry not an object"))
            continue
        text = re_.get("text")
        if not isinstance(text, str):
            doc["errors"].append(issue("schema", "raw_errors entry missing text"))
            continue
    return rows


def parse_tsv_lines(lines):
    """Yield row dicts from TSV text lines; silently skip malformed lines."""
    rows = []
    skipped = 0
    for rec in csv.reader(lines, delimiter="\t"):
        if not rec or rec == TSV_HEADER:
            continue
        if len(rec) != len(TSV_HEADER) or not _is_int_like(rec[0]):
            skipped += 1
            continue
        rows.append(dict(zip(TSV_HEADER, rec)))
    return rows, skipped


def write_snapshot(out_dir: Path, rows):
    path = out_dir / "snapshot.tsv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(TSV_HEADER)
        for r in sorted(rows, key=lambda r: (r["pid"] is None, r["pid"])):
            w.writerow([r["pid"], r["ppid"] if r["ppid"] is not None else "",
                        r["name"] or "", r["port"] if r["port"] is not None else "",
                        r["uid"] or "", r["status"] or "", r["leftover"]])


def apply_query(rows, query):
    out = list(rows)
    grep = (query or {}).get("grep")
    if grep:
        needle = str(grep)
        out = [r for r in out if any(needle in str(v) for v in r.values() if v is not None)]
    key = (query or {}).get("sort_by")
    if key in TSV_HEADER:
        def sk(r):
            v = r.get(key)
            return (0, int(v)) if _is_int_like(v) else (1, str(v or ""))
        out = sorted(out, key=sk)
    return out


def write_diff(out_dir: Path, fixture: dict) -> bool:
    a_name, b_name = fixture.get("snapshot_a"), fixture.get("snapshot_b")
    if not a_name or not b_name:
        return False
    try:
        a_rows, _ = parse_tsv_lines((FIXTURE_DIR / a_name).read_text(
            encoding="utf-8-sig").splitlines())
        b_rows, _ = parse_tsv_lines((FIXTURE_DIR / b_name).read_text(
            encoding="utf-8-sig").splitlines())
    except OSError as exc:
        return False
    amap = {int(r["pid"]): r for r in a_rows if _is_int_like(r.get("pid"))}
    bmap = {int(r["pid"]): r for r in b_rows if _is_int_like(r.get("pid"))}
    lines = []
    for pid in sorted(bmap.keys() - amap.keys()):
        lines.append(f"+ pid={pid} added: {bmap[pid]}")
    for pid in sorted(amap.keys() - bmap.keys()):
        lines.append(f"- pid={pid} removed: {amap[pid]}")
    for pid in sorted(amap.keys() & bmap.keys()):
        if amap[pid] != bmap[pid]:
            lines.append(f"~ pid={pid} changed: {amap[pid]} -> {bmap[pid]}")
    (out_dir / "diff.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def run_fixture_mode(args, out_dir: Path) -> dict:
    doc = new_result(args.case)
    t0 = time.perf_counter()
    try:
        fixture = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
    except Exception as exc:
        doc["errors"].append(issue("schema", f"fixture unreadable: {type(exc).__name__}"))
        doc["error_class"] = "schema"
        write_snapshot(out_dir, [])
        return doc

    timeout_ms = getattr(args, "timeout_ms", 800) or 800
    hang_ms = fixture.get("hang_ms") or 0
    if isinstance(hang_ms, (int, float)) and hang_ms > timeout_ms:
        doc["errors"].append(issue(
            "timeout", f"hang_ms {int(hang_ms)} exceeds timeout-ms {timeout_ms}; aborted"))
        doc["error_class"] = "timeout"

    rows = normalize_fixture(fixture, doc)

    skipped = 0
    for extra in fixture.get("tsv_extra_lines") or []:
        _, s = parse_tsv_lines([str(extra)])
        skipped += s
    doc["meta"]["skipped_tsv_lines"] = skipped

    write_snapshot(out_dir, rows)
    if write_diff(out_dir, fixture):
        doc["meta"]["diff"] = "diff.txt"

    doc["findings"] = apply_query(rows, fixture.get("parse_query"))
    if doc["errors"]:
        if doc["error_class"] is None:
            doc["error_class"] = doc["errors"][0]["error_class"]
        doc["message"] = doc["errors"][0]["message"]
        first = doc["errors"][0]
        doc["pid"], doc["port"], doc["uid"] = first.get("pid"), first.get("port"), first.get("uid")
    else:
        doc["message"] = f"{len(rows)} rows"
    doc["meta"]["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
    return doc


def run_live_mode(args, out_dir: Path) -> dict:
    doc = new_result(args.case or "live")
    doc["meta"]["strategy"] = "csv-tsv-live"
    rows = []
    try:
        import psutil
        conns = {}
        for c in psutil.net_connections(kind="tcp"):
            if c.pid is not None and c.laddr is not None:
                conns.setdefault(c.pid, (c.laddr.port, c.status))
        for p in psutil.process_iter(["pid", "ppid", "name", "username"]):
            info = p.info
            port, state = conns.get(info["pid"], (None, ""))
            rows.append(_row(info["pid"], info.get("ppid"), info.get("name") or "",
                             port, info.get("username"), state or "Running", 0))
        doc["message"] = f"{len(rows)} live rows"
    except Exception as exc:
        doc["errors"].append(issue("crash", f"live snapshot failed: {type(exc).__name__}"))
        doc["error_class"] = "crash"
        doc["message"] = doc["errors"][0]["message"]
    write_snapshot(out_dir, rows)
    doc["findings"] = rows[:200]
    return doc
