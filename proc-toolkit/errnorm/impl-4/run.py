# -*- coding: utf-8 -*-
"""errnorm impl-4: normalize crash/zombie/timeout/permission/schema into
a single JSON error record (result.json).

Strategy (D2): small normalizer stages chained into a pipeline (lib.py);
a record no stage claims falls through to `schema`. Structural scans of the
fixture (hang_ms, access_denied_pids, malformed process/connection rows,
orphan holders) also emit normalized errors. hang_ms > --timeout-ms emits
`timeout` without sleeping.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import (  # noqa: E402
    int_or_none, mkerr, normalize_raw_record,
)

TOOL = "errnorm"
IMPL = "impl-4"
STRATEGY = "pipeline+structural-scans; unmatched->schema"


def scan_hang(fixture: dict, timeout_ms: int) -> list:
    hang = int_or_none(fixture.get("hang_ms")) or 0
    if hang > timeout_ms:
        return [mkerr(
            "timeout",
            f"hang_ms {hang} exceeds --timeout-ms {timeout_ms}; timeout emitted without waiting",
        )]
    return []


def scan_denied(fixture: dict) -> list:
    out = []
    for p in fixture.get("access_denied_pids") or []:
        out.append(mkerr(
            "permission", f"access denied opening pid {p!r}", pid=int_or_none(p)))
    return out


def alive_pid_set(fixture: dict) -> set:
    alive = set()
    for proc in fixture.get("processes") or []:
        if not isinstance(proc, dict):
            continue
        if proc.get("alive") is False:
            continue
        pid_i = int_or_none(proc.get("pid"))
        if pid_i is not None:
            alive.add(pid_i)
    return alive


def dead_pid_set(fixture: dict) -> set:
    dead = set()
    for proc in fixture.get("processes") or []:
        if isinstance(proc, dict) and proc.get("alive") is False:
            pid_i = int_or_none(proc.get("pid"))
            if pid_i is not None:
                dead.add(pid_i)
    for o in fixture.get("orphans") or []:
        if isinstance(o, dict):
            pid_i = int_or_none(o.get("pid"))
            if pid_i is not None:
                dead.add(pid_i)
    return dead


def scan_processes(fixture: dict) -> list:
    out = []
    for proc in fixture.get("processes") or []:
        if not isinstance(proc, dict):
            out.append(mkerr(
                "schema",
                f"process record is not an object: {type(proc).__name__}"))
            continue
        uid = proc.get("uid") if isinstance(proc.get("uid"), str) else None
        pid = proc.get("pid")
        if pid is None or isinstance(pid, bool):
            missing = [k for k in ("pid", "name") if k not in proc]
            out.append(mkerr(
                "crash",
                f"process record unusable: null pid, missing keys {missing}; "
                "naive indexing raises",
                uid=uid))
            continue
        pid_i = int_or_none(pid)
        if pid_i is None:
            out.append(mkerr(
                "schema", f"process pid has wrong type: {pid!r}", uid=uid))
            continue
        if "name" in proc and proc["name"] is not None \
                and not isinstance(proc["name"], str):
            out.append(mkerr(
                "schema",
                f"process name has wrong type: {proc['name']!r}",
                pid=pid_i, uid=uid))
        for field in ("ppid", "thread_count", "priority"):
            if proc.get(field) is not None and int_or_none(proc[field]) is None:
                out.append(mkerr(
                    "schema",
                    f"process {field} has wrong type: {proc[field]!r}",
                    pid=pid_i, uid=uid))
    return out


def scan_connections(fixture: dict, alive: set) -> list:
    out = []
    for conn in fixture.get("connections") or []:
        if not isinstance(conn, dict):
            out.append(mkerr(
                "schema",
                f"connection record is not an object: {type(conn).__name__}"))
            continue
        port = int_or_none(conn.get("local_port"))
        if conn.get("local_port") is not None and port is None:
            out.append(mkerr(
                "schema",
                f"connection local_port has wrong type: {conn.get('local_port')!r}"))
        pid = conn.get("pid")
        if pid is None or isinstance(pid, bool):
            out.append(mkerr(
                "crash", "connection record has null pid", port=port))
            continue
        pid_i = int_or_none(pid)
        if pid_i is None:
            out.append(mkerr(
                "schema", f"connection pid has wrong type: {pid!r}", port=port))
            continue
        if alive is not None and pid_i not in alive:
            out.append(mkerr(
                "zombie",
                f"port {port} held by dead/orphan pid {pid_i}",
                pid=pid_i, port=port))
    return out


def scan_orphans(fixture: dict) -> list:
    out = []
    for o in fixture.get("orphans") or []:
        if not isinstance(o, dict):
            out.append(mkerr(
                "schema",
                f"orphan record is not an object: {type(o).__name__}"))
            continue
        out.append(mkerr(
            "zombie",
            f"orphan process {o.get('name') or '?'} pid {o.get('pid')} "
            f"alive={o.get('alive')}",
            pid=int_or_none(o.get("pid")),
            uid=o.get("uid") if isinstance(o.get("uid"), str) else None))
    return out


def normalize_fixture(fixture: dict, timeout_ms: int) -> list:
    if not isinstance(fixture, dict):
        return [mkerr("schema", "fixture root is not an object")]
    errors = []
    errors += scan_hang(fixture, timeout_ms)
    errors += scan_denied(fixture)
    errors += scan_processes(fixture)
    alive = alive_pid_set(fixture)
    errors += scan_connections(fixture, alive)
    errors += scan_orphans(fixture)
    ctx = {
        "denied": {p for p in
                   (int_or_none(x) for x in fixture.get("access_denied_pids") or [])
                   if p is not None},
        "dead": dead_pid_set(fixture),
    }
    for rec in fixture.get("raw_errors") or []:
        try:
            errors.append(normalize_raw_record(rec, ctx))
        except Exception as exc:
            errors.append(mkerr(
                "crash",
                f"normalizer raised on a record: {type(exc).__name__}: {exc}"))
    return errors


def gather_live() -> dict:
    """Optional read-only live probe (not part of Acceptance)."""
    fixture = {
        "case": "live", "processes": [], "connections": [],
        "orphans": [], "raw_errors": [], "hang_ms": 0,
        "access_denied_pids": [],
    }
    try:
        import psutil  # already installed on the demo-1 PC
    except Exception:
        fixture["raw_errors"].append(
            {"text": "live probe unavailable: psutil not importable"})
        return fixture
    for p in psutil.process_iter(["pid", "ppid", "name", "username"]):
        try:
            fixture["processes"].append({
                "pid": p.info.get("pid"),
                "ppid": p.info.get("ppid"),
                "name": p.info.get("name"),
                "uid": p.info.get("username"),
                "alive": True,
            })
        except Exception:
            fixture["raw_errors"].append(
                {"text": "live read failed on a process record", "pid": None})
    try:
        for c in psutil.net_connections(kind="inet"):
            if c.pid is None:
                continue  # kernel/other-owner socket: skip, never flag crash
            fixture["connections"].append({
                "proto": "tcp",
                "local_port": c.laddr.port if c.laddr else None,
                "pid": c.pid,
            })
    except Exception:
        fixture["raw_errors"].append(
            {"text": "Access is denied reading socket table", "code": 5})
    return fixture


def build_result(case: str, errors: list, elapsed_ms: int) -> dict:
    primary = errors[0] if errors else {}
    return {
        "tool": TOOL,
        "impl": IMPL,
        "case": case,
        "ok": True,
        "error_class": primary.get("error_class"),
        "message": primary.get("message", ""),
        "pid": primary.get("pid"),
        "port": primary.get("port"),
        "uid": primary.get("uid"),
        "findings": [],
        "errors": errors,
        "meta": {"elapsed_ms": elapsed_ms, "strategy": STRATEGY},
    }


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="errnorm impl-4")
    p.add_argument("--case", default="")
    p.add_argument("--fixture", default="")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    p.add_argument("--live", action="store_true")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    t0 = time.perf_counter()
    try:
        if args.live:
            fixture = gather_live()
        else:
            fixture = json.loads(
                Path(args.fixture).read_text(encoding="utf-8"))
        errors = normalize_fixture(fixture, args.timeout_ms)
        case = args.case or (fixture.get("case") if isinstance(fixture, dict) else "")
    except Exception as exc:
        # The impl itself must not die; report the failure as a crash record.
        errors = [mkerr(
            "crash", f"impl internal failure: {type(exc).__name__}: {exc}")]
        case = args.case or "crash"
    elapsed = int((time.perf_counter() - t0) * 1000)
    result = build_result(case, errors, elapsed)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
