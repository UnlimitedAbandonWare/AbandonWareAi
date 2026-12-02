#!/usr/bin/env python3
"""zombie_process_canceller.py — Cancels zombie and orphan processes with a two-stage termination protocol.

Protocol:
  Stage 1: Graceful SIGTERM (allows processes to release locks, ports, and flush memory)
  Stage 2: Force SIGKILL fallback for processes that fail to exit within the timeout
  Strict Safety: Enforces strict whitelist to guarantee development agents and OS stability
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from resource_metric_engine import ResourceMetricEngine
from zombie_process_detector import (
    ZombieProcessDetector,
    is_whitelisted_process,
    load_process_lease_records,
    process_lease_tags,
)


class ZombieProcessCanceller:
    """Manages graceful and force termination of orphan processes."""

    def __init__(self, dry_run: bool = True, grace_timeout_sec: float = 5.0, *,
                 port_lease_dir=None, scope_lease_dir=None):
        self.dry_run = dry_run
        self.grace_timeout = grace_timeout_sec
        self.engine = ResourceMetricEngine()
        self.detector = ZombieProcessDetector(
            self.engine, port_lease_dir=port_lease_dir, scope_lease_dir=scope_lease_dir,
        )

    def _fresh_lease_tag(self, pid: int, port: Optional[int] = None) -> Dict[str, Any]:
        """Re-read lease ownership immediately before a live termination attempt."""
        records = load_process_lease_records(
            self.detector.port_lease_dir,
            self.detector.scope_lease_dir,
        )
        return process_lease_tags(pid, records["pids"], port, records["ports"])

    def cancel_zombies(self, min_score: float = 0.70) -> Dict[str, Any]:
        """Scans and cancels eligible zombie processes."""
        candidates = self.detector.scan_processes()
        skipped_protected = [c for c in candidates if c.get("protectedByLease")]
        target_procs = [c for c in candidates
                        if not c.get("protectedByLease") and c["zombie_score"] >= min_score]

        killed_records = []
        before_ram_gb = (psutil.virtual_memory().available / (1024**3)) if psutil else 0.0

        print(f"=== Zombie Process Canceller ({'DRY-RUN' if self.dry_run else 'APPLY LIVE'}) ===")
        print(f"Scanned {len(candidates)} candidate(s), {len(target_procs)} above threshold ({min_score}).")
        for proc in skipped_protected:
            print(f"[SKIP-LEASE] PID {proc['pid']} is protected by {proc.get('leaseOwner')}.")

        for t in target_procs:
            pid = t["pid"]
            name = t["name"]
            mem_mb = t["memory_mb"]
            score = t["zombie_score"]

            if is_whitelisted_process(name):
                print(f"[SKIP-WHITELIST] PID {pid} ({name}) is protected.")
                continue

            if self.dry_run:
                print(f"[WOULD-CANCEL] PID {pid:5d} [{name:14s}] Score: {score:.2f} ({mem_mb:.1f} MB)")
                killed_records.append({"pid": pid, "name": name, "memory_mb": mem_mb, "status": "DRY_RUN"})
                continue

            # Live Run
            if not psutil:
                continue

            try:
                p = psutil.Process(pid)
                # Double-check whitelist with live cmdline
                if is_whitelisted_process(p.name(), p.cmdline()):
                    print(f"[SKIP-WHITELIST-LIVE] PID {pid} is protected.")
                    continue

                fresh_lease = self._fresh_lease_tag(pid, t.get("port"))
                if fresh_lease:
                    protected = {**t, **fresh_lease}
                    skipped_protected.append(protected)
                    print(f"[SKIP-LEASE-LIVE] PID {pid} is protected by {fresh_lease.get('leaseOwner')}.")
                    continue

                print(f"[CANCEL-STAGE1] Sending SIGTERM to PID {pid} ({name})...")
                p.terminate()

                # Wait for graceful drain
                try:
                    p.wait(timeout=self.grace_timeout)
                    print(f"[CANCEL-SUCCESS-GRACEFUL] PID {pid} exited gracefully.")
                    killed_records.append({"pid": pid, "name": name, "memory_mb": mem_mb, "status": "GRACEFUL_EXIT"})
                except psutil.TimeoutExpired:
                    print(f"[CANCEL-STAGE2] Timeout reached. Forcing SIGKILL on PID {pid}...")
                    p.kill()
                    p.wait(timeout=2.0)
                    print(f"[CANCEL-SUCCESS-FORCE] PID {pid} killed forcefully.")
                    killed_records.append({"pid": pid, "name": name, "memory_mb": mem_mb, "status": "FORCE_KILLED"})

            except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
                print(f"[CANCEL-NOTICE] PID {pid} already dead or access denied: {e}")
                killed_records.append({"pid": pid, "name": name, "memory_mb": mem_mb, "status": "ALREADY_DEAD"})

        after_ram_gb = (psutil.virtual_memory().available / (1024**3)) if psutil else 0.0

        # Compute batch yield
        b_snap = {"free_ram_gb": before_ram_gb}
        a_snap = {"free_ram_gb": after_ram_gb}
        yield_data = self.engine.compute_batch_yield(
            before_snapshot=b_snap,
            after_snapshot=a_snap,
            killed_processes=killed_records,
            freed_ports=[],
            cleaned_locks=0,
        )

        receipt = self.engine.export_jsonl_receipt(yield_data, prefix="zombie_canceller")
        print(f"\n[REPORT] Canceled: {len(killed_records)} | Reclaimed RAM: {yield_data['reclaimed_ram_mb']} MB")
        print(f"[RECEIPT] Saved audit receipt: {receipt}")

        return {
            "mode": "dry_run" if self.dry_run else "live_apply",
            "targets": target_procs,
            "results": killed_records,
            "skippedProtected": skipped_protected,
            "yield": yield_data,
        }


def main():
    parser = argparse.ArgumentParser(description="Zombie Process Canceller")
    parser.add_argument("--apply", action="store_true", help="Execute actual termination (Default is dry-run)")
    parser.add_argument("--threshold", type=float, default=0.70, help="Minimum ZombieScore threshold")
    parser.add_argument("--grace-timeout", type=float, default=5.0, help="Graceful SIGTERM wait timeout (seconds)")
    args = parser.parse_args()

    canceller = ZombieProcessCanceller(dry_run=not args.apply, grace_timeout_sec=args.grace_timeout)
    canceller.cancel_zombies(min_score=args.threshold)


if __name__ == "__main__":
    main()
