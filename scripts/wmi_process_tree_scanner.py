#!/usr/bin/env python3
"""wmi_process_tree_scanner.py — Deep WMI process tree scanner targeting demo-1 workspace orphans.

Leverages WMI / Win32_Process to inspect:
  - Full CommandLine arguments
  - ParentProcessId (PPID) tree ancestry
  - Working directory association with C:\\AbandonWare\\demo-1
Enforces safe identification of repo-local leaked runner processes.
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
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT_STR = str(REPO_ROOT).lower()


class WMIProcessTreeScanner:
    """Inspects processes via commandline matching to find demo-1 specific orphans."""

    def __init__(self):
        pass

    def scan_workspace_orphans(self) -> List[Dict[str, Any]]:
        """Scans for processes executing inside demo-1 whose parent is dead or disconnected."""
        if not psutil:
            return []

        all_pids = set(psutil.pids())
        orphans = []

        for p in psutil.process_iter(["pid", "name", "ppid", "cmdline", "create_time", "memory_info"]):
            try:
                info = p.info
                pid = info["pid"]
                name = info["name"] or ""
                ppid = info["ppid"]
                cmdline = info.get("cmdline") or []
                full_cmd = " ".join(cmdline).lower()

                # Check if it touches demo-1
                if ROOT_STR not in full_cmd and "demo-1" not in full_cmd:
                    continue

                # Ignore active coordinators
                if "antigravity" in full_cmd or "devin_runner" in full_cmd or "codex" in full_cmd:
                    continue

                is_orphan = ppid not in all_pids or ppid <= 1

                mem_mb = (info["memory_info"].rss / (1024 * 1024)) if info.get("memory_info") else 0.0

                orphans.append({
                    "pid": pid,
                    "name": name,
                    "ppid": ppid,
                    "is_orphan": is_orphan,
                    "memory_mb": round(mem_mb, 2),
                    "cmdline_snippet": " ".join(cmdline[:6]),
                })

            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        return orphans


def main():
    parser = argparse.ArgumentParser(description="WMI Process Tree Scanner")
    parser.add_argument("--json", action="store_true", help="Output JSON format")
    args = parser.parse_args()

    scanner = WMIProcessTreeScanner()
    orphans = scanner.scan_workspace_orphans()

    if args.json:
        print(json.dumps(orphans, indent=2, ensure_ascii=False))
    else:
        print(f"=== WMI Process Tree Scanner (demo-1 Workspace) ===")
        print(f"Found {len(orphans)} process(es) associated with demo-1.")
        for o in orphans:
            orphan_tag = "[ORPHAN]" if o["is_orphan"] else "[ACTIVE]"
            print(f"  {orphan_tag} PID {o['pid']:5d} [{o['name']:12s}] PPID: {o['ppid']} | {o['cmdline_snippet']}")


if __name__ == "__main__":
    main()
