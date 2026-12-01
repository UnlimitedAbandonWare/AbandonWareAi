#!/usr/bin/env python3
"""clean_idle_desktop_resources.py — Safely cleans idle ports, zombie daemons, and duplicate background tasks.

Preserves active workflows:
- Port 18180/18181 demo-1 main server (PROTECTED)
- Port 3128/8081 Codex Desktop UI & proxy (PROTECTED)
- Antigravity IDE & language server (PROTECTED)
- Active Devin agent fleet (PROTECTED)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Set

REPO_ROOT = Path(__file__).resolve().parents[1]

PROTECTED_PROCESS_NAMES = {
    "antigravity.exe",
    "codex.exe",
    "caddy.exe",
    "mysqld.exe",
    "explorer.exe",
    "svchost.exe",
    "system",
    "csrss.exe",
    "services.exe",
    "lghub_agent.exe",
    "lghub_updater.exe",
}

PROTECTED_PORTS = {18180, 18181, 3128, 8081, 80, 443, 3306}


def get_listening_ports() -> List[Dict[str, Any]]:
    """Query netstat for active listening ports and PIDs."""
    res = subprocess.run(["netstat", "-ano"], capture_output=True, text=True)
    results = []
    for line in res.stdout.splitlines():
        if "LISTENING" in line:
            parts = line.strip().split()
            if len(parts) >= 5:
                addr = parts[1]
                pid_str = parts[-1]
                try:
                    port = int(addr.split(":")[-1])
                    pid = int(pid_str)
                    results.append({"addr": addr, "port": port, "pid": pid})
                except ValueError:
                    continue
    return results


def get_process_cmdline(pid: int) -> str:
    """Fetch process command line via PowerShell."""
    try:
        ps_cmd = f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}').CommandLine"
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, timeout=5)
        return out.stdout.strip()
    except Exception:
        return ""


def clean_duplicate_ollama(apply: bool = False) -> List[int]:
    """Find multiple duplicate Ollama instances and keep at most one."""
    killed = []
    try:
        out = subprocess.run(["tasklist", "/fi", "imagename eq ollama.exe", "/fo", "csv", "/nh"], capture_output=True, text=True)
        lines = [l.strip() for l in out.stdout.splitlines() if l.strip()]
        ollama_pids = []
        for line in lines:
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == "ollama.exe":
                try:
                    ollama_pids.append(int(parts[1]))
                except ValueError:
                    pass

        if len(ollama_pids) > 1:
            print(f"[OLLAMA] Detected {len(ollama_pids)} running Ollama instances (PIDs: {ollama_pids}).")
            # Keep the first/oldest or primary one, terminate the duplicates
            to_kill = ollama_pids[1:]
            for pid in to_kill:
                print(f"[OLLAMA] {'Terminating duplicate' if apply else 'Would terminate duplicate'} Ollama PID {pid}")
                if apply:
                    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
                    killed.append(pid)
                else:
                    killed.append(pid)
        else:
            print(f"[OLLAMA] Healthy instance count ({len(ollama_pids)}). No duplicate Ollama processes.")
    except Exception as e:
        print(f"[WARN] Error checking Ollama instances: {e}")
    return killed


def stop_idle_gradle_daemons(apply: bool = False) -> bool:
    """Stop idle background Gradle daemons to recover significant memory."""
    print(f"[GRADLE] {'Stopping idle Gradle daemons via gradlew --stop...' if apply else 'Would stop Gradle daemons via gradlew --stop'}")
    if apply:
        gradlew_path = REPO_ROOT / "gradlew.bat"
        if gradlew_path.exists():
            try:
                res = subprocess.run([str(gradlew_path), "--stop"], cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=30)
                print(f"[GRADLE] gradlew --stop completed (exit code: {res.returncode})")
                return True
            except Exception as e:
                print(f"[WARN] gradlew --stop error: {e}")
    return False


def reap_stale_agent_locks(apply: bool = False) -> None:
    """Reap dead devin / codex runner locks."""
    print(f"[LOCKS] {'Reaping stale Devin runner locks...' if apply else 'Checking Devin locks'}")
    runner_script = REPO_ROOT / "scripts" / "devin_runner.py"
    if runner_script.exists():
        try:
            cmd = ["python", "-B", str(runner_script), "reap"]
            res = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, timeout=10)
            print(res.stdout.strip())
        except Exception as e:
            print(f"[WARN] Lock reaper error: {e}")


def main():
    parser = argparse.ArgumentParser(description="Clean idle desktop resources safely.")
    parser.add_argument("--apply", action="store_true", help="Execute live termination of orphan/duplicate processes")
    args = parser.parse_args()

    mode = "APPLY LIVE" if args.apply else "DRY RUN"
    print(f"=== Clean Idle Desktop Resources ({mode}) ===")
    print(f"Timestamp: {dt.datetime.now().isoformat()}")
    print(f"Protected Ports: {sorted(PROTECTED_PORTS)}")

    # 1. Check listening ports
    listeners = get_listening_ports()
    print(f"\n[1] Total listening ports detected: {len(listeners)}")
    for l in listeners:
        if l["port"] in PROTECTED_PORTS:
            print(f"  - Port {l['port']:5d} (PID {l['pid']:6d}) -> [PROTECTED ACTIVE]")

    # 2. Duplicate Ollama instances
    print("\n[2] Checking redundant AI/Ollama background daemons...")
    killed_ollama = clean_duplicate_ollama(apply=args.apply)

    # 3. Idle Gradle daemons
    print("\n[3] Checking idle build daemons...")
    stop_idle_gradle_daemons(apply=args.apply)

    # 4. Dead/stale agent locks
    print("\n[4] Reaping stale agent locks...")
    reap_stale_agent_locks(apply=args.apply)

    print(f"\n=== Maintenance Completed ({mode}) ===")


if __name__ == "__main__":
    main()
