#!/usr/bin/env python3
"""Task/session ID linker, 13-state classifier, conflict detector, and command advisor."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

from scripts.orch.eye.schema import CANONICAL_STATES, LEGACY_TO_CANONICAL, redact_text, sol_output_key, utc_now_iso
from scripts.orch.eye.win32_identity import verify_process_identity

_RATE_LIMIT_RE = re.compile(
    r"(?:\b429\b|rate[_-]?limit|usage[_-]?limit|quota|account_cooldown_wait|"
    r"model_cooldown_wait|free_recovery_wait|stop_no_retry)",
    re.I,
)
_AUTH_OR_PERM_RE = re.compile(
    r"(?:\b(?:401|403)\b|auth[_-]?(?:failed|hold|no_retry)|unauthorized|forbidden|permission_denied)",
    re.I,
)
_DELIVERY_UNKNOWN_RE = re.compile(
    r"(?:delivery_unknown|native_start_unobserved|awaiting_late_publication|"
    r"registration_id_unconfirmed|registration_lookup_unavailable|sol_delivery_unreconciled)",
    re.I,
)
_POLLUTION_OR_STALL_RE = re.compile(
    r"(?:hot_loop_detected|live_stall|identical_error_loop|unresponsive|context_pollution|context_overflow)",
    re.I,
)
_QUEUE_WAIT_RE = re.compile(
    r"(?:cpu_wait|cpu_peg|ram_wait|free_capacity_wait|free_pacing_wait|queued|wave_fenced)",
    re.I,
)


def classify_canonical_state(
    record: dict[str, Any] | None,
    *,
    is_runtime_only: bool = False,
    active_task_count: int = 0,
    stall_sec: float = 300.0,
    startup_grace_sec: float = 420.0,
    stale_observation: bool = False,
) -> dict[str, Any]:
    """Classify an agent runtime or task into one of the 13 canonical states with compatibility."""
    if not isinstance(record, dict) or not record:
        return {"canonicalState": "UNKNOWN", "legacyState": "UNKNOWN", "reason": "empty_record", "silentComputeProtected": False}
    if stale_observation and not record.get("allowStaleClassification"):
        raw_st = str(record.get("state") or record.get("stage") or "UNKNOWN").upper()
        return {"canonicalState": "UNKNOWN", "legacyState": raw_st, "reason": "stale_observation_expired", "silentComputeProtected": False}

    if is_runtime_only:
        state_lbl = "RUNNING" if active_task_count > 0 else "IDLE"
        return {
            "canonicalState": state_lbl,
            "legacyState": str(record.get("state") or state_lbl),
            "reason": "assigned_active_tasks" if active_task_count > 0 else "runtime_alive_no_assigned_task",
            "silentComputeProtected": False,
        }

    raw_state = str(record.get("state") or "").strip().upper()
    raw_stage = str(record.get("stage") or "").strip().upper()
    verdict = str(record.get("verdict") or "").strip().upper()
    reason = str(record.get("reason") or record.get("blockerReason") or "").strip()
    http_code = str(record.get("httpStatus") or "")
    combined = f"{raw_state} {raw_stage} {verdict} {reason} {http_code}".strip()
    legacy = raw_stage or raw_state or "UNKNOWN"

    accepted = record.get("accepted") is True
    returned = record.get("returned") is True or raw_state in ("DONE", "NEEDS_CONFIRM")
    verifying = (
        raw_stage in ("REVIEW", "VERIFYING")
        or record.get("verifying") is True
        or record.get("verifyPending") is True
        or str((record.get("solReview") or {}).get("stage") or "").upper() in ("SUBMITTING", "ACTIVE")
    )
    started = bool(record.get("started"))
    idle_sec = float(record.get("idleSeconds") or 0.0)
    stall_streak = int(record.get("stallStreak") or 0)
    local_wrapper = str(record.get("localWrapperState") or "").lower()
    remote_session = str(record.get("sessionId") or record.get("remoteSessionId") or "").strip()

    if raw_state == "RATE_LIMITED" or _RATE_LIMIT_RE.search(combined):
        return {"canonicalState": "RATE_LIMITED", "legacyState": legacy, "reason": reason or "provider_rate_limit", "silentComputeProtected": False}

    if (
        (accepted or ((raw_stage == "PASS" or verdict == "PASS") and record.get("accepted") is not False))
        and not verifying
        and verdict != "FAIL"
        and raw_stage != "FAIL"
        and raw_state not in ("FAILED", "BLOCKED", "CANCELLED", "STOPPED")
    ):
        return {"canonicalState": "COMPLETED", "legacyState": legacy, "reason": "independent_acceptance_pass", "silentComputeProtected": False}

    if verifying:
        return {"canonicalState": "VERIFYING", "legacyState": legacy, "reason": "independent_verification_in_progress", "silentComputeProtected": False}

    if raw_state in ("FAILED", "CANCELLED", "STOPPED") or raw_stage == "FAIL" or verdict == "FAIL":
        return {"canonicalState": "FAILED", "legacyState": legacy, "reason": reason or "confirmed_execution_failure", "silentComputeProtected": False}

    if _AUTH_OR_PERM_RE.search(combined) or raw_stage in ("ACCESS_HOLD", "REGISTRATION_HOLD") or raw_state == "BLOCKED":
        return {"canonicalState": "BLOCKED", "legacyState": legacy, "reason": reason or "blocked_policy_or_conflict", "silentComputeProtected": False}

    if raw_stage == "CLAIM_WAIT" or "lease_conflict" in combined.lower() or "claim_conflict" in combined.lower():
        return {"canonicalState": "BLOCKED", "legacyState": legacy, "reason": reason or "file_or_lease_conflict", "silentComputeProtected": False}

    if returned and not accepted:
        return {"canonicalState": "RETURNED", "legacyState": legacy, "reason": "worker_returned_awaiting_acceptance", "silentComputeProtected": False}

    if raw_state == "DELIVERY_UNKNOWN" or raw_stage in ("SOL_DELIVERY_HOLD", "UNOBSERVED") or _DELIVERY_UNKNOWN_RE.search(combined):
        return {"canonicalState": "DELIVERY_UNKNOWN", "legacyState": legacy, "reason": reason or "delivery_unconfirmed", "silentComputeProtected": False}

    if raw_state == "UNRESPONSIVE" or _POLLUTION_OR_STALL_RE.search(combined) or (stall_streak >= 2 and idle_sec > stall_sec):
        return {"canonicalState": "UNRESPONSIVE", "legacyState": legacy, "reason": reason or f"repeated_stall_{int(idle_sec)}s", "silentComputeProtected": False}

    if started and raw_state in ("RUNNING", "DISPATCHING") and local_wrapper in ("exited", "pid_reused") and not remote_session:
        if stall_streak >= 2:
            return {"canonicalState": "UNRESPONSIVE", "legacyState": legacy, "reason": "local_wrapper_exited_without_remote_session", "silentComputeProtected": False}
        return {"canonicalState": "DELIVERY_UNKNOWN", "legacyState": legacy, "reason": "wrapper_exited_reconciling_remote_state", "silentComputeProtected": False}

    if raw_state in ("RUNNING", "DISPATCHING") or (raw_stage == "ACTIVE" and started):
        silent_ok = float(record.get("cpuPct") or 0.0) < 1.0 and idle_sec <= max(stall_sec, startup_grace_sec)
        return {
            "canonicalState": "RUNNING",
            "legacyState": legacy,
            "reason": "silent_compute_active" if silent_ok else "active_execution",
            "silentComputeProtected": silent_ok,
        }

    if raw_state in ("PENDING", "QUEUED", "SUBMITTING") or (raw_stage in ("ACTIVE", "SUBMITTING") and not started):
        q_reason = reason if _QUEUE_WAIT_RE.search(reason) else (reason or "queued_for_dispatch")
        return {"canonicalState": "QUEUED", "legacyState": legacy, "reason": q_reason, "silentComputeProtected": False}

    if raw_stage == "READY" or raw_state == "WAITING" or record.get("waitingOnDeps"):
        return {"canonicalState": "WAITING", "legacyState": legacy, "reason": reason or "waiting_dependencies_or_response", "silentComputeProtected": False}

    if raw_state == "IDLE":
        return {"canonicalState": "IDLE", "legacyState": legacy, "reason": "idle_environment", "silentComputeProtected": False}

    mapped = LEGACY_TO_CANONICAL.get(raw_state) or LEGACY_TO_CANONICAL.get(raw_stage) or "UNKNOWN"
    return {"canonicalState": mapped, "legacyState": legacy, "reason": reason or "mapped_legacy_state", "silentComputeProtected": False}


def read_coordinator_readonly(repo_root: Path) -> dict[str, Any]:
    """Read central_exec_coordinator state without mutating or reaping persisted bytes."""
    scripts_dir = repo_root / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    try:
        import central_exec_coordinator as coord
        store = coord.Store(repo_root / "var" / "central-coord")
        return coord.read_status(store, read_only=True)
    except Exception:
        state_file = repo_root / "var" / "central-coord" / "state.json"
        try:
            return json.loads(state_file.read_text(encoding="utf-8-sig")) if state_file.is_file() else {}
        except Exception:
            return {}


def _read_devin_sub_summary(tools_root: Path) -> dict[str, Any]:
    sub_dir = tools_root / "devin-sub"
    tick_doc: dict[str, Any] = {}
    t_path = sub_dir / "tick-runtime.json"
    if t_path.is_file():
        try:
            tick_doc = json.loads(t_path.read_text(encoding="utf-8-sig"))
        except Exception:
            tick_doc = {}
    ticker_pid = int(tick_doc.get("pid") or 0)
    ticker_ident = verify_process_identity(ticker_pid) if ticker_pid > 0 else {"alive": False, "status": "unbound"}
    return {
        "tickerPid": ticker_pid,
        "tickerAlive": bool(ticker_ident.get("alive")),
        "tickerStatus": ticker_ident.get("status"),
        "startedAt": tick_doc.get("startedAt") or "",
    }


def _live_rate_limit_active(dispatch_dir: Path | None) -> bool:
    """Use the dispatcher's current account/model cooldown decision."""
    scripts_dir = str(Path(__file__).resolve().parents[2])
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    try:
        from devin_fleet_supervisor_helper import read_live_dispatcher_capacity

        capacity = read_live_dispatcher_capacity(dispatch_dir=dispatch_dir)
    except (ImportError, OSError, TypeError, ValueError, OverflowError):
        return False
    return capacity.get("reason") in {"account_cooldown_wait", "model_cooldown_wait"}


