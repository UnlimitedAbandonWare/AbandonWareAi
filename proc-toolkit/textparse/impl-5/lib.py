# -*- coding: utf-8 -*-
"""textparse impl-5: notepad TSV snapshot store.

Strategy: atomic write (temp file + os.replace) for snapshot.tsv / diff.txt /
result.json, and a pid-keyed diff between fixture snapshot_a / snapshot_b.
Rows are dicts keyed by the fixed header; typed values derived only where
needed so notepad-friendly text round-trips unchanged.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

TSV_FIELDS = ("pid", "ppid", "name", "port", "uid", "status", "leftover")
IMPL_DIR = Path(__file__).resolve().parent
FIXTURE_DIR = IMPL_DIR.parents[1] / "_shared" / "fixtures"


def issue(error_class, message, pid=None, port=None, uid=None):
    return {"error_class": error_class, "message": message,
            "pid": pid, "port": port, "uid": uid}


def new_result(case):
    return {"tool": "textparse", "impl": "impl-5", "case": case,
            "ok": True, "error_class": None, "message": "",
            "pid": None, "port": None, "uid": None,
            "findings": [], "errors": [],
            "meta": {"elapsed_ms": 0, "strategy": "atomic-write+pid-keyed-diff"}}


def _int_or_none(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def atomic_write_text(path: Path, text: str):
    """Write via sibling temp file then os.replace (atomic on same volume)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    os.replace(tmp, path)


def _row(pid, ppid=None, name="", port=None, uid=None, status="", leftover=0):
    return {"pid": pid, "ppid": ppid, "name": name, "port": port,
            "uid": uid, "status": status, "leftover": leftover}


def parse_tsv_lines(lines):
    """split('\\t') parse against the fixed header. Returns (rows, skipped)."""
    rows, skipped = [], 0
    for line in lines:
        if line is None:
            continue
        parts = str(line).rstrip("\r\n").split("\t")
        if parts == list(TSV_FIELDS):
            continue
        if len(parts) != len(TSV_FIELDS) or _int_or_none(parts[0]) is None:
            skipped += 1
            continue
        rows.append(dict(zip(TSV_FIELDS, parts)))
    return rows, skipped


def render_tsv(rows):
    def cell(v):
        return "" if v is None else str(v)
    out = ["\t".join(TSV_FIELDS)]
    for r in sorted(rows, key=lambda r: (r["pid"] is None, r["pid"])):
        out.append("\t".join(cell(r.get(k)) for k in TSV_FIELDS))
    return "\n".join(out) + "\n"


def write_snapshot(out_dir: Path, rows):
    atomic_write_text(out_dir / "snapshot.tsv", render_tsv(rows))


def build_rows(fixture, errors):
    """Normalize fixture processes/connections/orphans into TSV row dicts."""
    rows = []
    procs = fixture.get("processes") or []
    conns = fixture.get("connections") or []
    orphans = fixture.get("orphans") or []
    denied = {p for p in (_int_or_none(x) for x in (fixture.get("access_denied_pids") or []))
              if p is not None}

    port_by_pid, state_by_pid = {}, {}
    for i, c in enumerate(conns):
        if not isinstance(c, dict):
            errors.append(issue("schema", f"connections[{i}] is not an object"))
            continue
        lp, cpid = c.get("local_port"), c.get("pid")
        if lp is not None and _int_or_none(lp) is None:
            errors.append(issue("schema", f"connections[{i}].local_port not an int: {lp!r}"))
            continue
        if cpid is None:
            errors.append(issue("crash", f"connections[{i}] has null pid"))
            continue
        if _int_or_none(cpid) is None:
            errors.append(issue("schema", f"connections[{i}].pid not an int: {cpid!r}"))
            continue
        port_by_pid[int(cpid)] = _int_or_none(lp)
        state_by_pid[int(cpid)] = c.get("state") or ""

    live = set()
    for i, p in enumerate(procs):
        if not isinstance(p, dict):
            errors.append(issue("schema", f"processes[{i}] is not an object: {p!r}"))
            continue
        pid = p.get("pid")
        if pid is None:
            errors.append(issue("crash", f"processes[{i}] has null pid"))
            continue
        if _int_or_none(pid) is None:
            errors.append(issue("schema", f"processes[{i}].pid not an int: {pid!r}"))
            continue
        name = p.get("name")
        if name is not None and not isinstance(name, str):
            errors.append(issue("schema", f"processes[{i}].name not a string: {name!r}",
                                pid=int(pid)))
            continue
        pid = int(pid)
        live.add(pid)
        status = "AccessDenied" if pid in denied else (state_by_pid.get(pid) or "Running")
        rows.append(_row(pid, _int_or_none(p.get("ppid")), name or "",
                         port_by_pid.get(pid), p.get("uid"), status, 0))
        if pid in denied:
            errors.append(issue("permission", f"access denied for pid {pid}",
                                pid=pid, uid=p.get("uid")))

    have = {r["pid"] for r in rows}
    for i, o in enumerate(orphans):
        if not isinstance(o, dict) or _int_or_none(o.get("pid")) is None:
            errors.append(issue("schema", f"orphans[{i}] malformed"))
            continue
        opid = int(o["pid"])
        port = port_by_pid.get(opid)
        if opid not in have:
            rows.append(_row(opid, _int_or_none(o.get("ppid")), o.get("name") or "",
                             port, o.get("uid"), state_by_pid.get(opid) or "Listen", 1))
            have.add(opid)
        else:
            for r in rows:
                if r["pid"] == opid:
                    r["leftover"] = 1
        errors.append(issue("zombie", f"pid {opid} not alive but still holds port {port}",
                            pid=opid, port=port, uid=o.get("uid")))

    for cpid in sorted(port_by_pid):
        if cpid not in live and cpid not in have:
            rows.append(_row(cpid, None, "", port_by_pid[cpid], None,
                             state_by_pid.get(cpid) or "Listen", 1))
            have.add(cpid)
            errors.append(issue("zombie", f"pid {cpid} holds port {port_by_pid[cpid]} but is not alive",
                                pid=cpid, port=port_by_pid[cpid]))

    for re_ in fixture.get("raw_errors") or []:
        if not isinstance(re_, dict) or not isinstance(re_.get("text"), str):
            errors.append(issue("schema", "raw_errors entry missing text"))
    return rows


