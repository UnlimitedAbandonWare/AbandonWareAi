#!/usr/bin/env python3
"""scripts/vibe_bat_watchdog.py — GrokBot watchdog for vibe coding BAT omissions.

Detects if dot (or another agent) modified source code during vibe coding but
forgot to trigger the necessary BAT reload/verify (Start-RAG.bat, Verify-RAG.bat, etc.).

Usage:
    python -B scripts/vibe_bat_watchdog.py [--check] [--json]
    python -B scripts/vibe_bat_watchdog.py --fix
    python -B scripts/vibe_bat_watchdog.py --notify

Options:
    --check   Inspect modified files vs var/bat-runs/ and report if BAT was missed (default).
    --fix     Automatically execute the required BAT sequence via dot_bat_run.py.
    --notify  If missed, append a brief steer to GROK_DOT_CHANNEL.md (via chan.py).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

# Owned Windows process helpers (scripts/owned_windows_process.py): hidden
# subprocess flags (CREATE_NO_WINDOW + hidden STARTUPINFO). Fail-soft — the
# watchdog keeps working when the module is unavailable.
try:
    import owned_windows_process as _owp
except Exception:
    try:
        from scripts import owned_windows_process as _owp
    except Exception:
        _owp = None

SCHEMA = "awx.vibe_bat_watchdog.v1"
SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
LEDGER_DIR = PROJECT_ROOT / "var" / "bat-runs"
TRACE_FILE = PROJECT_ROOT / "var" / "vibe_bat_watchdog_trace.jsonl"
DOT_BAT_RUN = SCRIPTS_DIR / "dot_bat_run.py"
CHAN_PY = Path(r"C:\Users\nninn\grokbot-tools\channel\chan.py")
KST = timezone(timedelta(hours=9))


def _hidden_spawn_kwargs(detach: bool = False) -> Dict[str, Any]:
    """subprocess kwargs that keep spawned helpers off the console window
    (CREATE_NO_WINDOW on Windows via owned_windows_process when present).
    Non-Windows platforms get no extra kwargs."""
    if _owp is not None:
        try:
            return _owp.headless_popen_kwargs(detach)
        except Exception:
            pass
    if os.name != "nt":
        return {"start_new_session": True} if detach else {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    if detach:
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    info = subprocess.STARTUPINFO()
    info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0x00000001)
    info.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
    return {"creationflags": flags, "startupinfo": info}


def _trace(event: str, **fields: Any) -> None:
    """Append one structured JSONL trace row; never raises, never prints."""
    try:
        TRACE_FILE.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": datetime.now(KST).isoformat(timespec="seconds"),
               "schema": SCHEMA, "pid": os.getpid(), "event": event}
        row.update({k: v for k, v in fields.items() if v is not None})
        with TRACE_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _run_traced(cmd: List[Any], event: str, **kwargs: Any) -> "subprocess.CompletedProcess":
    """subprocess.run with hidden-console kwargs + JSONL trace of exit/error."""
    argv = [str(part)[:120] for part in cmd][:8]
    try:
        res = subprocess.run(cmd, **_hidden_spawn_kwargs(), **kwargs)
    except Exception as exc:
        _trace("subprocess.error", op=event, argv=argv,
               error=f"{type(exc).__name__}: {exc}")
        raise
    _trace("subprocess.run", op=event, argv=argv,
           returncode=res.returncode)
    return res


def get_git_modified_files() -> List[Dict[str, Any]]:
    """Return list of modified files with modification times."""
    try:
        res = _run_traced(
            ["git", "-C", str(PROJECT_ROOT), "status", "--porcelain"],
            "git.status",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if res.returncode != 0:
            return []
        items = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if len(line) >= 4:
                status = line[:2].strip()
                path_part = line[3:].strip()
                if " -> " in path_part:
                    path_part = path_part.split(" -> ")[1].strip()
                full_path = PROJECT_ROOT / path_part
                mtime = full_path.stat().st_mtime if full_path.exists() else 0
                items.append({
                    "path": path_part,
                    "status": status,
                    "mtime": mtime,
                })
        return items
    except Exception:
        return []


def get_recent_bat_runs(max_age_minutes: int = 30) -> List[Dict[str, Any]]:
    """Read recent bat-runs entries from today's JSONL."""
    if not LEDGER_DIR.is_dir():
        return []
    now_dt = datetime.now(KST)
    today_str = now_dt.strftime("%Y%m%d")
    jsonl_path = LEDGER_DIR / f"{today_str}.jsonl"
    if not jsonl_path.exists():
        return []

    cutoff = time.time() - (max_age_minutes * 60)
    entries = []
    try:
        with open(jsonl_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    entries.append(obj)
                except Exception:
                    pass
    except Exception:
        pass
    return entries


def evaluate_vibe_gap(modified_files: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Check if modified files require a BAT that hasn't been executed recently."""
    if not modified_files:
        return {
            "gap": False,
            "reason": "No uncommitted modified files.",
            "recommendedBat": [],
        }

    # Classify modified paths
    java_files = [f["path"] for f in modified_files if f["path"].endswith(".java") or "main/resources" in f["path"]]
    meta_files = [f["path"] for f in modified_files if "static/assets/display" in f["path"] or "receiver.js" in f["path"]]
    g2_files = [f["path"] for f in modified_files if "static/assets/g2" in f["path"] or "even-" in f["path"]]
    chat_files = [f["path"] for f in modified_files if "static/assets/chat" in f["path"] or "chat-stream" in f["path"]]

    needed_bats = []
    reasons = []

    if java_files:
        needed_bats.append("Start-RAG.bat")
        needed_bats.append("Verify-RAG.bat")
        reasons.append(f"{len(java_files)} Java/resource file(s) changed")
    elif meta_files:
        needed_bats.append("Start-Meta-Display.bat")
        needed_bats.append("Verify-Meta-Display.bat")
        reasons.append(f"{len(meta_files)} Meta Display file(s) changed")
    elif g2_files:
        needed_bats.append("Start-G2-Display.bat")
        needed_bats.append("Verify-G2-Display.bat")
        reasons.append(f"{len(g2_files)} G2 file(s) changed")
    elif chat_files:
        needed_bats.append("Verify-Chat-Fast.bat")
        reasons.append(f"{len(chat_files)} Chat UI file(s) changed")

    if not needed_bats:
        return {
            "gap": False,
            "reason": "Modified files do not require core service restart or test BAT.",
            "recommendedBat": [],
        }

    # Check if a BAT run has occurred recently
    recent_runs = get_recent_bat_runs(max_age_minutes=20)
    recent_bat_names = {r.get("bat") for r in recent_runs if r.get("phase") in ("end", "completed", None)}

    missing_bats = [b for b in needed_bats if b not in recent_bat_names]

    if missing_bats:
        return {
            "gap": True,
            "reason": f"Changes detected ({', '.join(reasons)}) but required BAT not run recently: {', '.join(missing_bats)}",
            "recommendedBat": needed_bats,
            "missingBats": missing_bats,
        }

    return {
        "gap": False,
        "reason": f"Required BAT ({', '.join(needed_bats)}) executed recently in var/bat-runs/.",
        "recommendedBat": needed_bats,
    }


def send_channel_notice(msg: str) -> bool:
    """Send a notification to GROK_DOT_CHANNEL.md if chan.py is present."""
    if not CHAN_PY.is_file():
        return False
    try:
        _run_traced(
            [
                sys.executable,
                str(CHAN_PY),
                "append",
                "--from",
                "grok",
                "--to",
                "dot",
                "--kind",
                "INFO",
                "--item",
                msg[:300],
            ],
            "channel.append",
            capture_output=True,
            timeout=10,
        )
        return True
    except Exception:
        return False


def main():
    parser = argparse.ArgumentParser(description="GrokBot vibe coding BAT watchdog.")
    parser.add_argument("--check", action="store_true", default=True, help="Check for BAT execution gaps")
    parser.add_argument("--fix", action="store_true", help="Auto-run required BAT via dot_bat_run.py")
    parser.add_argument("--notify", action="store_true", help="Post alert to channel if gap detected")
    parser.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args()

    mods = get_git_modified_files()
    eval_res = evaluate_vibe_gap(mods)
    eval_res["schemaVersion"] = SCHEMA
    eval_res["modifiedCount"] = len(mods)
    _trace("watchdog.eval", gap=bool(eval_res.get("gap")),
           reason=eval_res.get("reason"),
           modifiedCount=len(mods), fix=bool(args.fix), notify=bool(args.notify))

    if args.fix and eval_res.get("gap"):
        # Run dot_bat_run.py --auto
        run_proc = _run_traced(
            [sys.executable, "-B", str(DOT_BAT_RUN), "--auto"],
            "bat.fix",
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        eval_res["fixed"] = True
        eval_res["fixExitCode"] = run_proc.returncode
        eval_res["fixStdout"] = run_proc.stdout[-500:] if run_proc.stdout else ""

    if args.notify and eval_res.get("gap"):
        notice = f"vibe-bat gap: {eval_res['reason']}. Run: python -B scripts/dot_bat_run.py --auto"
        sent = send_channel_notice(notice)
        eval_res["notified"] = sent

    if args.json:
        print(json.dumps(eval_res, indent=2, ensure_ascii=False))
    else:
        if eval_res.get("gap"):
            print(f"[WATCHDOG: GAP] {eval_res['reason']}")
            print(f"  Fix command: python -B scripts/dot_bat_run.py --auto")
            if eval_res.get("fixed"):
                print(f"  [FIX EXECUTED] exit={eval_res.get('fixExitCode')}")
        else:
            print(f"[WATCHDOG: OK] {eval_res['reason']}")

    return 0 if not eval_res.get("gap") or eval_res.get("fixed") else 1


if __name__ == "__main__":
    sys.exit(main())
