"""Shared supervision, DAG dependency normalization, progress projection, and capacity helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import zlib
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import central_exec_coordinator as coord
from devin_free_model_policy import DEFAULT_MANAGED_MODEL, managed_model_settings


TERMINAL_STATES = frozenset({"DONE", "FAILED", "BLOCKED", "CANCELLED", "SKIPPED"})
TERMINAL_VERDICTS = frozenset({"PASS", "FAIL", "CANCELLED"})
ACTIVE_RUN_STATES = frozenset({"SUBMITTING", "PENDING", "DISPATCHING", "RUNNING", "NEEDS_CONFIRM"})
NON_RETRYABLE_REASONS = ("401", "403", "429", "auth_failed", "rate_limited", "quota")
DISPATCH_DIR_DEFAULT = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch")
AUTO_REINFORCE_SENSORS = Path(r"D:\auto\auto-reinforce\sensors.ps1")
FREE_MODEL_CEILING = 20


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_after_iso(seconds: int) -> str:
    delta = timedelta(seconds=max(0, int(seconds)))
    return (datetime.now(timezone.utc) + delta).isoformat()


def _parse_iso(ts: Any) -> datetime | None:
    raw = str(ts or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def pid_alive(pid: Any, expected_start_ticks: int | None = None) -> bool:
    """Return True only if pid is an active nonsignaled OS process (and matches startTicks if given)."""
    try:
        num = int(pid)
    except (TypeError, ValueError):
        return False
    if num <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.WaitForSingleObject.restype = ctypes.c_uint32
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.GetProcessTimes.restype = ctypes.c_int
        kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] * 5
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]

        handle = kernel.OpenProcess(0x1000 | 0x00100000, False, num)
        if not handle:
            err = ctypes.get_last_error()
            if err == 5:  # ERROR_ACCESS_DENIED -> protected live process
                return True
            return False
        try:
            wait_rc = kernel.WaitForSingleObject(handle, 0)
            if wait_rc != 0x00000102:  # WAIT_TIMEOUT
                return False
            if expected_start_ticks is not None:
                times = (ctypes.c_uint64 * 4)()
                if kernel.GetProcessTimes(
                    handle, ctypes.byref(times), ctypes.byref(times, 8),
                    ctypes.byref(times, 16), ctypes.byref(times, 24),
                ):
                    if int(times[0]) != int(expected_start_ticks):
                        return False
            return True
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(num, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _string_refs(raw: Any, field: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(x, str) and x.strip() for x in raw):
        raise ValueError(f"{field} must be a list of non-empty task ids")
    return [x.strip() for x in raw]


def normalize_task_dependencies(task: dict[str, Any]) -> list[str]:
    """Merge after / dependsOn / depends_on aliases cleanly into canonical after."""
    merged: list[str] = []
    for key in ("after", "dependsOn", "depends_on"):
        if key in task and task.get(key) is not None:
            for ref in _string_refs(task.get(key), key):
                if ref not in merged:
                    merged.append(ref)
    return merged


def acceptance_flags(counts, total):
    """Direct acceptance and readiness after repairs/skips are distinct."""
    accepted = counts["accepted"]
    satisfied = (accepted > 0 and counts.get("satisfied", accepted) == total
                 and counts.get("unrepairedFailures", counts.get("failedVerdict", 0)) == 0)
    return {"allAccepted": total > 0 and accepted == total, "allSatisfied": satisfied}


def directly_accepted(job):
    stage = str(job.get("stage") or "").upper()
    verdict = str(job.get("verdict") or "").upper()
    return ((stage == "PASS" or (not stage and verdict == "PASS"))
            and job.get("accepted", True) is True and job.get("returned", True) is True
            and job.get("acceptanceStatus", "PASS") == "PASS"
            and job.get("terminal", True) is True and verdict in {"", "PASS", "DONE"}
            and job.get("state") in (None, "", "DONE") and not job.get("bindHold")
            and (job.get("access") != "edit" or job.get("released") is True))


def _is_repaired_failure(job: dict[str, Any], jobs: dict[str, Any]) -> bool:
    repairs = job.get("repairs")
    if not isinstance(repairs, list) or not repairs:
        return False
    return any(isinstance(jobs.get(r), dict) and directly_accepted(jobs[r]) for r in repairs)


def summarize_progress_jobs(jobs: dict[str, Any]) -> dict[str, Any]:
    """Compute strict separated counts for devin-fleet-progress/v1 jobs."""
    counts: dict[str, Any] = {
        "total": 0, "requested": 0, "registered": 0, "ready": 0,
        "submitting": 0, "pending": 0, "dispatching": 0, "running": 0,
        "terminal": 0, "done": 0, "failed": 0, "blocked": 0, "accepted": 0,
        "failedVerdict": 0, "repaired": 0, "unrepairedFailures": 0,
        "satisfied": 0, "skipped": 0, "released": 0, "blocked4xx": 0,
        "solFallbackTotal": 0, "solFallbackPassed": 0, "solFallbackFailed": 0,
        "solFallbackActive": 0,
        "canonicalStates": {
            "RUNNING": 0, "IDLE": 0, "QUEUED": 0, "WAITING": 0, "BLOCKED": 0,
            "RATE_LIMITED": 0, "UNRESPONSIVE": 0, "DELIVERY_UNKNOWN": 0,
            "RETURNED": 0, "VERIFYING": 0, "COMPLETED": 0, "FAILED": 0, "UNKNOWN": 0,
        },
    }
    try:
        from scripts.orch.eye.state_classifier import classify_canonical_state as _cls_eye
    except Exception:
        _cls_eye = None
    for job in (jobs or {}).values():
        if not isinstance(job, dict):
            continue
        counts["total"] += 1
        counts["requested"] += 1
        if _cls_eye is not None:
            c_st = _cls_eye({**job, "waitingOnDeps": str(job.get("stage") or "").upper() == "READY"})["canonicalState"]
            counts["canonicalStates"][c_st] = counts["canonicalStates"].get(c_st, 0) + 1
        stage = str(job.get("stage") or "").upper()
        state = str(job.get("state") or "").upper()
        verdict = str(job.get("verdict") or "").upper()
        reason = str(job.get("reason") or job.get("blockerReason") or "").lower()
        if state == "BLOCKED" or stage in {"ACCESS_HOLD", "REGISTRATION_HOLD", "CLAIM_WAIT"}:
            counts["blocked"] += 1
        is_sol_fb = job.get("executor") == "sol62_fallback" or isinstance(job.get("solFallback"), dict)
        if is_sol_fb:
            counts["solFallbackTotal"] += 1
            if stage == "PASS":
                counts["solFallbackPassed"] += 1
            elif stage == "FAIL" or state in {"FAILED", "BLOCKED"}:
                counts["solFallbackFailed"] += 1
            elif stage in {"ACTIVE", "REVIEW"}:
                counts["solFallbackActive"] += 1
        if job.get("run_id"):
            counts["registered"] += 1
        if stage == "READY":
            counts["ready"] += 1
        if stage == "SUBMITTING" or state == "SUBMITTING":
            counts["submitting"] += 1
        elif state == "PENDING":
            counts["pending"] += 1
        elif state == "DISPATCHING":
            counts["dispatching"] += 1
        elif state == "RUNNING":
            counts["running"] += 1
        if state in TERMINAL_STATES or stage in {"PASS", "FAIL", "SKIPPED", "TERMINAL"}:
            counts["terminal"] += 1
        if state == "DONE":
            counts["done"] += 1
        elif state in {"FAILED", "BLOCKED"}:
            counts["failed"] += 1
        if directly_accepted(job):
            counts["accepted"] += 1
            counts["satisfied"] += 1
        elif stage == "SKIPPED":
            counts["skipped"] += 1
            counts["satisfied"] += 1
        elif stage == "FAIL" or verdict == "FAIL" or state in {"FAILED", "BLOCKED"}:
            counts["failedVerdict"] += 1
            if stage == "FAIL" and _is_repaired_failure(job, jobs):
                counts["repaired"] += 1
                counts["satisfied"] += 1
            else:
                counts["unrepairedFailures"] += 1
        if job.get("released") is True:
            counts["released"] += 1
        if any(tok in reason for tok in NON_RETRYABLE_REASONS):
            counts["blocked4xx"] += 1
    counts["held"] = counts["total"] - counts["satisfied"]
    return counts


def state_signature(jobs: dict[str, Any], status: str) -> str:
    """Stable hash of job stages, states, run_ids, and verdicts."""
    rows = []
    for name in sorted(jobs or {}):
        job = jobs[name] if isinstance(jobs[name], dict) else {}
        rows.append([
            name,
            job.get("stage"),
            job.get("state"),
            job.get("run_id"),
            job.get("verdict"),
            job.get("released"),
        ])
    raw = json.dumps({"status": status, "rows": rows}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def compute_dynamic_interval(
    counts: dict[str, Any],
    jobs: dict[str, Any],
    status: str,
    prev_signature: str | None,
    idle_streak: int,
    min_sec: int = 60,
    max_sec: int = 120,
    *,
    fair_share_waiting: bool = False,
    jitter_key: str = "",
) -> tuple[int, str, int, str]:
    """Adjust polling interval dynamically between 60s and 120s based on state changes.

    When ``fair_share_waiting`` is True (Mode C fair-share active with runnable READY demand and
    positive provider capacity), uses a jittered 12-15s refill cadence to reclaim freed seats
    quickly without speculative cap overshoot.
    """
    lo = max(1, int(min_sec))
    hi = max(lo, int(max_sec))
    sig = state_signature(jobs, status)
    if fair_share_waiting and (counts.get("ready", 0) > 0 or counts.get("submitting", 0) > 0):
        jitter = (zlib.crc32(f"{jitter_key}:{sig}:{idle_streak}".encode("utf-8")) % 4) if jitter_key else 0
        fast_iv = min(lo, max(2, 12 + int(jitter)))
        next_streak = 0 if (prev_signature is None or sig != prev_signature) else int(idle_streak) + 1
        return fast_iv, sig, next_streak, "fair_share_fast_refill"
    if prev_signature is not None and sig != prev_signature:
        return lo, sig, 0, "state_transition"
    streak = 0 if prev_signature is None else int(idle_streak) + 1
    if counts.get("ready", 0) > 0 or counts.get("submitting", 0) > 0:
        return lo, sig, streak, "ready_or_submitting"
    if counts.get("running", 0) > 0:
        step = min(hi, lo + 30) if streak >= 3 else lo
        return step, sig, streak, "active_workers"
    if counts.get("pending", 0) > 0 or counts.get("dispatching", 0) > 0:
        if streak >= 3:
            return hi, sig, streak, "stable_queue_wait_max"
        if streak >= 1:
            return min(hi, lo + 30), sig, streak, "stable_queue_wait_mid"
    return lo, sig, streak, "initial_monitor"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=True, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def supervisor_state_path(manifest_path: Path) -> Path:
    return manifest_path.with_name(f"{manifest_path.stem}.supervisor.state.json")


def find_supervisor_state_file(manifest_path: Path) -> Path:
    canonical = manifest_path.with_name(manifest_path.name + ".supervisor") / "state.json"
    if canonical.exists():
        return canonical
    stem = manifest_path.name.replace(".fleet-progress.json", "")
    nested = manifest_path.parent / stem / "supervisor" / "state.json"
    if nested.exists():
        return nested
    dot_nested = manifest_path.parent / stem / ".supervisor" / "state.json"
    if dot_nested.exists():
        return dot_nested
    sib = manifest_path.with_name(f"{stem}.supervisor.json")
    return canonical if canonical.parent.exists() else (nested if nested.exists() else (sib if sib.exists() else canonical))


def read_supervisor_state(supervisor_path: Path) -> dict[str, Any]:
    """Read supervisor state and check live PID + heartbeat freshness."""
    if not supervisor_path.exists():
        return {"exists": False, "pidAlive": False, "stale": False, "path": str(supervisor_path)}
    try:
        doc = json.loads(supervisor_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"exists": True, "corrupt": True, "pidAlive": False, "stale": True, "path": str(supervisor_path)}
    if not isinstance(doc, dict):
        return {"exists": True, "corrupt": True, "pidAlive": False, "stale": True, "path": str(supervisor_path)}
    alive = pid_alive(doc.get("pid"))
    hb = _parse_iso(doc.get("lastHeartbeatUtc") or doc.get("observedAt"))
    try:
        interval = max(60, int(float(doc.get("intervalSec") or 60)))
    except (TypeError, ValueError, OverflowError):
        interval = 60
    age_sec = int((datetime.now(timezone.utc) - hb).total_seconds()) if hb else None
    is_running = str(doc.get("status") or "").upper() == "RUNNING"
    stale = bool(is_running and (not alive or (age_sec is not None and age_sec > max(interval * 3, 420))))
    out = dict(doc)
    out.update({"exists": True, "path": str(supervisor_path), "pidAlive": alive, "ageSec": age_sec, "stale": stale})
    return out


def write_supervisor_heartbeat(
    supervisor_path: Path,
    *,
    manifest_path: str,
    status: str,
    cycle: int,
    interval_sec: int,
    counts: dict[str, Any],
    idle_streak: int,
    wait_reason: str,
    next_action: str,
    state_hash: str,
    owner_generation: int = 1,
    last_progress_utc: str | None = None,
    sol_verification: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Atomically write supervisor schedule and heartbeat state."""
    now = utc_now_iso()
    payload: dict[str, Any] = {
        "schemaVersion": "awx.fleet-supervisor.v1",
        "manifest": manifest_path,
        "status": status,
        "pid": os.getpid(),
        "ownerGeneration": int(owner_generation or 1),
        "cycle": int(cycle),
        "observedAt": now,
        "lastHeartbeatUtc": now,
        "lastProgressAtUtc": last_progress_utc or now,
        "intervalSec": int(interval_sec),
        "nextCheckAtUtc": utc_after_iso(interval_sec) if status == "CONTINUE" or status == "RUNNING" else None,
        "stateHash": state_hash,
        "idleStreak": int(idle_streak),
        "waitReason": wait_reason,
        "nextAction": next_action,
        "counts": counts,
    }
    if sol_verification is not None:
        payload["solVerification"] = sol_verification
    if extra:
        payload.update(extra)
    _atomic_write_json(supervisor_path, payload)
    return payload


