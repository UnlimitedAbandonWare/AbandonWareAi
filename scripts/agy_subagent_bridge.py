#!/usr/bin/env python3
"""Antigravity commander bridge for Grok CLI and routed multi-agent subagents.

Enforces Antigravity Account Protection (2026-12-01): never spawns Antigravity
as a child process or accesses ~/.gemini/antigravity auth; coordinates atomically
through commander_ownership_guard.py with commander='antigravity' and emits <2.4KB receipts.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import uuid
from typing import Any

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cli_subagent_interface import ErrorClass, SubagentTaskSpec  # noqa: E402
import commander_ownership_guard as guard  # noqa: E402
import grok_cli_policy as grok_pol  # noqa: E402
import grok_provider_adapter as grok_adapter  # noqa: E402
import grok_subagent_receipt as receipt_mod  # noqa: E402
import subagent_router as router  # noqa: E402

DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
MAX_BRIDGE_BYTES = 2400


def _compact_receipt(payload: dict[str, Any], cap: int = MAX_BRIDGE_BYTES) -> dict[str, Any]:
    out = dict(payload)
    for drop_key in ("snapshots", "argv", "stdout"):
        out.pop(drop_key, None)
    if len(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > cap:
        if isinstance(out.get("summary"), str):
            out["summary"] = out["summary"][:360]
    return out


def agy_status(root: Path = REPO_ROOT, *, store_dir: Path = DEFAULT_STORE) -> dict[str, Any]:
    snaps = router.default_health_snapshots(root)
    active = guard.list_commander_runs(store_dir=store_dir, active_only=True)
    out = {
        "ok": True,
        "commander": "antigravity",
        "antigravityChildSpawnBlocked": True,
        "grok": snaps["grok"].to_dict(),
        "devin": snaps["devin"].to_dict(),
        "sol": snaps["sol"].to_dict(),
        "activeCommanderRuns": len(active),
    }
    for extra in ("junie", "rule_breaker", "antigravity_cli"):
        if extra in snaps:
            out[extra] = snaps[extra].to_dict()
    return out


def agy_route(
    *,
    goal: str,
    access: str = "read-only",
    allowed_paths: list[str] | None = None,
    task_class: str = "",
    difficulty: str = "medium",
    devin_state: dict[str, Any] | None = None,
    root: Path = REPO_ROOT,
) -> dict[str, Any]:
    spec = SubagentTaskSpec(
        goal=goal,
        access=access,
        allowed_paths=allowed_paths or [],
        task_class=task_class,
        difficulty=difficulty,
        commander="antigravity",
    )
    snaps = router.default_health_snapshots(root, devin_state=devin_state)
    res = router.route_task(spec, snapshots=snaps, root=root)
    res["commander"] = "antigravity"
    return _compact_receipt(res)


def agy_run_subagent(
    *,
    goal: str,
    provider: str = "auto",
    access: str = "read-only",
    allowed_paths: list[str] | None = None,
    acceptance: list[str] | None = None,
    context: str = "",
    model: str = "",
    session_id: str = "",
    resume: bool = False,
    fork_session: bool = False,
    max_turns: int = 20,
    timeout_sec: int = 180,
    dry_run: bool = False,
    replaces_run_id: str = "",
    devin_state: dict[str, Any] | None = None,
    root: Path = REPO_ROOT,
    store_dir: Path = DEFAULT_STORE,
) -> dict[str, Any]:
    """Route (if provider=='auto'), acquire atomic dual-commander guard, and execute Grok CLI subagent."""
    spec = SubagentTaskSpec(
        goal=goal,
        access=access,
        allowed_paths=allowed_paths or [],
        acceptance=acceptance or ["verify"],
        context=context,
        model=model,
        commander="antigravity",
        session_id=session_id,
        resume=resume,
        fork_session=fork_session,
        max_turns=max_turns,
        timeout_sec=timeout_sec,
        dry_run=dry_run,
        replaces_run_id=replaces_run_id,
    )
    groq_ok, groq_reason = grok_pol.check_groq_prohibition(prompt=goal + "\n" + context, model=model)
    if not groq_ok:
        return {
            "ok": False, "commander": "antigravity", "provider": provider,
            "errorClass": ErrorClass.GROQ_API_FORBIDDEN.value, "reason": groq_reason, "providerAttempts": 0,
        }

    chosen = provider.strip().lower()
    route_info: dict[str, Any] | None = None
    if chosen in ("", "auto"):
        snaps = router.default_health_snapshots(root, devin_state=devin_state)
        route_info = router.route_task(spec, snapshots=snaps, root=root)
        if not route_info.get("ok"):
            return _compact_receipt({"ok": False, "commander": "antigravity", **route_info, "providerAttempts": 0})
        chosen = str(route_info["provider"])

    if chosen != "grok":
        return _compact_receipt({
            "ok": True,
            "commander": "antigravity",
            "routedProvider": chosen,
            "routeReason": (route_info or {}).get("reason", "explicit_provider"),
            "fallbackChain": (route_info or {}).get("fallbackChain", []),
            "handoffRequired": True,
            "providerAttempts": 0,
        })

    run_token = f"agy-grok-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    guard_res = guard.begin_commander_run(
        work_identity=spec.work_identity(),
        run_id=run_token,
        commander="antigravity",
        provider="grok",
        access=spec.access,
        allowed_paths=spec.allowed_paths,
        replaces_run_id=replaces_run_id,
        store_dir=store_dir,
    )
    if not guard_res.get("ok"):
        return _compact_receipt({
            "ok": False,
            "commander": "antigravity",
            "provider": "grok",
            "providerAttempts": 0,
            **guard_res,
        })

    try:
        res = grok_adapter.run_task(
            task=goal + ("\n\n" + context if context else ""),
            project=root,
            access=spec.access,
            allowed_paths=spec.allowed_paths,
            worker=f"agy-{run_token}",
            commander="antigravity",
            model=model,
            max_turns=max_turns,
            timeout=timeout_sec,
            session_id=session_id,
            resume=resume,
            fork_session=fork_session,
            store=store_dir,
            dry_run=dry_run,
            replaces_run_id=replaces_run_id,
        )
        final_state = res.get("state") or ("DONE" if res.get("ok") else "FAILED")
        if dry_run:
            final_state = "DONE"
        guard.finish_commander_run(
            run_id=run_token,
            state=str(final_state),
            reason=str(res.get("reason") or ""),
            store_dir=store_dir,
        )
        if route_info:
            res["routeReason"] = route_info.get("reason")
        res["guardRunId"] = run_token
        return _compact_receipt(res)
    except Exception as exc:
        guard.finish_commander_run(
            run_id=run_token,
            state="REMOTE_STATE_UNKNOWN",
            reason=type(exc).__name__,
            store_dir=store_dir,
        )
        return {
            "ok": False,
            "commander": "antigravity",
            "provider": "grok",
            "guardRunId": run_token,
            "errorClass": ErrorClass.REMOTE_STATE_UNKNOWN.value,
            "reason": f"bridge_exception:{type(exc).__name__}",
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Antigravity -> Grok CLI & subagent bridge")
    sp = ap.add_subparsers(dest="cmd")

    st = sp.add_parser("status")
    st.add_argument("--root", default=str(REPO_ROOT))
    st.add_argument("--store", default=str(DEFAULT_STORE))

    rt = sp.add_parser("route")
    rt.add_argument("--goal", required=True)
    rt.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    rt.add_argument("--allowed-path", action="append", default=[])
    rt.add_argument("--task-class", default="")
    rt.add_argument("--difficulty", default="medium")
    rt.add_argument("--devin-saturated", action="store_true")
    rt.add_argument("--root", default=str(REPO_ROOT))

    rn = sp.add_parser("run")
    rn.add_argument("--goal", required=True)
    rn.add_argument("--provider", default="grok")
    rn.add_argument("--access", choices=("read-only", "edit"), default="read-only")
    rn.add_argument("--allowed-path", action="append", default=[])
    rn.add_argument("--accept", action="append", default=[])
    rn.add_argument("--context", default="")
    rn.add_argument("--model", default="")
    rn.add_argument("--session-id", default="")
    rn.add_argument("--resume", action="store_true")
    rn.add_argument("--fork-session", action="store_true")
    rn.add_argument("--max-turns", type=int, default=20)
    rn.add_argument("--timeout", type=int, default=180)
    rn.add_argument("--dry-run", action="store_true")
    rn.add_argument("--replaces", default="")
    rn.add_argument("--devin-saturated", action="store_true")
    rn.add_argument("--root", default=str(REPO_ROOT))
    rn.add_argument("--store", default=str(DEFAULT_STORE))

    args = ap.parse_args(argv)
    if args.cmd == "status":
        out = agy_status(Path(args.root), store_dir=Path(args.store))
    elif args.cmd == "route":
        d_state = {"saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"} if args.devin_saturated else None
        out = agy_route(
            goal=args.goal, access=args.access, allowed_paths=args.allowed_path,
            task_class=args.task_class, difficulty=args.difficulty,
            devin_state=d_state, root=Path(args.root),
        )
    elif args.cmd == "run":
        d_state = {"saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"} if args.devin_saturated else None
        out = agy_run_subagent(
            goal=args.goal, provider=args.provider, access=args.access,
            allowed_paths=args.allowed_path, acceptance=args.accept or ["verify"],
            context=args.context, model=args.model, session_id=args.session_id,
            resume=args.resume, fork_session=args.fork_session,
            max_turns=args.max_turns, timeout_sec=args.timeout,
            dry_run=args.dry_run, replaces_run_id=args.replaces,
            devin_state=d_state, root=Path(args.root), store_dir=Path(args.store),
        )
    else:
        ap.print_help()
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