def apply_query(rows, query):
    out = list(rows)
    grep = (query or {}).get("grep")
    if grep:
        needle = str(grep)
        out = [r for r in out if any(needle in str(v) for v in r.values() if v is not None)]
    key = (query or {}).get("sort_by")
    if key in TSV_FIELDS:
        out = sorted(out, key=lambda r: (_int_or_none(r.get(key)) is None,
                                         _int_or_none(r.get(key)) or 0,
                                         str(r.get(key) or "")))
    return out


def diff_snapshot_texts(a_text, b_text):
    """Pid-keyed diff of two TSV snapshots. Returns diff body lines."""
    a_rows, _ = parse_tsv_lines(a_text.splitlines())
    b_rows, _ = parse_tsv_lines(b_text.splitlines())
    amap = {int(r["pid"]): r for r in a_rows}
    bmap = {int(r["pid"]): r for r in b_rows}
    lines = [f"+ pid={p} added: {bmap[p]}" for p in sorted(bmap.keys() - amap.keys())]
    lines += [f"- pid={p} removed: {amap[p]}" for p in sorted(amap.keys() - bmap.keys())]
    lines += [f"~ pid={p} changed: {amap[p]} -> {bmap[p]}"
              for p in sorted(amap.keys() & bmap.keys()) if amap[p] != bmap[p]]
    return lines


def write_diff(out_dir: Path, fixture):
    a_name, b_name = fixture.get("snapshot_a"), fixture.get("snapshot_b")
    if not a_name or not b_name:
        return False
    try:
        a_text = (FIXTURE_DIR / a_name).read_text(encoding="utf-8-sig")
        b_text = (FIXTURE_DIR / b_name).read_text(encoding="utf-8-sig")
    except OSError:
        return False
    lines = diff_snapshot_texts(a_text, b_text)
    atomic_write_text(out_dir / "diff.txt", "\n".join(lines) + "\n")
    return True


def run_fixture_case(case, fixture_path, out_dir: Path, timeout_ms):
    doc = new_result(case)
    try:
        fixture = json.loads(Path(fixture_path).read_text(encoding="utf-8"))
    except Exception as exc:
        doc["errors"].append(issue("schema", f"fixture unreadable: {type(exc).__name__}"))
        doc["error_class"] = "schema"
        write_snapshot(out_dir, [])
        return doc

    hang_ms = fixture.get("hang_ms") or 0
    if isinstance(hang_ms, (int, float)) and hang_ms > timeout_ms:
        doc["errors"].append(issue("timeout",
            f"hang_ms {int(hang_ms)} exceeds timeout-ms {timeout_ms}; aborted without sleeping"))
        doc["error_class"] = "timeout"

    errors = []
    rows = build_rows(fixture, errors)
    doc["errors"].extend(errors)

    skipped = sum(parse_tsv_lines([str(x)])[1]
                  for x in (fixture.get("tsv_extra_lines") or []))
    doc["meta"]["skipped_tsv_lines"] = skipped

    write_snapshot(out_dir, rows)
    if write_diff(out_dir, fixture):
        doc["meta"]["diff"] = "diff.txt"

    doc["findings"] = apply_query(rows, fixture.get("parse_query"))
    if doc["errors"]:
        if doc["error_class"] is None:
            doc["error_class"] = doc["errors"][0]["error_class"]
        first = doc["errors"][0]
        doc["message"] = first["message"]
        doc["pid"], doc["port"], doc["uid"] = first.get("pid"), first.get("port"), first.get("uid")
    else:
        doc["message"] = f"{len(rows)} rows"
    return doc


def run_live(out_dir: Path):
    doc = new_result("live")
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
            rows.append(_row(info["pid"], _int_or_none(info.get("ppid")),
                             info.get("name") or "", port, info.get("username"),
                             state or "Running", 0))
        doc["message"] = f"{len(rows)} live rows"
    except Exception as exc:
        doc["errors"].append(issue("crash", f"live snapshot failed: {type(exc).__name__}"))
        doc["error_class"] = "crash"
        doc["message"] = doc["errors"][0]["message"]
    write_snapshot(out_dir, rows)
    doc["findings"] = rows[:200]
    return doc