def _collect_fleet_tasks(repo_root: Path, raw_processes: dict[int, dict[str, Any]], coord_doc: dict[str, Any]) -> list[dict[str, Any]]:
    fleet_dir = repo_root / "data" / "agent-handoff" / "devin-fleet"
    if not fleet_dir.is_dir():
        return []
    vq_pending_workers = {
        str(v.get("worker") or "")
        for v in (coord_doc.get("verifyQueue") or [])
        if isinstance(v, dict) and v.get("state") == "pending"
    }
    now_ts = datetime.now(timezone.utc).timestamp()
    tasks: list[dict[str, Any]] = []
    manifests = sorted(fleet_dir.glob("*.fleet-progress.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:6]
    for mf in manifests:
        try:
            if now_ts - mf.stat().st_mtime > 12 * 3600:
                continue
            doc = json.loads(mf.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(doc, dict):
            continue
        fleet_id = mf.name.replace(".fleet-progress.json", "")
        jobs = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else {}
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            pid = int(job.get("pid") or 0)
            wrapper_state = "unbound"
            cpu_pct = 0.0
            if pid > 0:
                if pid in raw_processes:
                    wrapper_state = "alive"
                    cpu_pct = float(raw_processes[pid].get("cpuPct") or 0.0)
                else:
                    ident = verify_process_identity(pid)
                    wrapper_state = "alive" if ident.get("alive") else str(ident.get("status") or "exited")
            sol_fb = job.get("solFallback") if isinstance(job.get("solFallback"), dict) else {}
            req_model = str(sol_fb.get("model") or job.get("requestedModel") or job.get("model") or "swe-2-1-max")
            obs_model = str(sol_fb.get("observedModel") or job.get("modelSeen") or "")
            merged = {
                **job,
                "verifyPending": str(job.get("worker") or "") in vq_pending_workers,
                "localWrapperState": wrapper_state,
                "cpuPct": cpu_pct,
                "waitingOnDeps": job.get("stage") == "READY",
            }
            cls = classify_canonical_state(merged)
            tasks.append({
                "taskId": f"{fleet_id}:{job_name}",
                "fleetId": fleet_id,
                "worker": job.get("worker") or job_name,
                "runId": job.get("run_id") or "",
                "executor": job.get("executor") or ("sol" if sol_fb else "devin"),
                "requestedModel": req_model,
                "observedModel": obs_model,
                "access": job.get("access") or "read-only",
                "allowedPaths": list(job.get("allowed_paths") or [])[:6],
                "pid": pid,
                "localWrapperState": wrapper_state,
                "canonicalState": cls["canonicalState"],
                "legacyState": cls["legacyState"],
                "stateReason": cls["reason"],
                "silentComputeProtected": cls["silentComputeProtected"],
            })
    return tasks


def _collect_recent_sol_sessions(repo_root: Path, raw_processes: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    sol_root = repo_root / "data" / "agent-handoff" / "agy-codex"
    if not sol_root.is_dir():
        return []
    live_output_keys = {p["solOutputKey"] for p in raw_processes.values() if p.get("solOutputKey")}
    out: list[dict[str, Any]] = []
    now_ts = datetime.now(timezone.utc).timestamp()
    for sdir in sorted((d for d in sol_root.iterdir() if d.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
        try:
            age_s = now_ts - sdir.stat().st_mtime
            if age_s > 3600:
                continue
            ev_file = sdir / "events.jsonl"
            last_msg = sdir / "last_message.md"
            tid = ""
            obs_model = ""
            if ev_file.is_file():
                for line in ev_file.read_text(encoding="utf-8", errors="replace").splitlines()[:60]:
                    if '"thread_id"' in line and not tid:
                        m = re.search(r'"thread_id"\s*:\s*"([^"]+)"', line)
                        if m:
                            tid = m.group(1)
                    if '"model"' in line and '"turn_context"' not in line and not obs_model:
                        m2 = re.search(r'"model"\s*:\s*"([^"]+)"', line)
                        if m2:
                            obs_model = m2.group(1)
            if sol_output_key(last_msg) in live_output_keys:
                c_state = "RUNNING"
            elif last_msg.is_file() and last_msg.stat().st_size > 0:
                c_state = "RETURNED"
            else:
                c_state = "DELIVERY_UNKNOWN"
            out.append({
                "sessionId": sdir.name,
                "threadId": tid,
                "provider": "codex-sol",
                "observedModel": obs_model,
                "canonicalState": c_state,
                "ageSec": round(age_s, 1),
            })
        except OSError:
            continue
    return out


def link_and_classify_workspace(
    *,
    repo_root: Path,
    logical_entities: list[dict[str, Any]],
    raw_processes: dict[int, dict[str, Any]],
    port_rows: list[dict[str, Any]],
    tools_root: Path | None = None,
) -> dict[str, Any]:
    """Link OS process trees with coordinator claims, leases, fleet tasks, and conflicts."""
    configured_tools_root = os.environ.get("AWX_TOOLS_ROOT")
    t_root = tools_root or Path(configured_tools_root or (Path.home() / "grokbot-tools"))
    coord_doc = read_coordinator_readonly(repo_root)
    devin_sub_info = _read_devin_sub_summary(t_root)
    tasks = _collect_fleet_tasks(repo_root, raw_processes, coord_doc)
    sol_sessions = _collect_recent_sol_sessions(repo_root, raw_processes)

    active_tasks_by_exec: dict[str, int] = {"devin": 0, "sol": 0}
    for t in tasks:
        if t["canonicalState"] in ("RUNNING", "VERIFYING"):
            key = "sol" if "sol" in str(t.get("executor") or "") else "devin"
            active_tasks_by_exec[key] += 1

    enriched_entities: list[dict[str, Any]] = []
    for ent in logical_entities:
        kind = ent.get("kind") or ""
        assigned = 0
        if kind == "devin-cli-wrapper":
            assigned = 1
        elif kind == "codex-exec-worker":
            assigned = 1
        elif kind == "devin-sub-ticker":
            assigned = active_tasks_by_exec["devin"]
        elif kind in ("fleet-progress-supervisor", "demo1-spring-rag", "caddy-proxy"):
            assigned = 1
        cls = classify_canonical_state(ent, is_runtime_only=True, active_task_count=assigned)
        enriched_entities.append({**ent, "canonicalState": cls["canonicalState"], "stateReason": cls["reason"]})

    # Detect duplicate task scopes & conflicts (include raw persisted claims for un-reaped PID reuse)
    conflicts: list[dict[str, Any]] = []
    path_owners: dict[str, list[str]] = {}
    reused_seen: set[tuple[str, int]] = set()
    raw_coord_file = repo_root / "var" / "central-coord" / "state.json"
    raw_claims: list[Any] = []
    if raw_coord_file.is_file():
        try:
            raw_claims = (json.loads(raw_coord_file.read_text(encoding="utf-8-sig")) or {}).get("claims") or []
        except Exception:
            raw_claims = []
    for claim in list(coord_doc.get("claims") or []) + list(raw_claims):
        if not isinstance(claim, dict):
            continue
        w = str(claim.get("worker") or "")
        c_pid = int(claim.get("pid") or 0)
        if c_pid > 0 and (w, c_pid) not in reused_seen:
            ident = verify_process_identity(c_pid, expected_start_ticks=claim.get("pidStart"), expected_host_hash=claim.get("hostHash"))
            if ident.get("reused"):
                reused_seen.add((w, c_pid))
                conflicts.append({"kind": "claim_owner_pid_reused", "worker": w, "pid": c_pid})
    for claim in (coord_doc.get("claims") or []):
        if not isinstance(claim, dict):
            continue
        w = str(claim.get("worker") or "")
        for p in (claim.get("paths") or []):
            path_owners.setdefault(str(p).lower(), []).append(w)

    for p, owners in path_owners.items():
        if len(set(owners)) > 1:
            conflicts.append({"kind": "overlapping_edit_claims", "path": p, "owners": sorted(set(owners))})

    run_id_seen: dict[str, list[str]] = {}
    for t in tasks:
        rid = str(t.get("runId") or "")
        if rid and t["canonicalState"] in ("RUNNING", "QUEUED"):
            run_id_seen.setdefault(rid, []).append(t["taskId"])
    for rid, tids in run_id_seen.items():
        if len(tids) > 1:
            conflicts.append({"kind": "duplicate_run_execution", "runId": rid, "tasks": tids})

    git_lock = repo_root / ".git" / "index.lock"
    if git_lock.exists():
        conflicts.append({"kind": "git_index_lock_present", "path": ".git/index.lock"})

    state_counts = {st: 0 for st in CANONICAL_STATES}
    for t in tasks:
        state_counts[t["canonicalState"]] = state_counts.get(t["canonicalState"], 0) + 1
    for ent in enriched_entities:
        if ent["canonicalState"] == "IDLE":
            state_counts["IDLE"] += 1

    dispatch_dir = t_root / "devin-dispatch" if tools_root or configured_tools_root else None
    directives = _build_directives(
        state_counts, conflicts, devin_sub_info, coord_doc,
        live_rate_limit_active=(
            state_counts["RATE_LIMITED"] > 0 and _live_rate_limit_active(dispatch_dir)
        ),
    )
    return {
        "entities": enriched_entities,
        "tasks": tasks,
        "solSessions": sol_sessions,
        "devinSub": devin_sub_info,
        "coordinator": {
            "activeClaims": len(coord_doc.get("claims") or []),
            "claimWorkers": [c.get("worker") for c in (coord_doc.get("claims") or [])[:8] if isinstance(c, dict)],
            "verifyPending": sum(1 for v in (coord_doc.get("verifyQueue") or []) if isinstance(v, dict) and v.get("state") == "pending"),
            "portAuthHolder": ((coord_doc.get("portAuth") or {}).get("worker") if isinstance(coord_doc.get("portAuth"), dict) else None),
        },
        "canonicalStateCounts": state_counts,
        "conflicts": conflicts,
        "directives": directives,
    }


def _build_directives(
    counts: dict[str, int],
    conflicts: list[dict[str, Any]],
    devin_sub_info: dict[str, Any],
    coord_doc: dict[str, Any],
    *,
    live_rate_limit_active: bool = False,
) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if conflicts:
        out.append({"action": "HOLD_RESOLVE_CONFLICT", "reason": redact_text(conflicts[0].get("kind"), 80)})
    if counts.get("DELIVERY_UNKNOWN", 0) > 0:
        out.append({"action": "RECONCILE_DELIVERY_UNKNOWN", "reason": "reconcile_exact_run_id_before_replacement"})
    if counts.get("RETURNED", 0) > 0:
        out.append({"action": "DISPATCH_INDEPENDENT_VERIFIER", "reason": "returned_work_requires_independent_acceptance"})
    if live_rate_limit_active and counts.get("RATE_LIMITED", 0) > 0:
        out.append({"action": "REROUTE_ELIGIBLE_TO_SOL_NO_429_RETRY", "reason": "provider_rate_limit_active"})
    if counts.get("UNRESPONSIVE", 0) > 0:
        out.append({"action": "COMPACT_HANDOFF_FRESH_SESSION", "reason": "confirmed_multi_sample_stall"})
    if not devin_sub_info.get("tickerAlive"):
        out.append({"action": "CHECK_DEVIN_SUB_TICKER", "reason": "ticker_not_confirmed_alive"})
    if not out:
        out.append({"action": "NORMAL_PARALLEL_SUPERVISION", "reason": "healthy_common_observation"})
    return out
