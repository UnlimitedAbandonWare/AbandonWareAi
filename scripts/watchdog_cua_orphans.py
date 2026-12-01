#!/usr/bin/env python3
"""scripts/watchdog_cua_orphans.py — Codex CUA orphan node process reclaimer.

Codex Desktop spawns Computer Use Agent (CUA) helpers under
``...\\OpenAI\\Codex\\runtimes\\cua_node\\...`` (``node_repl.exe`` and ``node.exe``
running mcp/launch.mjs, server.mjs). When a chat session ends these helpers can
stay behind with a dead parent and accumulate (90+ processes, thousands of
threads), causing system lag. This watchdog detects and reclaims them.

A process is a reclaim CANDIDATE only when ALL of:
  - image name is ``node.exe`` or ``node_repl.exe``
  - exe path contains ``cua_node`` (or the name is ``node_repl.exe``)

It is classified ORPHAN when either:
  - parent (ppid) no longer exists, or the ppid was reused by a process
    created *after* the child, or
  - it is older than ``--max-age`` seconds (default 1800) AND shows no CPU
    activity across ``--idle-sample`` seconds.

Orphans get a graceful ``terminate()`` (SIGTERM equivalent). codex.exe itself
and non-cua_node node.exe (e.g. ``C:\\Program Files\\nodejs``, the
``.cache\\codex-runtimes`` primary runtime) are never candidates.

Usage:
    python -B scripts/watchdog_cua_orphans.py --once [--dry-run] [--json]
    python -B scripts/watchdog_cua_orphans.py --daemon --interval 300
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

import psutil

SCHEMA = "awx.watchdog_cua_orphans.v1"
SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPTS_DIR.parent
DEFAULT_LOG_DIR = PROJECT_ROOT / "var" / "watchdog-cua"
KST = timezone(timedelta(hours=9))

CANDIDATE_NAMES = {"node.exe", "node_repl.exe"}
PATH_MARKER = "cua_node"
CPU_IDLE_EPSILON = 0.01  # seconds of CPU over the sample window counts as idle
TERM_WAIT_SEC = 3.0


def _safe(fn, default=None):
    try:
        return fn()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return default


def collect_candidates() -> List[Dict[str, Any]]:
    """Enumerate cua_node node.exe / node_repl.exe processes."""
    out: List[Dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "ppid", "create_time"]):
        info = p.info
        name = (info.get("name") or "").lower()
        if name not in CANDIDATE_NAMES:
            continue
        exe = _safe(p.exe, "") or ""
        if PATH_MARKER not in exe.lower() and name != "node_repl.exe":
            continue
        out.append({
            "pid": info["pid"],
            "ppid": info.get("ppid") or 0,
            "name": name,
            "exe": exe,
            "create_time": info.get("create_time") or 0.0,
        })
    return out


def _live_pids() -> Dict[int, float]:
    """Map pid -> create_time for all live processes (reuse detection)."""
    snap: Dict[int, float] = {}
    for p in psutil.process_iter(["pid", "create_time"]):
        try:
            snap[p.info["pid"]] = p.info["create_time"] or 0.0
        except Exception:
            continue
    return snap


def _protected_pids() -> set:
    """Own pid + ancestors — never terminate ourselves."""
    prot = {os.getpid()}
    try:
        cur = psutil.Process(os.getpid())
        prot.update(a.pid for a in cur.parents())
    except Exception:
        pass
    return prot


def classify(cands: List[Dict[str, Any]], max_age: float, idle_sample: float) -> List[Dict[str, Any]]:
    """Mark each candidate orphan / live with a reason."""
    now = time.time()
    live = _live_pids()
    for c in cands:
        c["age_sec"] = max(0.0, now - c["create_time"]) if c["create_time"] else 0.0
        ppid = c["ppid"]
        c["parent_alive"] = ppid in live
        c["parent_reused"] = bool(c["parent_alive"] and live[ppid] > c["create_time"] + 1.0)
        c["orphan"] = False
        c["reason"] = ""
        if not c["parent_alive"]:
            c["orphan"] = True
            c["reason"] = "dead_parent"
        elif c["parent_reused"]:
            c["orphan"] = True
            c["reason"] = "ppid_reused"
        elif c["age_sec"] >= max_age:
            c["needs_idle_check"] = True
        else:
            c["reason"] = "active_child"

    aged = [c for c in cands if c.get("needs_idle_check")]
    if aged:
        before: Dict[int, float] = {}
        for c in aged:
            proc = psutil.Process(c["pid"])
            ct = _safe(proc.cpu_times)
            before[c["pid"]] = (ct.user + ct.system) if ct else -1.0
        time.sleep(max(0.2, idle_sample))
        for c in aged:
            proc = psutil.Process(c["pid"])
            ct = _safe(proc.cpu_times)
            after = (ct.user + ct.system) if ct else -1.0
            prev = before[c["pid"]]
            delta = (after - prev) if (after >= 0 and prev >= 0) else -1.0
            c["cpu_delta_sec"] = delta
            if delta < 0:
                c["reason"] = "active_child"  # vanished mid-check; treat as live
            elif delta <= CPU_IDLE_EPSILON:
                c["orphan"] = True
                c["reason"] = "aged_idle"
            else:
                c["reason"] = "active_child"
    return cands


def reclaim(orphans: List[Dict[str, Any]], dry_run: bool) -> List[Dict[str, Any]]:
    """SIGTERM each orphan; record outcome."""
    prot = _protected_pids()
    for c in orphans:
        pid = c["pid"]
        if pid in prot:
            c["action"] = "skipped_self"
            continue
        if dry_run:
            c["action"] = "dry_run"
            continue
        try:
            proc = psutil.Process(pid)
            if proc.create_time() != c["create_time"]:
                c["action"] = "skipped_pid_reused"
                continue
            proc.terminate()
            try:
                proc.wait(timeout=TERM_WAIT_SEC)
                c["action"] = "terminated"
            except psutil.TimeoutExpired:
                c["action"] = "term_pending"
        except psutil.NoSuchProcess:
            c["action"] = "already_gone"
        except psutil.AccessDenied:
            c["action"] = "access_denied"
        except Exception as exc:  # noqa: BLE001
            c["action"] = f"error:{type(exc).__name__}"
    return orphans


def log_run(log_dir: Path, payload: Dict[str, Any]) -> Optional[Path]:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        day = datetime.now(KST).strftime("%Y%m%d")
        path = log_dir / f"orphans-{day}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        return path
    except Exception:
        return None


def run_once(args) -> Dict[str, Any]:
    cands = collect_candidates()
    classify(cands, args.max_age, args.idle_sample)
    orphans = [c for c in cands if c["orphan"]]
    reclaim(orphans, args.dry_run)
    return {
        "schemaVersion": SCHEMA,
        "ts": datetime.now(KST).isoformat(timespec="seconds"),
        "mode": "dry-run" if args.dry_run else "live",
        "scanned": len(cands),
        "orphans": len(orphans),
        "terminated": sum(1 for c in orphans if c.get("action") == "terminated"),
        "candidates": cands,
    }


def print_human(res: Dict[str, Any]) -> None:
    print(
        f"[CUA-WATCHDOG] {res['ts']} mode={res['mode']} "
        f"scanned={res['scanned']} orphans={res['orphans']} terminated={res['terminated']}"
    )
    for c in res["candidates"]:
        flag = "ORPHAN" if c["orphan"] else "keep"
        act = c.get("action", "")
        print(
            f"  {flag:6} pid={c['pid']:<6} ppid={c['ppid']:<6} {c['name']:<14} "
            f"age={c['age_sec'] / 60:6.1f}m parent_alive={c['parent_alive']} "
            f"reason={c['reason']} {act}"
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="Codex CUA orphan node process reclaimer.")
    ap.add_argument("--once", action="store_true", help="Run a single scan+reclaim pass (default)")
    ap.add_argument("--daemon", action="store_true", help="Loop forever every --interval seconds")
    ap.add_argument("--interval", type=float, default=300.0, help="Daemon interval seconds (default 300)")
    ap.add_argument("--max-age", type=float, default=1800.0, help="Age threshold seconds for idle check (default 1800)")
    ap.add_argument("--idle-sample", type=float, default=1.0, help="CPU sample window seconds (default 1.0)")
    ap.add_argument("--dry-run", action="store_true", help="Report only, do not terminate")
    ap.add_argument("--json", action="store_true", help="Print JSON result")
    ap.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR, help="JSONL log directory")
    args = ap.parse_args()

    if args.daemon:
        while True:
            res = run_once(args)
            if args.json:
                print(json.dumps(res, ensure_ascii=False))
            else:
                print_human(res)
            log_run(args.log_dir, res)
            try:
                time.sleep(args.interval)
            except KeyboardInterrupt:
                return 0
    else:
        res = run_once(args)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print_human(res)
        log_run(args.log_dir, res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
