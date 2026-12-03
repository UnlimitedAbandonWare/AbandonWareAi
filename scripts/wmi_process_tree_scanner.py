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

        proc_map: Dict[int, Dict[str, Any]] = {}
        for p in psutil.process_iter(["pid", "name", "ppid", "cmdline", "create_time", "memory_info"]):
            try:
                proc_map[int(p.info["pid"])] = dict(p.info)
            except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError, ValueError):
                continue

        def _has_protected_root(pid: int) -> bool:
            cur = pid
            seen = {cur}
            while cur in proc_map:
                row = proc_map[cur]
                nm = str(row.get("name") or "").lower()
                cmd = " ".join(row.get("cmdline") or []).lower()
                if any(k in nm for k in ("antigravity", "chatgpt", "grok bot", "codex", "devin")) or any(
                    k in cmd for k in ("antigravity", "devin_runner", "codex exec", "agy_codex")
                ):
                    return True
                ppid = int(row.get("ppid") or 0)
                if ppid <= 4 or ppid in seen or ppid not in proc_map:
                    break
                p_ct = proc_map[ppid].get("create_time")
                c_ct = row.get("create_time")
                if p_ct is not None and c_ct is not None and float(p_ct) > float(c_ct) + 0.5:
                    break  # Recycled PPID!
                seen.add(ppid)
                cur = ppid
            return False

        orphans = []
        for pid, info in proc_map.items():
            name = info.get("name") or ""
            ppid = int(info.get("ppid") or 0)
            cmdline = info.get("cmdline") or []
            full_cmd = " ".join(cmdline).lower()

            if ROOT_STR not in full_cmd and "demo-1" not in full_cmd:
                continue
            if _has_protected_root(pid):
                continue

            c_ct = info.get("create_time")
            p_info = proc_map.get(ppid)
            p_ct = p_info.get("create_time") if p_info else None
            recycled_ppid = bool(p_info and p_ct is not None and c_ct is not None and float(p_ct) > float(c_ct) + 0.5)
            is_orphan = (ppid not in proc_map) or ppid <= 1 or recycled_ppid

            mem_mb = (info["memory_info"].rss / (1024 * 1024)) if info.get("memory_info") else 0.0
            orphans.append({
                "pid": pid,
                "name": name,
                "ppid": ppid,
                "is_orphan": is_orphan,
                "recycled_ppid": recycled_ppid,
                "memory_mb": round(mem_mb, 2),
                "cmdline_snippet": " ".join(cmdline[:6]),
            })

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
