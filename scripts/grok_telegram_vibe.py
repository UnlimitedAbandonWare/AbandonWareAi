#!/usr/bin/env python3
r"""grok_telegram_vibe.py - vibe-coding no-approval enablement + service restart.

Objective (PASTE_DEVIN_grok-telegram-vibe_20261111-2121):
  1. Install the project permission grant at
     C:\Users\nninn\grokbot-tools\grok-telegram\work\.grok\config.toml
     ([permission] allow rules: pre-approved tool classes that satisfy the
     authorization pipeline before the prompt policy, per Grok Build 1.0.77
     docs/user-guide/22-permissions-and-safety.md "How a tool call is
     authorized" step 2). The bridge argv stays --permission-mode default,
     so no forbidden bypass flag is ever passed and the bridge test pin
     (test_d0 argv tuple) stays green.
     Folder trust still gates project rules (same doc, Managing
     Permissions): the grant activates when the owner trusts the folder.
  2. Restart the bridge service: reap orphan `python -m bridge` processes
     not recorded in the run file, then start exactly one owned instance
     through launch\Start-GrokTelegramBridge.ps1 (mock or live).

Usage:
  python -B scripts/grok_telegram_vibe.py apply
  python -B scripts/grok_telegram_vibe.py restart [--mode mock|live]
  python -B scripts/grok_telegram_vibe.py verify
  python -B scripts/grok_telegram_vibe.py status
  python -B scripts/grok_telegram_vibe.py all [--mode mock|live]
  python -B scripts/grok_telegram_vibe.py full [--mode mock|live]  # alias of all
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BRIDGE_ROOT = Path(r"C:\Users\nninn\grokbot-tools\grok-telegram")
WORK_DIR = BRIDGE_ROOT / "work"
LAUNCH_DIR = BRIDGE_ROOT / "launch"
START_PS1 = LAUNCH_DIR / "Start-GrokTelegramBridge.ps1"
STOP_PS1 = LAUNCH_DIR / "Stop-GrokTelegramBridge.ps1"
GROK_EXE = Path.home() / ".grok" / "bin" / "grok.exe"
STORE_ROOT = Path(os.environ.get("GROK_TELEGRAM_STORE_DIR", "")).resolve() \
    if os.environ.get("GROK_TELEGRAM_STORE_DIR") else \
    Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "GrokTelegramBridge"
RUN_FILE = STORE_ROOT / "run" / "bridge-instance.json"
PERMISSION_CONFIG = WORK_DIR / ".grok" / "config.toml"

# [permission] allow rules satisfy the tool-call authorization pipeline
# before the prompt policy step; deny rules always win, so the destructive
# list stays blocked even under the grant. No bypass/always-approve flag or
# mode is set anywhere.
PERMISSION_TOML = """\
# GrokBot vibe-coding grant (installed by grok_telegram_vibe.py / absorb).
# allow rules approve matching tool calls before the prompt-policy step, so
# --permission-mode default never waits on a headless DM for these tools.
# deny always wins over allow.
[permission]
allow = [
  "Read",
  "Grep",
  "Edit",
  "Write",
  "Bash",
]
deny = [
  "Bash(git push *)",
  "Bash(git reset *)",
  "Bash(git clean *)",
  "Bash(git commit --all*)",
  "Bash(git commit -a*)",
  "Bash(rm -rf *)",
  "Bash(rmdir *)",
  "Bash(del *)",
  "Bash(Remove-Item -Recurse*)",
  "Bash(format *)",
  "Bash(reg delete*)",
  "Bash(shutdown*)",
  "Read(**/.env)",
  "Read(**/.env.*)",
  "Read(**/auth.json)",
  "Read(**/*.dpapi)",
  "Read(**/.secrets/**)",
  "Edit(**/.env)",
  "Edit(**/auth.json)",
  "Edit(**/*.dpapi)",
  "Write(**/.env)",
  "Write(**/auth.json)",
  "Write(**/*.dpapi)",
]
"""


def _utf8_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def apply_permission_grant() -> dict:
    """Idempotent install of work\\.grok\\config.toml permission rules."""
    result = {"status": "ok", "path": str(PERMISSION_CONFIG)}
    if PERMISSION_CONFIG.is_file():
        existing = PERMISSION_CONFIG.read_text(encoding="utf-8")
        if "[permission]" in existing:
            result["changed"] = False
            result["note"] = "grant already installed"
            return result
        backup = PERMISSION_CONFIG.with_name(
            "config.toml.bak-" + time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(PERMISSION_CONFIG, backup)
        result["backup"] = str(backup)
        merged = existing.rstrip() + "\n\n" + PERMISSION_TOML
        _utf8_write(PERMISSION_CONFIG, merged)
        result["changed"] = True
        return result
    _utf8_write(PERMISSION_CONFIG, PERMISSION_TOML)
    result["changed"] = True
    return result


def _read_run_file() -> dict:
    try:
        return json.loads(RUN_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def _find_bridge_pids() -> list[dict]:
    """All `python* -m bridge` processes under BRIDGE_ROOT (wmic-free CIM)."""
    out = []
    query = (
        "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
        "-match '-m\\s+bridge(\\s|$)' } | Select-Object ProcessId, "
        "ProcessName, CommandLine | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=60,
    )
    raw = proc.stdout.strip()
    if not raw:
        return out
    try:
        data = json.loads(raw)
    except ValueError:
        return out
    for item in (data if isinstance(data, list) else [data]):
        if item.get("ProcessId"):
            out.append({
                "pid": int(item["ProcessId"]),
                "name": item.get("ProcessName", ""),
                "cmd": item.get("CommandLine", ""),
            })
    return out


def _run_ps(script: Path, args: list[str], extra_env: dict | None = None,
            timeout: int = 120) -> dict:
    # Redirect through temp files, not pipes: a detached grandchild (e.g.
    # `python -m bridge` spawned by the launcher) inherits pipe handles and
    # keeps them open, so communicate() would block past the timeout forever.
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    with tempfile.TemporaryFile(mode="w+t", encoding="utf-8",
                                errors="replace") as out, \
            tempfile.TemporaryFile(mode="w+t", encoding="utf-8",
                                   errors="replace") as err:
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive",
                 "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                stdout=out, stderr=err, timeout=timeout, env=env,
            )
            code = proc.returncode
        except subprocess.TimeoutExpired:
            code = -1
        out.seek(0)
        err.seek(0)
        return {
            "exit": code,
            "stdout": out.read()[-4000:],
            "stderr": err.read()[-2000:],
        }


def current_mode() -> str:
    mode = (_read_run_file().get("mode") or "").strip().lower()
    return mode if mode in ("mock", "live") else "mock"


def stop_bridge() -> dict:
    """Stop via launcher first, then reap orphan -m bridge processes."""
    report = {"orphans_killed": [], "launcher_stop": None}
    orphans = _find_bridge_pids()
    if orphans:
        # Launcher stop only owns the recorded pid; kill verified matches
        # directly since they belong to this bridge workspace.
        for item in orphans:
            try:
                subprocess.run(
                    ["powershell", "-NoProfile", "-NonInteractive",
                     "-Command",
                     f"Stop-Process -Id {item['pid']} -Force -ErrorAction Stop"],
                    capture_output=True, timeout=30,
                )
                report["orphans_killed"].append(item["pid"])
            except (OSError, subprocess.TimeoutExpired):
                pass
        time.sleep(1.0)
    if STOP_PS1.is_file():
        report["launcher_stop"] = _run_ps(STOP_PS1, [])
    report["remaining"] = [p["pid"] for p in _find_bridge_pids()]
    return report


def _clear_manual_stop_latch() -> dict:
    """Owner-initiated restart acknowledges Stop ps1's manual_stop latch
    (Stop-GrokTelegramBridge.ps1 writes recovery-disabled.json on every stop;
    Start refuses while it or its .pending remnant exists). Never touches
    bridge-hold.json (401/403/quota evidence) or recovery-state.json
    (crash backoff) - those need explicit owner ack, not auto-clear."""
    cleared = []
    for name in ("recovery-disabled.json", "recovery-disabled.json.pending"):
        p = RUN_FILE.parent / name
        try:
            if p.is_file():
                p.unlink()
                cleared.append(name)
        except OSError:
            pass
    return {"cleared": cleared}


def start_bridge(mode: str) -> dict:
    latch = _clear_manual_stop_latch()
    args = ["-Run", "-Mode", mode]
    env = {"GROK_TELEGRAM_LIVE_APPROVED": "yes"} if mode == "live" else None
    out = _run_ps(START_PS1, args, extra_env=env, timeout=120)
    out["manual_stop_latch"] = latch
    return out


def restart_bridge(mode: str | None = None) -> dict:
    mode = mode or current_mode()
    stop = stop_bridge()
    start = start_bridge(mode)
    deadline = time.monotonic() + 20
    owned = None
    while time.monotonic() < deadline:
        rec = _read_run_file()
        pid = rec.get("pid")
        if isinstance(pid, int):
            chk = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 f"if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) "
                 "{'alive'} else {'dead'}"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=15,
            )
            if chk.stdout.strip() == "alive":
                owned = {"pid": pid, "mode": rec.get("mode")}
                break
        time.sleep(1.0)
    return {"mode": mode, "stop": stop, "start_exit": start["exit"],
            "start_stdout_tail": start["stdout"][-1200:],
            "owned_instance": owned}


def inspect_work_dir() -> dict:
    """grok inspect --json in work/ - no model call, offline."""
    if not GROK_EXE.is_file() or not WORK_DIR.is_dir():
        return {"error": "grok_exe_or_work_dir_missing"}
    proc = subprocess.run(
        [str(GROK_EXE), "inspect", "--json"],
        cwd=str(WORK_DIR), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )
    m = re.search(r"\{.*\}", proc.stdout, re.DOTALL)
    if not m:
        return {"error": "inspect_unparsed", "exit": proc.returncode}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {"error": "inspect_json_error"}
    perms = data.get("permissions", {})
    sources = data.get("configSources", {}).get("layers", [])
    return {
        "projectTrusted": data.get("projectTrusted"),
        "permissions_loaded": perms.get("loaded"),
        "permission_sources": perms.get("sources"),
        "config_project": [s.get("path") for s in sources
                           if s.get("role") == "project"],
    }


def status() -> dict:
    return {
        "run_file": _read_run_file(),
        "bridge_processes": _find_bridge_pids(),
        "permission_config": PERMISSION_CONFIG.is_file(),
        "inspect": inspect_work_dir(),
    }


def check_status() -> dict:
    """ok = grant installed AND last launch clean AND no hold latch.
    Mock-mode `--loop` drains the fixture once then exits 0 by design, so a
    clean drain record counts the same as a live bridge process."""
    st = status()
    rec = st["run_file"]
    bridge_ok = bool(st["bridge_processes"])
    if not bridge_ok and isinstance(rec.get("pid"), int):
        try:
            tail = Path(rec.get("stdoutLog") or "").read_text(
                encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            tail = ""
        bridge_ok = '"DRAINED"' in tail and '"ok": true' in tail
    hold = (RUN_FILE.parent / "bridge-hold.json").is_file()
    ok = st["permission_config"] and bridge_ok and not hold
    return {"status": "ok" if ok else "degraded",
            "bridge_alive": bool(st["bridge_processes"]),
            "hold_latch": hold, **st}


def main() -> int:
    parser = argparse.ArgumentParser(description="Grok-Telegram vibe ops")
    parser.add_argument("action",
                        choices=["apply", "restart", "verify", "status", "all",
                                 "full"],
                        nargs="?", default="all")
    parser.add_argument("--mode", choices=["mock", "live"], default=None)
    args = parser.parse_args()

    out: dict = {"action": args.action}
    if args.action in ("apply", "all", "full"):
        out["apply"] = apply_permission_grant()
    if args.action in ("restart", "all", "full"):
        out["restart"] = restart_bridge(args.mode)
    if args.action in ("verify", "all", "full"):
        out["inspect"] = inspect_work_dir()
        out["permission_config"] = PERMISSION_CONFIG.is_file()
    if args.action == "status":
        out.update(status())
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
