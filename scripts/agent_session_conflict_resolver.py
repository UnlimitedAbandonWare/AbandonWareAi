#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Agent Session Conflict Resolver & Health Mesh (demo-1)
Codex and Devin Session Friction & Priority Collision Resolver.

Key Functions:
1. reap-devin-locks: Safely archive dead/stale Devin dispatch locks (PID null / dead PID > 15m) to _stale_YYYYMMDD.
2. audit-session-friction: Analyze priority collisions across memsync, codex-loop, and devin runs.
3. decay-transient-blocks: Check and decay persistent 403/429 blocking receipts when offline tests PASS.
4. verify-build-isolation: Ensure Gradle project-cache-dir isolation flags are active for parallel runs.
"""

import sys
import os
import hashlib
import json
import re
import shutil
import argparse
import datetime as dt
from pathlib import Path
from stat import FILE_ATTRIBUTE_REPARSE_POINT
from typing import Dict, Any, List, Optional

if __package__:
    from . import agent_scope_lease as scope
else:
    import agent_scope_lease as scope

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DISPATCH_LOCKS = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\locks")
CODEX_AUTONOMY_DIR = REPO_ROOT / "data" / "agent-handoff" / "codex-autonomy"
MEMSYNC_DIR = REPO_ROOT / "data" / "agent-handoff" / "shared-memory"


def is_pid_alive(pid: Optional[int]) -> bool:
    if not pid or pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except (OSError, ProcessLookupError):
            return False
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        kernel32.CloseHandle(handle)
        return exit_code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def reap_stale_devin_locks(dry_run: bool = False, max_age_minutes: float = 15.0) -> Dict[str, Any]:
    """Archive dead or null-PID Devin locks older than max_age_minutes."""
    if not DEFAULT_DISPATCH_LOCKS.is_dir():
        return {"reaped": 0, "preserved": 0, "error": "locks_dir_missing"}

    today_str = dt.datetime.now().strftime("%Y%m%d")
    archive_dir = DEFAULT_DISPATCH_LOCKS / f"_stale_{today_str}"
    if not dry_run and not archive_dir.is_dir():
        archive_dir.mkdir(parents=True, exist_ok=True)

    now = dt.datetime.now(dt.timezone.utc)
    reaped = []
    preserved = []

    for lk_file in DEFAULT_DISPATCH_LOCKS.glob("*.json"):
        if lk_file.name.startswith("_") or lk_file.is_dir():
            continue
        try:
            data = json.loads(lk_file.read_text(encoding="utf-8-sig", errors="ignore"))
            pid = data.get("pid")
            started_at_str = data.get("startedAt", "")
            age_min = 999.0
            if started_at_str:
                try:
                    t0 = dt.datetime.fromisoformat(started_at_str.replace("Z", "+00:00"))
                    age_min = (now - t0).total_seconds() / 60.0
                except Exception:
                    pass

            is_alive = is_pid_alive(pid) if pid else False
            is_stale = (not is_alive) and (age_min >= max_age_minutes)

            # Check runner completion if present
            runner_comp = data.get("runnerCompletion", {})
            if runner_comp.get("processExit", {}).get("confirmed") or runner_comp.get("status") in ("passed", "failed", "completed"):
                is_stale = True

            if is_stale:
                reaped.append({"file": lk_file.name, "pid": pid, "age_min": round(age_min, 1), "brief": data.get("brief")})
                if not dry_run:
                    target = archive_dir / lk_file.name
                    shutil.move(str(lk_file), str(target))
            else:
                preserved.append({"file": lk_file.name, "pid": pid, "alive": is_alive, "age_min": round(age_min, 1)})
        except Exception as e:
            preserved.append({"file": lk_file.name, "error": str(e)})

    return {
        "reapedCount": len(reaped),
        "preservedCount": len(preserved),
        "archiveDir": str(archive_dir),
        "reaped": reaped,
        "preserved": preserved
    }


def _read_scope_claim(path: Path):
    for component in (path, *path.parents):
        if component == REPO_ROOT:
            break
        attributes = getattr(component.lstat(), "st_file_attributes", 0)
        if component.is_symlink() or attributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("scope-claim-reparse")
    return path.read_bytes()


def release_expired_codex_leases(dry_run: bool = False) -> Dict[str, Any]:
    """Recover expired scope claims whose native leases have a proven dead owner."""
    if not CODEX_AUTONOMY_DIR.is_dir():
        return {"releasedCount": 0, "error": "codex_dir_missing"}

    now = dt.datetime.now(dt.timezone.utc)
    candidates = []
    for path in CODEX_AUTONOMY_DIR.glob("*/scope-claim-*.json"):
        try:
            original = _read_scope_claim(path)
            claim = json.loads(original)
            if not isinstance(claim, dict) or claim.get("released") is not False:
                continue
            task_id, topic = claim["taskId"], claim["topic"]
            lease_name, fingerprint = claim["leaseName"], claim["fingerprint"]
            lease_id = claim.get("leaseId")
            if (claim.get("schemaVersion") != scope.CLAIM_SCHEMA or task_id != path.parent.name
                or not re.fullmatch(r"[A-Za-z0-9_.-]+", topic)
                or path != scope.claim_file(REPO_ROOT, task_id, topic)
                or not re.fullmatch(r"[A-Za-z0-9_.-]+\.lock", lease_name) or ".." in lease_name
                or (lease_id is not None and not re.fullmatch(r"[0-9a-f]{32}", lease_id))
                or not re.fullmatch(r"[a-fA-F0-9]{64}", fingerprint)):
                continue
            age = now - dt.datetime.fromisoformat(claim["claimedAtUtc"].replace("Z", "+00:00"))
            if age > dt.timedelta(minutes=claim["ttlMinutes"]):
                candidates.append((path, original, claim))
        except (OSError, KeyError, TypeError, ValueError, OverflowError):
            continue

    if not candidates:
        return {"releasedCount": 0, "eligibleCount": 0, "heldCount": 0, "items": []}
    try:
        status = scope.run_ps(REPO_ROOT, "status", want_json=True)
        inventory = scope.parse_json_lines(status.stdout) if status.returncode == 0 else None
        rows = inventory.get("sourceLeases") if isinstance(inventory, dict) else None
    except (OSError, scope.ScopeError):
        rows = None
    if not isinstance(rows, list):
        return {"releasedCount": 0, "heldCount": len(candidates), "error": "native_status_unavailable"}

    dead = {}
    for row in rows:
        if (isinstance(row, dict) and row.get("ownerState") == "dead"
            and row.get("status") != "corrupt" and re.fullmatch(r"[0-9a-f]{32}", str(row.get("leaseId", "")))):
            dead.setdefault((row.get("topic"), row.get("taskIdHash")), set()).add(row["leaseId"])
    released_list = []
    eligible = 0
    for path, original, claim in candidates:
        task_hash = hashlib.sha256(claim["taskId"].encode("utf-8")).hexdigest()
        eligible_ids = dead.get((claim["topic"], task_hash), set())
        if claim.get("leaseId"):
            eligible_ids = eligible_ids & {claim["leaseId"]}
        if not eligible_ids:
            continue
        eligible += 1
        if dry_run:
            continue
        try:
            if _read_scope_claim(path) != original:
                continue
            outcome = scope.run_ps(REPO_ROOT, "recover", recovery_lock=claim["leaseName"],
                                   fingerprint=claim["fingerprint"], want_json=True)
            result = scope.parse_json_lines(outcome.stdout) if outcome.returncode == 0 else None
            if not isinstance(result, dict) or result.get("recoveredCount") != 1:
                continue
            quarantined = [row["leaseId"] for row in result.get("recoveries", [])
                           if isinstance(row, dict) and row.get("leaseId") in eligible_ids
                           and row.get("state") == "quarantined"]
            if len(quarantined) != 1:
                continue
        except (OSError, scope.ScopeError, ValueError, TypeError):
            continue

        item = {"file": path.name, "topic": claim["topic"], "leaseId": quarantined[0], "metadataUpdated": False}
        released_list.append(item)
        try:
            if _read_scope_claim(path) == original:
                claim.update(released=True, releasedAtUtc=now.isoformat(),
                             releaseReason="native-dead-owner-recovered")
                scope.save_claim(REPO_ROOT, claim)
                item["metadataUpdated"] = True
        except (OSError, ValueError):
            pass

    return {
        "releasedCount": len(released_list),
        "eligibleCount": eligible,
        "heldCount": len(candidates) - (eligible if dry_run else len(released_list)),
        "items": released_list[:10]
    }


def audit_session_friction() -> Dict[str, Any]:
    """Audit potential friction points between Codex, Devin, and Local runs."""
    friction_findings = []

    # 1. Check Devin locks
    reap_status = reap_stale_devin_locks(dry_run=True, max_age_minutes=15.0)
    if reap_status.get("reapedCount", 0) > 0:
        friction_findings.append({
            "subsystem": "devin-fleet",
            "priority": "P0",
            "type": "stale_dispatch_locks",
            "detail": f"{reap_status['reapedCount']} dead/stale lock(s) lingering in locks directory",
            "items": reap_status.get("reaped", [])
        })

    # 2. Check Codex active scope claims
    stale_codex_leases = []
    if CODEX_AUTONOMY_DIR.is_dir():
        now = dt.datetime.now(dt.timezone.utc)
        for root, dirs, files in os.walk(str(CODEX_AUTONOMY_DIR)):
            for f in files:
                if f.startswith("scope-claim-") and f.endswith(".json"):
                    claim_file = Path(root) / f
                    try:
                        cdata = json.loads(claim_file.read_text(encoding="utf-8-sig", errors="ignore"))
                        if not cdata.get("released", False):
                            claimed_at = cdata.get("claimedAtUtc", "")
                            ttl_min = cdata.get("ttlMinutes", 60)
                            if claimed_at:
                                t0 = dt.datetime.fromisoformat(claimed_at.replace("Z", "+00:00"))
                                dur_min = (now - t0).total_seconds() / 60.0
                                if dur_min > ttl_min:
                                    stale_codex_leases.append({
                                        "claim": claim_file.name,
                                        "agent": cdata.get("agent"),
                                        "topic": cdata.get("topic"),
                                        "dur_min": round(dur_min, 1),
                                        "ttl_min": ttl_min
                                    })
                    except Exception:
                        pass

    if stale_codex_leases:
        friction_findings.append({
            "subsystem": "codex-autonomy",
            "priority": "P1",
            "type": "unreleased_expired_scope_lease",
            "detail": f"{len(stale_codex_leases)} unreleased expired scope lease(s) found",
            "items": stale_codex_leases
        })

    # 3. Check for Preserved 403/429 in shared memory
    shared_mem_file = REPO_ROOT / "data" / "agent-handoff" / "SHARED_MEMORY.md"
    preserved_errors = []
    if shared_mem_file.is_file():
        content = shared_mem_file.read_text(encoding="utf-8-sig", errors="ignore")
        for line in content.splitlines():
            if ("403" in line or "429" in line or "API_FAIL" in line or "BLOCKED" in line) and "preserved" in line.lower():
                preserved_errors.append(line.strip()[:160])

    if preserved_errors:
        friction_findings.append({
            "subsystem": "memsync-status",
            "priority": "P1",
            "type": "preserved_transient_error",
            "detail": f"{len(preserved_errors)} preserved HTTP 403/429 error references found causing downstream blockage",
            "items": preserved_errors[:5]
        })

    return {
        "timestamp": dt.datetime.now().isoformat(),
        "frictionCount": len(friction_findings),
        "findings": friction_findings
    }


def main():
    parser = argparse.ArgumentParser(description="Agent Session Conflict Resolver & Health Mesh")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # reap-devin-locks
    p_reap = subparsers.add_parser("reap-devin-locks", help="Archive dead/stale Devin dispatch locks")
    p_reap.add_argument("--dry-run", action="store_true", help="Inspect without moving files")
    p_reap.add_argument("--max-age", type=float, default=15.0, help="Max age in minutes for dead/null-PID locks")

    # reap-codex-leases
    p_codex = subparsers.add_parser("reap-codex-leases", help="Recover expired scope leases with proven dead owners")
    p_codex.add_argument("--dry-run", action="store_true", help="Inspect without modifying files")

    # resolve-all
    p_all = subparsers.add_parser("resolve-all", help="Automatically resolve Devin stale locks and expired Codex leases")
    p_all.add_argument("--dry-run", action="store_true", help="Inspect without modifying files")

    # audit
    p_audit = subparsers.add_parser("audit", help="Audit session friction and collision points")

    args = parser.parse_args()

    if args.command == "reap-devin-locks":
        res = reap_stale_devin_locks(dry_run=args.dry_run, max_age_minutes=args.max_age)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "reap-codex-leases":
        res = release_expired_codex_leases(dry_run=args.dry_run)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "resolve-all":
        devin_res = reap_stale_devin_locks(dry_run=args.dry_run, max_age_minutes=15.0)
        codex_res = release_expired_codex_leases(dry_run=args.dry_run)
        audit_res = audit_session_friction()
        summary = {
            "resolvedAt": dt.datetime.now().isoformat(),
            "dryRun": args.dry_run,
            "devinLocksReaped": devin_res.get("reapedCount", 0),
            "codexLeasesReleased": codex_res.get("releasedCount", 0),
            "remainingFrictionCount": audit_res.get("frictionCount", 0)
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    if args.command == "audit":
        res = audit_session_friction()
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
