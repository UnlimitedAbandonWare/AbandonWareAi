#!/usr/bin/env python3
"""zombie_canceller_daemon.py — Autonomous background monitor and periodic reaper for zombie resources.

Modes:
  --once: Executes a single tick and exits
  --daemon: Runs an infinite loop ticking every --interval seconds (default: 300s)
  --apply: Directly terminates zombies on triggers (default: dry-run)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from orphan_port_releaser import OrphanPortReleaser
from resource_quant_report import ResourceQuantReporter
from stale_lease_lock_cleaner import StaleLeaseLockCleaner
from zombie_process_canceller import ZombieProcessCanceller

DAEMON_STATE_FILE = REPO_ROOT / "var" / "zombie-daemon-state.json"


class ZombieCancellerDaemon:
    """Orchestrates periodic sweeps of orphan processes, stale ports, and dead locks."""

    def __init__(self, apply: bool = False, interval_sec: int = 300, min_free_ram_gb: float = 6.0):
        self.apply = apply
        self.interval = interval_sec
        self.min_free_ram = min_free_ram_gb
        self.proc_canceller = ZombieProcessCanceller(dry_run=not apply)
        self.port_releaser = OrphanPortReleaser(dry_run=not apply)
        self.lock_cleaner = StaleLeaseLockCleaner(dry_run=not apply)
        self.reporter = ResourceQuantReporter()

    def tick(self) -> Dict[str, Any]:
        """Runs a single maintenance tick."""
        now_ts = dt.datetime.now().isoformat()
        vmem = psutil.virtual_memory() if psutil else None
        free_ram_gb = (vmem.available / (1024**3)) if vmem else 0.0

        print(f"[{now_ts}] Daemon Tick: Free RAM = {free_ram_gb:.2f} GB (Threshold: {self.min_free_ram:.2f} GB)")

        # 1. Cancel zombie processes
        proc_res = self.proc_canceller.cancel_zombies(min_score=0.70)

        # 2. Free stale ports
        port_res = self.port_releaser.release_ports()

        # 3. Clean stale locks and leases
        lock_res = self.lock_cleaner.clean_leases_and_locks()

        # 4. Generate refreshed quantification report
        self.reporter.generate_report()

        state = {
            "last_tick": now_ts,
            "mode": "live_apply" if self.apply else "dry_run",
            "free_ram_gb": round(free_ram_gb, 2),
            "proc_canceled": len(proc_res.get("results", [])),
            "ports_freed": port_res.get("freed_ports_count", 0),
            "locks_cleaned": lock_res.get("cleaned_count", 0),
        }

        DAEMON_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        DAEMON_STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
        return state

    def run_loop(self):
        """Runs the continuous daemon loop."""
        print(f"=== Starting Zombie Canceller Daemon (Interval: {self.interval}s, Mode: {'APPLY' if self.apply else 'DRY-RUN'}) ===")
        try:
            while True:
                self.tick()
                time.sleep(self.interval)
        except KeyboardInterrupt:
            print("\nDaemon stopped by user.")


def main():
    parser = argparse.ArgumentParser(description="Zombie Canceller Background Daemon")
    parser.add_argument("--once", action="store_true", help="Run single tick and exit")
    parser.add_argument("--apply", action="store_true", help="Execute live termination instead of dry-run")
    parser.add_argument("--interval", type=int, default=300, help="Loop interval in seconds (default: 300)")
    args = parser.parse_args()

    daemon = ZombieCancellerDaemon(apply=args.apply, interval_sec=args.interval)
    if args.once:
        daemon.tick()
    else:
        daemon.run_loop()


if __name__ == "__main__":
    main()
