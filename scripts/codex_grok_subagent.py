#!/usr/bin/env python3
"""Codex Desktop / SOL 6.2 commander bridge for Grok CLI subagent execution.

Tags all claims and receipts with commander='codex', invokes commander_ownership_guard.py
atomically before execution, enforces Codex isolation flags (GROK_CODEX_SESSIONS_ENABLED=false),
and supports optional SOL-2 independent verification.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import subprocess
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
import subagent_router as router  # noqa: E402

DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
SOL_BRIDGE = SCRIPT_DIR / "agy_codex_sol.py"


def codex_status(root: Path = REPO_ROOT, *, store_dir: Path = DEFAULT_STORE) -> dict[str, Any]:
    snaps = router.default_health_snapshots(root)
    active = guard.list_commander_runs(store_dir=store_dir, active_only=True)
    out = {
        "ok": True,
        "commander": "codex",
        "codexIsolationFlags": {
            "GROK_CODEX_SESSIONS_ENABLED": "false",
            "GROK_CURSOR_MCPS_ENABLED": "false",
            "GROK_CLAUDE_MCPS_ENABLED": "false",
        },
        "grok": snaps["grok"].to_dict(),
        "devin": snaps["devin"].to_dict(),
        "sol": snaps["sol"].to_dict(),
        "activeCommanderRuns": len(active),
    }
    for extra in ("junie", "rule_breaker", "antigravity_cli"):
        if extra in snaps:
            out[extra] = snaps[extra].to_dict()
    return out


def codex_run_grok(
    *,
    goal: str,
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
    verify_with_sol: bool = False,
    root: Path = REPO_ROOT,
    store_dir: Path = DEFAULT_STORE,
) -> dict[str, Any]:
    """Run a scoped Grok CLI subagent from Codex Desktop with atomic ownership fencing."""
    spec = SubagentTaskSpec(
        goal=goal,
        access=access,
        allowed_paths=allowed_paths or [],
        acceptance=acceptance or ["verify"],
        context=context,
        model=model,
        commander="codex",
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
            "ok": False, "commander": "codex", "provider": "grok",
            "errorClass": ErrorClass.GROQ_API_FORBIDDEN.value, "reason": groq_reason, "providerAttempts": 0,
        }

    run_token = f"codex-grok-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    guard_res = guard.begin_commander_run(
        work_identity=spec.work_identity(),
        run_id=run_token,
        commander="codex",
        provider="grok",
        access=spec.access,
        allowed_paths=spec.allowed_paths,
        replaces_run_id=replaces_run_id,
        store_dir=store_dir,
    )
    if not guard_res.get("ok"):
        return {
            "ok": False,
            "commander": "codex",
            "provider": "grok",
            "providerAttempts": 0,
            **guard_res,
        }

    try:
        res = grok_adapter.run_task(
            task=goal + ("\n\n" + context if context else ""),
            project=root,
            access=spec.access,
            allowed_paths=spec.allowed_paths,
            worker=f"codex-{run_token}",
            commander="codex",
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
        res["guardRunId"] = run_token
        res["codexIsolated"] = True
        if verify_with_sol and res.get("ok") and not dry_run and SOL_BRIDGE.is_file():
            packet = json.dumps(res.get("evidencePacket") or {}, ensure_ascii=False)
            prompt = (
                "Independently verify this Grok CLI subagent receipt (read-only). "
                "Report PASS or FAIL with exact file/session observations:\n" + packet[:1500]
            )
            proc = subprocess.run(
                [sys.executable, "-B", str(SOL_BRIDGE), "exec", "--role", "sol-verifier", "--sandbox", "read-only", "--timeout", "180", prompt],
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=200,
            )
            res["solVerification"] = {"exit": proc.returncode, "excerpt": (proc.stdout or proc.stderr)[:600]}
        return res
    except Exception as exc:
        guard.finish_commander_run(
            run_id=run_token,
            state="REMOTE_STATE_UNKNOWN",
            reason=type(exc).__name__,
            store_dir=store_dir,
        )
        return {
            "ok": False,
            "commander": "codex",
            "provider": "grok",
            "guardRunId": run_token,
            "errorClass": ErrorClass.REMOTE_STATE_UNKNOWN.value,
            "reason": f"codex_bridge_exception:{type(exc).__name__}",
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Codex Desktop -> Grok CLI subagent bridge")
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
    rn.add_argument("--verify-with-sol", action="store_true")
    rn.add_argument("--root", default=str(REPO_ROOT))
    rn.add_argument("--store", default=str(DEFAULT_STORE))

    args = ap.parse_args(argv)
    if args.cmd == "status":
        out = codex_status(Path(args.root), store_dir=Path(args.store))
    elif args.cmd == "route":
        d_state = {"saturated": True, "occupied": 20, "limit": 20, "reason": "slot_shortage"} if args.devin_saturated else None
        spec = SubagentTaskSpec(
            goal=args.goal, access=args.access, allowed_paths=args.allowed_path,
            task_class=args.task_class, difficulty=args.difficulty, commander="codex",
        )
        snaps = router.default_health_snapshots(Path(args.root), devin_state=d_state)
        out = router.route_task(spec, snapshots=snaps, root=Path(args.root))
        out["commander"] = "codex"
    elif args.cmd == "run":
        out = codex_run_grok(
            goal=args.goal, access=args.access, allowed_paths=args.allowed_path,
            acceptance=args.accept or ["verify"], context=args.context, model=args.model,
            session_id=args.session_id, resume=args.resume, fork_session=args.fork_session,
            max_turns=args.max_turns, timeout_sec=args.timeout, dry_run=args.dry_run,
            replaces_run_id=args.replaces, verify_with_sol=args.verify_with_sol,
            root=Path(args.root), store_dir=Path(args.store),
        )
    else:
        ap.print_help()
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
