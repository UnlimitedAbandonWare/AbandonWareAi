#!/usr/bin/env python3
"""zombie_process_detector.py — Diagnoses orphaned processes and ghost/dead listening ports.

Scans the local Windows OS for:
  1. Orphan node/python/java/conhost/gradle processes whose parent is dead
  2. Ports stuck in LISTEN state with zero active connections or failing health probes
  3. Enforces strict whitelist rules so development tools and OS processes are untouched
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import socket
import sys
from typing import Any, Dict, List, Optional, Set

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))
from resource_metric_engine import ResourceMetricEngine

WHITELIST_PATTERNS = [
    r"^antigravity(\.exe)?$",
    r"^devin(\.exe)?$",
    r"^codex(\.exe)?$",
    r"^ollama(\.exe)?$",
    r"^ollama_llama_server(\.exe)?$",
    r"^grok\s*bot(\.exe)?$",
    r"^chatgpt(\.exe)?$",
    r"^code(\.exe)?$",
    r"^idea64(\.exe)?$",
    r"^cursor(\.exe)?$",
    r"^explorer(\.exe)?$",
    r"^svchost(\.exe)?$",
    r"^system$",
    r"^registry$",
    r"^smss(\.exe)?$",
    r"^csrss(\.exe)?$",
    r"^services(\.exe)?$",
    r"^wininit(\.exe)?$",
    r"^lsass(\.exe)?$",
]

TARGET_PROCESS_NAMES = {
    "node.exe",
    "python.exe",
    "java.exe",
    "conhost.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
}

MONITORED_PORTS = {18180, 18190, 8080, 5173, 9898, 3000, 8000}


def _positive_int(value: Any) -> int:
    """Return a positive integer-like value, or zero for missing/invalid input."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def load_process_lease_records(port_lease_dir=None, scope_lease_dir=None, *, strict=False) -> dict[str, dict[int, str]]:
    """Read active lease ownership without writing lease caches or store state.

    Returns separate positive PID and port ownership maps. Each store is read
    independently so one unavailable/corrupt store cannot suppress the other.
    The scope override may be either a checkout root or its source-edit-locks
    directory, which keeps the lookup injectable for isolated tests.
    """
    owners: dict[str, dict[int, str]] = {"pids": {}, "ports": {}}
    try:
        from agent_scope_lease import fast_lease_summary

        root = REPO_ROOT if scope_lease_dir is None else Path(scope_lease_dir)
        if root.name == "source-edit-locks" and root.parent.name == "__patch_drop__":
            root = root.parent.parent
        summary = fast_lease_summary(root, use_cache=False)
        if strict and summary.get("sourceLeaseCorruptCount"):
            raise OSError("scope-store-incomplete")
        for record in summary["sourceLeases"]:
            pid = _positive_int(record.get("ownerProcessId"))
            owner = record.get("role") or record.get("topic")
            if (record.get("status") == "active" and pid and owner
                    and record.get("ownerState") != "dead"
                    and record.get("recoveryReason") != "remote-owner-evidence-needed"):
                owners["pids"][pid] = owner
    except Exception:
        # An unavailable store must not suppress evidence from the other store.
        if strict:
            raise OSError("scope-store-unavailable") from None
    try:
        from agent_port_lease import list_port_owners

        for record in list_port_owners(port_lease_dir, strict=strict):
            owner = record.get("owner")
            if not owner:
                continue
            pid = _positive_int(record.get("pid"))
            port = _positive_int(record.get("port"))
            if pid:
                owners["pids"][pid] = owner
            if port:
                owners["ports"][port] = owner
    except Exception:
        if strict:
            raise OSError("port-store-unavailable") from None
    return owners


def load_process_lease_owners(port_lease_dir=None, scope_lease_dir=None) -> dict[int, str]:
    """Read positive PID ownership from active port and scope leases."""
    return load_process_lease_records(port_lease_dir, scope_lease_dir)["pids"]


def load_process_lease_ports(port_lease_dir=None, scope_lease_dir=None) -> dict[int, str]:
    """Read active agent_port_lease port ownership."""
    return load_process_lease_records(port_lease_dir, scope_lease_dir)["ports"]


