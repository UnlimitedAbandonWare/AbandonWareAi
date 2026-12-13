#!/usr/bin/env python3
"""orphan_port_releaser.py — Recovers leaked or orphaned TCP ports on Windows.

Targets:
  - 18180 (Main Spring Boot Chat UI)
  - 18190 (Secondary / Staging Chat UI)
  - 8080  (Standard Web / Mock Server)
  - 5173  (Vite / Lens Frontend)
  - 9898  (Even Realities G2 Simulator)

Enforces protection for healthy servers and Ollama (11434, 11435).
"""
from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Set

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from resource_metric_engine import ResourceMetricEngine
from stale_lease_lock_cleaner import release_stopped_leases
from zombie_process_detector import MONITORED_PORTS, ZombieProcessDetector, is_whitelisted_process


class OrphanPortReleaser:
    """Reconcile stopped leases while preserving live port owners."""

    def __init__(self, dry_run: bool = True):
        self.dry_run = dry_run
        self.engine = ResourceMetricEngine()
        self.detector = ZombieProcessDetector(self.engine)

    def release_ports(self, target_ports: Optional[Set[int]] = None) -> Dict[str, Any]:
        """Scans and frees dead/orphan ports."""
        scope = MONITORED_PORTS if target_ports is None else MONITORED_PORTS.intersection(target_ports)
        stale_ports = [p for p in self.detector.scan_ports() if p["port"] in scope]

        freed_ports = []
        action_log = []

        print(f"=== Orphan Port Releaser ({'DRY-RUN' if self.dry_run else 'APPLY LIVE'}) ===")
        print(f"Detected {len(stale_ports)} dead/orphan port listener(s).")

        for sp in stale_ports:
            port = sp["port"]
            pid = sp["pid"]
            pname = sp["process_name"]

            # A failed loopback probe cannot authorize stopping an owner.
            # Reconcile only a previously stopped lease after its port clears.
            if sp.get("protectedByLease") or sp.get("responsive") or is_whitelisted_process(pname):
                action_log.append({"port": port, "pid": pid, "status": "PROTECTED"})
                continue
            action_log.append({"port": port, "pid": pid, "status": "OWNER_STOP_REQUIRED"})

        # Vacant ports have no listener row. The lease manager rechecks
        # bindability under its allocation lock before changing a record.
        vacant = scope.difference(sp["port"] for sp in stale_ports)
        _, released = release_stopped_leases(REPO_ROOT, self.dry_run, 0, vacant)
        action_log.extend(released)
        if not self.dry_run:
            freed_ports = sorted({item["port"] for item in released})

        # Log receipt
        receipt_data = {
            "timestamp": dt.datetime.now().isoformat(),
            "mode": "dry_run" if self.dry_run else "live",
            "freed_ports_count": len(freed_ports),
            "freed_ports": freed_ports,
            "actions": action_log,
        }
        receipt = self.engine.export_jsonl_receipt(receipt_data, prefix="port_releaser")
        print(f"\n[SUMMARY] Freed {len(freed_ports)} port(s). Receipt: {receipt}")

        return receipt_data


def main():
    parser = argparse.ArgumentParser(description="Orphan Port Releaser")
    parser.add_argument("--apply", action="store_true", help="Release verified stopped leases on vacant ports")
    parser.add_argument("--ports", type=str, help="Comma-separated list of ports to target (e.g. 18190,8080)")
    args = parser.parse_args()

    target_ports = None
    if args.ports:
        target_ports = {int(p.strip()) for p in args.ports.split(",") if p.strip().isdigit()}

    releaser = OrphanPortReleaser(dry_run=not args.apply)
    releaser.release_ports(target_ports=target_ports)


if __name__ == "__main__":
    main()
