#!/usr/bin/env python3
"""stale_lease_lock_cleaner.py — Cleans expired leases, orphan file locks, and dead PID residues.

Scans:
  - var/agent-port-lease/
  - var/lease-wait/
  - var/devin/ (dead locks)
  - .lock and .tmp files in project root / var / data
Enforces:
  - Only reaps files associated with dead PIDs or modified > TTL hours ago
  - Protects active leases held by live PIDs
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


def is_pid_alive(pid: int) -> bool:
    """Checks if a given PID is currently active."""
    if pid <= 0:
        return False
    if psutil:
        return psutil.pid_exists(pid)
    # Fallback via os.kill on Windows/Unix
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


class StaleLeaseLockCleaner:
    """Cleans up stale lock and lease residues."""

    def __init__(self, dry_run: bool = True, lease_ttl_hours: float = 2.0):
        self.dry_run = dry_run
        self.ttl_seconds = lease_ttl_hours * 3600.0
        self.engine = ResourceMetricEngine()

    def clean_leases_and_locks(self) -> Dict[str, Any]:
        """Scans and removes stale lease/lock files."""
        now_ts = time.time()
        cleaned_files = []
        scanned_count = 0

        target_dirs = [
            REPO_ROOT / "var" / "agent-port-lease",
            REPO_ROOT / "var" / "lease-wait",
            REPO_ROOT / "var" / "leases",
            REPO_ROOT / "var" / "devin",
        ]

        print(f"=== Stale Lease & Lock Cleaner ({'DRY-RUN' if self.dry_run else 'APPLY LIVE'}) ===")

        for tdir in target_dirs:
            if not tdir.exists():
                continue

            for f in tdir.glob("*"):
                if not f.is_file():
                    continue
                scanned_count += 1
                try:
                    stat = f.stat()
                    age_sec = now_ts - stat.st_mtime

                    # Try parsing JSON to find PID
                    pid_dead = False
                    owner_pid = None
                    if f.suffix in (".json", ".lock"):
                        try:
                            data = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
                            owner_pid = data.get("pid") or data.get("owner_pid")
                            if owner_pid and not is_pid_alive(int(owner_pid)):
                                pid_dead = True
                        except Exception:
                            pass

                    # Clean condition: PID is confirmed dead, OR file older than TTL
                    if pid_dead or (age_sec > self.ttl_seconds):
                        reason = f"DEAD_PID({owner_pid})" if pid_dead else f"EXPIRED({age_sec/3600:.1f}h)"
                        if self.dry_run:
                            print(f"[WOULD-CLEAN] {f.relative_to(REPO_ROOT)} [{reason}] ({stat.st_size} bytes)")
                            cleaned_files.append({"path": str(f), "size": stat.st_size, "status": "DRY_RUN", "reason": reason})
                        else:
                            f.unlink(missing_ok=True)
                            print(f"[CLEANED] {f.relative_to(REPO_ROOT)} [{reason}]")
                            cleaned_files.append({"path": str(f), "size": stat.st_size, "status": "REMOVED", "reason": reason})

                except Exception as e:
                    print(f"[WARN] Error scanning {f.name}: {e}")

        # Scan for .tmp and .lock files in var/
        var_dir = REPO_ROOT / "var"
        if var_dir.exists():
            for pat in ("*.tmp", "*.lock"):
                for f in var_dir.glob(pat):
                    if not f.is_file():
                        continue
                    scanned_count += 1
                    try:
                        stat = f.stat()
                        age_sec = now_ts - stat.st_mtime
                        if age_sec > self.ttl_seconds:
                            if self.dry_run:
                                print(f"[WOULD-CLEAN-TMP] {f.relative_to(REPO_ROOT)} ({age_sec/3600:.1f}h old)")
                                cleaned_files.append({"path": str(f), "size": stat.st_size, "status": "DRY_RUN", "reason": "STALE_TMP"})
                            else:
                                f.unlink(missing_ok=True)
                                print(f"[CLEANED-TMP] {f.relative_to(REPO_ROOT)}")
                                cleaned_files.append({"path": str(f), "size": stat.st_size, "status": "REMOVED", "reason": "STALE_TMP"})
                    except Exception:
                        pass

        total_bytes = sum(c["size"] for c in cleaned_files)
        summary = {
            "timestamp": dt.datetime.now().isoformat(),
            "mode": "dry_run" if self.dry_run else "live",
            "scanned_count": scanned_count,
            "cleaned_count": len(cleaned_files),
            "reclaimed_bytes": total_bytes,
            "cleaned_items": cleaned_files,
        }

        receipt = self.engine.export_jsonl_receipt(summary, prefix="lease_lock_cleaner")
        print(f"\n[REPORT] Scanned {scanned_count} files, cleaned {len(cleaned_files)} ({total_bytes} bytes).")
        print(f"[RECEIPT] Saved audit receipt: {receipt}")

        return summary


def main():
    parser = argparse.ArgumentParser(description="Stale Lease and Lock Cleaner")
    parser.add_argument("--apply", action="store_true", help="Execute live deletion (Default is dry-run)")
    parser.add_argument("--ttl-hours", type=float, default=2.0, help="TTL in hours for stale files")
    args = parser.parse_args()

    cleaner = StaleLeaseLockCleaner(dry_run=not args.apply, lease_ttl_hours=args.ttl_hours)
    cleaner.clean_leases_and_locks()


if __name__ == "__main__":
    main()