def process_lease_tags(pid: int, owners: dict[int, str],
                       port: Optional[int] = None,
                       port_owners: Optional[dict[int, str]] = None) -> dict[str, Any]:
    pid = _positive_int(pid)
    if pid in owners:
        return {"protectedByLease": True, "leaseOwner": owners[pid]}
    port = _positive_int(port)
    if port_owners and port in port_owners:
        return {"protectedByLease": True, "leaseOwner": port_owners[port]}
    return {}


def is_whitelisted_process(name: str, cmdline: Optional[List[str]] = None) -> bool:
    """Returns True if the process matches our protected whitelist."""
    name_lower = name.lower().strip()
    for pat in WHITELIST_PATTERNS:
        if re.search(pat, name_lower):
            return True

    if cmdline:
        full_cmd = " ".join(cmdline).lower()
        if "antigravity" in full_cmd or "devin_runner" in full_cmd or "agy_devin" in full_cmd:
            return True
        if "codex exec" in full_cmd or "agy_codex" in full_cmd:
            return True
        if "memsync.py" in full_cmd or "grok" in full_cmd:
            return True
    return False


def is_port_responsive(port: int, host: str = "127.0.0.1", timeout: float = 0.2) -> bool:
    """Attempts a quick TCP connection to test responsiveness."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


class ZombieProcessDetector:
    """Detects orphan processes and dead ports on Windows."""

    def __init__(self, metric_engine: Optional[ResourceMetricEngine] = None, *,
                 port_lease_dir=None, scope_lease_dir=None):
        self.engine = metric_engine or ResourceMetricEngine()
        self.port_lease_dir = port_lease_dir
        self.scope_lease_dir = scope_lease_dir

    def scan_processes(self) -> List[Dict[str, Any]]:
        """Scans running processes and computes ZombieScores."""
        if not psutil:
            print("[WARN] psutil not installed, falling back to dummy scan.", file=sys.stderr)
            return []

        candidates = []
        now_ts = dt.datetime.now().timestamp()
        lease_owners = load_process_lease_owners(self.port_lease_dir, self.scope_lease_dir)
        # Launchers routinely exit before detached servers. One socket table
        # per scan also covers dynamically assigned, non-project ports.
        try:
            network_owners = {conn.pid for conn in psutil.net_connections(kind="inet")
                              if conn.pid and conn.status in ("LISTEN", "ESTABLISHED")}
        except (psutil.Error, OSError):
            network_owners = None

        proc_table: Dict[int, Dict[str, Any]] = {}
        for p in psutil.process_iter(["pid", "name", "ppid", "create_time", "memory_info", "cmdline"]):
            try:
                proc_table[int(p.info["pid"])] = dict(p.info)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, TypeError, ValueError):
                continue

        def _protected_by_ancestor(pid: int) -> bool:
            cur = pid
            seen = {cur}
            while cur in proc_table:
                row = proc_table[cur]
                if is_whitelisted_process(row.get("name") or "", row.get("cmdline") or []):
                    return True
                ppid = int(row.get("ppid") or 0)
                if ppid <= 4 or ppid in seen or ppid not in proc_table:
                    break
                p_ct = proc_table[ppid].get("create_time")
                c_ct = row.get("create_time")
                if p_ct is not None and c_ct is not None and float(p_ct) > float(c_ct) + 0.5:
                    break  # Recycled PPID!
                seen.add(ppid)
                cur = ppid
            return False

        for pid, info in proc_table.items():
            try:
                name = info.get("name") or ""
                ppid = int(info.get("ppid") or 0)
                cmdline = info.get("cmdline") or []

                if pid <= 4 or _protected_by_ancestor(pid):
                    continue

                if name.lower() not in TARGET_PROCESS_NAMES:
                    continue

                raw_ctime = info.get("create_time")
                create_time = float(raw_ctime) if isinstance(raw_ctime, (int, float)) and raw_ctime > 0 else now_ts
                parent_info = proc_table.get(ppid)
                p_ctime = parent_info.get("create_time") if parent_info else None
                recycled_ppid = bool(
                    parent_info and isinstance(p_ctime, (int, float)) and raw_ctime is not None
                    and float(p_ctime) > float(raw_ctime) + 0.5
                )
                is_orphan = (ppid not in proc_table) or ppid <= 1 or recycled_ppid

                alive_seconds = max(0.0, now_ts - create_time)
                # Do not conflate total process lifetime with idle hang for non-orphan processes
                effective_idle_seconds = alive_seconds if is_orphan else min(alive_seconds, 180.0)

                mem_info = info.get("memory_info")
                mem_mb = (mem_info.rss / (1024 * 1024)) if mem_info else 0.0

                eval_res = self.engine.calculate_zombie_score(
                    idle_seconds=effective_idle_seconds,
                    memory_mb=mem_mb,
                    is_orphan=is_orphan,
                    is_unresponsive=False,
                )

                if eval_res["should_cancel"] or is_orphan:
                    guard = ("network-unknown" if network_owners is None else
                             "network-active" if pid in network_owners else
                             "birth-unknown" if not raw_ctime else None)
                    candidates.append({
                        "pid": pid,
                        "name": name,
                        "ppid": ppid,
                        "create_time": raw_ctime,
                        "is_orphan": is_orphan,
                        "recycled_ppid": recycled_ppid,
                        "alive_seconds": round(alive_seconds, 1),
                        "memory_mb": round(mem_mb, 2),
                        "zombie_score": 0.0 if guard else eval_res["zombie_score"],
                        "verdict": guard or eval_res["verdict"],
                        "guard": guard,
                        **process_lease_tags(pid, lease_owners),
                    })
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, TypeError, ValueError):
                continue

        return sorted(candidates, key=lambda x: x["zombie_score"], reverse=True)

    def scan_ports(self) -> List[Dict[str, Any]]:
        """Scans monitored ports using fast netstat parsing."""
        import subprocess
        stale_ports = []
        try:
            res = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=5)
            lines = res.stdout.splitlines()
        except Exception:
            return []

        lease_records = load_process_lease_records(self.port_lease_dir, self.scope_lease_dir)
        lease_owners = lease_records["pids"]
        lease_ports = lease_records["ports"]

        # Find lines with LISTENING and monitored ports
        for line in lines:
            parts = line.strip().split()
            if len(parts) >= 4 and "LISTENING" in parts:
                laddr = parts[1]
                pid_str = parts[-1]
                try:
                    port = int(laddr.split(":")[-1])
                    pid = int(pid_str)
                except ValueError:
                    continue

                if port in MONITORED_PORTS:
                    pname = "UNKNOWN"
                    is_whitelisted = False
                    if psutil and pid > 0:
                        try:
                            proc = psutil.Process(pid)
                            pname = proc.name()
                            is_whitelisted = is_whitelisted_process(pname)
                        except psutil.AccessDenied:
                            pname = "PROTECTED_PID"
                            is_whitelisted = True
                        except psutil.NoSuchProcess:
                            pname = "DEAD_PID"
                        except Exception:
                            pname = "UNKNOWN"

                    responsive = is_port_responsive(port)
                    if responsive:
                        continue
                    if is_whitelisted:
                        continue

                    stale_ports.append({
                        "port": port,
                        "pid": pid,
                        "process_name": pname,
                        "responsive": responsive,
                        "status": "STALE_ORPHAN_PORT",
                        **process_lease_tags(pid, lease_owners, port, lease_ports),
                    })
        return stale_ports


def main():
    parser = argparse.ArgumentParser(description="Zombie Process & Ghost Port Detector")
    parser.add_argument("--json", action="store_true", help="Output results in JSON")
    args = parser.parse_args()

    detector = ZombieProcessDetector()
    proc_candidates = detector.scan_processes()
    port_candidates = detector.scan_ports()

    summary = {
        "timestamp": dt.datetime.now().isoformat(),
        "total_zombie_candidates": len(proc_candidates),
        "total_stale_ports": len(port_candidates),
        "candidates": proc_candidates[:15],
        "stale_ports": port_candidates,
    }

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"=== Zombie Process & Ghost Port Diagnostic Scan ===")
        print(f"Identified {len(proc_candidates)} zombie process candidate(s).")
        for p in proc_candidates[:10]:
            print(f"  - PID {p['pid']:5d} [{p['name']:14s}] Score: {p['zombie_score']:.2f} ({p['verdict']}) Mem: {p['memory_mb']:.1f}MB PPID: {p['ppid']}")
        print(f"\nIdentified {len(port_candidates)} stale port(s).")
        for pt in port_candidates:
            print(f"  - Port {pt['port']} bound to PID {pt['pid']} ({pt['process_name']}) [Responsive: {pt['responsive']}]")


if __name__ == "__main__":
    main()
