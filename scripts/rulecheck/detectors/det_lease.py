"""Inspect existing local lease metadata without claiming, releasing, or writing.

RULECHECK_OWNER identifies the caller; unknown/expired ownership remains a warning.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

from core import Finding, ROOT
from collection import safe_path


def _overlaps(a: str, b: str) -> bool:
    a, b = a.replace("\\", "/").lower().rstrip("/"), b.replace("\\", "/").lower().rstrip("/")
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _records(root: Path):
    override = os.environ.get("RULECHECK_LEASE_DIR")
    if override:
        folder = Path(override)
    else:
        # Reuse the current ownership ledger's read-only iterator and path SSOT.
        from scripts.lease_conflict_autoflow import LOCKS_DIR, iter_lock_leases
        folder = root / LOCKS_DIR
    try:
        folder.resolve().relative_to(root.resolve())
    except ValueError:
        raise ValueError("lease-directory-outside-root") from None
    if folder.is_symlink():
        raise ValueError("linked-lease-directory")
    if not folder.exists():
        return
    relative = folder.relative_to(root).as_posix()
    if safe_path(root, relative)[1]:
        raise ValueError("unsafe-lease-directory")
    if not override:
        for p in folder.glob("*.lock"):
            if safe_path(root, (p / "lease.json").relative_to(root).as_posix())[1]:
                raise ValueError("unsafe-lease-record")
        for _, _, record, _ in iter_lock_leases(root):
            if record is None:
                raise ValueError("unreadable-lease-record")
            yield record
        return
    for p in sorted(folder.glob("*.lock")):
        if p.is_symlink():
            raise ValueError("linked-lease-record")
        candidates = [p] if p.is_file() else [p / "lease.json", p / "owner.json"]
        for record in candidates:
            if not record.is_file():
                continue
            if record.is_symlink() or record.stat().st_size > 1024 * 1024:
                raise ValueError("invalid-lease-record")
            yield json.loads(record.read_text(encoding="utf-8-sig"))
            break


def _paths(record):
    values = list(record.get("targetPaths", [])) + list(record.get("reservePaths", []))
    for target in record.get("targets", []):
        values.append(target.get("path", "") if isinstance(target, dict) else target)
    return [p for p in values if isinstance(p, str) and p]


def detect(changes):
    root = Path(os.environ.get("RULECHECK_ROOT", str(ROOT)))
    caller = os.environ.get("RULECHECK_OWNER", "")
    findings = []
    for record in _records(root):
        if not isinstance(record, dict):
            raise ValueError("invalid-lease-metadata")
        owner = record.get("ownerId", "")
        caller_hash = hashlib.sha256(caller.encode("utf-8")).hexdigest() if caller else ""
        if caller and (owner == caller or record.get("ownerHash") == caller_hash):
            continue
        if str(record.get("state", record.get("status", ""))).lower() in ("released", "done", "aborted", "closed"):
            continue
        active = False
        if record.get("expiresAtUtc"):
            until = datetime.fromisoformat(record["expiresAtUtc"].replace("Z", "+00:00"))
            active = until.astimezone(timezone.utc) > datetime.now(timezone.utc)
        paths = _paths(record)
        for cf in changes:
            if any(_overlaps(cf.path, p) for p in paths):
                findings.append(Finding("LEASE-PRESERVE-FOREIGN", "BLOCK" if active else "WARN",
                                        cf.path, 0, "File overlaps another lease; ownership must be verified."))
    return findings
