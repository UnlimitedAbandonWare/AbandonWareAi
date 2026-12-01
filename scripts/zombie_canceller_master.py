#!/usr/bin/env python3
"""zombie_canceller_master.py — Master One-Stop Orchestrator for the Zombie Resource Canceller Fleet.

Executes all core reclamation engines in unified sequence:
  1. Orphan Process Detection & 2-Stage Termination (zombie_process_canceller.py)
  2. Dead / Leaked Port Recovery (orphan_port_releaser.py)
  3. Stale Lease, Dead PID & File Lock Purge (stale_lease_lock_cleaner.py)
  4. Quantitative Yield & Status Report Generation (resource_quant_report.py)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from orphan_port_releaser import OrphanPortReleaser
from resource_quant_report import ResourceQuantReporter
from stale_lease_lock_cleaner import StaleLeaseLockCleaner
from zombie_process_canceller import ZombieProcessCanceller


class ZombieCancellerMaster:
    """Master controller orchestrating complete workspace resource reclamation."""

    def __init__(self, apply: bool = False, min_score: float = 0.70):
        self.apply = apply
        self.min_score = min_score
        self.proc_canceller = ZombieProcessCanceller(dry_run=not apply)
        self.port_releaser = OrphanPortReleaser(dry_run=not apply)
        self.lock_cleaner = StaleLeaseLockCleaner(dry_run=not apply)
        self.reporter = ResourceQuantReporter()

    def run_all(self) -> Dict[str, Any]:
        """Runs the complete suite of reclamation engines."""
        mode_str = "APPLY LIVE (IRREVERSIBLE CLEANUP)" if self.apply else "DRY-RUN (REPORT ONLY)"
        print("=================================================================")
        print(f"      ZOMBIE RESOURCE CANCELLER MASTER ORCHESTRATOR")
        print(f"      Mode: {mode_str}")
        print("=================================================================\n")

        # Step 1: Cancel Zombie Processes
        print("[STEP 1/4] Scanning and Cancelling Zombie / Orphan Processes...")
        proc_res = self.proc_canceller.cancel_zombies(min_score=self.min_score)
        print()

        # Step 2: Release Dead / Orphan Ports
        print("[STEP 2/4] Inspecting and Freeing Ghost / Dead Ports...")
        port_res = self.port_releaser.release_ports()
        print()

        # Step 3: Purge Stale Leases & File Locks
        print("[STEP 3/4] Purging Expired Leases, Dead Locks & Temporary Residues...")
        lock_res = self.lock_cleaner.clean_leases_and_locks()
        print()

        # Step 4: Refresh Quantitative Report
        print("[STEP 4/4] Generating Comprehensive Resource Quantification Report...")
        md_report = self.reporter.generate_report()
        print()

        print("=================================================================")
        print("      ZOMBIE RESOURCE RECLAMATION COMPLETE")
        print(f"      - Processes Handled: {len(proc_res.get('results', []))}")
        print(f"      - Ports Freed:       {port_res.get('freed_ports_count', 0)}")
        print(f"      - Locks Purged:      {lock_res.get('cleaned_count', 0)}")
        print(f"      - Audit Artifact:    docs/reports/RESOURCE_QUANT_LATEST.md")
        print("=================================================================")

        return {
            "mode": "live" if self.apply else "dry_run",
            "processes": proc_res,
            "ports": port_res,
            "locks": lock_res,
        }


def main():
    parser = argparse.ArgumentParser(description="Zombie Resource Canceller Master Launcher")
    parser.add_argument("--apply", action="store_true", help="Execute live termination and deletion (Default: dry-run)")
    parser.add_argument("--threshold", type=float, default=0.70, help="Minimum ZombieScore threshold")
    args = parser.parse_args()

    master = ZombieCancellerMaster(apply=args.apply, min_score=args.threshold)
    master.run_all()


if __name__ == "__main__":
    main()
