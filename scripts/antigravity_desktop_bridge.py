#!/usr/bin/env python3
"""Inspect recent Antigravity sessions locally and dispatch Devin tasks.

Prepare Antigravity handoffs with orchestra_paste.py for the user to open
in an official session.

Usage:
    python -B scripts/antigravity_desktop_bridge.py status
    python -B scripts/antigravity_desktop_bridge.py session-summary [--limit 5]
    python -B scripts/antigravity_desktop_bridge.py auto-devin --topic <topic> --goal "<goal>"
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
BRAIN_DIR = Path(os.environ.get("USERPROFILE", "C:/Users/nninn")) / ".gemini" / "antigravity" / "brain"
HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff" / "antigravity-desktop-bridge"


def get_recent_sessions(limit: int = 5) -> List[Dict[str, Any]]:
    """Scan and parse recent Antigravity sessions from the brain directory."""
    if not BRAIN_DIR.exists():
        return []

    sessions = []
    session_paths = sorted(BRAIN_DIR.glob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)

    for p in session_paths:
        if not p.is_dir():
            continue
        session_id = p.name
        transcript_path = p / ".system_generated" / "logs" / "transcript.jsonl"
        if not transcript_path.exists():
            continue

        user_prompts = []
        try:
            with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        if record.get("type") == "USER_INPUT":
                            content = record.get("content", "").strip()
                            if content:
                                user_prompts.append(content)
                    except json.JSONDecodeError:
                        continue
        except Exception:
            continue

        sessions.append({
            "session_id": session_id,
            "modified_time": dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(),
            "prompt_count": len(user_prompts),
            "prompts": user_prompts,
        })
        if len(sessions) >= limit:
            break

    return sessions


def inject_into_antigravity_desktop(text: str, press_enter: bool = False) -> Dict[str, Any]:
    """Reject legacy callers before any desktop or clipboard access."""
    return {
        "reason": "antigravity_automation_disabled",
        "copied_to_clipboard": False,
        "desktop_injected": False,
        "details": "Use an Orchestra handoff in your official Antigravity session.",
        "text_preview": "",
    }


def trigger_auto_devin(topic: str, goal: str, files: Optional[str] = None) -> Dict[str, Any]:
    """Launch Devin SWE-2 run automatically using agy_devin.py."""
    cmd = [
        sys.executable,
        "-B",
        str(SCRIPTS_DIR / "agy_devin.py"),
        "launch",
        "--topic",
        topic,
        "--goal",
        goal,
    ]
    if files:
        cmd.extend(["--files", files])

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return {
            "exit_code": proc.returncode,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "success": proc.returncode == 0,
        }
    except Exception as e:
        return {"exit_code": -1, "stdout": "", "stderr": str(e), "success": False}


def main():
    parser = argparse.ArgumentParser(description="Antigravity session inspection and Devin dispatch")
    subparsers = parser.add_subparsers(dest="command")

    # status
    subparsers.add_parser("status", help="Show current bridge status and recent sessions summary")

    # session-summary
    ss_parser = subparsers.add_parser("session-summary", help="Analyze and summarize recent sessions")
    ss_parser.add_argument("--limit", type=int, default=5, help="Number of sessions to inspect")
    ss_parser.add_argument("--json", action="store_true", help="Output in raw JSON")

    # inject
    inj_parser = subparsers.add_parser("inject", help="Retired desktop automation command")
    inj_parser.add_argument("--text", required=True, help=argparse.SUPPRESS)
    inj_parser.add_argument("--press-enter", action="store_true", help=argparse.SUPPRESS)

    # auto-devin
    devin_parser = subparsers.add_parser("auto-devin", help="Dispatch Devin SWE-2 automatically")
    devin_parser.add_argument("--topic", type=str, required=True, help="Task topic name")
    devin_parser.add_argument("--goal", type=str, required=True, help="One-line goal description")
    devin_parser.add_argument("--files", type=str, default="", help="Allowed files comma-separated")

    args = parser.parse_args()

    if args.command == "status" or not args.command:
        sessions = get_recent_sessions(limit=3)
        print("=== Antigravity Session Status ===")
        print(f"Brain Directory: {BRAIN_DIR}")
        print(f"Recent Sessions Found: {len(sessions)}")
        for idx, s in enumerate(sessions, 1):
            print(f"  [{idx}] {s['session_id'][:12]}.. ({s['modified_time'][:19]}) prompts={s['prompt_count']}")
        print("\nUse Orchestra handoffs for manual Antigravity review. Devin dispatch is available.")

    elif args.command == "session-summary":
        sessions = get_recent_sessions(limit=args.limit)
        if args.json:
            print(json.dumps(sessions, ensure_ascii=False, indent=2))
        else:
            print(f"=== Antigravity Recent Sessions ({len(sessions)}) ===")
            for s in sessions:
                print(f"\n[Session {s['session_id']}] ({s['modified_time']}) - Total Prompts: {s['prompt_count']}")
                for i, p in enumerate(s["prompts"], 1):
                    clean_p = p.replace("\n", " ").strip()
                    print(f"   {i}. {clean_p[:100]}")

    elif args.command == "inject":
        res = inject_into_antigravity_desktop(args.text, press_enter=args.press_enter)
        print(json.dumps(res, ensure_ascii=False))
        return 2

    elif args.command == "auto-devin":
        res = trigger_auto_devin(args.topic, args.goal, args.files)
        print("=== Auto-Devin Launch Result ===")
        print(f"Success: {res['success']}")
        print(res["stdout"])
        if res["stderr"]:
            print("STDERR:", res["stderr"])


if __name__ == "__main__":
    raise SystemExit(main())
