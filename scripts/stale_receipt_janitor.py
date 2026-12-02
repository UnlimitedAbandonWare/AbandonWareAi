#!/usr/bin/env python3
"""stale_receipt_janitor.py — Idempotent sweep that archives orphaned receipt locks.

Scans:
  - locks/
  - var/grokbot-codex-runs/.locks/
for receipt lock files (*.lock, *.lock.json).

A lock is stale iff ALL of:
  - it parses as JSON and carries an owner PID ("pid" or "owner_pid"), AND
  - that PID is not alive (checked via psutil or os.kill(pid, 0)), AND
  - the newest evidence timestamp (file mtime or parsed "startedAt") is older
    than the grace period (default 60m, --grace-minutes).

Stale locks are MOVED into locks/_stale_archive/ (source-slug prefixed to avoid
collisions). Locks without a PID, with a live PID, or inside the grace period are
left untouched. This script never kills or signals any process. Dry-run is the
default; --apply performs the moves. Archived files are outside the scan set, so
repeated runs are no-ops.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any, Dict, Iterator, List, Optional

try:
    import psutil
except ImportError:
    psutil = None

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCAN_DIRS = [
    REPO_ROOT / "locks",
    REPO_ROOT / "var" / "grokbot-codex-runs" / ".locks",
]
DEFAULT_ARCHIVE_DIR = REPO_ROOT / "locks" / "_stale_archive"
ARCHIVE_DIR_NAME = "_stale_archive"
LOCK_SUFFIXES = (".lock", ".lock.json")
DEFAULT_GRACE_MINUTES = 60.0


def is_pid_alive(pid: int) -> bool:
    """True if a process with this PID currently exists. Never sends a real signal."""
    if pid <= 0:
        return False
    if psutil is not None:
        return bool(psutil.pid_exists(pid))
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def parse_lock(path: Path) -> Optional[Dict[str, Any]]:
    """Parse a lock receipt as JSON; returns None when unreadable or not an object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def extract_pid(data: Dict[str, Any]) -> Optional[int]:
    """Pull the owner PID from a parsed receipt, or None when absent/invalid."""
    raw = data.get("pid", data.get("owner_pid"))
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _parse_started_at(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.datetime.now().astimezone().tzinfo)
    return parsed.timestamp()


def evidence_ts(path: Path, data: Optional[Dict[str, Any]]) -> float:
    """Newest known-good timestamp for the lock (mtime vs startedAt)."""
    candidates = [path.stat().st_mtime]
    if data:
        started = _parse_started_at(data.get("startedAt"))
        if started is not None:
            candidates.append(started)
    return max(candidates)


def is_lock_file(path: Path) -> bool:
    name = path.name.lower()
    return path.is_file() and any(name.endswith(sfx) for sfx in LOCK_SUFFIXES)


def iter_lock_files(scan_dir: Path) -> Iterator[Path]:
    """Yield candidate lock files directly inside scan_dir (archive dir excluded)."""
    if not scan_dir.is_dir():
        return
    for entry in sorted(scan_dir.iterdir()):
        if entry.is_dir() and entry.name == ARCHIVE_DIR_NAME:
            continue
        if is_lock_file(entry):
            yield entry


def source_slug(scan_dir: Path) -> str:
    """Stable archive prefix derived from the scan dir identity."""
    if scan_dir.name == ".locks":
        parent = scan_dir.parent.name or "locks"
        return f"{parent}-locks"
    return scan_dir.name or "locks"


def classify_lock(path: Path, now: float, grace_seconds: float) -> Dict[str, Any]:
    """Classify one lock file: stale | active | grace | no_pid | unparsed | error."""
    record: Dict[str, Any] = {"path": str(path), "name": path.name}
    try:
        data = parse_lock(path)
        if data is None:
            record["status"] = "unparsed"
            return record
        pid = extract_pid(data)
        record["pid"] = pid
        if pid is None:
            record["status"] = "no_pid"
            return record
        if is_pid_alive(pid):
            record["status"] = "active"
            return record
        age = now - evidence_ts(path, data)
        record["age_seconds"] = round(age, 1)
        if age < grace_seconds:
            record["status"] = "grace"
            return record
        record["status"] = "stale"
        record["reason"] = f"DEAD_PID({pid}) AGE({age / 60.0:.1f}m)"
        return record
    except Exception as exc:
        record["status"] = "error"
        record["error"] = str(exc)
        return record


