#!/usr/bin/env python3
"""Additive MCP server exposing Antigravity Grok CLI & conditional subagent tools (stdio).

Keeps fixed_core agy_fleet_mcp.py (10 tools) untouched while exposing agy_subagent_route
and agy_grok_subagent over stdio MCP delegating to scripts/agy_subagent_bridge.py.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Union

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

_mcp_sdk_path = os.environ.get("AWX_MCP_SDK_V2_PATH")
if _mcp_sdk_path:
    sys.path.insert(0, _mcp_sdk_path)
    from mcp.server.mcpserver import MCPServer as FastMCP
else:
    from mcp.server.fastmcp import FastMCP

mcp = FastMCP("agy_subagent")


def _run_bridge(args: list[str], *, timeout: int = 30) -> dict[str, Any]:
    cmd = [sys.executable, "-B", str(SCRIPTS_DIR / "agy_subagent_bridge.py"), *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or "").strip()
        if out:
            parsed = json.loads(out)
            if isinstance(parsed, dict):
                return parsed
        return {"ok": proc.returncode == 0, "rc": proc.returncode, "stderr": (proc.stderr or "")[:400]}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"ok": False, "reason": f"bridge_error:{type(exc).__name__}"}


@mcp.tool()
def agy_subagent_route(
    goal: str,
    access: str = "read-only",
    allowed_paths: Union[list[str], str] = None,  # type: ignore[assignment]
    task_class: str = "",
    difficulty: str = "medium",
    devin_saturated: bool = False,
) -> dict[str, Any]:
    """Route a task conditionally across Devin, Grok CLI, SOL 6.2, and Junie Lite."""
    args = ["route", "--goal", str(goal or "").strip(), "--access", "edit" if access == "edit" else "read-only"]
    if difficulty:
        args.extend(["--difficulty", str(difficulty).strip()])
    if task_class:
        args.extend(["--task-class", str(task_class).strip()])
    if devin_saturated:
        args.append("--devin-saturated")
    paths = [allowed_paths] if isinstance(allowed_paths, str) and allowed_paths.strip() else (allowed_paths or [])
    for p in paths[:8]:
        if str(p).strip():
            args.extend(["--allowed-path", str(p).strip()])
    return _run_bridge(args, timeout=25)


@mcp.tool()
def agy_grok_subagent(
    action: str = "status",
    goal: str = "",
    access: str = "read-only",
    allowed_paths: Union[list[str], str] = None,  # type: ignore[assignment]
    context: str = "",
    model: str = "",
    session_id: str = "",
    timeout_sec: int = 180,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Inspect Grok CLI subagent status or launch a scoped Grok CLI subagent via agy_subagent_bridge.py."""
    act = str(action or "status").strip().lower()
    if act == "status":
        return _run_bridge(["status"], timeout=25)
    if act != "run":
        return {"ok": False, "reason": f"unsupported_action:{act}"}
    args = [
        "run", "--provider", "grok", "--goal", str(goal or "").strip(),
        "--access", "edit" if access == "edit" else "read-only",
        "--timeout", str(max(10, min(600, int(timeout_sec)))),
    ]
    if context.strip():
        args.extend(["--context", context.strip()[:2000]])
    if model.strip():
        args.extend(["--model", model.strip()])
    if session_id.strip():
        args.extend(["--session-id", session_id.strip()])
    if dry_run:
        args.append("--dry-run")
    paths = [allowed_paths] if isinstance(allowed_paths, str) and allowed_paths.strip() else (allowed_paths or [])
    for p in paths[:8]:
        if str(p).strip():
            args.extend(["--allowed-path", str(p).strip()])
    return _run_bridge(args, timeout=max(30, min(620, int(timeout_sec) + 20)))


def main() -> int:
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