def resolve_progress_status(doc: dict[str, Any], jobs_ready: bool, stages: set[str]) -> str:
    """Compute canonical manifest readiness status shared by progress.report and supervisor digest."""
    rec_status = doc.get("recoveryStatus", "active")
    review_gaps = doc.get("reviewReceiptGaps") if isinstance(doc.get("reviewReceiptGaps"), list) else []
    sol_ver = doc.get("solVerification") if isinstance(doc.get("solVerification"), dict) else None
    sol_review = doc.get("solReview") if isinstance(doc.get("solReview"), dict) else None
    sol_stage = str((sol_review or {}).get("stage") or "READY")
    sol_pending = bool(doc.get("solReviewTask") or sol_review is not None or sol_ver is not None)
    sol_passed = bool(sol_review and sol_stage == "PASS") and (bool(sol_ver.get("ok")) if sol_ver is not None else True)
    if rec_status != "active":
        return "HOLD"
    if jobs_ready:
        if review_gaps or sol_stage.startswith(("HOLD", "STOP")) or (sol_ver is not None and not bool(sol_ver.get("ok"))):
            return "HOLD"
        if sol_pending and not sol_passed:
            return "CONTINUE"
        return "READY_FOR_REVIEW"
    jobs = (doc.get("jobs") or {}).values()
    alternate_waiting = any((job.get("nativeRateLimitReview") or {}).get("state") in {"NATIVE_WAIT", "NATIVE_ACTIVE"}
                            for job in jobs if isinstance(job, dict))
    # Legacy REVIEW rows may lack a native state. Keep observing those until a state is available.
    review_state_unobserved = any(
        job.get("stage") == "REVIEW" and not job.get("state")
        for job in jobs if isinstance(job, dict)
    )
    sol_fb_ready = bool((doc.get("solFallbackPolicy") or {}).get("enabled")) and ("READY" in stages)
    if (doc.get("awaitingFirstTick") or doc.get("budgetYielded") or alternate_waiting or sol_fb_ready
            or review_state_unobserved
            or bool(stages & {"ACTIVE", "SUBMITTING", "CLAIM_WAIT", "RELEASE_PENDING", "UNOBSERVED", "VERIFYING"})):
        return "CONTINUE"
    return "HOLD"


def _progress_decision(path, doc, jobs, counts, supervisor, status, previous):
    if previous and not re.fullmatch(r"[0-9a-f]{24}", previous):
        return {"ok": False, "reason": "invalid-decision-cursor"}
    supervisor_running = (supervisor.get("manifest") == str(path.resolve())
                          and supervisor.get("status") == "RUNNING"
                          and supervisor.get("pidAlive") is True and supervisor.get("stale") is False
                          and type(supervisor.get("ageSec")) is int and supervisor["ageSec"] >= 0)
    review = doc.get("solReview") or {}
    finalization = doc.get("finalization") or {}
    gaps = doc.get("reviewReceiptGaps") or []
    attention = {name: j["stage"] for name, j in jobs.items() if isinstance(j, dict)
                 and (str(j.get("stage") or "").endswith("_HOLD") or j.get("stage") in {"FAIL", "RELEASE_PENDING"})}
    if status == "READY_FOR_REVIEW":
        accepted = (finalization.get("ok") is True and finalization.get("status") == "FINALIZED"
                    and review.get("stage") == "PASS")
        action = "REVIEW_FINAL_ACCEPTANCE" if accepted else "SOL_ACCEPTANCE_REQUIRED"
    elif "SOL_DELIVERY_HOLD" in attention.values():
        action = "RECONCILE_DELIVERY"
    elif status == "HOLD":
        action = "REVIEW_BLOCKER"
    else:
        action = "WAIT_FOR_DECISION" if supervisor_running else "RECONCILE_SUPERVISOR"
    payload = {"status": status, "nextAction": action, "supervisorRunning": supervisor_running,
               "counts": {k: counts[k] for k in ("registered", "pending", "dispatching", "running", "accepted", "terminal")},
               "reviewReceiptGaps": len(gaps), "attention": attention}
    evidence = {name: [j.get(k) for k in ("resultSha256", "failureClass", "blockerReason", "dependencyHolds")]
                for name, j in jobs.items() if isinstance(j, dict)}
    identity = [str(path.resolve()), doc.get("planSha256"), doc.get("executionOwner"),
                state_signature(jobs, status), payload, evidence, gaps, review.get("stage"),
                review.get("run_id"), finalization.get("status"), supervisor.get("ownerGeneration")]
    cursor = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]
    if previous == cursor:
        return {"ok": True, "changed": False, "cursor": cursor}
    interval = supervisor.get("intervalSec")
    if action == "WAIT_FOR_DECISION" and type(interval) is int and interval > 0:
        payload["pollAfterSec"] = interval
    return {"ok": True, "changed": True, "cursor": cursor, **payload}


