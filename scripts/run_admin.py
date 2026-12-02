#!/usr/bin/env python3
"""run_admin.py — Universal Python CLI for running elevated Administrator PowerShell commands.

Dispatches PowerShell commands or scripts with Administrator privileges via the
sanctioned GrokBotAdminRelay (RunLevel Highest) or inline elevation without prompting
the user for manual elevation.

Usage:
  python -B scripts/run_admin.py -c "net session"
  python -B scripts/run_admin.py -c "Get-Process -Id $PID"
  python -B scripts/run_admin.py -s "path/to/script.ps1"
  python -B scripts/run_admin.py --check
  python -B scripts/run_admin.py -c "net session" --json
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PS1_SCRIPT = REPO_ROOT / "scripts" / "run_admin.ps1"
FALLBACK_PS1_SCRIPT = Path(r"C:\Users\nninn\grokbot-tools\Run-Admin.ps1")


def resolve_run_admin_ps1() -> Path:
    """Finds run_admin.ps1 in the repository or fallback tools directory."""
    if DEFAULT_PS1_SCRIPT.is_file():
        return DEFAULT_PS1_SCRIPT
    if FALLBACK_PS1_SCRIPT.is_file():
        return FALLBACK_PS1_SCRIPT
    raise FileNotFoundError(f"Neither {DEFAULT_PS1_SCRIPT} nor {FALLBACK_PS1_SCRIPT} exists.")


def run_admin(
    command: Optional[str] = None,
    script_path: Optional[str] = None,
    timeout_sec: int = 60,
    direct: bool = False,
) -> Dict[str, Any]:
    """Executes a command or script with Administrator privileges.

    Returns a dict with:
      exit_code: int
      stdout: str
      stderr: str
      is_admin: bool
    """
    ps1 = resolve_run_admin_ps1()
    cmd: List[str] = [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(ps1),
        "-TimeoutSec",
        str(timeout_sec),
    ]

    if direct:
        cmd.append("-Direct")

    if command:
        cmd.extend(["-Command", command])
    elif script_path:
        resolved_script = Path(script_path).resolve()
        if not resolved_script.is_file():
            return {
                "exit_code": 3,
                "stdout": "",
                "stderr": f"Script not found: {script_path}",
                "is_admin": False,
            }
        cmd.extend(["-Script", str(resolved_script)])
    else:
        return {
            "exit_code": 3,
            "stdout": "",
            "stderr": "Either command or script_path must be specified.",
            "is_admin": False,
        }

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec + 15,
        )
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        exit_code = proc.returncode

        # Determine if executed with admin privileges
        is_admin = exit_code == 0
        return {
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "is_admin": is_admin,
        }
    except subprocess.TimeoutExpired:
        return {
            "exit_code": 124,
            "stdout": "",
            "stderr": f"Execution timed out after {timeout_sec} seconds.",
            "is_admin": False,
        }
    except Exception as e:
        return {
            "exit_code": 1,
            "stdout": "",
            "stderr": str(e),
            "is_admin": False,
        }


def check_elevation(timeout_sec: int = 30) -> Dict[str, Any]:
    """Runs a self-test probe verifying that GrokBotAdminRelay can elevate commands."""
    probe = (
        "[Security.Principal.WindowsPrincipal]::new("
        "[Security.Principal.WindowsIdentity]::GetCurrent()"
        ").IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"
    )
    res = run_admin(command=probe, timeout_sec=timeout_sec)
    res["is_admin"] = res["exit_code"] == 0 and "True" in res["stdout"]
    return res


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(
        description="Universal Python CLI for running elevated Administrator PowerShell commands",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-c", "--command", help="PowerShell command string to execute with Admin privileges")
    group.add_argument("-s", "--script", help="Path to .ps1 script file to execute with Admin privileges")
    group.add_argument("--check", action="store_true", help="Perform self-check verifying admin elevation capability")

    parser.add_argument("-t", "--timeout", type=int, default=60, help="Timeout in seconds (default: 60)")
    parser.add_argument("--direct", action="store_true", help="Use interactive UAC prompt (-Direct) instead of relay")
    parser.add_argument("--json", action="store_true", help="Output result as JSON object")

    args = parser.parse_args(argv)

    if args.check:
        res = check_elevation(timeout_sec=args.timeout)
    else:
        res = run_admin(
            command=args.command,
            script_path=args.script,
            timeout_sec=args.timeout,
            direct=args.direct,
        )

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res["stdout"]:
            print(res["stdout"])
        if res["stderr"]:
            print(res["stderr"], file=sys.stderr)

    return res["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
