# -*- coding: utf-8 -*-
"""errnorm impl-1: normalize crash/zombie/timeout/permission/schema into
a single JSON error record (result.json).

Strategy (D2): keyword-dictionary scoring for raw_errors text (lib.py) plus
structural scans of the fixture — hang_ms > --timeout-ms emits `timeout`
without sleeping; access_denied_pids emit `permission`; malformed records
emit `schema`; dead pid holding a port emits `zombie`; null-pid records
emit `crash`.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import int_or_none, mkerr, normalize_raw_record  # noqa: E402

TOOL = "errnorm"
IMPL = "impl-1"
STRATEGY = "keyword-dict scoring + structural scans"


def scan_process(proc) -> list:
    if not isinstance(proc, dict):
        return [mkerr("schema",
                      f"process record is not an object: {type(proc).__name__}")]
    uid = proc.get("uid") if isinstance(proc.get("uid"), str) else None
    pid = proc.get("pid")
    if pid is None or isinstance(pid, bool):
        return [mkerr("crash",
                      "process record has null pid; naive indexing raises",
                      uid=uid)]
    pid_i = int_or_none(pid)
    if pid_i is None:
        return [mkerr("schema", f"process pid has wrong type: {pid!r}", uid=uid)]
    out = []
    if "name" in proc and proc["name"] is not None \
            and not isinstance(proc["name"], str):
        out.append(mkerr("schema",
                         f"process name has wrong type: {proc['name']!r}",
                         pid=pid_i, uid=uid))
    for field in ("ppid", "thread_count", "priority"):
        if proc.get(field) is not None and int_or_none(proc[field]) is None:
            out.append(mkerr(
                "schema", f"process {field} has wrong type: {proc[field]!r}",
                pid=pid_i, uid=uid))
    return out


def scan_connection(conn, alive: set) -> list:
    if not isinstance(conn, dict):
        return [mkerr("schema",
                      f"connection record is not an object: {type(conn).__name__}")]
    out = []
    port = int_or_none(conn.get("local_port"))
    if conn.get("local_port") is not None and port is None:
        out.append(mkerr(
            "schema",
            f"connection local_port has wrong type: {conn.get('local_port')!r}"))
    pid = conn.get("pid")
    if pid is None or isinstance(pid, bool):
        out.append(mkerr("crash", "connection record has null pid", port=port))
        return out
    pid_i = int_or_none(pid)
    if pid_i is None:
        out.append(mkerr("schema",
                         f"connection pid has wrong type: {pid!r}", port=port))
    elif pid_i not in alive:
        out.append(mkerr("zombie",
                         f"port {port} held by dead/orphan pid {pid_i}",
                         pid=pid_i, port=port))
    return out


def scan_orphan(o) -> list:
    if not isinstance(o, dict):
        return [mkerr("schema",
                      f"orphan record is not an object: {type(o).__name__}")]
    return [mkerr(
        "zombie",
        f"orphan process {o.get('name') or '?'} pid {o.get('pid')} "
        f"alive={o.get('alive')}",
        pid=int_or_none(o.get("pid")),
        uid=o.get("uid") if isinstance(o.get("uid"), str) else None)]


def normalize_fixture(fixture, timeout_ms: int) -> list:
    if not isinstance(fixture, dict):
        return [mkerr("schema", "fixture root is not an object")]
    errors = []
    hang = int_or_none(fixture.get("hang_ms")) or 0
    if hang > timeout_ms:
        errors.append(mkerr(
            "timeout",
            f"hang_ms {hang} exceeds --timeout-ms {timeout_ms}; "
            "timeout emitted without waiting"))
    for p in fixture.get("access_denied_pids") or []:
        errors.append(mkerr("permission",
                            f"access denied opening pid {p!r}",
                            pid=int_or_none(p)))
    alive = set()
    for proc in fixture.get("processes") or []:
        if isinstance(proc, dict) and proc.get("alive") is not False:
            pid_i = int_or_none(proc.get("pid"))
            if pid_i is not None:
                alive.add(pid_i)
    for proc in fixture.get("processes") or []:
        errors += scan_process(proc)
    for conn in fixture.get("connections") or []:
        errors += scan_connection(conn, alive)
    for o in fixture.get("orphans") or []:
        errors += scan_orphan(o)
    for rec in fixture.get("raw_errors") or []:
        try:
            errors.append(normalize_raw_record(rec))
        except Exception as exc:
            errors.append(mkerr(
                "crash",
                f"normalizer raised on a record: {type(exc).__name__}: {exc}"))
    return errors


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
    p = argparse.ArgumentParser(prog="errnorm impl-1")
    p.add_argument("--case", default="")
    p.add_argument("--fixture", default="")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    t0 = time.perf_counter()
    try:
        fixture = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        errors = normalize_fixture(fixture, args.timeout_ms)
        case = args.case or (fixture.get("case")
                             if isinstance(fixture, dict) else "")
    except Exception as exc:
        errors = [mkerr("crash",
                        f"impl internal failure: {type(exc).__name__}: {exc}")]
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
