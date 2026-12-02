#!/usr/bin/env python3
"""Read-only post-boot checkpoint resume inventory for demo-1.

The collector inspects the durable fleet progress manifests, the central
execution coordinator state, the devin-sub tick runtime marker, and active work
journals.  It never writes those inputs, never releases or mutates a claim, and
emits only redacted metadata.  A checkpoint is marked ``resumable`` only when
it is unfinished and there is no live/unverified owner PID, no no-retry
auth/quota hold, and no overlapping live foreign central claim.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from datetime import datetime, timezone
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import central_exec_coordinator as central_coord
import devin_fleet_progress as fleet_progress
import work_journal
from codex_parallel_lib import recent_journals
from post_boot_chat_readiness import redact_text as redact_transport_text
from post_boot_restart_guard import redact_text

SCHEMA = "awx.post-boot-checkpoint-resume/v1"
ROOT = Path(__file__).resolve().parents[1]
FLEET_DIR_REL = Path("data") / "agent-handoff" / "devin-fleet"
CENTRAL_STATE_REL = Path("var") / "central-coord" / "state.json"
JOURNAL_BASE_REL = work_journal.BASE
DEFAULT_TICK_RUNTIME = Path(r"C:\Users\nninn\grokbot-tools\devin-sub\tick-runtime.json")
TICK_RUNTIME_ENV = "POST_BOOT_CHECKPOINT_TICK_RUNTIME"
MAX_JSON_BYTES = 1024 * 1024
MAX_FLEET_FILES = 128
MAX_PATHS_IN_OUTPUT = 12
MAX_REASONS = 8
NO_AUTO_RESUME_STAGES = {"ACCESS_HOLD", "REGISTRATION_HOLD", "RELEASE_HOLD"}
MANUAL_JOB_STATES = {"BLOCKED", "NEEDS_CONFIRM"}
FINALIZED = "FINALIZED"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_iso(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat()


def clean_text(value: Any, limit: int = 180) -> str:
    return redact_transport_text(redact_text(value, limit=limit), limit=limit)


def clean_path_text(value: Any) -> str:
    text = str(value or "").replace("\\", "/").strip()
    while text.startswith("./"):
        text = text[2:]
    return text


def clean_paths(value: Any, limit: int = MAX_PATHS_IN_OUTPUT) -> list[str]:
    if not isinstance(value, list):
        return []
    rows = []
    for item in value[:limit]:
        if isinstance(item, str) and item.strip():
            rows.append(clean_text(clean_path_text(item), limit=240))
    return rows


def all_clean_paths(value: Any, limit: int = 64) -> list[str]:
    if not isinstance(value, list):
        return []
    rows = []
    for item in value[:limit]:
        if isinstance(item, str) and item.strip():
            rows.append(clean_path_text(item).lower())
    return rows


def display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return str(path).replace("\\", "/")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json_object(path: Path, *, max_bytes: int = MAX_JSON_BYTES) -> dict[str, Any]:
    info: dict[str, Any] = {
        "path": str(path).replace("\\", "/"),
        "exists": False,
        "bytes": 0,
        "sha256": None,
        "doc": None,
        "error": None,
    }
    try:
        if not path.is_file():
            return info
        data = path.read_bytes()
        info.update(exists=True, bytes=len(data), sha256=sha256_bytes(data))
        if len(data) > max_bytes:
            info["error"] = "json-oversize"
            return info
        doc = json.loads(data.decode("utf-8-sig", errors="replace"))
        if not isinstance(doc, dict):
            info["error"] = "json-root-not-object"
            return info
        info["doc"] = doc
    except (OSError, ValueError) as exc:
        info["error"] = clean_text(f"{exc.__class__.__name__}:read-failed", limit=120)
    return info


def coerce_pid(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        pid = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return pid if pid > 0 else 0


def probe_entry(entry: dict[str, Any], cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any]:
    pid = coerce_pid(entry.get("pid"))
    if not pid:
        return {"bound": False, "state": "unbound", "live": False, "dead": False, "reused": False}
    key = (pid, entry.get("pidStart"), str(entry.get("hostHash") or entry.get("ownerHostHash") or "").lower())
    if key not in cache:
        try:
            cache[key] = dict(central_coord._owner_probe(entry))
        except Exception:
            cache[key] = {"bound": True, "state": "unknown", "live": False, "dead": False, "reused": False}
    return dict(cache[key])


def pid_blocking_reason(probe: dict[str, Any]) -> str | None:
    state = str(probe.get("state") or "")
    if probe.get("live") is True or state == "alive":
        return "active-pid-live"
    if state in {"unknown", "remote"}:
        return "active-pid-unverified"
    return None


def pid_reference(source: str, owner: str, entry: dict[str, Any],
                  cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any] | None:
    pid = coerce_pid(entry.get("pid"))
    if not pid:
        return None
    probe = probe_entry(entry, cache)
    blocking = pid_blocking_reason(probe)
    return {
        "pid": pid,
        "source": source,
        "owner": clean_text(owner or "-", limit=120),
        "state": str(probe.get("state") or "unknown"),
        "live": bool(probe.get("live")),
        "dead": bool(probe.get("dead")),
        "reused": bool(probe.get("reused")),
        "blocking": bool(blocking),
        "blockingReason": blocking,
    }


def merge_pid_observations(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[int, dict[str, Any]] = {}
    for row in rows:
        pid = coerce_pid(row.get("pid"))
        if not pid:
            continue
        current = merged.setdefault(pid, {
            "pid": pid,
            "sources": [],
            "owners": [],
            "state": str(row.get("state") or "unknown"),
            "live": False,
            "dead": False,
            "reused": False,
            "blocking": False,
            "blockingReasons": [],
        })
        for key, value in (("sources", row.get("source")), ("owners", row.get("owner"))):
            if value and value not in current[key]:
                current[key].append(value)
        current["live"] = current["live"] or bool(row.get("live"))
        current["dead"] = current["dead"] or bool(row.get("dead"))
        current["reused"] = current["reused"] or bool(row.get("reused"))
        current["blocking"] = current["blocking"] or bool(row.get("blocking"))
        if row.get("blocking"):
            current["state"] = str(row.get("state") or current["state"])
        reason = row.get("blockingReason")
        if reason and reason not in current["blockingReasons"]:
            current["blockingReasons"].append(reason)
    return [merged[pid] for pid in sorted(merged)]


def central_claim_rows(doc: dict[str, Any] | None, now: datetime,
                       cache: dict[tuple[Any, ...], dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    live_rows: list[dict[str, Any]] = []
    pid_rows: list[dict[str, Any]] = []
    if not isinstance(doc, dict):
        return rows, live_rows, pid_rows
    boot = central_coord.windows_last_boot_time(now)
    for index, claim in enumerate(doc.get("claims") or []):
        if not isinstance(claim, dict):
            continue
        paths = all_clean_paths(claim.get("paths"))
        probe = probe_entry(claim, cache)
        try:
            live = bool(central_coord._owner_live(claim, now, boot))
        except Exception:
            live = True
        worker = clean_text(claim.get("worker") or f"claim-{index}", limit=120)
        row = {
            "id": clean_text(claim.get("id") or f"claim-{index}", limit=120),
            "worker": worker,
            "paths": clean_paths(claim.get("paths")),
            "pathCount": len(paths),
            "generation": claim.get("generation"),
            "pid": coerce_pid(claim.get("pid")) or None,
            "ownerState": str(probe.get("state") or "unknown"),
            "active": live,
            "acquiredAt": clean_text(claim.get("acquiredAt") or "", limit=80),
            "expiresAt": clean_text(claim.get("expiresAt") or "", limit=80),
            "runId": clean_text(claim.get("runId") or "", limit=120) or None,
            "taskId": clean_text(claim.get("taskId") or "", limit=120) or None,
        }
        rows.append(row)
        if live:
            live_rows.append({**row, "pathsAll": paths})
        ref = pid_reference("central-claim", worker, claim, cache)
        if ref:
            pid_rows.append(ref)
    auth = doc.get("portAuth")
    if isinstance(auth, dict):
        ref = pid_reference("central-port-auth", str(auth.get("worker") or "port-auth"), auth, cache)
        if ref:
            pid_rows.append(ref)
    return rows, live_rows, pid_rows


def overlap_any(paths: list[str], other_paths: list[str]) -> bool:
    return any(first and second and central_coord.overlap(first, second)
               for first in paths for second in other_paths)


def foreign_claim_conflicts(worker: str, paths: list[str], live_claims: list[dict[str, Any]],
                            *, self_task_id: str | None = None,
                            self_run_id: str | None = None) -> list[dict[str, Any]]:
    conflicts = []
    for claim in live_claims:
        same_owner = claim.get("worker") == worker
        same_task = self_task_id and claim.get("taskId") == self_task_id
        same_run = self_run_id and claim.get("runId") == self_run_id
        if same_owner or same_task or same_run:
            continue
        claim_paths = list(claim.get("pathsAll") or [])
        if overlap_any(paths, claim_paths):
            conflicts.append({
                "claimId": claim.get("id"),
                "worker": claim.get("worker"),
                "ownerState": claim.get("ownerState"),
                "pathCount": claim.get("pathCount", len(claim_paths)),
            })
    return conflicts[:MAX_REASONS]


def no_retry_boundary(job: dict[str, Any]) -> str | None:
    signal = " ".join(str(job.get(key) or "") for key in ("reason", "blockerReason", "verdict", "state"))
    return fleet_progress.boundary_reason(signal)


def fleet_job_row(name: str, job: dict[str, Any], live_claims: list[dict[str, Any]],
                  cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any]:
    stage = str(job.get("stage") or "UNKNOWN")
    state_text = str(job.get("state") or "")
    worker = clean_text(job.get("worker") or name, limit=140)
    run_id = clean_text(job.get("run_id") or "", limit=140) or None
    access = str(job.get("access") or "edit")
    paths = all_clean_paths(job.get("allowed_paths"))
    ref = pid_reference("fleet-job", worker, job, cache)
    pid_reason = pid_blocking_reason(probe_entry(job, cache)) if ref else None
    boundary = no_retry_boundary(job)
    manual_stage = stage in NO_AUTO_RESUME_STAGES or state_text in MANUAL_JOB_STATES
    conflicts = [] if access == "read-only" else foreign_claim_conflicts(
        worker, paths, live_claims, self_run_id=run_id)
    finished = stage in fleet_progress.FINISHED
    reasons: list[str] = []
    if finished:
        status = "TERMINAL"
        reasons.append("terminal-stage")
    elif pid_reason:
        status = "ACTIVE_DUPLICATE_GUARD"
        reasons.append(pid_reason)
    elif boundary:
        status = "HOLD_NO_RETRY"
        reasons.append("no-retry-boundary:" + str(boundary))
    elif manual_stage:
        status = "HOLD_MANUAL_REVIEW"
        reasons.append("manual-checkpoint-state")
    elif conflicts:
        status = "BLOCKED_FOREIGN_CLAIM"
        reasons.append("foreign-active-claim-overlap")
    else:
        status = "RESUMABLE"
        reasons.append("unfinished-stage:" + stage[:48])
    return {
        "name": clean_text(name, limit=120),
        "worker": worker,
        "runId": run_id,
        "access": access,
        "stage": stage,
        "state": state_text or None,
        "started": bool(job.get("started")),
        "released": bool(job.get("released")),
        "pathCount": len(paths),
        "paths": clean_paths(job.get("allowed_paths")),
        "terminal": finished,
        "unfinished": not finished,
        "checkpointState": status,
        "resumable": status == "RESUMABLE",
        "reasons": reasons[:MAX_REASONS],
        "pid": ref,
        "foreignClaimConflicts": conflicts,
        "reason": clean_text(job.get("reason") or "", limit=180) or None,
        "blockerReason": clean_text(job.get("blockerReason") or "", limit=180) or None,
    }


def fleet_file_row(path: Path, root: Path, live_claims: list[dict[str, Any]],
                   cache: dict[tuple[Any, ...], dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fleet_id = path.name[:-len(".fleet-progress.json")]
    info = read_json_object(path)
    row: dict[str, Any] = {
        "type": "fleet",
        "id": clean_text(fleet_id, limit=160),
        "file": display_path(path, root),
        "fileSha256": info.get("sha256"),
        "schema": None,
        "state": "INVALID",
        "resumable": False,
        "unfinished": True,
        "reasons": [],
        "counts": {"jobs": 0, "terminalJobs": 0, "unfinishedJobs": 0, "resumableJobs": 0},
        "jobs": [],
        "finalization": {"status": None, "ok": False},
        "activePids": [],
    }
    pid_rows: list[dict[str, Any]] = []
    if info.get("error"):
        row["reasons"] = ["input-unreadable:" + str(info["error"])]
        return row, pid_rows
    doc = info.get("doc")
    if not isinstance(doc, dict) or doc.get("schema") != fleet_progress.SCHEMA:
        row["reasons"] = ["fleet-schema-mismatch"]
        return row, pid_rows
    jobs_doc = doc.get("jobs")
    if not isinstance(jobs_doc, dict):
        row["schema"] = doc.get("schema")
        row["reasons"] = ["fleet-jobs-missing"]
        return row, pid_rows

    jobs = []
    for name in sorted(jobs_doc):
        job = jobs_doc[name]
        if not isinstance(job, dict):
            jobs.append({
                "name": clean_text(name, limit=120), "stage": "INVALID", "terminal": False,
                "unfinished": True, "checkpointState": "INVALID", "resumable": False,
                "reasons": ["job-not-object"], "paths": [], "pathCount": 0,
                "foreignClaimConflicts": [], "pid": None,
            })
            continue
        job_row = fleet_job_row(name, job, live_claims, cache)
        jobs.append(job_row)
        if job_row.get("pid"):
            pid_rows.append(job_row["pid"])

    terminal = sum(1 for job in jobs if job.get("terminal"))
    unfinished_rows = [job for job in jobs if job.get("unfinished")]
    resumable_rows = [job for job in unfinished_rows if job.get("resumable")]
    final = doc.get("finalization") if isinstance(doc.get("finalization"), dict) else {}
    final_status = str(final.get("status") or "") or None
    final_ok = final.get("ok") is True or final_status == FINALIZED
    final_incomplete = not final_ok

    blocking_states = {job.get("checkpointState") for job in unfinished_rows}
    if not jobs:
        state = "INVALID"
        reasons = ["fleet-jobs-empty"]
        resumable = False
    elif unfinished_rows:
        if "ACTIVE_DUPLICATE_GUARD" in blocking_states:
            state = "ACTIVE_DUPLICATE_GUARD"
        elif "HOLD_NO_RETRY" in blocking_states:
            state = "HOLD_NO_RETRY"
        elif "BLOCKED_FOREIGN_CLAIM" in blocking_states:
            state = "BLOCKED_FOREIGN_CLAIM"
        elif "HOLD_MANUAL_REVIEW" in blocking_states or "INVALID" in blocking_states:
            state = "HOLD_MANUAL_REVIEW"
        else:
            state = "RESUMABLE"
        reasons = sorted({reason for job in unfinished_rows for reason in job.get("reasons", [])})[:MAX_REASONS]
        resumable = state == "RESUMABLE" and bool(resumable_rows) and len(resumable_rows) == len(unfinished_rows)
    elif final_incomplete:
        failed = any(job.get("stage") == "FAIL" for job in jobs)
        state = "FINALIZATION_INCOMPLETE" if not failed else "COMPLETE_WITH_FAILURES"
        reasons = ["finalization-incomplete"] if not failed else ["terminal-failure-manual-review", "finalization-incomplete"]
        resumable = not failed
    else:
        state = "COMPLETE"
        reasons = ["all-jobs-terminal-finalized"]
        resumable = False

    active_pids = [job["pid"] for job in jobs if isinstance(job.get("pid"), dict) and job["pid"].get("blocking")]
    row.update(
        schema=doc.get("schema"),
        state=state,
        resumable=resumable,
        unfinished=bool(unfinished_rows) or final_incomplete,
        reasons=reasons,
        counts={
            "jobs": len(jobs),
            "terminalJobs": terminal,
            "unfinishedJobs": len(unfinished_rows),
            "resumableJobs": len(resumable_rows),
        },
        jobs=jobs,
        finalization={
            "status": final_status,
            "ok": bool(final.get("ok") is True),
            "verifiedAtUtc": clean_text(final.get("verifiedAtUtc") or "", limit=80) or None,
        },
        activePids=active_pids,
        planSha256=doc.get("planSha256"),
        executionOwner=clean_text(doc.get("executionOwner") or "", limit=80) or None,
    )
    return row, pid_rows


def collect_fleets(root: Path, live_claims: list[dict[str, Any]],
                   cache: dict[tuple[Any, ...], dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    directory = root / FLEET_DIR_REL
    info: dict[str, Any] = {
        "path": display_path(directory, root),
        "exists": directory.is_dir(),
        "filesScanned": 0,
        "filesPresent": 0,
        "fileCap": MAX_FLEET_FILES,
        "truncated": False,
        "errors": [],
    }
    rows: list[dict[str, Any]] = []
    pid_rows: list[dict[str, Any]] = []
    if not directory.is_dir():
        return rows, info, pid_rows
    try:
        paths = sorted(directory.glob("*.fleet-progress.json"))
    except OSError as exc:
        info["errors"].append(clean_text(f"{exc.__class__.__name__}:scan-failed", limit=120))
        return rows, info, pid_rows
    info["filesPresent"] = len(paths)
    info["truncated"] = len(paths) > MAX_FLEET_FILES
    for path in paths[:MAX_FLEET_FILES]:
        row, refs = fleet_file_row(path, root, live_claims, cache)
        rows.append(row)
        pid_rows.extend(refs)
    info["filesScanned"] = len(rows)
    return rows, info, pid_rows


def collect_verify_queue(doc: dict[str, Any] | None, live_claims: list[dict[str, Any]],
                         cache: dict[tuple[Any, ...], dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    pid_rows: list[dict[str, Any]] = []
    tickets = doc.get("verifyQueue") if isinstance(doc, dict) else []
    if not isinstance(tickets, list):
        tickets = []
    pending = [ticket for ticket in tickets if isinstance(ticket, dict) and ticket.get("state") == "pending"]
    for ticket in pending:
        worker = clean_text(ticket.get("worker") or "-", limit=140)
        paths = all_clean_paths(ticket.get("paths"))
        ref = pid_reference("verify-queue", worker, ticket, cache)
        if ref:
            pid_rows.append(ref)
        pid_reason = pid_blocking_reason(probe_entry(ticket, cache)) if ref else None
        conflicts = foreign_claim_conflicts(worker, paths, live_claims)
        reasons = ["pending-verify-ticket"]
        if pid_reason:
            state = "ACTIVE_DUPLICATE_GUARD"
            reasons.append(pid_reason)
        elif conflicts:
            state = "BLOCKED_FOREIGN_CLAIM"
            reasons.append("foreign-active-claim-overlap")
        else:
            state = "RESUMABLE"
        postimages = ticket.get("postimages")
        rows.append({
            "type": "verifyQueue",
            "id": clean_text(ticket.get("id") or "-", limit=140),
            "worker": worker,
            "state": state,
            "resumable": state == "RESUMABLE",
            "unfinished": True,
            "reasons": reasons[:MAX_REASONS],
            "note": clean_text(ticket.get("note") or "", limit=220),
            "paths": clean_paths(ticket.get("paths")),
            "pathCount": len(paths),
            "enqueuedAt": clean_text(ticket.get("enqueuedAt") or "", limit=80),
            "pid": ref,
            "postimageCount": len(postimages) if isinstance(postimages, dict) else 0,
            "foreignClaimConflicts": conflicts,
        })
    summary = {
        "total": len(tickets),
        "pending": len(pending),
        "nonPending": len(tickets) - len(pending),
    }
    return rows, summary, pid_rows


def collect_active_journals(root: Path, live_claims: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    base = root / JOURNAL_BASE_REL
    info: dict[str, Any] = {
        "path": JOURNAL_BASE_REL,
        "exists": base.is_dir(),
        "activeCount": 0,
        "rowsReturned": 0,
        "rowCap": work_journal.MAX_JOURNALS,
        "discovery": {},
        "errors": [],
    }
    rows: list[dict[str, Any]] = []
    if not base.is_dir():
        return rows, info
    discovery: dict[str, Any] = {}
    try:
        journals = list(recent_journals(root, work_journal.MAX_JOURNALS, active_only=True, diagnostics=discovery))
        info["discovery"] = discovery
    except Exception as exc:
        info["errors"].append(clean_text(f"{exc.__class__.__name__}:list-failed", limit=120))
        return rows, info
    info["activeCount"] = len(journals)
    for journal in journals:
        if not isinstance(journal, dict):
            continue
        task_id = str(journal.get("taskId") or "")
        scope = all_clean_paths(journal.get("plannedScope"))
        agent = clean_text(journal.get("agent") or "-", limit=120)
        conflicts = foreign_claim_conflicts(agent, scope, live_claims, self_task_id=task_id)
        reasons = ["journal-in-progress", "owner-pid-not-recorded"]
        if conflicts:
            state = "BLOCKED_FOREIGN_CLAIM"
            reasons.append("foreign-active-claim-overlap")
        else:
            state = "RESUMABLE"
        rows.append({
            "type": "workJournal",
            "id": clean_text(task_id or "-", limit=140),
            "agent": agent,
            "status": clean_text(journal.get("status") or "in_progress", limit=40),
            "result": clean_text(journal.get("result") or "", limit=60) or None,
            "state": state,
            "resumable": state == "RESUMABLE",
            "unfinished": True,
            "reasons": reasons[:MAX_REASONS],
            "purpose": clean_text(journal.get("purpose") or "", limit=180),
            "pathCount": len(scope),
            "paths": clean_paths(journal.get("plannedScope")),
            "eventCount": len(journal.get("events") or []),
            "startedAtUtc": clean_text(journal.get("startedAtUtc") or "", limit=80),
            "updatedAtUtc": clean_text(journal.get("updatedAtUtc") or "", limit=80),
            "foreignClaimConflicts": conflicts,
            "loadError": None,
        })
    info["rowsReturned"] = len(rows)
    return rows, info


def tick_runtime_summary(path: Path, cache: dict[tuple[Any, ...], dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    info = read_json_object(path, max_bytes=256 * 1024)
    doc = info.get("doc") if isinstance(info.get("doc"), dict) else {}
    ref = pid_reference("devin-sub-tick", "devin-sub", doc, cache) if doc else None
    row = {
        "path": str(path).replace("\\", "/"),
        "exists": bool(info.get("exists")),
        "sha256": info.get("sha256"),
        "error": info.get("error"),
        "pid": coerce_pid(doc.get("pid")) or None,
        "startedAt": clean_text(doc.get("startedAt") or "", limit=80) or None,
        "indexVersion": doc.get("indexVersion"),
        "loadedSourceSha256": doc.get("loadedSourceSha256"),
        "loadedFallbackSha256": doc.get("loadedFallbackSha256"),
        "pidObservation": ref,
        "duplicateGuard": bool(ref and ref.get("blocking")),
    }
    return row, [ref] if ref else []


def collect_resumable_checkpoints(root=None) -> dict:
    """Collect read-only post-boot checkpoint resume evidence.

    ``root`` defaults to the repository root containing this script.  The return
    value is JSON-serializable and contains no event bodies, command lines,
    credentials, preimage/postimage maps, or raw journal text.
    """
    root_path = Path(root).resolve() if root is not None else ROOT
    now = utc_now()
    cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    central_path = root_path / CENTRAL_STATE_REL
    central_info = read_json_object(central_path)
    central_doc = central_info.get("doc") if isinstance(central_info.get("doc"), dict) else None
    claim_rows, live_claims, central_pid_rows = central_claim_rows(central_doc, now, cache)

    tick_path = Path(os.environ.get(TICK_RUNTIME_ENV, str(DEFAULT_TICK_RUNTIME)))
    tick_row, tick_pid_rows = tick_runtime_summary(tick_path, cache)

    fleet_rows, fleet_info, fleet_pid_rows = collect_fleets(root_path, live_claims, cache)
    verify_rows, verify_summary, verify_pid_rows = collect_verify_queue(central_doc, live_claims, cache)
    journal_rows, journal_info = collect_active_journals(root_path, live_claims)

    pid_observations = merge_pid_observations(
        central_pid_rows + tick_pid_rows + fleet_pid_rows + verify_pid_rows)
    active_pids = [row for row in pid_observations if row.get("blocking")]

    checkpoints = []
    for row in fleet_rows:
        if row.get("state") != "COMPLETE":
            checkpoints.append(row)
    checkpoints.extend(verify_rows)
    checkpoints.extend(journal_rows)

    summary = {
        "fleetsScanned": len(fleet_rows),
        "unfinishedFleets": sum(1 for row in fleet_rows if row.get("unfinished")),
        "resumableFleets": sum(1 for row in fleet_rows if row.get("resumable")),
        "invalidFleets": sum(1 for row in fleet_rows if row.get("state") == "INVALID"),
        "verifyPending": len(verify_rows),
        "resumableVerifyTickets": sum(1 for row in verify_rows if row.get("resumable")),
        "activeJournals": len(journal_rows),
        "resumableJournals": sum(1 for row in journal_rows if row.get("resumable")),
        "checkpointCount": len(checkpoints),
        "resumableCheckpoints": sum(1 for row in checkpoints if row.get("resumable")),
        "activeOrUnverifiedPids": len(active_pids),
        "liveCentralClaims": sum(1 for row in claim_rows if row.get("active")),
    }

    return {
        "schema": SCHEMA,
        "generatedAtUtc": utc_iso(now),
        "root": str(root_path).replace("\\", "/"),
        "summary": summary,
        "inputs": {
            "fleetProgress": fleet_info,
            "centralState": {
                "path": display_path(central_path, root_path),
                "exists": bool(central_info.get("exists")),
                "bytes": central_info.get("bytes"),
                "sha256": central_info.get("sha256"),
                "error": central_info.get("error"),
                "schemaVersion": (central_doc or {}).get("schemaVersion"),
                "counts": {
                    "claims": len(claim_rows),
                    "liveClaims": summary["liveCentralClaims"],
                    "verifyTotal": verify_summary.get("total", 0),
                    "verifyPending": verify_summary.get("pending", 0),
                },
            },
            "devinSubTickRuntime": tick_row,
            "workJournals": journal_info,
        },
        "pidObservations": pid_observations,
        "activePids": active_pids,
        "centralClaims": claim_rows,
        "fleets": fleet_rows,
        "verifyQueue": verify_rows,
        "workJournals": journal_rows,
        "checkpoints": checkpoints,
        "safety": {
            "readOnly": True,
            "mutatedForeignClaims": False,
            "retriesAuthOrQuota": False,
            "secretRedaction": "redacted-key-token-patterns-and-bounded-text",
            "duplicatePidGuard": "live-or-unverified-owner-pids-block-resume",
        },
    }


def compact_lines(report: dict[str, Any], *, max_rows: int = 24) -> list[str]:
    summary = report.get("summary") or {}
    lines = [
        "POST_BOOT_CHECKPOINT_RESUME fleets={fleetsScanned} resumableFleets={resumableFleets} "
        "verifyPending={verifyPending} resumableVerify={resumableVerifyTickets} "
        "activeJournals={activeJournals} resumableJournals={resumableJournals} "
        "checkpoints={checkpointCount} resumable={resumableCheckpoints} activePids={activeOrUnverifiedPids}".format(
            **{key: summary.get(key, 0) for key in (
                "fleetsScanned", "resumableFleets", "verifyPending", "resumableVerifyTickets",
                "activeJournals", "resumableJournals", "checkpointCount", "resumableCheckpoints",
                "activeOrUnverifiedPids")})
    ]
    checkpoints = report.get("checkpoints") or []
    for row in checkpoints[:max_rows]:
        reason_text = ",".join(str(reason) for reason in (row.get("reasons") or [])[:3]) or "-"
        lines.append("{} {} state={} resumable={} reasons={}".format(
            str(row.get("type") or "checkpoint").upper(),
            clean_text(row.get("id") or "-", limit=100),
            row.get("state") or row.get("checkpointState") or "UNKNOWN",
            str(bool(row.get("resumable"))).lower(),
            clean_text(reason_text, limit=160),
        ))
    if len(checkpoints) > max_rows:
        lines.append("MORE_CHECKPOINTS={}".format(len(checkpoints) - max_rows))
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="post_boot_checkpoint_resume.py",
        description="Read-only post-boot fleet/verifyQueue/journal checkpoint inventory")
    parser.add_argument("--root", help="repository root (default: script parent root)")
    parser.add_argument("--json", action="store_true", help="print full JSON report (default)")
    parser.add_argument("--compact", action="store_true", help="print bounded grep-able summary lines")
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    args = build_parser().parse_args(argv)
    report = collect_resumable_checkpoints(args.root)
    if args.compact and not args.json:
        for line in compact_lines(report):
            print(line)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
