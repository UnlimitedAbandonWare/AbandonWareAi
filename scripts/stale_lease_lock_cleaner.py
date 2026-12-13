#!/usr/bin/env python3
"""Recover terminal managed leases without unlinking shared stores or locks."""
from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path
from typing import Any, Dict

from agent_port_lease import AgentPortLease, parse_iso, utc_now
from resource_metric_engine import ResourceMetricEngine

REPO_ROOT = Path(__file__).resolve().parents[1]


def release_stopped_leases(root, dry_run, ttl_seconds, ports=None):
    """Only the owning lease manager mutates records, under its allocation lock."""
    manager = AgentPortLease(root)
    cleaned_files = []
    rows = manager.list_leases()
    now = utc_now()
    for row in rows:
        if not isinstance(row, dict) or row.get("state") not in ("stopped", "expired") or row.get("pid"):
            continue
        try:
            port = int(row["port"])
            if not 1 <= port <= 65535 or (ports is not None and port not in ports):
                continue
            ended = parse_iso(row.get("endedAt") or row.get("expiresAt"))
            if not ended or (now - ended).total_seconds() < ttl_seconds or row.get("generation") is None:
                continue
            if not manager.port_bindable(port):
                continue
            if not dry_run:
                result = manager.release(row["owner"], row["session"], row["leaseId"],
                                         expired_only=True, expected_generation=row["generation"])
                if not result["ok"]:
                    continue
            cleaned_files.append({"leaseId": row["leaseId"], "port": port, "size": 0,
                                  "status": "DRY_RUN" if dry_run else "RELEASED"})
        except (KeyError, OSError, ValueError, TypeError, OverflowError):
            continue
    return len(rows), cleaned_files


class StaleLeaseLockCleaner:
    """Leave generic locks, journals and active leases with their writers."""

    def __init__(self, dry_run: bool = True, lease_ttl_hours: float = 2.0):
        self.dry_run = dry_run
        self.ttl_seconds = max(0, lease_ttl_hours * 3600.0)
        self.engine = ResourceMetricEngine()

    def clean_leases_and_locks(self) -> Dict[str, Any]:
        scanned_count, cleaned_files = release_stopped_leases(REPO_ROOT, self.dry_run, self.ttl_seconds)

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
    parser.add_argument("--apply", action="store_true", help="Release verified stopped leases (default is dry-run)")
    parser.add_argument("--ttl-hours", type=float, default=2.0, help="TTL in hours for stale files")
    args = parser.parse_args()

    cleaner = StaleLeaseLockCleaner(dry_run=not args.apply, lease_ttl_hours=args.ttl_hours)
    cleaner.clean_leases_and_locks()


if __name__ == "__main__":
    main()