def archive_target(archive_dir: Path, scan_dir: Path, name: str) -> Path:
    """Destination path inside the archive; deduplicates on collision."""
    base = f"{source_slug(scan_dir)}__{name}"
    target = archive_dir / base
    n = 1
    while target.exists():
        target = archive_dir / f"{base}.{n}"
        n += 1
    return target


def sweep(
    scan_dirs: List[Path],
    archive_dir: Path,
    grace_seconds: float,
    dry_run: bool = True,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Scan, classify and (unless dry_run) archive stale locks. Returns summary."""
    now = time.time() if now is None else now
    summary: Dict[str, Any] = {
        "timestamp": dt.datetime.now().isoformat(),
        "mode": "dry_run" if dry_run else "apply",
        "grace_seconds": grace_seconds,
        "archive_dir": str(archive_dir),
        "scanned": 0,
        "stale": 0,
        "moved": 0,
        "skipped": {"active": 0, "grace": 0, "no_pid": 0, "unparsed": 0, "error": 0},
        "items": [],
    }

    for scan_dir in scan_dirs:
        for lock_path in iter_lock_files(scan_dir):
            summary["scanned"] += 1
            rec = classify_lock(lock_path, now, grace_seconds)
            status = rec["status"]
            if status == "stale":
                summary["stale"] += 1
                target = archive_target(archive_dir, scan_dir, lock_path.name)
                rec["archive_to"] = str(target)
                if dry_run:
                    rec["action"] = "would_move"
                else:
                    archive_dir.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(lock_path), str(target))
                    rec["action"] = "moved"
                    summary["moved"] += 1
            else:
                summary["skipped"][status] = summary["skipped"].get(status, 0) + 1
            summary["items"].append(rec)

    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Archive orphaned stale receipt locks.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report only (default).")
    mode.add_argument("--apply", action="store_true", help="Move stale locks into the archive dir.")
    parser.add_argument("--grace-minutes", type=float, default=DEFAULT_GRACE_MINUTES,
                        help="Minimum dead-PID lock age before archiving (default: 60).")
    parser.add_argument("--scan-dir", action="append", default=None,
                        help="Extra/override dir to scan (repeatable). Defaults: locks/ and var/grokbot-codex-runs/.locks.")
    parser.add_argument("--archive-dir", default=str(DEFAULT_ARCHIVE_DIR),
                        help="Archive destination (default: locks/_stale_archive).")
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    args = parser.parse_args(argv)

    scan_dirs = [Path(p) for p in args.scan_dir] if args.scan_dir else list(DEFAULT_SCAN_DIRS)
    dry_run = not args.apply
    summary = sweep(
        scan_dirs=scan_dirs,
        archive_dir=Path(args.archive_dir),
        grace_seconds=args.grace_minutes * 60.0,
        dry_run=dry_run,
    )

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"=== Stale Receipt Janitor ({'DRY-RUN' if dry_run else 'APPLY'}) grace={args.grace_minutes}m ===")
        for item in summary["items"]:
            if item["status"] == "stale":
                tag = "WOULD-ARCHIVE" if dry_run else "ARCHIVED"
                print(f"[{tag}] {item['name']} -> {item['archive_to']} [{item.get('reason', '')}]")
            else:
                print(f"[SKIP:{item['status'].upper()}] {item['name']}")
        sk = summary["skipped"]
        print(f"[REPORT] scanned={summary['scanned']} stale={summary['stale']} moved={summary['moved']} "
              f"skipped(active={sk.get('active', 0)} grace={sk.get('grace', 0)} no_pid={sk.get('no_pid', 0)} "
              f"unparsed={sk.get('unparsed', 0)} error={sk.get('error', 0)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
