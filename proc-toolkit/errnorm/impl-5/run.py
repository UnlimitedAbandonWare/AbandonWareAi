# -*- coding: utf-8 -*-
"""errnorm impl-5: normalize crash/zombie/timeout/permission/schema into a
single JSON error record (result.json).

Strategy (D2): weighted-evidence classifier in lib.py (score -> argmax with
fixed tie-break) over fixture raw_errors, plus structural validators over the
fixture (hang_ms, access_denied_pids, malformed process/connection rows,
orphan holders). hang_ms > --timeout-ms emits `timeout` without sleeping.
`--image-hook <path>` calls _shared/vision_hook.describe_screenshot (stub;
never prints key values, never calls JEV or paid APIs).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "_shared"))

from lib import ERROR_CLASSES, mkerr, normalize_raw_record, to_int  # noqa: E402

TOOL = "errnorm"
IMPL = "impl-5"
STRATEGY = "weighted-evidence argmax + structural validators; --image-hook stub"


def scan_hang(fixture, timeout_ms):
    hang = to_int(fixture.get("hang_ms")) or 0
    if hang > timeout_ms:
        return [mkerr(
            "timeout",
            f"hang_ms {hang} exceeds --timeout-ms {timeout_ms}; "
            "timeout emitted without waiting")]
    return []


def scan_denied(fixture):
    return [mkerr("permission", f"access denied opening pid {p!r}",
                  pid=to_int(p))
            for p in fixture.get("access_denied_pids") or []]


def pid_sets(fixture):
    alive, dead = set(), set()
    for proc in fixture.get("processes") or []:
        if not isinstance(proc, dict):
            continue
        pid = to_int(proc.get("pid"))
        if pid is None:
            continue
        (dead if proc.get("alive") is False else alive).add(pid)
    for o in fixture.get("orphans") or []:
        if isinstance(o, dict):
            pid = to_int(o.get("pid"))
            if pid is not None:
                dead.add(pid)
    return alive, dead


def scan_processes(fixture):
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
            out.append(mkerr(
                "crash",
                "process record unusable: null pid; naive indexing raises",
                uid=uid))
            continue
        pid_i = to_int(pid)
        if pid_i is None:
            out.append(mkerr("schema",
                             f"process pid has wrong type: {pid!r}", uid=uid))
            continue
        if "name" in proc and proc["name"] is not None \
                and not isinstance(proc["name"], str):
            out.append(mkerr("schema",
                             f"process name has wrong type: {proc['name']!r}",
                             pid=pid_i, uid=uid))
        for field in ("ppid", "thread_count", "priority"):
            if proc.get(field) is not None and to_int(proc[field]) is None:
                out.append(mkerr("schema",
                                 f"process {field} has wrong type: {proc[field]!r}",
                                 pid=pid_i, uid=uid))
    return out


def scan_connections(fixture, alive):
    out = []
    for conn in fixture.get("connections") or []:
        if not isinstance(conn, dict):
            out.append(mkerr(
                "schema",
                f"connection record is not an object: {type(conn).__name__}"))
            continue
        port = to_int(conn.get("local_port"))
        if conn.get("local_port") is not None and port is None:
            out.append(mkerr(
                "schema",
                f"connection local_port has wrong type: {conn.get('local_port')!r}"))
        pid = conn.get("pid")
        if pid is None or isinstance(pid, bool):
            out.append(mkerr("crash", "connection record has null pid",
                             port=port))
            continue
        pid_i = to_int(pid)
        if pid_i is None:
            out.append(mkerr("schema",
                             f"connection pid has wrong type: {pid!r}",
                             port=port))
            continue
        if pid_i not in alive:
            out.append(mkerr("zombie",
                             f"port {port} held by dead/orphan pid {pid_i}",
                             pid=pid_i, port=port))
    return out


def scan_orphans(fixture):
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
            pid=to_int(o.get("pid")),
            uid=o.get("uid") if isinstance(o.get("uid"), str) else None))
    return out


def normalize_fixture(fixture, timeout_ms):
    if not isinstance(fixture, dict):
        return [mkerr("schema", "fixture root is not an object")], {}
    errors = []
    errors += scan_hang(fixture, timeout_ms)
    errors += scan_denied(fixture)
    errors += scan_processes(fixture)
    alive, dead = pid_sets(fixture)
    errors += scan_connections(fixture, alive)
    errors += scan_orphans(fixture)
    ctx = {
        "denied": {p for p in (to_int(x) for x in
                               fixture.get("access_denied_pids") or [])
                   if p is not None},
        "dead": dead,
    }
    for rec in fixture.get("raw_errors") or []:
        try:
            errors.append(normalize_raw_record(rec, ctx))
        except Exception as exc:
            errors.append(mkerr(
                "crash",
                f"normalizer raised on a record: {type(exc).__name__}: {exc}"))
    return errors, ctx


def run_image_hook(image_path):
    """Call the _shared vision stub. Returns a sanitized dict (no key values)."""
    import vision_hook  # proc-toolkit/_shared/vision_hook.py (read-only)
    try:
        res = vision_hook.describe_screenshot(image_path)
    except Exception as exc:
        res = {"ok": False, "error_class": "crash",
               "message": f"image-hook raised: {type(exc).__name__}",
               "provider": None, "image_path": image_path}
    if not isinstance(res, dict):
        res = {"ok": False, "error_class": "schema",
               "message": "image-hook returned a non-object", "provider": None,
               "image_path": image_path}
    return res


def gather_live():
    """Optional read-only live probe (not part of Acceptance)."""
    fixture = {"case": "live", "processes": [], "connections": [],
               "orphans": [], "raw_errors": [], "hang_ms": 0,
               "access_denied_pids": []}
    try:
        import psutil  # already installed on the demo-1 PC
    except Exception:
        fixture["raw_errors"].append(
            {"text": "live probe unavailable: psutil not importable"})
        return fixture
    for p in psutil.process_iter(["pid", "ppid", "name", "username"]):
        try:
            fixture["processes"].append({
                "pid": p.info.get("pid"), "ppid": p.info.get("ppid"),
                "name": p.info.get("name"), "uid": p.info.get("username"),
                "alive": True})
        except Exception:
            fixture["raw_errors"].append(
                {"text": "live read failed on a process record", "pid": None})
    try:
        for c in psutil.net_connections(kind="inet"):
            if c.pid is None:
                continue
            fixture["connections"].append({
                "proto": "tcp",
                "local_port": c.laddr.port if c.laddr else None,
                "pid": c.pid})
    except Exception:
        fixture["raw_errors"].append(
            {"text": "Access is denied reading socket table", "code": 5})
    return fixture


def build_result(case, errors, elapsed_ms, hook_res=None):
    primary = errors[0] if errors else {}
    meta = {"elapsed_ms": elapsed_ms, "strategy": STRATEGY}
    if hook_res is not None:
        meta["image_hook"] = hook_res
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
        "meta": meta,
    }


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="errnorm impl-5")
    p.add_argument("--case", default="")
    p.add_argument("--fixture", default="")
    p.add_argument("--out", required=True)
    p.add_argument("--timeout-ms", type=int, default=800)
    p.add_argument("--image-hook", default="")
    p.add_argument("--live", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    t0 = time.perf_counter()
    hook_res = None
    try:
        if args.live:
            fixture = gather_live()
        else:
            fixture = json.loads(
                Path(args.fixture).read_text(encoding="utf-8"))
        errors, _ctx = normalize_fixture(fixture, args.timeout_ms)
        case = args.case or (fixture.get("case")
                             if isinstance(fixture, dict) else "")
    except Exception as exc:
        errors = [mkerr(
            "crash", f"impl internal failure: {type(exc).__name__}: {exc}")]
        case = args.case or "crash"
    if args.image_hook:
        hook_res = run_image_hook(args.image_hook)
        if hook_res.get("error_class") in ERROR_CLASSES:
            errors.append(mkerr(
                hook_res["error_class"],
                f"image-hook: {hook_res.get('message') or 'no message'}"))
    elapsed = int((time.perf_counter() - t0) * 1000)
    result = build_result(case, errors, elapsed, hook_res=hook_res)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