def project_progress_manifest_digest(manifest_path: Path, supervisor_path: Path | None = None,
                                     *, decision_since: str | None = None,
                                     document: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return canonical digest for a devin-fleet-progress/v1 manifest."""
    doc = document
    if doc is None:
        if not manifest_path.exists():
            return {"ok": False, "reason": "manifest_not_found", "manifest": str(manifest_path)}
        doc = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    counts = summarize_progress_jobs(jobs)
    sup_file = supervisor_path or find_supervisor_state_file(manifest_path)
    sup = read_supervisor_state(sup_file)
    stages = {str(j.get("stage") or "").upper() for j in jobs.values() if isinstance(j, dict) and j.get("stage")}
    ready_done = acceptance_flags(counts, counts["total"])["allSatisfied"]
    status = resolve_progress_status(doc, ready_done, stages)
    if decision_since is not None:
        if doc.get("schema") != "devin-fleet-progress/v1" or doc.get("executionOwner") not in ("codex", "agy"):
            return {"ok": False, "reason": "decision-requires-codex-progress-manifest"}
        return _progress_decision(manifest_path, doc, jobs, counts, sup, status, decision_since)
    rows = []
    for name in sorted(jobs):
        j = jobs[name] if isinstance(jobs[name], dict) else {}
        rows.append({
            "id": name,
            "stage": j.get("stage"),
            "state": j.get("state"),
            "run_id": j.get("run_id"),
            "verdict": j.get("verdict"),
            "released": j.get("released"),
            "attempts": j.get("attempts", 0),
            "nativeRateLimitReview": j.get("nativeRateLimitReview"),
        })
    return {
        "ok": True,
        "schema": doc.get("schema", "devin-fleet-progress/v1"),
        "manifest": str(manifest_path),
        "plan": doc.get("plan"),
        "executionOwner": doc.get("executionOwner"),
        "recoveryStatus": doc.get("recoveryStatus", "active"),
        "status": status,
        "counts": counts,
        "supervisor": sup,
        "solReview": doc.get("solReview"),
        "solVerification": doc.get("solVerification"),
        "devinRecoveryState": doc.get("devinRecoveryState"),
        "solFallbackPolicy": doc.get("solFallbackPolicy"),
        "finalization": doc.get("finalization"),
        "jobs": rows,
    }


def find_active_workspace_fleets(root: Path, stale_after_sec: int = 21600) -> list[dict[str, Any]]:
    """Find active non-terminal .fleet-progress.json workflows in the workspace."""
    fleet_dir = root / "data" / "agent-handoff" / "devin-fleet"
    if not fleet_dir.is_dir():
        return []
    now = datetime.now(timezone.utc)
    found: list[dict[str, Any]] = []
    for mf in sorted(fleet_dir.glob("*.fleet-progress.json")):
        try:
            age = (now - datetime.fromtimestamp(mf.stat().st_mtime, tz=timezone.utc)).total_seconds()
            if age > stale_after_sec:
                continue
            digest = project_progress_manifest_digest(mf)
        except (OSError, ValueError):
            continue
        if not digest.get("ok"):
            continue
        if str(digest.get("recoveryStatus") or "").lower() in {"paused", "stopped", "cancelled", "completed"}:
            continue
        c = digest["counts"]
        pending_workers = max(c["total"] - c["accepted"] - c.get("repaired", 0) - c.get("skipped", 0), 0)
        blocked_only = pending_workers > 0 and c["blocked4xx"] >= pending_workers and c["running"] == 0
        if digest.get("status") == "CONTINUE" and not blocked_only:
            found.append(digest)
    return found


def _json_object_file(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _as_int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def canonical_free_ceiling(cfg: dict[str, Any]) -> int:
    """Configured managed Free ceiling with the dispatcher's hard ceiling of 20."""
    cap = _as_int(cfg.get("freeMaxConcurrent"), 3)
    return max(1, min(FREE_MODEL_CEILING, int(cap)))


def admission_deadline_status(entry: Any, checked_at: datetime, scope: str) -> dict[str, Any]:
    """Project one canonical account/model cooldown entry at a specific instant."""
    if entry is None:
        return {"state": f"no_{scope}_deadline"}
    if not isinstance(entry, dict):
        return {"state": "unknown", "reason": f"invalid_{scope}_record"}
    stamp = entry.get("cooldownUntilUtc")
    if not stamp:
        return {"state": f"no_{scope}_deadline"}
    try:
        due = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if due.tzinfo is None:
            raise ValueError("timezone-missing")
    except (TypeError, ValueError):
        return {"state": "unknown", "reason": f"invalid_{scope}_deadline"}
    moment = checked_at if checked_at.tzinfo is not None else checked_at.replace(tzinfo=timezone.utc)
    if due > moment:
        state = f"{scope}_cooldown_wait"
    elif str(entry.get("recoveredUntilUtc") or "") == str(stamp):
        state = f"{scope}_recovery_confirmed"
    else:
        state = f"{scope}_recovery_unconfirmed"
    return {"state": state, "dueUtc": due.isoformat(), "checkedAtUtc": moment.isoformat()}


def canonical_admission_status(snapshot: dict[str, Any], checked_at: datetime, models=()) -> dict[str, Any]:
    """Read cooldown plus additive recovery/ramp fields without recalculating admission."""
    if not isinstance(snapshot, dict) or snapshot.get("scopeVersion") != 1:
        return {"state": "unknown", "reason": "unsupported_snapshot"}
    account = admission_deadline_status(snapshot.get("account"), checked_at, "account")
    model_gates = snapshot.get("models")
    if models and isinstance(model_gates, dict):
        account["models"] = {
            model: admission_deadline_status(model_gates.get(model), checked_at, "model") for model in models
        }
    recovery = snapshot.get("recovery")
    ramp = snapshot.get("ramp")
    account["recovery"] = dict(recovery) if isinstance(recovery, dict) else {"probePending": False}
    account["ramp"] = dict(ramp) if isinstance(ramp, dict) else None
    account["stateUnconfirmed"] = bool(snapshot.get("stateUnconfirmed"))
    account["authHold"] = bool(snapshot.get("authHold"))
    return account


def read_live_dispatcher_capacity(dispatch_dir: Path | None = None, model: str | None = None) -> dict[str, Any]:
    """Read canonical cooldown/ramp admission capacity; the dispatcher owns cap math."""
    base = Path(dispatch_dir) if dispatch_dir else DISPATCH_DIR_DEFAULT
    cd_path = base / "ratelimit-cooldown.json"
    config_path = base / "dispatch.config.json"
    cfg = _json_object_file(config_path)
    managed_model, free_until = managed_model_settings(config_path)
    if model is None:
        model = managed_model or DEFAULT_MANAGED_MODEL
    cd = _json_object_file(cd_path)
    ceiling = canonical_free_ceiling(cfg)
    now = datetime.now(timezone.utc)
    admission = canonical_admission_status(cd, now, (model,)) if cd else {
        "state": "unknown", "reason": "snapshot_unavailable", "recovery": {"probePending": False},
        "ramp": None, "stateUnconfirmed": True, "authHold": False,
    }
    states = [str(admission.get("state") or "")]
    model_status = (admission.get("models") or {}).get(model) if isinstance(admission.get("models"), dict) else {}
    states.append(str((model_status or {}).get("state") or ""))
    recovery = admission.get("recovery") if isinstance(admission.get("recovery"), dict) else {}
    drain = _json_object_file(base / "recovery-drain.json")
    drain_probe = bool(isinstance(drain.get("probe"), dict) and drain.get("probe"))
    ramp = admission.get("ramp") if isinstance(admission.get("ramp"), dict) else {}
    ramp_cap = _as_int(ramp.get("cap")) if ramp else None
    if admission.get("stateUnconfirmed") or admission.get("reason") in {"snapshot_unavailable", "unsupported_snapshot"}:
        eff_cap, reason = 0, "state_unconfirmed"
    elif admission.get("authHold"):
        eff_cap, reason = 0, "auth_hold"
    elif model == managed_model and free_until is not None and now >= free_until:
        eff_cap, reason = 0, "free_window_expired_recheck_required"
    elif any(state.endswith("cooldown_wait") for state in states):
        eff_cap = 0
        reason = "account_cooldown_wait" if states[0].endswith("cooldown_wait") else "model_cooldown_wait"
    elif bool(recovery.get("probePending")) or drain_probe or any(state.endswith("recovery_unconfirmed") for state in states):
        eff_cap, reason = 0, "free_recovery_wait"
    elif ramp_cap is not None:
        eff_cap, reason = max(0, min(ceiling, ramp_cap)), "canonical_ramp"
    else:
        eff_cap, reason = ceiling, "configured_ceiling"
    outcomes = cd.get("recentModelOutcomes") if isinstance(cd.get("recentModelOutcomes"), dict) else {}
    sample = outcomes.get(model) if isinstance(outcomes.get(model), dict) else {}
    rl = cfg.get("rateLimitOptimization") if isinstance(cfg.get("rateLimitOptimization"), dict) else {}
    latency_base = rl.get("freeHealthyLatencyBaseSec") or cfg.get("freeHealthyLatencyBaseSec") or 1500.0
    return {
        "model": model,
        "ceiling": FREE_MODEL_CEILING,
        "configuredCap": ceiling,
        "effectiveModelCap": eff_cap,
        "cap": eff_cap,
        "freeHealthyLatencyBaseSec": float(latency_base),
        "finished": int(sample.get("finished") or 0),
        "passed": int(sample.get("passed") or 0),
        "limited": int(sample.get("limited") or 0),
        "reason": reason,
        "source": str(cd_path),
        "admissionState": admission.get("state"),
        "modelAdmissionState": (model_status or {}).get("state"),
        "admission": admission,
        "active": bool(cd.get("active")),
        "cooldownUntilUtc": cd.get("cooldownUntilUtc"),
        "globalActive": bool(cd.get("globalActive")),
        "rateEpoch": cd.get("rateEpoch"),
        "recovery": dict(recovery),
        "ramp": dict(ramp) if ramp else None,
        "stateUnconfirmed": bool(admission.get("stateUnconfirmed")),
    }


def format_active_fleet_block_reason(fleets: list[dict[str, Any]]) -> str:
    """Format concise Stop-gate reason listing active non-terminal workspaces fleets."""
    parts = []
    for f in fleets[:3]:
        c = f.get("counts") or {}
        sup = f.get("supervisor") or {}
        parts.append(
            f"{Path(str(f.get('manifest'))).name}(run={c.get('running', 0)},pend={c.get('pending', 0)},"
            f"ready={c.get('ready', 0)},acc={c.get('accepted', 0)}/{c.get('total', 0)},supAlive={sup.get('pidAlive')})"
        )
    return (
        "Completion gate CONTINUE: active devin-fleet work remains -> "
        + "; ".join(parts)
        + ". Advance ready DAG waves, poll 60-120s, and complete SOL 6.2 verification + finalize before exiting."
    )


def _verify_chat_ok(verify: Any, ticket_ids=()) -> bool:
    if not isinstance(verify, dict):
        return False
    st = str(verify.get("status") or "").lower()
    if st in {"missing_script", "skipped", "fail", "failed", "error", "hold", "blocked", "queued"}:
        return False
    if "ok" in verify and not bool(verify.get("ok")):
        return False
    applied = verify.get("verifiedTicketIds")
    return type(verify.get("exit")) is int and verify["exit"] == 0 and (
        not ticket_ids or isinstance(applied, list) and all(tid in applied for tid in ticket_ids))


def _bound_results_current(jobs, root):
    """Only locally managed, already named return files have a known digest contract."""
    from devin_fleet_progress import result_digest

    base = Path(root).resolve() / "data/agent-handoff/devin-sub"
    for job in jobs.values():
        if not isinstance(job, dict) or not job.get("resultSha256") or not job.get("resultDir"):
            continue
        rid = job.get("run_id")
        if not isinstance(rid, str) or rid in ("", ".", "..") or Path(rid).name != rid:
            return False
        if Path(job["resultDir"]) != base / rid:
            continue
        target = base / rid / "result.json"
        try:
            if target.resolve(strict=True) != target or target.stat().st_size > 4 * 1024 * 1024:
                return False
            if result_digest(json.loads(target.read_text(encoding="utf-8-sig"))) != job["resultSha256"]:
                return False
        except (OSError, ValueError, RuntimeError):
            return False
    return True


def _progress_digest(doc, jobs, roll, counts, ok, request_hash):
    from devin_fleet_legacy_finalize import final_digest, worker_decision

    projected, decisions = [], []
    for name, job in jobs.items():
        if not isinstance(job, dict):
            continue
        stage = str(job.get("stage") or "").upper()
        accepted = directly_accepted(job)
        if accepted:
            status = "ACCEPTED"
        elif stage == "SKIPPED":
            status = "SKIPPED"
        elif stage == "FAIL" and _is_repaired_failure(job, jobs):
            status = "REPAIRED"
        else:
            status = "HELD"
        worker = dict(job, worker=name, accepted=accepted,
                      state=job.get("state") or ("DONE" if accepted else stage),
                      acceptanceStatus="PASS" if accepted else job.get("acceptanceStatus"))
        projected.append(worker)
        decisions.append(worker_decision(worker, status))
    worker_doc = {"fleetId": doc.get("fleetId", ""), "workers": projected}
    return dict(final_digest(worker_doc, roll, decisions, counts, ok), requestSha256=request_hash)


def _progress_finalization_inputs(doc, jobs, verify_chat, verify_target, dry_run, orch_mod):
    counts = summarize_progress_jobs(jobs)
    rec_active = doc.get("recoveryStatus", "active") == "active"
    all_terminal = counts["total"] > 0 and counts["terminal"] == counts["total"]
    flags = acceptance_flags(counts, counts["total"])
    gaps = doc.get("reviewReceiptGaps") if isinstance(doc.get("reviewReceiptGaps"), list) else []
    receipts_ok = len(gaps) == 0
    sol_ver = doc.get("solVerification") if isinstance(doc.get("solVerification"), dict) else None
    sol_review = doc.get("solReview") if isinstance(doc.get("solReview"), dict) else None
    sol_ok = bool(sol_review and sol_review.get("stage") == "PASS")
    if sol_ver is not None and not bool(sol_ver.get("ok")):
        sol_ok = False
    edit_workers = [{"worker": k, **v} for k, v in jobs.items() if isinstance(v, dict) and v.get("access") == "edit"]
    still_open = [w["worker"] for w in edit_workers if not w.get("released")]
    verify = {"status": "skipped", "reason": "not_requested" if not verify_chat else ("open_edits" if still_open else "incomplete")}
    verify_tickets = False
    ticket_ids = [w["verifyTicketId"] for w in edit_workers if w.get("verifyTicketId")]
    if verify_chat and rec_active and all_terminal and flags["allSatisfied"] and receipts_ok and sol_ok and not still_open and not dry_run and orch_mod is not None:
        from vibe_chat_autorefresh import packaged_path
        missing = [w["worker"] for w in edit_workers if not w.get("verifyTicketId")
                   and w.get("verifyEnqueueStatus") not in {"no_runtime_changes", "ignored"}
                   and any(packaged_path(p) for p in w.get("allowed_paths", ()))]
        if missing:
            verify.update(reason="runtime-ticket-evidence-unavailable", workers=missing)
        elif ticket_ids:
            verify_tickets = True
        elif any(w.get("verifyEnqueueStatus") in {"no_runtime_changes", "ignored"} for w in edit_workers):
            verify.update(reason="no_runtime_changes")
        else:
            verify = {"status": "skipped", "reason": "no_completed_edit_tickets"}
    return dict(recoveryActive=rec_active, allTerminal=all_terminal, **flags,
                receiptsOk=receipts_ok, reviewReceiptGaps=gaps, solOk=sol_ok,
                stillOpen=still_open, counts=counts, verifyChat=verify), ticket_ids, verify_tickets


def _finalize_progress_snapshot(path, snapshot, doc, jobs, result, tickets, *, orch, verify_chat,
                                verify_target, dry_run, rollup, paths, root, packet_out, devin_sub):
    from devin_fleet_legacy_finalize import publish_final_digest

    ticket_ids, verify_tickets = tickets
    report, request_hash = None, None
    if paths:
        inputs = {key: value for key, value in doc.items() if key != "finalization"}
        bound = [str(path), [str(part) for part in paths], verify_chat, verify_target, str(packet_out),
                 str(Path(root).resolve()), str(devin_sub), inputs]
        if not dry_run and not _bound_results_current(jobs, root):
            result.update(ok=False, reason="result-changed", solDigest=None)
            return True
        request_hash = hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest()
        finalization = doc.get("finalization")
        saved = finalization.get("solDigest") if isinstance(finalization, dict) else None
        if not dry_run and isinstance(saved, dict) and saved.get("requestSha256") == request_hash:
            report = publish_final_digest(paths, saved, checkpointed=True)
            # A completed publication leaves incomplete runtime verification eligible for a fresh attempt.
            if finalization["ok"] or not verify_tickets or report["status"] != "unchanged":
                result.update(ok=finalization["ok"], verifyChat=finalization["verifyChat"],
                              rollup=None, solDigest=report)
                return True
    roll = None
    if not dry_run and (rollup or paths) and orch is not None:
        from devin_fleet_parallel_ext import evidence_rollup

        workers = [dict(job, worker=name) for name, job in jobs.items()
                   if isinstance(job, dict) and job.get("run_id")]
        roll = evidence_rollup(workers, devin_sub=devin_sub, repo_root=str(root), out_dir=packet_out or None)
    verify = result["verifyChat"]
    if verify_tickets:
        verify = orch.run_verify_cycle(target=verify_target, store=doc.get("store"), ticket_ids=ticket_ids)
    verify_ok = not verify_chat or verify.get("reason") == "no_runtime_changes" or _verify_chat_ok(verify, ticket_ids)
    ok = bool(verify_ok and all(result[key] for key in (
        "recoveryActive", "allTerminal", "allSatisfied", "receiptsOk", "solOk")) and not result["stillOpen"])
    if dry_run:
        if paths:
            report = {"status": "dry-run", "md": str(paths[0]), "json": str(paths[1])}
    else:
        finalization = {"status": "FINALIZED" if ok else "INCOMPLETE", "verifiedAtUtc": utc_now_iso(),
                        "ok": ok, "verifyChat": verify}
        if paths:
            finalization["solDigest"] = _progress_digest(doc, jobs, roll, result["counts"], ok, request_hash)
        if paths and not _bound_results_current(jobs, root):
            result.update(ok=False, reason="result-changed", solDigest=None)
            return True
        if not path.is_file() or path.read_bytes() != snapshot:
            result.update(ok=False, reason="manifest-changed", solDigest=None)
            return True
        doc["finalization"] = finalization
        _atomic_write_json(path, doc)
        if paths:
            if _json_object_file(path) != doc:
                result.update(ok=False, reason="manifest-changed", solDigest=None)
                return True
            report = publish_final_digest(paths, finalization["solDigest"])
    result.update(ok=ok, verifyChat=verify, rollup=roll, solDigest=report)
    return False


def finalize_progress_manifest(
    manifest_path: Path,
    *,
    verify_chat: bool = False,
    verify_target: str = "main",
    dry_run: bool = False,
    rollup: bool = False,
    sol_digest: str | None = None,
    packet_out: str | None = None,
    devin_sub: str | None = None,
    repo_root: Path | None = None,
    orch_mod: Any = None,
) -> tuple[int, dict[str, Any]]:
    """Finalize a rolling manifest and publish its report under the same snapshot lock."""
    from devin_fleet_legacy_finalize import digest_paths

    m_path = Path(manifest_path).resolve()
    if not m_path.is_file():
        return 1, {"ok": False, "reason": "manifest_not_found"}
    try:
        snapshot = m_path.read_bytes()
    except (FileNotFoundError, IsADirectoryError):
        return 1, {"ok": False, "reason": "manifest_not_found"}
    try:
        doc = json.loads(snapshot.decode("utf-8-sig"))
        paths = digest_paths(sol_digest, m_path) if sol_digest else None
    except ValueError as exc:
        reason = "digest-path-conflict" if str(exc) == "digest-path-conflict" else "manifest_unreadable"
        return 1, {"ok": False, "reason": reason}
    if not isinstance(doc, dict):
        return 1, {"ok": False, "reason": "manifest_unreadable"}
    root = repo_root or Path(__file__).resolve().parents[1]
    jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
    run_ids = [job["run_id"] for job in jobs.values() if isinstance(job, dict) and job.get("run_id")]
    if any(not isinstance(run_id, str) for run_id in run_ids) or len(set(run_ids)) != len(run_ids):
        return 1, {"ok": False, "reason": "duplicate_run_binding", "manifest": str(m_path)}
    result, ticket_ids, verify_tickets = _progress_finalization_inputs(
        doc, jobs, verify_chat, verify_target, dry_run, orch_mod)
    verify = result["verifyChat"]
    with ExitStack() as locked:
        if not dry_run:
            store = coord.Store(m_path.with_name(m_path.name + ".lock"))
            try:
                locked.enter_context(store.mutex(blocking=False))
                if not m_path.is_file() or m_path.read_bytes() != snapshot:
                    return 1, {"ok": False, "reason": "manifest-changed", "verifyChat": verify}
            except (FileNotFoundError, IsADirectoryError):
                return 1, {"ok": False, "reason": "manifest-changed", "verifyChat": verify}
            except coord.CoordError as exc:
                if str(exc) != "state-lock-busy":
                    raise
                return 1, {"ok": False, "reason": "manifest-finalize-busy", "verifyChat": verify}
        reused = _finalize_progress_snapshot(
            m_path, snapshot, doc, jobs, result, (ticket_ids, verify_tickets), orch=orch_mod, verify_chat=verify_chat,
            verify_target=verify_target, dry_run=dry_run, rollup=rollup, paths=paths, root=root,
            packet_out=packet_out, devin_sub=devin_sub)
    if not dry_run and not reused and result["allTerminal"]:
        try:
            from scripts.orch.dyn import bridges as _dyn_bridges

            _dyn_bridges.record_progress_outcomes_to_store(doc, repo_root=root, refresh_strategy=result["ok"])
        except Exception:
            pass
    report = result["solDigest"]
    result["finalizationOk"] = result["ok"]
    if report and report["status"] in {"write-failed", "write-busy"}:
        result.update(ok=False, reason=report["reason"])
    result.update(schema=doc.get("schema"), manifest=str(m_path))
    return (0 if result["ok"] else 1), result


def sample_host_resources(sensors_ps1: Path | None = None, *, cpu_samples: int = 3) -> dict[str, Any]:
    """Read live CPU, RAM, and disk I/O headroom with median CPU smoothing."""
    out: dict[str, Any] = {
        "cpuPercent": None,
        "freeRamGB": None,
        "diskBusyPercent": None,
        "source": "unavailable",
        "sampledAtUtc": utc_now_iso(),
    }
    try:
        import psutil  # type: ignore
        import statistics
        import time as _time

        t0 = _time.monotonic()
        d0 = psutil.disk_io_counters()
        n_samples = max(1, min(5, int(cpu_samples or 3)))
        samples = [float(psutil.cpu_percent(interval=0.04)) for _ in range(n_samples)]
        out["cpuPercent"] = round(float(statistics.median(samples)), 2)
        d1 = psutil.disk_io_counters()
        dt_ms = max(1.0, (_time.monotonic() - t0) * 1000.0)
        out["freeRamGB"] = round(float(psutil.virtual_memory().available) / (1024 ** 3), 2)
        if d0 is not None and d1 is not None and hasattr(d0, "busy_time") and hasattr(d1, "busy_time"):
            busy_pct = max(0.0, min(100.0, float(d1.busy_time - d0.busy_time) / dt_ms * 100.0))
            out["diskBusyPercent"] = round(busy_pct, 2)
        elif d0 is not None and d1 is not None:
            io_ms = max(0, (getattr(d1, "read_time", 0) - getattr(d0, "read_time", 0))
                       + (getattr(d1, "write_time", 0) - getattr(d0, "write_time", 0)))
            out["diskBusyPercent"] = round(max(0.0, min(100.0, float(io_ms) / dt_ms * 100.0)), 2)
        out["source"] = "psutil"
    except Exception:
        pass
    ps1 = Path(sensors_ps1) if sensors_ps1 else AUTO_REINFORCE_SENSORS
    if (out["cpuPercent"] is None or out["freeRamGB"] is None) and ps1.is_file() and os.name == "nt":
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1), "-AdmissionOnly"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                doc = json.loads(proc.stdout.strip().splitlines()[-1])
                if isinstance(doc, dict):
                    if out["cpuPercent"] is None and doc.get("cpuPercent") is not None:
                        out["cpuPercent"] = float(doc["cpuPercent"])
                    if out["freeRamGB"] is None and doc.get("freeRamGB") is not None:
                        out["freeRamGB"] = round(float(doc["freeRamGB"]), 2)
                    out["source"] = "auto-reinforce-sensors"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    if out["diskBusyPercent"] is None and os.name == "nt":
        try:
            dp = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter \"Name='_Total'\").PercentDiskTime"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            val = dp.stdout.strip()
            if dp.returncode == 0 and val:
                out["diskBusyPercent"] = round(max(0.0, min(100.0, float(val))), 2)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return out


