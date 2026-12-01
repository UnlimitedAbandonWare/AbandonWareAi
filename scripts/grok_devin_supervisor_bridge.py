#!/usr/bin/env python3
"""grok_devin_supervisor_bridge.py — Grok CLI bridge onto the Antigravity DevinSupervisor
and the devin_sub batch/approval observers.

Wraps existing read-side APIs without copying their private locking:
  - scripts/agy_devin_supervisor.py: DevinSupervisor fleet circumstances,
    management pass, lock reaping, live watch (pulse / manage / reap / watch).
  - grokbot-tools/devin-sub/devin_sub.py: approval_rollup and batch_status
    passive views that never tick or advance the subagent queue
    (approvals / batch).

Every subcommand prints a compact table capped at 25 lines by default, or a
single JSON object (JSONL event stream for `watch`) with --json. The bridge
never answers approval prompts, never kills processes, and never writes to
dispatch state.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

TABLE_LINE_CAP = 25
ACTIVE_CODES = ("RUNNING_ACTIVE", "STALLED", "HOT_LOOP", "AWAITING_APPROVAL")
TERMINAL_CODES = ("COMPLETED_PASS", "COMPLETED_FAIL", "INTERRUPTED")
FALLBACK_DEVIN_SUB = Path(r"C:\Users\nninn\grokbot-tools\devin-sub\devin_sub.py")


@lru_cache(maxsize=1)
def _supervisor_module():
    """Import the sibling supervisor module only when a view needs it."""
    import agy_devin_supervisor

    return agy_devin_supervisor


def _devin_sub_path() -> Path:
    override = os.environ.get("GROK_DEVIN_SUB_PATH") or os.environ.get("DEVIN_SUB_PATH")
    if override:
        return Path(override)
    try:
        return Path(_supervisor_module().DEFAULT_DISPATCH_DIR).parent / "devin-sub" / "devin_sub.py"
    except Exception:
        return FALLBACK_DEVIN_SUB


@lru_cache(maxsize=1)
def _devin_sub_module():
    """Lazy-load devin_sub.py by path, mirroring agy_devin_supervisor._approval_reader."""
    path = _devin_sub_path()
    spec = importlib.util.spec_from_file_location("grok_devin_sub", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load devin_sub module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _clip_table(lines: List[str], cap: int = TABLE_LINE_CAP) -> List[str]:
    if len(lines) <= cap:
        return lines
    kept = lines[: cap - 1]
    kept.append(f"... (+{len(lines) - cap + 1} more lines truncated)")
    return kept


def _emit(payload: Dict[str, Any], table: Sequence[str], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in _clip_table(list(table)):
            print(line)


def _circ_field(c: Any, name: str, default: Any = None) -> Any:
    return getattr(c, name, default)


def _circumstance_row(c: Any) -> List[str]:
    name = _circ_field(c, "brief_name") or _circ_field(c, "name", "?")
    if name == "unknown":
        name = _circ_field(c, "name", "?")
    name = str(name)
    if len(name) > 36:
        name = name[:33] + "..."
    desc = str(_circ_field(c, "circumstance_desc", ""))
    if len(desc) > 38:
        desc = desc[:35] + "..."
    return [
        name,
        str(_circ_field(c, "circumstance_code", "UNKNOWN")),
        str(_circ_field(c, "total_steps", 0)),
        f"{float(_circ_field(c, 'cache_pct', 0.0) or 0.0):.1f}",
        desc,
    ]


def _pulse_table(circumstances: Sequence[Any]) -> List[str]:
    lines = ["Run / Brief | Circumstance | Steps | Cache% | Detail"]
    for c in circumstances:
        lines.append(" | ".join(_circumstance_row(c)))
    active = sum(1 for c in circumstances if _circ_field(c, "circumstance_code") in ACTIVE_CODES)
    lines.append(f"tracked={len(circumstances)} active={active}")
    return lines


def cmd_pulse(supervisor: Any, as_json: bool = False) -> int:
    circumstances = list(supervisor.get_fleet_circumstances())
    data = [
        {
            "run": _circ_field(c, "name"),
            "brief": _circ_field(c, "brief_name"),
            "pid": _circ_field(c, "pid"),
            "status": _circ_field(c, "status"),
            "code": _circ_field(c, "circumstance_code"),
            "desc": _circ_field(c, "circumstance_desc"),
            "steps": _circ_field(c, "total_steps"),
            "cachePct": _circ_field(c, "cache_pct"),
            "idleSec": _circ_field(c, "idle_sec"),
            "elapsedMin": _circ_field(c, "elapsed_min"),
        }
        for c in circumstances
    ]
    active = sum(1 for c in circumstances if _circ_field(c, "circumstance_code") in ACTIVE_CODES)
    payload = {
        "ok": True,
        "command": "pulse",
        "tracked": len(circumstances),
        "active": active,
        "circumstances": data,
    }
    _emit(payload, _pulse_table(circumstances), as_json)
    return 0


def _manage_table(result: Dict[str, Any]) -> List[str]:
    lines = [
        f"tracked={result.get('total_tracked', 0)} active={result.get('active_count', 0)} "
        f"stalled={result.get('stalled_count', 0)} hot_loop={result.get('hot_loop_count', 0)} "
        f"completed={result.get('completed_count', 0)}",
        "Run | Code | Steps | Detail",
    ]
    for item in result.get("circumstances", []):
        desc = str(item.get("desc", ""))
        if len(desc) > 40:
            desc = desc[:37] + "..."
        lines.append(f"{item.get('brief', '?')} | {item.get('code', '?')} | {item.get('steps', 0)} | {desc}")
    lines.append("reap done; fleet state recorded")
    return lines


def cmd_manage(supervisor: Any, as_json: bool = False) -> int:
    result = supervisor.perform_management_pass()
    payload = {"ok": True, "command": "manage", "result": result}
    _emit(payload, _manage_table(result), as_json)
    return 0


def cmd_reap(supervisor: Any, as_json: bool = False, force: bool = True) -> int:
    rc = supervisor.reap_stale_and_dead_locks(force=force)
    ok = rc == 0
    payload = {"ok": ok, "command": "reap", "reapExitCode": rc, "force": force}
    table = [f"reap exit={rc} force={force}", "dead locks archived" if ok else "reap reported a nonzero exit"]
    _emit(payload, table, as_json)
    return 0 if ok else 1


def _approvals_table(rollup: Dict[str, Any]) -> List[str]:
    lines = [
        f"runs={rollup.get('runCount', 0)} observed={rollup.get('observedRequests', 0)} "
        f"pending={rollup.get('observedPendingRequests', 0)} pendingCmd={rollup.get('observedPendingCommandRequests', 0)}",
        "Run | Status | Pending | PendingCmd",
    ]
    for row in rollup.get("runs", []):
        lines.append(
            f"{row.get('run_id', '?')} | {row.get('status', '?')} | "
            f"{row.get('observedPendingRequests', 0)} | {row.get('observedPendingCommandRequests', 0)}"
        )
    return lines


def cmd_approvals(
    run_ids: Optional[Sequence[str]] = None,
    acp_trace: Optional[str] = None,
    as_json: bool = False,
    devin_sub: Any = None,
) -> int:
    ds = devin_sub if devin_sub is not None else _devin_sub_module()
    if run_ids:
        rollup = ds.approval_rollup(list(run_ids))
        ok = bool(rollup.get("ok"))
        payload = {"ok": ok, "command": "approvals", "result": rollup}
        table = _approvals_table(rollup) if ok else [f"approvals failed: {rollup.get('reason', 'unknown')}"]
        _emit(payload, table, as_json)
        return 0 if ok else 1
    if acp_trace:
        observation = ds.observe_approvals(acp_trace)
        payload = {"ok": True, "command": "approvals", "result": observation}
        table = [
            f"status={observation.get('status')} observed={observation.get('observedRequests', 0)} "
            f"pending={observation.get('observedPendingRequests', 0)} pendingCmd={observation.get('observedPendingCommandRequests', 0)}"
        ]
        _emit(payload, table, as_json)
        return 0
    payload = {"ok": False, "command": "approvals", "reason": "run_id or acp_trace required"}
    _emit(payload, ["approvals needs --run-id <id> (repeatable) or an acp_trace path"], as_json)
    return 1


def _batch_table(result: Dict[str, Any]) -> List[str]:
    counts = result.get("counts", {})
    lines = [
        f"requested={counts.get('requested', 0)} registered={counts.get('registered', 0)} "
        f"queued={counts.get('queued', 0)} started={counts.get('started', 0)} terminal={counts.get('terminal', 0)} "
        f"returned={counts.get('returned', 0)} accepted={counts.get('accepted', 0)}",
        "Run | State | Term | Accept | Acceptance | Verdict",
    ]
    for row in result.get("runs", []):
        lines.append(
            f"{row.get('run_id', '?')} | {row.get('state', '?')} | {int(bool(row.get('terminal')))} | "
            f"{int(bool(row.get('accepted')))} | {row.get('acceptanceStatus', '?')} | {row.get('verdict') or row.get('reason') or '-'}"
        )
    return lines


def cmd_batch(
    run_ids: Optional[Sequence[str]] = None,
    as_json: bool = False,
    devin_sub: Any = None,
) -> int:
    if not run_ids:
        payload = {"ok": False, "command": "batch", "reason": "at least one --run-id required"}
        _emit(payload, ["batch needs --run-id <id> (repeatable)"], as_json)
        return 1
    ds = devin_sub if devin_sub is not None else _devin_sub_module()
    result = ds.batch_status(list(run_ids))
    ok = bool(result.get("ok"))
    payload = {"ok": ok, "command": "batch", "result": result}
    table = _batch_table(result) if ok else [f"batch failed: {result.get('reason', 'unknown')}"]
    _emit(payload, table, as_json)
    return 0 if ok else 1


def _find_target(circumstances: Sequence[Any], target: str) -> Optional[Any]:
    needle = target.lower().strip()
    for c in circumstances:
        if (
            needle in str(_circ_field(c, "name", "")).lower()
            or needle in str(_circ_field(c, "brief_name", "")).lower()
            or (_circ_field(c, "pid") and str(_circ_field(c, "pid")) == needle)
        ):
            return c
    return None


def _watch_json(
    supervisor: Any,
    target: str,
    timeout_sec: int,
    poll_sec: int,
    clock=time.time,
    sleep=time.sleep,
) -> int:
    last_sig = None
    t0 = clock()
    while clock() - t0 < timeout_sec:
        c = _find_target(supervisor.get_fleet_circumstances(), target)
        if c is None:
            sig = ("waiting",)
            if sig != last_sig:
                last_sig = sig
                print(json.dumps({"ok": True, "watch": "waiting", "target": target}, ensure_ascii=False))
        else:
            code = _circ_field(c, "circumstance_code", "")
            if _circ_field(c, "is_terminal") or code in TERMINAL_CODES:
                passed = code == "COMPLETED_PASS"
                exit_code = _circ_field(c, "exit_code")
                print(json.dumps({
                    "ok": passed, "final": True, "run": _circ_field(c, "name"),
                    "code": code, "exitCode": exit_code, "verdict": _circ_field(c, "verdict") or None,
                }, ensure_ascii=False))
                return 0 if passed else int(exit_code or 1)
            sig = (_circ_field(c, "circumstance_code"), _circ_field(c, "total_steps"), _circ_field(c, "circumstance_desc"))
            if sig != last_sig:
                last_sig = sig
                print(json.dumps({
                    "ok": True,
                    "run": _circ_field(c, "name"),
                    "code": _circ_field(c, "circumstance_code"),
                    "desc": _circ_field(c, "circumstance_desc"),
                    "steps": _circ_field(c, "total_steps"),
                    "elapsedMin": _circ_field(c, "elapsed_min"),
                }, ensure_ascii=False))
        sleep(poll_sec)
    print(json.dumps({"ok": False, "final": True, "watch": "timeout", "target": target, "timeoutSec": timeout_sec}, ensure_ascii=False))
    return 8


def cmd_watch(supervisor: Any, target: str, timeout_sec: int = 1200, poll_sec: int = 5, as_json: bool = False) -> int:
    if as_json:
        return _watch_json(supervisor, target, timeout_sec, poll_sec)
    return supervisor.watch_run(target, timeout_sec=timeout_sec, poll_sec=poll_sec)


def _self_test_checks() -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []

    def record(name: str, fn) -> None:
        try:
            fn()
            checks.append({"name": name, "ok": True})
        except Exception as exc:  # noqa: BLE001 - report, never raise, in self-test
            checks.append({"name": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"})

    def check_supervisor_import() -> None:
        mod = _supervisor_module()
        for attr in ("DevinSupervisor", "DevinCircumstance", "cmd_pulse"):
            if not hasattr(mod, attr):
                raise AttributeError(f"agy_devin_supervisor missing {attr}")

    def check_devin_sub_import() -> None:
        mod = _devin_sub_module()
        for attr in ("approval_rollup", "batch_status"):
            if not hasattr(mod, attr):
                raise AttributeError(f"devin_sub missing {attr}")

    def check_table_cap() -> None:
        class Fake:
            name = "fake"
            brief_name = "fake-brief"
            pid = 0
            status = "unknown"
            circumstance_code = "RUNNING_ACTIVE"
            circumstance_desc = "synthetic"
            total_steps = 1
            cache_pct = 0.0
            idle_sec = 0.0
            elapsed_min = 0.0
            exit_code = None
            verdict = ""
            is_terminal = False

        lines = _clip_table(_pulse_table([Fake() for _ in range(60)]))
        if len(lines) > TABLE_LINE_CAP:
            raise AssertionError(f"table cap violated: {len(lines)} lines")

    def check_json_roundtrip() -> None:
        parsed = json.loads(json.dumps({"ok": True, "command": "self-test"}, ensure_ascii=False))
        if parsed.get("ok") is not True:
            raise AssertionError("json roundtrip lost ok flag")

    def check_parser() -> None:
        parser = _build_parser()
        for cmd in ("pulse", "manage", "reap", "approvals", "batch", "watch", "self-test"):
            args = parser.parse_args([cmd] + (["--json"] if cmd != "watch" else ["t", "--json"]))
            if args.command != cmd:
                raise AssertionError(f"parser misrouted {cmd}")

    record("supervisor_import", check_supervisor_import)
    record("devin_sub_import", check_devin_sub_import)
    record("table_cap", check_table_cap)
    record("json_roundtrip", check_json_roundtrip)
    record("parser_routes", check_parser)
    return checks


def cmd_self_test(as_json: bool = False) -> int:
    checks = _self_test_checks()
    ok = all(c["ok"] for c in checks)
    payload = {"ok": ok, "command": "self-test", "checks": checks}
    table = ["self-test " + ("OK" if ok else "FAIL")]
    table += [f"{c['name']}: {'ok' if c['ok'] else 'FAIL ' + str(c.get('detail', ''))}" for c in checks]
    _emit(payload, table, as_json)
    return 0 if ok else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Grok CLI bridge: DevinSupervisor pulse/manage/reap/watch + devin_sub approvals/batch views"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("pulse", help="Fleet circumstance overview")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("manage", help="One management pass (reap + fleet audit)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("reap", help="Reap dead locks and stale singletons")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-force", dest="force", action="store_false", default=True)

    p = sub.add_parser("approvals", help="Passive approval rollup for exact run IDs or one acp trace")
    p.add_argument("acp_trace", nargs="?", default=None)
    p.add_argument("--run-id", dest="run_ids", action="append", default=[])
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("batch", help="Passive batch progress view for exact run IDs")
    p.add_argument("--run-id", dest="run_ids", action="append", default=[])
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("watch", help="Watch one run until terminal; --json streams JSONL events")
    p.add_argument("target")
    p.add_argument("--timeout", type=int, default=1200)
    p.add_argument("--poll", type=int, default=5)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("self-test", help="Offline sanity check of the bridge")
    p.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "self-test":
            return cmd_self_test(as_json=args.json)
        if args.command == "approvals":
            return cmd_approvals(run_ids=args.run_ids, acp_trace=args.acp_trace, as_json=args.json)
        if args.command == "batch":
            return cmd_batch(run_ids=args.run_ids, as_json=args.json)

        supervisor = _supervisor_module().DevinSupervisor()
        if args.command == "pulse":
            return cmd_pulse(supervisor, as_json=args.json)
        if args.command == "manage":
            return cmd_manage(supervisor, as_json=args.json)
        if args.command == "reap":
            return cmd_reap(supervisor, as_json=args.json, force=args.force)
        if args.command == "watch":
            return cmd_watch(supervisor, args.target, timeout_sec=args.timeout, poll_sec=args.poll, as_json=args.json)
        return 2
    except Exception as exc:  # noqa: BLE001 - surface bridge errors as JSON, never a stack dump
        print(json.dumps({"ok": False, "command": args.command, "reason": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
