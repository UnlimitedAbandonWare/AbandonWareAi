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
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional, Set

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from resource_metric_engine import ResourceMetricEngine
from zombie_process_detector import ZombieProcessDetector, is_whitelisted_process


class OrphanPortReleaser:
    """Detects and force-releases dead or zombie listening ports."""

    def __init__(self, dry_run: bool = True):
        self.dry_run = dry_run
        self.engine = ResourceMetricEngine()
        self.detector = ZombieProcessDetector(self.engine)

    def release_ports(self, target_ports: Optional[Set[int]] = None) -> Dict[str, Any]:
        """Scans and frees dead/orphan ports."""
        stale_ports = self.detector.scan_ports()
        if target_ports:
            stale_ports = [p for p in stale_ports if p["port"] in target_ports]

        freed_ports = []
        action_log = []

        print(f"=== Orphan Port Releaser ({'DRY-RUN' if self.dry_run else 'APPLY LIVE'}) ===")
        print(f"Detected {len(stale_ports)} dead/orphan port listener(s).")

        for sp in stale_ports:
            port = sp["port"]
            pid = sp["pid"]
            pname = sp["process_name"]

            # Double check protection
            if is_whitelisted_process(pname):
                print(f"[SKIP-PROTECTED] Port {port} held by protected process {pname} (PID {pid}).")
                continue

            if self.dry_run:
                print(f"[WOULD-FREE] Port {port:5d} currently held by PID {pid} ({pname})")
                freed_ports.append(port)
                action_log.append({"port": port, "pid": pid, "status": "DRY_RUN"})
                continue

            # Live Run: Stop the process holding the port
            if pid and pid > 0:
                print(f"[RELEASING] Terminating PID {pid} ({pname}) to free Port {port}...")
                try:
                    # Use taskkill on Windows for reliable port release
                    res = subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"], capture_output=True, text=True)
                    if res.returncode == 0:
                        print(f"[FREED-SUCCESS] Port {port} released via PID {pid} kill.")
                        freed_ports.append(port)
                        action_log.append({"port": port, "pid": pid, "status": "FREED"})
                    else:
                        print(f"[RELEASE-FAIL] Failed to kill PID {pid}: {res.stderr.strip()}")
                        action_log.append({"port": port, "pid": pid, "status": "KILL_FAILED", "error": res.stderr.strip()})
                except Exception as e:
                    print(f"[RELEASE-ERR] Exception freeing port {port}: {e}")
                    action_log.append({"port": port, "pid": pid, "status": "ERROR", "error": str(e)})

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
    parser.add_argument("--apply", action="store_true", help="Execute live termination of port-holding processes")
    parser.add_argument("--ports", type=str, help="Comma-separated list of ports to target (e.g. 18190,8080)")
    args = parser.parse_args()

    target_ports = None
    if args.ports:
        target_ports = {int(p.strip()) for p in args.ports.split(",") if p.strip().isdigit()}

    releaser = OrphanPortReleaser(dry_run=not args.apply)
    releaser.release_ports(target_ports=target_ports)


if __name__ == "__main__":
    main()