AUTO_REINFORCE_STATE = Path(r"D:\auto\auto-reinforce\data\learning-pool\state.json")


def read_auto_reinforce_occupancy(state_path: Path | None = None) -> dict[str, Any]:
    """Read-only inspection of occupied Devin slots in D:\\auto\\auto-reinforce."""
    target = Path(state_path) if state_path else AUTO_REINFORCE_STATE
    out: dict[str, Any] = {
        "schemaVersion": "awx.auto-reinforce-occupancy.v1",
        "available": False,
        "devinOccupied": 0,
        "states": {},
        "statePath": str(target),
    }
    if not target.is_file():
        return out
    try:
        doc = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return out
    slots = doc.get("slots") if isinstance(doc, dict) else None
    if not isinstance(slots, list):
        return out
    counts: dict[str, int] = {}
    occupied = 0
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        phase = str(slot.get("phase") or "WAITING")
        counts[phase] = counts.get(phase, 0) + 1
        if phase != "WAITING":
            occupied += 1
    out["available"] = True
    out["devinOccupied"] = occupied
    out["states"] = counts
    return out


def compute_dynamic_devin_budget(
    requested_slots: int,
    live_capacity: dict[str, Any] | None,
    host_resources: dict[str, Any] | None,
    pending_ready_count: int = 0,
    *,
    cpu_soft: float = 75.0,
    cpu_hard: float = 87.0,
    min_free_ram_gb: float = 4.0,
    disk_io_high: float = 85.0,
    prev_effective_slots: int | None = None,
    ramp_step: int = 2,
    peer_occupied: int = 0,
    hysteresis_samples: list[dict[str, float]] | None = None,
    prev_throttled: bool | None = None,
    pending_p0_count: int = 0,
    fair_share_ceiling: int | None = None,
) -> dict[str, Any]:
    """Scale Devin concurrency dynamically by CPU, RAM, Disk I/O, hysteresis deadbands, and provider capacity.

    ``fair_share_ceiling`` (agy5 B1) bounds this fleet's own in-flight ceiling by its cross-fleet
    max-min share; ``None`` keeps the previous single-fleet behaviour exactly.
    """
    req = max(1, min(FREE_MODEL_CEILING, int(requested_slots or FREE_MODEL_CEILING)))
    cap_doc = live_capacity if isinstance(live_capacity, dict) else {}
    host = host_resources if isinstance(host_resources, dict) else {}
    provider_cap = _as_int(cap_doc.get("effectiveModelCap"), req)
    if provider_cap is None:
        provider_cap = req
    provider_cap = max(0, min(FREE_MODEL_CEILING, provider_cap))
    peer = max(0, int(peer_occupied or 0))
    if cap_doc.get("globalScope") is False:
        provider_headroom = max(0, min(provider_cap, FREE_MODEL_CEILING - peer))
    else:
        provider_headroom = max(0, provider_cap - peer)
    fair_limited = False
    if fair_share_ceiling is not None:
        fair_cap = max(0, int(fair_share_ceiling))
        if fair_cap < provider_headroom:
            provider_headroom, fair_limited = fair_cap, True

    cpu = host.get("cpuPercent")
    ram = host.get("freeRamGB")
    disk = host.get("diskBusyPercent")

    # Optional rolling-window hysteresis smoothing when sample history is supplied
    if isinstance(hysteresis_samples, list) and len(hysteresis_samples) >= 2 and cpu is not None and ram is not None:
        win = [*hysteresis_samples[-2:], {"cpu": float(cpu), "ram": float(ram), "disk": float(disk or 0.0)}]
        soft_hits = sum(1 for s in win if float(s.get("cpu", 0.0)) >= cpu_soft or float(s.get("ram", 99.0)) < min_free_ram_gb or float(s.get("disk", 0.0)) >= disk_io_high)
        hard_hits = sum(1 for s in win if float(s.get("cpu", 0.0)) >= cpu_hard or float(s.get("ram", 99.0)) < min_free_ram_gb)
        rec_hits = sum(1 for s in win[-2:] if float(s.get("cpu", 0.0)) <= (cpu_soft - 5.0) and float(s.get("ram", 99.0)) >= (min_free_ram_gb + 0.6) and float(s.get("disk", 0.0)) <= (disk_io_high - 7.0))
        if prev_throttled:
            if rec_hits < 2 and float(cpu) < cpu_hard and float(ram) >= min_free_ram_gb:
                cpu = max(float(cpu), cpu_soft)
        else:
            if hard_hits < 3 and float(ram) >= 2.0 and float(cpu) < 96.5:
                if float(cpu) >= cpu_hard:
                    cpu = cpu_soft
            if soft_hits < 3 and float(ram) >= min_free_ram_gb and float(cpu) < cpu_hard:
                cpu = min(float(cpu), cpu_soft - 0.5)
                if disk is not None:
                    disk = min(float(disk), disk_io_high - 0.5)
                if float(ram) < min_free_ram_gb:
                    ram = min_free_ram_gb

    # Native admission rechecks the host-wide RAM floor before each start.
    ram_slots = 0 if ram is not None and float(ram) < min_free_ram_gb else FREE_MODEL_CEILING

    adjustments: list[str] = []
    if provider_headroom == 0 and not fair_limited:
        eff = 0
        reason = str(cap_doc.get("reason") or ("peer_pool_occupied" if provider_cap > 0 and peer > 0 else "provider_cap_zero"))
        throttled = True
        adjustments.append("SOL_62_TAKEOVER_P0" if pending_ready_count > 0 else "DEFER_ADMISSION_NO_DUPLICATE")
    elif ram is not None and float(ram) < float(min_free_ram_gb):
        eff, reason, throttled = 0, "ram_wait", True
        adjustments.append("DEFER_ADMISSION_NO_DUPLICATE")
    elif cpu is not None and float(cpu) >= float(cpu_hard):
        eff, reason, throttled = 0, "cpu_wait", True
        adjustments.append("SOL_62_TAKEOVER_P0" if pending_ready_count > 0 else "DEFER_ADMISSION_NO_DUPLICATE")
    elif provider_headroom == 0:
        # Host is healthy and peers hold the shared pool fairly: defer, never stampede SOL takeover.
        # Real host/provider holds above keep precedence so their reason and fallback path stay visible.
        eff, reason, throttled = 0, "fair_share_wait", True
        adjustments.append("DEFER_ADMISSION_NO_DUPLICATE")
    elif cpu is None or ram is None:
        eff, reason, throttled = min(req, provider_headroom, ram_slots, 2), "host_metrics_unobserved", True
        adjustments.append("HOST_METRICS_UNOBSERVED_CAP")
    else:
        bound = min(req, provider_headroom, ram_slots)
        if cpu is not None and float(cpu) >= float(cpu_soft):
            eff = max(1, bound // 2) if bound > 0 else 0
            reason, throttled = "cpu_soft_throttle", True
            adjustments.append("REDUCE_BURST_CONCURRENCY")
        elif disk is not None and float(disk) >= float(disk_io_high):
            eff = max(1, bound // 2) if bound > 0 else 0
            reason, throttled = "disk_io_throttle", True
            adjustments.append("STAGGER_WORKTREE_IO")
        else:
            eff, reason, throttled = bound, "headroom_ok", False
            if (peer > 0 or fair_limited) and provider_headroom < min(req, ram_slots):
                adjustments.append("SHARED_POOL_COEXISTENCE")

    if prev_effective_slots is not None and not throttled and eff > int(prev_effective_slots):
        step = max(1, int(ramp_step or 2))
        ramped = int(prev_effective_slots) + step
        if eff > ramped:
            eff = ramped
            adjustments.append("GRADUAL_RAMP_UP")

    return {
        "schemaVersion": "awx.dynamic-devin-budget.v1",
        "requestedSlots": req,
        "providerCap": provider_cap,
        "peerOccupied": peer,
        "providerHeadroom": provider_headroom,
        "prevEffectiveSlots": prev_effective_slots,
        "ramSlots": ram_slots,
        "effectiveSlots": eff,
        "throttled": throttled,
        "reason": reason,
        "cpuPercent": cpu,
        "freeRamGB": ram,
        "diskBusyPercent": disk,
        "recommendedRoleAdjustments": adjustments,
        **({"fairShareCeiling": int(fair_share_ceiling), "fairShareLimited": fair_limited,
            # True only when fairness (not host/provider pressure) set this tick's ceiling.
            "fairShareBinding": bool(fair_limited and reason in {"fair_share_wait", "headroom_ok"}
                                     and "GRADUAL_RAMP_UP" not in adjustments)}
           if fair_share_ceiling is not None else {}),
    }


# ---------------------------------------------------------------------------
# agy5 B1: cross-fleet (cross-session) max-min fair share of the single Devin pool.
# Every fleet supervisor computes the same deterministic allocation from the shared
# fleet-progress files, so N concurrent Antigravity/Codex sessions converge on
# ceil-free fair shares without a new queue, daemon, or dispatcher change.
# ---------------------------------------------------------------------------
FAIR_SHARE_ENV = "AWX_FLEET_FAIR_SHARE"
FAIR_SHARE_MODE_ENV = "AWX_FLEET_FAIR_SHARE_MODE"
PEER_FLEET_FRESH_SEC = 600
EYE_SNAPSHOT_FRESH_SEC = 180
FLEET_INFLIGHT_STAGES = frozenset({"ACTIVE", "UNOBSERVED", "SUBMITTING"})
FAIR_SHARE_ROTATION_SEC = 600
FAIR_SHARE_LEASE_TTL_SEC = 45.0
_PEER_GLOBS = (
    "devin-fleet/*.fleet-progress.json",
    "codex-autonomy/*/*.fleet-progress.json",
    "*/*.fleet-progress.json",
    "agy-campaigns/*/waves/*.fleet-progress.json",
)
_SUPERVISOR_LIVE = frozenset({"RUNNING", "STARTING", "WAITING", "IDLE"})
FAIR_SHARE_PREFETCH = 0  # Mode C: strict zero cap/epoch overshoot; fast refill replaces prefetch
FAIR_SHARE_PREFETCH_MODE_B = 1  # Preserved V1 Mode B baseline for A/B/C comparison


def fair_share_enabled() -> bool:
    """Opt-in (default OFF) until SOL-5 live acceptance; set AWX_FLEET_FAIR_SHARE=1 to enable."""
    return str(os.environ.get(FAIR_SHARE_ENV, "0")).strip().lower() in {"1", "on", "true", "yes"}


def fair_share_mode() -> str:
    """Return 'B' (V1 v4 static+prefetch) or 'C' (V2 dynamic runnable+LRU+lease, default)."""
    raw = str(os.environ.get(FAIR_SHARE_MODE_ENV, "C")).strip().upper()
    return "B" if raw == "B" else "C"


def _job_deps_runnable(name: str, deps_map: dict[str, dict[str, str]] | None, jobs: dict[str, Any]) -> bool:
    if not deps_map or name not in deps_map:
        return True
    req = deps_map.get(name) or {}
    for ref, expected in req.items():
        if str(ref).startswith("crosswave:"):
            continue
        parent = jobs.get(ref) if isinstance(jobs, dict) else None
        actual = str((parent or {}).get("stage") or "").upper()
        if actual != str(expected or "PASS").upper():
            return False
    return True


def fleet_job_demand(
    jobs: dict[str, Any] | None,
    slots: int | None = None,
    *,
    dependencies: dict[str, dict[str, str]] | None = None,
    specs_by_name: dict[str, dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Own in-flight Devin jobs, OS-running jobs, and runnable READY backlog.

    - ``os_running`` excludes ``PENDING``, ``DISPATCHING``, and ``SUBMITTING`` jobs so queued
      submissions are never subtracted from ``observed_headless`` when ``own_running`` is unknown.
    - ``dependencies`` excludes downstream ``READY`` tasks whose parents have not yet satisfied
      their required stage so non-runnable DAG tails never hoard capacity from runnable peers.
    - ``p0_ready`` counts runnable critical-path / high-priority (priority <= 1) READY tasks.
    """
    inflight = os_running = ready = dep_blocked = p0_ready = served = 0
    job_map = jobs or {}
    dep_parents: set[str] = set()
    if dependencies:
        for child, refs in dependencies.items():
            st_child = str((job_map.get(child) or {}).get("stage") or "").upper()
            if st_child not in {"PASS", "SKIPPED", "FAIL"}:
                for ref in (refs or {}):
                    if not str(ref).startswith("crosswave:"):
                        dep_parents.add(ref)
    for name, job in job_map.items():
        if not isinstance(job, dict):
            continue
        stage = job.get("stage")
        if stage in FLEET_INFLIGHT_STAGES and job.get("executor") != "sol62_fallback":
            inflight += 1
            if stage == "ACTIVE":
                if "state" in job:
                    if str(job.get("state") or "").upper() == "RUNNING":
                        os_running += 1
                elif job.get("started") is not False:
                    os_running += 1
        elif stage == "READY":
            if "model" in str(job.get("blockerReason") or "").lower():
                continue
            if job.get("dependencyHolds") or not _job_deps_runnable(str(name), dependencies, job_map):
                dep_blocked += 1
                continue
            ready += 1
            spec = (specs_by_name or {}).get(str(name)) or {}
            prio = job.get("priority", spec.get("priority", 2))
            try:
                is_p0 = int(prio) <= 1
            except (TypeError, ValueError):
                is_p0 = False
            if is_p0 or str(name) in dep_parents:
                p0_ready += 1
        elif job.get("started"):
            served += 1
    demand = inflight + ready
    if slots:
        demand = min(demand, max(inflight, int(slots)))
    return {
        "inflight": inflight,
        "os_running": os_running,
        "ready": ready,
        "dep_blocked": dep_blocked,
        "p0_ready": p0_ready,
        "demand": demand,
        "served": served,
    }


def _rotation_key(key: str, epoch: int) -> str:
    return hashlib.sha256(f"{key}:{epoch}".encode("utf-8")).hexdigest()


def fair_share_allocation(
    capacity: int,
    inflight: dict[str, int],
    demand: dict[str, int],
    *,
    rotation_epoch: int | None = None,
    served: dict[str, int] | None = None,
    last_grant_seq: dict[str, int] | None = None,
    p0_ready: dict[str, int] | None = None,
) -> dict[str, int]:
    """Progressive filling without preemption.

    When ``last_grant_seq`` is supplied (Mode C), ties break by monotonic LRU grant sequence
    (guaranteeing every active group is served within <= N single-seat returns regardless of
    historical solo borrow counts), then by runnable P0/critical-path presence, then stable id.
    When ``last_grant_seq`` is None, preserves V1 ``served`` + optional ``rotation_epoch`` tie-breaking.
    """
    alloc = {k: max(0, int(inflight.get(k) or 0)) for k in demand}
    want = {k: max(alloc[k], int(demand.get(k) or 0)) for k in demand}
    srv = dict(served or {})
    p0 = p0_ready or {}
    tie = (lambda x: x) if rotation_epoch is None else (lambda x: _rotation_key(x, int(rotation_epoch)))
    base_lgs = {k: max(0, int(last_grant_seq.get(k) or 0)) for k in demand} if last_grant_seq is not None else None
    contested_winners: list[str] = []
    remaining = max(0, int(capacity or 0)) - sum(alloc.values())
    while remaining > 0:
        cands = [k for k in want if alloc[k] < want[k]]
        if not cands:
            break
        if base_lgs is not None:
            k = min(
                cands,
                key=lambda x: (
                    alloc[x],
                    base_lgs.get(x, 0),
                    -(1 if int(p0.get(x) or 0) > 0 else 0),
                    tie(x),
                ),
            )
            min_a = alloc[k]
            tied_count = sum(1 for x in cands if alloc[x] == min_a)
            if remaining < tied_count:
                contested_winners.append(k)
            alloc[k] += 1
        else:
            k = min(
                cands,
                key=lambda x: (
                    alloc[x],
                    int(srv.get(x) or 0),
                    -(1 if int(p0.get(x) or 0) > 0 else 0),
                    tie(x),
                ),
            )
            alloc[k] += 1
            srv[k] = int(srv.get(k) or 0) + 1
        remaining -= 1
    if last_grant_seq is not None and base_lgs is not None:
        next_seq = max(base_lgs.values(), default=0)
        for w in contested_winners:
            next_seq += 1
            base_lgs[w] = next_seq
        last_grant_seq.update(base_lgs)
    return alloc


def supervisor_running(manifest: Path | str, *, fresh_sec: int = PEER_FLEET_FRESH_SEC,
                       now_epoch: float | None = None) -> int | None:
    """Native running count from the manifest's fresh live supervisor state, else None."""
    import time as _time

    m = Path(manifest)
    st = m.with_name(m.name + ".supervisor") / "state.json"
    try:
        if (_time.time() if now_epoch is None else float(now_epoch)) - st.stat().st_mtime > fresh_sec:
            return None
        doc = json.loads(st.read_text(encoding="utf-8-sig")) or {}
        if "pid" in doc and doc.get("pid") is not None and not pid_alive(doc.get("pid"), doc.get("pidStart")):
            return None
        counts = doc.get("counts") or {}
        return max(0, int(counts.get("running") or 0))  # DISPATCHING has no PID yet: not OS-visible
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _supervisor_dead(manifest: Path) -> bool:
    """True when the manifest's supervisor record has a dead PID or non-live status."""
    st = manifest.with_name(manifest.name + ".supervisor") / "state.json"
    try:
        doc = json.loads(st.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False  # no supervisor record: rely on mtime freshness only
    if not isinstance(doc, dict):
        return False
    if "pid" in doc and doc.get("pid") is not None:
        if not pid_alive(doc.get("pid"), doc.get("pidStart")):
            return True
    status = str(doc.get("status") or "").upper()
    return status not in _SUPERVISOR_LIVE


def _canonical_handoff_root(manifest: Path) -> Path | None:
    """data/agent-handoff root when ``manifest`` sits in a known live layout, else None (tests/tmp)."""
    handoff = manifest.parent
    while handoff.name and handoff.name != "agent-handoff" and handoff.parent != handoff:
        handoff = handoff.parent
    if handoff.name != "agent-handoff":
        return None
    try:
        rel = manifest.relative_to(handoff)
    except ValueError:
        return None
    return handoff if any(rel.match(pattern) and len(rel.parts) == len(Path(pattern).parts)
                          for pattern in _PEER_GLOBS) else None


def read_peer_fleet_demand(
    self_path: Path | str,
    roots: list[Path] | None = None,
    *,
    fresh_sec: int = PEER_FLEET_FRESH_SEC,
    now_epoch: float | None = None,
) -> dict[str, dict[str, Any]]:
    """Demand of other live fleets from their progress files (read-only).

    Skips self, files older than ``fresh_sec``, unreadable files, idle fleets and fleets whose
    supervisor record proves it stopped. ``roots`` are scanned flat (tests); by default the
    ``data/agent-handoff`` tree is scanned with the known manifest layouts.
    """
    import time as _time

    me = Path(self_path)
    try:
        me = me.resolve()
    except OSError:
        pass
    now = _time.time() if now_epoch is None else float(now_epoch)
    files: list[Path] = []
    if roots is not None:
        for root in roots:
            files.extend(Path(root).glob("*.fleet-progress.json"))
    else:
        handoff = _canonical_handoff_root(me)
        if handoff is None:
            files.extend(me.parent.glob("*.fleet-progress.json"))
        else:
            for pattern in _PEER_GLOBS:
                files.extend(handoff.glob(pattern))
    peers: dict[str, dict[str, Any]] = {}
    seen: set[Path] = set()
    for f in files:
        try:
            rf = f.resolve()
            if rf == me or rf in seen:
                continue
            seen.add(rf)
            age = now - f.stat().st_mtime
            if age > fresh_sec:
                continue
            doc = json.loads(f.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
            continue
        dem = fleet_job_demand(doc["jobs"], doc.get("slots"))
        if dem["demand"] <= 0 or _supervisor_dead(f):
            continue
        fid = fleet_identity(f)
        group = str(doc.get("orchestrationSession") or doc.get("campaignId") or fid)
        run = supervisor_running(f, fresh_sec=fresh_sec, now_epoch=now)
        peers[fid] = {
            **dem,
            "running": dem["os_running"] if run is None else min(run, dem["inflight"]),
            "group": group,
            "ageSec": round(max(0.0, age), 1),
        }
    return peers


def fleet_identity(manifest: Path | str) -> str:
    """Collision-free fleet id: bare stem in devin-fleet, '<campaign>/waves:<stem>' for campaign
    waves, else '<parent>:<stem>'."""
    p = Path(manifest)
    stem = p.name[: -len(".fleet-progress.json")] if p.name.endswith(".fleet-progress.json") else p.name
    if p.parent.name in {"devin-fleet", ""}:
        return stem
    if p.parent.name == "waves":
        return f"{p.parent.parent.name}/waves:{stem}"
    return f"{p.parent.name}:{stem}"


def read_observed_headless(snapshot_path: Path | str | None = None, *, fresh_sec: int = EYE_SNAPSHOT_FRESH_SEC,
                           now_epoch: float | None = None) -> int | None:
    """Headless Devin count from a fresh agent-eye snapshot (read-only); None when unavailable."""
    import time as _time

    p = Path(snapshot_path) if snapshot_path else Path(__file__).resolve().parent.parent / "var" / "agent-eye" / "snapshot.json"
    try:
        if (_time.time() if now_epoch is None else float(now_epoch)) - p.stat().st_mtime > fresh_sec:
            return None
        doc = json.loads(p.read_text(encoding="utf-8-sig"))
        val = (doc.get("admission") or {}).get("providerObservedHeadless")
        return None if val is None else max(0, int(val))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _compute_group_member_ceiling(
    *,
    self_id: str,
    self_group: str,
    own: dict[str, int],
    peers: dict[str, dict[str, Any]],
    buffered: int,
    epoch: int | None,
    use_lgs: bool,
    group_lgs: dict[str, int] | None,
    member_lgs: dict[str, int] | None,
) -> tuple[int, dict[str, int], dict[str, int], dict[str, int]]:
    g_inflight: dict[str, int] = {self_group: own["inflight"]}
    g_demand: dict[str, int] = {self_group: own["demand"]}
    g_served: dict[str, int] = {self_group: own["served"]}
    g_p0: dict[str, int] = {self_group: own.get("p0_ready", 0)}
    members: dict[str, dict[str, tuple[int, int, int, int]]] = {
        self_group: {self_id: (own["inflight"], own["demand"], own["served"], own.get("p0_ready", 0))}
    }
    for k, v in peers.items():
        g = str(v.get("group") or k)
        inf = max(0, int(v.get("inflight") or 0))
        dem = max(inf, int(v.get("demand") or 0))
        srv = max(0, int(v.get("served") or 0))
        p0c = max(0, int(v.get("p0_ready") or 0))
        g_inflight[g] = g_inflight.get(g, 0) + inf
        g_demand[g] = g_demand.get(g, 0) + dem
        g_served[g] = g_served.get(g, 0) + srv
        g_p0[g] = g_p0.get(g, 0) + p0c
        members.setdefault(g, {})[k] = (inf, dem, srv, p0c)
    alloc = fair_share_allocation(
        buffered,
        g_inflight,
        g_demand,
        rotation_epoch=epoch,
        served=g_served,
        last_grant_seq=group_lgs if use_lgs else None,
        p0_ready=g_p0 if use_lgs else None,
    )
    mine = members[self_group]
    sub = fair_share_allocation(
        alloc[self_group],
        {k: v[0] for k, v in mine.items()},
        {k: v[1] for k, v in mine.items()},
        rotation_epoch=epoch,
        served={k: v[2] for k, v in mine.items()},
        last_grant_seq=member_lgs if use_lgs else None,
        p0_ready={k: v[3] for k, v in mine.items()} if use_lgs else None,
    )
    ceiling = max(own["inflight"], min(own["demand"], sub[self_id]))
    return int(ceiling), alloc, sub, g_demand


def _lease_peer_alive(
    fid: str,
    frec: dict[str, Any],
    live_peers: dict[str, dict[str, Any]],
    leases_rec: dict[str, dict[str, Any]],
    *,
    peers_explicit: bool,
) -> bool:
    mpath_raw = str(frec.get("manifestPath") or "").strip()
    if mpath_raw:
        mp = Path(mpath_raw)
        if _supervisor_dead(mp):
            return False
        if not peers_explicit and mp.is_file() and fid not in live_peers:
            return False
    spid = frec.get("supervisorPid")
    if spid is not None and not pid_alive(spid):
        return False
    if fid not in live_peers and fid not in leases_rec:
        return False
    return True


def sync_fair_share_inflight(
    self_path: Path | str,
    jobs: dict[str, Any],
    *,
    slots: int | None = None,
    dependencies: dict[str, dict[str, str]] | None = None,
    specs_by_name: dict[str, dict[str, Any]] | None = None,
    lease_store: Path | str | None = None,
    group: str | None = None,
    now_epoch: float | None = None,
) -> None:
    """Release any unused fair-share seat reservation above actual in-flight jobs after submit()."""
    if lease_store is None:
        return
    import time as _time

    now = _time.time() if now_epoch is None else float(now_epoch)
    self_id = fleet_identity(self_path)
    self_group = str(group or self_id)
    own = fleet_job_demand(jobs, slots, dependencies=dependencies, specs_by_name=specs_by_name)
    store = coord.Store(Path(lease_store) / "fair_share_leases")
    with store.mutex():
        doc = _json_object_file(store.state_path)
        if not doc and own["demand"] <= 0:
            return
        doc.setdefault("schema", "awx.fair-share-leases.v1")
        fleets_rec = doc.get("fleets") if isinstance(doc.get("fleets"), dict) else {}
        leases_rec = doc.get("leases") if isinstance(doc.get("leases"), dict) else {}
        if own["demand"] > 0:
            fleets_rec[self_id] = {
                "group": self_group,
                "manifestPath": str(Path(self_path)),
                "supervisorPid": os.getpid(),
                "inflight": own["inflight"],
                "os_running": own["os_running"],
                "ready": own["ready"],
                "p0_ready": own["p0_ready"],
                "demand": own["demand"],
                "served": own["served"],
                "updatedAtEpoch": now,
            }
        else:
            fleets_rec.pop(self_id, None)
        if own["inflight"] > 0:
            leases_rec[self_id] = {
                "group": self_group,
                "ceiling": int(own["inflight"]),
                "grantedAtEpoch": now,
                "expiresAtEpoch": now + max(1.0, float(FAIR_SHARE_LEASE_TTL_SEC)),
            }
        else:
            leases_rec.pop(self_id, None)
        doc["fleets"] = fleets_rec
        doc["leases"] = leases_rec
        doc["updatedAtEpoch"] = now
        _atomic_write_json(store.state_path, doc)


def fleet_fair_share(
    self_path: Path | str,
    jobs: dict[str, Any],
    capacity: int,
    *,
    slots: int | None = None,
    peers: dict[str, dict[str, Any]] | None = None,
    group: str | None = None,
    observed_headless: int | None = None,
    own_running: int | None = None,
    rotation_epoch: int | None = None,
    dependencies: dict[str, dict[str, str]] | None = None,
    specs_by_name: dict[str, dict[str, Any]] | None = None,
    lease_store: Path | str | None = None,
    last_grant_seq: dict[str, int] | None = None,
    mode: str | None = None,
    now_epoch: float | None = None,
    lease_ttl_sec: float = FAIR_SHARE_LEASE_TTL_SEC,
    claim_seat: bool = False,
) -> dict[str, Any]:
    """Own in-flight ceiling from a no-preemption progressive fill over session groups.

    Mode C (default) enforces:
    1. Runnable-only demand (excludes dependency-blocked READY tails) + priority/critical-path tie-break.
    2. Accurate OS-running external subtraction (PENDING/DISPATCHING never undercount external runs).
    3. Zero cap/epoch overshoot (prefetch=0, no wall-clock 600s flip).
    4. Monotonic LRU grant-sequence tie-breaking (<= N returns service guarantee even on skewed history).
    5. Optional atomic byte-locked seat reservation ledger (``lease_store``) preventing concurrent
       supervisor ticks with skewed peer views from claiming the same freed seat.
    """
    import time as _time

    now = _time.time() if now_epoch is None else float(now_epoch)
    eff_mode = (str(mode or fair_share_mode()).strip().upper() or "C")
    is_mode_b = eff_mode == "B"
    self_id = fleet_identity(self_path)
    self_group = str(group or self_id)
    cap = max(0, int(capacity or 0))
    epoch = (int(now // FAIR_SHARE_ROTATION_SEC) if rotation_epoch is None else int(rotation_epoch)) if is_mode_b else rotation_epoch
    own = fleet_job_demand(jobs, slots, dependencies=dependencies, specs_by_name=specs_by_name)
    peers_explicit = peers is not None
    seat_claimed: bool | None = None

    if not is_mode_b and lease_store is not None:
        store = coord.Store(Path(lease_store) / "fair_share_leases")
        with store.mutex():
            live_peers_raw = read_peer_fleet_demand(self_path, now_epoch=now) if not peers_explicit else peers
            peers = {k: dict(v) for k, v in (live_peers_raw or {}).items() if k != self_id and isinstance(v, dict)}
            mine_running = own["os_running"] if own_running is None else min(max(0, int(own_running)), own["inflight"])
            known_running = mine_running + sum(
                max(0, int(v.get("running", v.get("os_running", v.get("inflight"))) or 0)) for v in peers.values()
            )
            external = max(0, int(observed_headless) - known_running) if observed_headless is not None else 0
            pool = max(0, cap - external)
            prefetch = FAIR_SHARE_PREFETCH if pool > 0 else 0
            buffered = pool + prefetch

            doc = _json_object_file(store.state_path)
            fleets_rec = doc.get("fleets") if isinstance(doc.get("fleets"), dict) else {}
            leases_rec = doc.get("leases") if isinstance(doc.get("leases"), dict) else {}
            group_lgs = {str(k): int(v) for k, v in (doc.get("lastGrantSeq") or {}).items() if isinstance(v, (int, float))}
            member_lgs = {str(k): int(v) for k, v in (doc.get("memberGrantSeq") or {}).items() if isinstance(v, (int, float))}
            if last_grant_seq:
                for k, v in last_grant_seq.items():
                    group_lgs.setdefault(str(k), int(v))
            # Prune expired seat reservations first, then prune dead/excluded peers from both dicts
            leases_rec = {
                k: v for k, v in leases_rec.items()
                if isinstance(v, dict) and float(v.get("expiresAtEpoch") or 0.0) > now
            }
            alive_fleets: dict[str, dict[str, Any]] = {}
            for k, v in fleets_rec.items():
                if not isinstance(v, dict) or (now - float(v.get("updatedAtEpoch") or 0.0)) > PEER_FLEET_FRESH_SEC:
                    leases_rec.pop(k, None)
                    continue
                if k != self_id and not _lease_peer_alive(
                    k, v, peers, leases_rec, peers_explicit=peers_explicit
                ):
                    leases_rec.pop(k, None)
                    continue
                alive_fleets[k] = v
            fleets_rec = alive_fleets

            merged_peers = dict(peers)
            for fid, frec in fleets_rec.items():
                if fid == self_id:
                    continue
                cur = dict(merged_peers.get(fid) or {})
                obs_inf = int(cur.get("inflight") or 0) if fid in peers else 0
                lease_inf = int((leases_rec.get(fid) or {}).get("ceiling") or 0)
                rec_recent = (fid in leases_rec) or ((now - float(frec.get("updatedAtEpoch") or 0.0)) <= float(lease_ttl_sec))
                rec_inf = int(frec.get("inflight") or 0) if rec_recent else 0
                disk_inf = 0
                if peers_explicit and fid in peers and not rec_recent:
                    mpath_raw = str(frec.get("manifestPath") or "").strip()
                    mp = Path(mpath_raw) if mpath_raw else None
                    if mp is not None and mp.is_file() and not _supervisor_dead(mp):
                        try:
                            if (now - mp.stat().st_mtime) <= PEER_FLEET_FRESH_SEC:
                                mp_doc = json.loads(mp.read_text(encoding="utf-8-sig"))
                                if isinstance(mp_doc, dict) and isinstance(mp_doc.get("jobs"), dict):
                                    disk_inf = fleet_job_demand(mp_doc["jobs"], mp_doc.get("slots"))["inflight"]
                        except (OSError, ValueError):
                            disk_inf = int(frec.get("inflight") or 0)
                    else:
                        disk_inf = int(frec.get("inflight") or 0)
                eff_inf = max(obs_inf, lease_inf, rec_inf, disk_inf)
                eff_dem = max(eff_inf, int(cur.get("demand") or 0), int(frec.get("demand") or 0))
                if eff_dem <= 0:
                    continue
                merged_peers[fid] = {
                    **cur,
                    "group": str(cur.get("group") or frec.get("group") or fid),
                    "inflight": eff_inf,
                    "demand": eff_dem,
                    "served": max(int(cur.get("served") or 0), int(frec.get("served") or 0)),
                    "p0_ready": max(int(cur.get("p0_ready") or 0), int(frec.get("p0_ready") or 0)),
                    "running": int(cur.get("running", frec.get("os_running", 0)) or 0),
                }
            prev_self_lease = int((leases_rec.get(self_id) or {}).get("ceiling") or 0)
            lgs_work = dict(group_lgs)
            mlgs_work = dict(member_lgs)
            ceiling, alloc, sub, g_demand = _compute_group_member_ceiling(
                self_id=self_id, self_group=self_group, own=own, peers=merged_peers,
                buffered=buffered, epoch=epoch, use_lgs=True, group_lgs=lgs_work, member_lgs=mlgs_work,
            )
            # Hard invariant: total reserved seats across self + peers never exceed buffered pool
            peer_reserved = sum(int(v.get("inflight") or 0) for v in merged_peers.values())
            if ceiling > own["inflight"]:
                max_avail = max(own["inflight"], buffered - peer_reserved)
                ceiling = min(ceiling, max_avail)

            recorded_inflight = own["inflight"]
            if claim_seat:
                needed = own["inflight"] + 1
                seat_claimed = bool(
                    own["ready"] > 0 and needed <= ceiling and (needed + peer_reserved) <= buffered
                )
                if seat_claimed:
                    recorded_inflight = needed

            fleets_rec[self_id] = {
                "group": self_group,
                "manifestPath": str(Path(self_path)),
                "supervisorPid": os.getpid(),
                "inflight": recorded_inflight,
                "os_running": own["os_running"],
                "ready": max(0, own["ready"] - (1 if seat_claimed else 0)),
                "p0_ready": own["p0_ready"],
                "demand": own["demand"],
                "served": own["served"],
                "updatedAtEpoch": now,
            }
            if ceiling > max(own["inflight"], prev_self_lease) and (not claim_seat or seat_claimed):
                if lgs_work.get(self_group, 0) > group_lgs.get(self_group, 0):
                    next_seq = max(group_lgs.values(), default=0) + 1
                    group_lgs[self_group] = next_seq
                if mlgs_work.get(self_id, 0) > member_lgs.get(self_id, 0):
                    m_next = max(member_lgs.values(), default=0) + 1
                    member_lgs[self_id] = m_next
            if ceiling > own["inflight"] and (not claim_seat or seat_claimed):
                leases_rec[self_id] = {
                    "group": self_group,
                    "ceiling": int(ceiling),
                    "grantedAtEpoch": now,
                    "expiresAtEpoch": now + max(1.0, float(lease_ttl_sec)),
                }
            elif recorded_inflight > own["inflight"]:
                leases_rec[self_id] = {
                    "group": self_group,
                    "ceiling": int(recorded_inflight),
                    "grantedAtEpoch": now,
                    "expiresAtEpoch": now + max(1.0, float(lease_ttl_sec)),
                }
            else:
                leases_rec.pop(self_id, None)
            _atomic_write_json(store.state_path, {
                "schema": "awx.fair-share-leases.v1",
                "updatedAtEpoch": now,
                "fleets": fleets_rec,
                "leases": leases_rec,
                "lastGrantSeq": group_lgs,
                "memberGrantSeq": member_lgs,
            })
            peers = merged_peers
    else:
        if peers is None:
            peers = read_peer_fleet_demand(self_path, now_epoch=now)
        peers = {k: dict(v) for k, v in (peers or {}).items() if k != self_id and isinstance(v, dict)}
        mine_running = own["os_running"] if own_running is None else min(max(0, int(own_running)), own["inflight"])
        known_running = mine_running + sum(
            max(0, int(v.get("running", v.get("os_running", v.get("inflight"))) or 0)) for v in peers.values()
        )
        external = max(0, int(observed_headless) - known_running) if observed_headless is not None else 0
        pool = max(0, cap - external)
        prefetch = (FAIR_SHARE_PREFETCH_MODE_B if is_mode_b else FAIR_SHARE_PREFETCH) if pool > 0 else 0
        buffered = pool + prefetch
        use_lgs = (not is_mode_b) and (last_grant_seq is not None)
        ceiling, alloc, sub, g_demand = _compute_group_member_ceiling(
            self_id=self_id, self_group=self_group, own=own, peers=peers,
            buffered=buffered, epoch=epoch, use_lgs=use_lgs,
            group_lgs=last_grant_seq, member_lgs=None,
        )
        if claim_seat:
            peer_inf = sum(int(v.get("inflight") or 0) for v in peers.values())
            needed = own["inflight"] + 1
            seat_claimed = bool(own["ready"] > 0 and needed <= ceiling and (needed + peer_inf) <= buffered)

    out_doc: dict[str, Any] = {
        "schema": "awx.fleet-fair-share.v4" if is_mode_b else "awx.fleet-fair-share.v5",
        "mode": "B" if is_mode_b else "C",
        "enabled": True,
        "capacity": cap,
        "externalOccupied": external,
        "prefetch": prefetch,
        "self": {"id": self_id, "group": self_group, **own,
                 "groupAllocation": alloc[self_group], "memberAllocation": sub[self_id]},
        "activePeers": len(peers),
        "activeGroups": sum(1 for d in g_demand.values() if d > 0),
        "peerInflight": sum(int(v.get("inflight") or 0) for v in peers.values()),
        "peerDemand": sum(int(v.get("demand") or 0) for v in peers.values()),
        "rotationEpoch": epoch,
        "ceiling": int(ceiling),
    }
    if seat_claimed is not None:
        out_doc["seatClaimed"] = seat_claimed
    return out_doc
