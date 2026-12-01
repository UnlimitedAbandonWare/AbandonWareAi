#!/usr/bin/env python3
"""Automatic SOL 6.2 fallback executor and independent SOL 6.2 #2 verifier."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_codex_sol as codex_sol  # noqa: E402
import central_exec_coordinator as coord  # noqa: E402
import devin_context_reset_plan as reset_plan  # noqa: E402
import fleet_exec_trace as trace_mod  # noqa: E402

try:
    import devin_sol_evidence_packet as pkt  # noqa: E402
except ImportError:
    pkt = None

try:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from scripts.orch.dyn import adaptive_allocator as _dyn_alloc  # noqa: E402
except ImportError:
    _dyn_alloc = None

DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
FALLBACK_ARTIFACTS_ROOT = REPO_ROOT / "data" / "agent-handoff" / "devin-fleet" / "sol62-fallback"
SOL62_MODEL = "gpt-6.2-sol"
SOL62_EFFORT = "ultra"
MAX_SOL62_TOTAL = 5
MIN_FREE_RAM_GB = 4.0

_PROVIDER_LIMIT_RE = re.compile(
    r"(?:\b(?:401|403|429)\b|rate[_-]?limit(?:ed|_no_replay)?|usage[_-]?limit|"
    r"auth[_-]?(?:failed|no[_-]retry|hold)|account_cooldown_wait|model_cooldown_wait|"
    r"free_recovery_wait|provider_http_(?:401|403|429)|stop_no_retry)",
    re.I,
)
_DISPATCH_FAIL_RE = re.compile(
    r"(?:sub_registration_owner_exited|registration_id_unconfirmed|registration_lookup_unavailable|"
    r"devin_sub_unavailable|work_scope_preimage_changed|campaign_registration_unavailable|"
    r"free_capacity_wait|cap_headroom|free_pacing_wait|dispatch_in_progress)",
    re.I,
)
_HARD_DISPATCH_FAIL_RE = re.compile(
    r"(?:sub_registration_owner_exited|registration_id_unconfirmed|registration_lookup_unavailable|"
    r"devin_sub_unavailable|work_scope_preimage_changed|campaign_registration_unavailable)",
    re.I,
)
_ABNORMAL_TERMINAL_RE = re.compile(
    r"(?:exited_unverified|live_stall|hot_loop_detected|identical_error_loop|"
    r"max_worker_replacements_reached|context_overflow|context_pollution)",
    re.I,
)
_AMBIGUOUS_REASON_RE = re.compile(
    r"(?:native_start_unobserved|native_dedupe_unconfirmed|awaiting_late_publication)",
    re.I,
)
_RESULT_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _safe_pid_alive(pid: Any) -> bool:
    try:
        num = int(pid)
    except (TypeError, ValueError):
        return False
    if num <= 0:
        return False
    state, _ = coord.pid_state(num)
    return state == "alive"


def _free_ram_gb() -> float:
    try:
        import psutil
        return round(psutil.virtual_memory().available / (1024 ** 3), 2)
    except Exception:
        return 16.0


def _current_head(repo_root: Path) -> str:
    try:
        res = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--verify", "HEAD"],
            cwd=repo_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=True,
        )
        head = res.stdout.strip()
        return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _scoped_hashes(paths: list[str], repo_root: Path) -> dict[str, str]:
    root = repo_root.resolve()
    hashes: dict[str, str] = {}
    for rel in paths[:12]:
        try:
            candidate = (root / rel).resolve()
            rel_obj = candidate.relative_to(root)
            if any(part.lower() in {".git", ".secrets", ".aws", "auth.json"} or part.lower().startswith(".env")
                   for part in rel_obj.parts):
                continue
            if candidate.is_file():
                with candidate.open("rb") as fh:
                    hashes[rel] = hashlib.file_digest(fh, "sha256").hexdigest()
        except (OSError, RuntimeError, ValueError):
            continue
    return hashes


def _scoped_git_diff_summary(paths: list[str], base_commit: str, repo_root: Path) -> str:
    if not paths or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base_commit or ""):
        return ""
    try:
        res = subprocess.run(
            ["git", "--no-optional-locks", "diff", "--stat", "--no-ext-diff", base_commit, "--", *paths[:8]],
            cwd=repo_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if res.returncode == 0:
            return trace_mod.redact_text(res.stdout.strip())[:600]
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _downstream_counts(dependencies: dict[str, dict[str, str]] | None) -> dict[str, int]:
    deps = dependencies or {}
    children: dict[str, set[str]] = {k: set() for k in deps}
    for node, parents in deps.items():
        for p in parents or {}:
            children.setdefault(p, set()).add(node)
    memo: dict[str, set[str]] = {}

    def reach(node: str, seen: set[str]) -> set[str]:
        if node in memo:
            return memo[node]
        acc: set[str] = set()
        for ch in children.get(node, set()):
            if ch in seen:
                continue
            acc.add(ch)
            acc |= reach(ch, seen | {ch})
        memo[node] = acc
        return acc

    return {k: len(reach(k, {k})) for k in deps}


def classify_fallback_eligibility(
    job: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
    devin_capacity: dict[str, Any] | None = None,
    *,
    sustain_sec: float = 120.0,
    prefer_devin_compaction: bool = False,
) -> dict[str, Any]:
    """Classify failure/hold state cleanly and decide whether SOL 6.2 fallback applies."""
    s = status_row if isinstance(status_row, dict) else {}
    h = health if isinstance(health, dict) else {}
    cap = devin_capacity if isinstance(devin_capacity, dict) else {}

    stage = str(job.get("stage") or "").upper()
    state = str(s.get("state") or job.get("state") or "").upper()
    sol_fb = job.get("solFallback") if isinstance(job.get("solFallback"), dict) else {}
    job_reason = " ".join(
        str(x) for x in (
            job.get("blockerReason"), job.get("reason"), sol_fb.get("reason"),
            f"http_{job.get('httpStatus')}" if job.get("httpStatus") else "",
        ) if x
    ).strip()
    s_reason = " ".join(
        str(x) for x in (
            s.get("reason"),
            f"http_{s.get('httpStatus')}" if s.get("httpStatus") else "",
        ) if x
    ).strip()
    reason = str(s.get("reason") or job.get("blockerReason") or job.get("reason") or h.get("reason") or "").strip()
    verdict = str(s.get("verdict") or job.get("verdict") or "").upper()
    action = str(h.get("action") or "").upper()
    signals = [str(x) for x in (h.get("signals") or [])]
    combined = " ".join(x for x in (s_reason, job_reason, h.get("reason"), verdict, action, *signals) if x)
    fb = s.get("fallback") if isinstance(s.get("fallback"), dict) else (job.get("fallback") if isinstance(job.get("fallback"), dict) else {})
    fb_prov = str(fb.get("provider") or s.get("fallbackProvider") or "").lower()

    if stage in ("PASS", "SKIPPED") or (state == "DONE" and (s.get("accepted") is True or job.get("accepted") is True)):
        return {"eligible": False, "decision": "ALREADY_DONE", "failureClass": "NONE", "retryDevin": False, "reason": "already_accepted"}

    if job.get("executor") == "sol62_fallback" and stage in ("ACTIVE", "REVIEW"):
        return {"eligible": False, "decision": "KEEP_SOL62_IN_FLIGHT", "failureClass": "NONE", "retryDevin": False, "reason": "sol62_in_flight"}

    if job.get("executor") == "sol62_fallback" and (
        _PROVIDER_LIMIT_RE.search(job_reason)
        or _PROVIDER_LIMIT_RE.search(str(sol_fb.get("reason") or ""))
        or (not s_reason and _PROVIDER_LIMIT_RE.search(combined))
    ):
        return {
            "eligible": False,
            "decision": "STOP_NO_RETRY",
            "failureClass": "SOL_PROVIDER_LIMIT",
            "retryDevin": False,
            "reason": job_reason or reason or "sol_provider_limit_no_retry",
        }

    if state == "NEEDS_CONFIRM" and reason == "fallback_exited" and fb_prov == "sol" and fb.get("exit") in (0, None):
        return {
            "eligible": True,
            "decision": "VERIFY_ONLY_SOL2",
            "failureClass": "SOL_FALLBACK_UNVERIFIED",
            "retryDevin": False,
            "reason": "sol_fallback_exited_needs_independent_verify",
        }

    pid_alive = h.get("pidAlive")
    if pid_alive is None and (s.get("pid") or job.get("pid")):
        pid_alive = _safe_pid_alive(s.get("pid") or job.get("pid"))
    started = bool(s.get("started") if "started" in s else job.get("started"))
    hold_sec = float(s.get("holdSeconds") or job.get("holdSeconds") or 0.0)
    queued_in_flight = (
        state in ("PENDING", "QUEUED")
        and bool(s.get("run_id") or job.get("run_id"))
        and int(cap.get("effectiveModelCap") or 0) > 0
        and not _PROVIDER_LIMIT_RE.search(combined)
        and not _HARD_DISPATCH_FAIL_RE.search(combined)
        and hold_sec < max(float(sustain_sec), 180.0)
    )
    healthy_running = (
        state == "RUNNING"
        and (pid_alive is True or (pid_alive is None and started))
        and not _ABNORMAL_TERMINAL_RE.search(combined)
        and not _PROVIDER_LIMIT_RE.search(combined)
    )

    if (
        state in ("DELIVERY_UNKNOWN", "DISPATCHING")
        or stage in ("SUBMITTING", "UNOBSERVED")
        or _AMBIGUOUS_REASON_RE.search(combined)
        or healthy_running
        or queued_in_flight
        or (pid_alive is True and "live_stall" not in combined and "hot_loop" not in combined)
    ):
        return {
            "eligible": False,
            "decision": "AMBIGUOUS_HOLD",
            "failureClass": "AMBIGUOUS_IN_FLIGHT",
            "retryDevin": False,
            "reason": "queued_devin_wait_in_flight" if queued_in_flight else "reconcile_live_or_delivery_before_fallback",
        }

    if (
        prefer_devin_compaction
        and action == "COMPACT_AND_RESPAWN"
        and int(job.get("replaceCount") or 0) == 0
        and int(cap.get("effectiveModelCap") or 0) > 0
        and not _PROVIDER_LIMIT_RE.search(combined)
    ):
        return {
            "eligible": False,
            "decision": "COMPACT_TO_FRESH_DEVIN",
            "failureClass": "CONTEXT_POLLUTION",
            "retryDevin": True,
            "reason": "compact_and_respawn_fresh_devin",
        }

    if (
        stage == "ACCESS_HOLD"
        or action == "STOP_NO_RETRY"
        or _PROVIDER_LIMIT_RE.search(combined)
        or str(cap.get("reason") or "") in ("account_cooldown_wait", "model_cooldown_wait", "free_recovery_wait", "auth_hold")
        or (cap and int(cap.get("effectiveModelCap") or 0) == 0 and stage in ("READY", "ACCESS_HOLD", "CLAIM_WAIT", "NO_RESULT"))
    ):
        return {
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "PROVIDER_LIMIT_OR_COOLDOWN",
            "retryDevin": False,
            "reason": reason or str(cap.get("reason") or "provider_limit"),
        }

    if (
        stage == "REGISTRATION_HOLD"
        or _DISPATCH_FAIL_RE.search(combined)
        or (state == "PENDING" and hold_sec >= sustain_sec)
    ):
        return {
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "DISPATCH_OR_ASSIGNMENT_FAIL",
            "retryDevin": False,
            "reason": reason or "dispatch_or_registration_failed",
        }

    if (
        stage in ("NO_RESULT", "FAIL")
        or state in ("FAILED", "EXITED_UNVERIFIED", "BLOCKED", "STOPPED")
        or action in ("ESCALATE_SOL", "COMPACT_AND_RESPAWN", "RECOMMEND_COMPACT_REPLACE")
        or _ABNORMAL_TERMINAL_RE.search(combined)
        or (state == "NEEDS_CONFIRM" and reason not in ("", "fallback_exited"))
    ):
        return {
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "ABNORMAL_EXIT_OR_STALL",
            "retryDevin": False,
            "reason": reason or state or action or "abnormal_exit",
        }

    if cap and int(cap.get("effectiveModelCap") or 0) > 0 and stage in ("READY", "CLAIM_WAIT"):
        return {
            "eligible": False,
            "decision": "ROUTE_TO_DEVIN",
            "failureClass": "NONE",
            "retryDevin": True,
            "reason": "devin_capacity_healthy",
        }

    return {
        "eligible": False,
        "decision": "WAIT_IN_FLIGHT",
        "failureClass": "NONE",
        "retryDevin": False,
        "reason": reason or state or "in_flight",
    }


def _kept_sol_pool_slots(pool_path: Path, *, max_age_sec: float = 900.0, bucket: str = "active") -> dict[str, dict[str, Any]]:
    try:
        doc = json.loads(pool_path.read_text(encoding="utf-8")) if pool_path.is_file() else {}
    except (OSError, ValueError, TypeError):
        return {}
    slots = doc.get(bucket) if isinstance(doc, dict) and isinstance(doc.get(bucket), dict) else {}
    now = time.time()
    return {
        k: v for k, v in slots.items()
        if isinstance(v, dict)
        and (now - float(v.get("startedAtEpoch") or 0.0)) <= max_age_sec
        and (not v.get("pid") or _safe_pid_alive(v.get("pid")))
    }


def _read_sol_pool_count(pool_path: Path, *, max_age_sec: float = 900.0, bucket: str = "active") -> int:
    try:
        with coord.Store(pool_path.parent).mutex():
            return len(_kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket))
    except Exception:
        return len(_kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket))


def _try_acquire_sol_pool_slot(pool_path: Path, slot_key: str, *, max_workers: int = 4, max_age_sec: float = 900.0, bucket: str = "active") -> bool:
    pool_path.parent.mkdir(parents=True, exist_ok=True)
    with coord.Store(pool_path.parent).mutex():
        try:
            doc = json.loads(pool_path.read_text(encoding="utf-8")) if pool_path.is_file() else {}
        except (OSError, ValueError, TypeError):
            doc = {}
        other = "verifiers" if bucket == "active" else "active"
        kept = _kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket)
        if slot_key not in kept and len(kept) >= max(1, int(max_workers or 4)):
            return False
        kept[slot_key] = {"pid": os.getpid(), "startedAtEpoch": time.time()}
        other_kept = _kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=other)
        pool_path.write_text(json.dumps({bucket: kept, other: other_kept}, indent=2) + "\n", encoding="utf-8")
        return True


def _release_sol_pool_slot(pool_path: Path, slot_key: str, *, max_age_sec: float = 900.0, bucket: str = "active") -> None:
    try:
        with coord.Store(pool_path.parent).mutex():
            other = "verifiers" if bucket == "active" else "active"
            kept = _kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket)
            kept.pop(slot_key, None)
            other_kept = _kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=other)
            pool_path.write_text(json.dumps({bucket: kept, other: other_kept}, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


def _acquire_verifier_slot_wait(pool_path: Path, slot_key: str, *, wait_sec: float = 30.0) -> bool:
    deadline = time.monotonic() + max(0.5, float(wait_sec or 30.0))
    while True:
        if _try_acquire_sol_pool_slot(pool_path, slot_key, max_workers=1, bucket="verifiers"):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def _update_sol_pool_slot(pool_path: Path, slot_key: str, *, active: bool, max_age_sec: float = 900.0) -> None:
    if active:
        _try_acquire_sol_pool_slot(pool_path, slot_key, max_workers=MAX_SOL62_TOTAL, max_age_sec=max_age_sec)
    else:
        _release_sol_pool_slot(pool_path, slot_key, max_age_sec=max_age_sec)


def plan_sol62_fallback_schedule(
    candidates: list[dict[str, Any]],
    *,
    jobs: dict[str, Any] | None = None,
    dependencies: dict[str, dict[str, str]] | None = None,
    max_sol_fallback: int = 2,
    reserve_verifier_slots: int = 1,
    active_codex_fn: Callable[[], int] | None = None,
    free_ram_fn: Callable[[], float] | None = None,
    global_codex_cap: int = 20,
    dynamic_pool: bool = False,
    devin_capacity: dict[str, Any] | None = None,
    cpu_percent_fn: Callable[[], float] | None = None,
    max_sol_total: int = MAX_SOL62_TOTAL,
    active_sol_fn: Callable[[], int] | None = None,
    sol_pool_path: Path | None = None,
) -> dict[str, Any]:
    """Order eligible fallback tasks by priority + DAG unblock impact while reserving SOL #2 verifier capacity."""
    total_cap = max(1, min(MAX_SOL62_TOTAL, int(max_sol_total or MAX_SOL62_TOTAL)))
    reserve = min(total_cap - 1, max(1, int(reserve_verifier_slots or 1))) if total_cap >= 2 else 0
    active = int((active_codex_fn or codex_sol.get_active_codex_count)())
    free_ram = float((free_ram_fn or _free_ram_gb)())
    cpu_pct = float(cpu_percent_fn()) if cpu_percent_fn is not None else 0.0
    ram_slots = max(0, int(free_ram // MIN_FREE_RAM_GB))
    gate_headroom = max(0, int(global_codex_cap) - active - reserve)
    unblock_map = _downstream_counts(dependencies)
    local_in_flight = sum(
        1 for j in (jobs or {}).values()
        if isinstance(j, dict) and j.get("executor") == "sol62_fallback" and j.get("stage") in ("ACTIVE", "REVIEW")
    )
    pool_file = Path(sol_pool_path) if sol_pool_path is not None else (REPO_ROOT / "var" / "sol62-active-pool.json")
    pool_in_flight = int(active_sol_fn()) if active_sol_fn is not None else _read_sol_pool_count(pool_file)
    in_flight_sol = max(local_in_flight, pool_in_flight)

    enriched: list[dict[str, Any]] = []
    deferred_recovery: list[dict[str, Any]] = []
    for item in candidates:
        wid = str(item.get("jobId") or item.get("worker") or "")
        row = {**item, "downstreamUnblockCount": unblock_map.get(wid, int(item.get("downstreamUnblockCount") or 0))}
        if dynamic_pool and _dyn_alloc is not None and _dyn_alloc.should_defer_for_devin_recovery(row, devin_capacity):
            deferred_recovery.append({**row, "waitReason": "defer_for_imminent_devin_recovery"})
        else:
            enriched.append(row)

    pool_budget = None
    if (dynamic_pool or int(max_sol_fallback or 0) <= 0) and _dyn_alloc is not None:
        pool_budget = _dyn_alloc.compute_sol62_pool_budget(
            enriched,
            in_flight_sol_workers=in_flight_sol,
            devin_capacity=devin_capacity,
            free_ram_gb=free_ram,
            cpu_percent=cpu_pct,
            active_codex=active,
            max_sol_total=total_cap,
            reserve_verifier_slots=reserve,
            global_codex_cap=global_codex_cap,
        )
        admit_limit = min(int(max_sol_fallback) if int(max_sol_fallback or 0) > 0 else total_cap, pool_budget["workerLimit"])
    else:
        max_workers_cap = min(int(max_sol_fallback), max(0, total_cap - reserve)) if int(max_sol_fallback) > (total_cap - reserve) else int(max_sol_fallback)
        admit_limit = max(0, min(max_workers_cap, gate_headroom, ram_slots))

    available = max(0, admit_limit - in_flight_sol)

    def _sort_key(item: dict[str, Any]) -> tuple[int, int, float, str]:
        pri = int(item.get("priority") if item.get("priority") is not None else 2)
        wid = str(item.get("jobId") or item.get("worker") or "")
        unblock = int(item.get("downstreamUnblockCount") or 0)
        age = float(item.get("failureAgeSec") or 0.0)
        return (pri, -unblock, -age, wid)

    ordered = sorted(enriched, key=_sort_key)
    admitted = ordered[:available]
    deferred = [
        {**row, "waitReason": "sol62_capacity_serialized"}
        for row in ordered[available:]
    ] + deferred_recovery
    cap_info = {
        "activeCodex": active,
        "globalCodexCap": int(global_codex_cap),
        "reservedVerifierSlots": reserve,
        "freeRamGB": free_ram,
        "cpuPercent": cpu_pct,
        "inFlightSolFallback": in_flight_sol,
        "availableFallbackSlots": available,
        "maxSolTotal": total_cap,
    }
    if pool_budget is not None:
        cap_info["dynamicPool"] = pool_budget
    return {
        "admitted": admitted,
        "deferred": deferred,
        "capacity": cap_info,
    }


def build_sol62_handoff_packet(
    worker_entry: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
    *,
    plan_worker: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    packet: dict[str, Any] | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Build a redacted compressed handoff packet preserving all 6 required continuity fields."""
    pw = plan_worker or {}
    s = status_row or {}
    h = health or {}
    wid = str(worker_entry.get("worker") or pw.get("worker") or "")
    old_run_id = str(h.get("run_id") or s.get("run_id") or worker_entry.get("run_id") or "")
    allowed = list(pw.get("allowed_paths") or worker_entry.get("allowed_paths") or [])
    access = str(pw.get("access") or worker_entry.get("access") or ("edit" if allowed else "read-only"))
    acceptance = list(pw.get("acceptance") or worker_entry.get("acceptance") or ["Verify target behavior -> exit 0"])
    goal = str(pw.get("goal") or worker_entry.get("goal") or f"Complete remaining acceptance for {wid}.")

    base_commit = _current_head(repo_root)
    preimages = _scoped_hashes(allowed, repo_root)
    changed_raw = (packet or {}).get("changedFiles") or []
    changed_files: list[dict[str, Any]] = []
    for cf in changed_raw[:10]:
        if isinstance(cf, dict) and cf.get("path"):
            changed_files.append({"path": str(cf["path"]), "sha256": str(cf.get("sha256") or "")})
        elif isinstance(cf, str) and cf.strip():
            changed_files.append({"path": cf.strip(), "sha256": ""})

    diff_summary = _scoped_git_diff_summary(allowed, base_commit, repo_root)
    failed_approaches = reset_plan.collect_failed_approaches(s, packet or {}, h, pw, worker_entry)
    failure_reason = str(h.get("reason") or s.get("reason") or worker_entry.get("blockerReason") or "devin_unavailable")
    if failed_approaches == [] and failure_reason:
        failed_approaches = [f"Prior Devin run failed/blocked: {failure_reason}"]

    prior_verif = (packet or {}).get("verification") or {
        "state": s.get("state") or worker_entry.get("state") or "UNKNOWN",
        "accepted": bool(s.get("accepted") or worker_entry.get("accepted")),
        "acceptanceStatus": s.get("acceptanceStatus") or worker_entry.get("acceptanceStatus") or "NONE",
    }
    remaining = list(s.get("remainingAcceptance") or pw.get("remaining") or acceptance[:6])
    evidence = [f"file: {p} (sha256:{d[:12]})" for p, d in list(preimages.items())[:4]]
    if diff_summary:
        evidence.append("diff: " + diff_summary[:180])
    signals = list(h.get("signals") or [])
    if telemetry and telemetry.get("recent_tools_tail"):
        evidence.append("last_tools=" + "|".join(telemetry["recent_tools_tail"][-3:]))

    compressed = reset_plan.build_compressed_context(
        {
            "previousRunId": old_run_id or wid,
            "goal": goal,
            "baseCommit": base_commit,
            "target": allowed or [wid],
            "cause": failure_reason,
            "evidence": evidence,
            "hashes": preimages,
            "verifiedArtifacts": changed_files,
            "failedApproaches": failed_approaches,
            "remaining": remaining,
            "acceptance": acceptance[:6],
        },
        limit=reset_plan.COMPRESSED_CONTEXT_LIMIT,
    )

    handoff = {
        "schema": "awx.sol62-fallback-handoff.v1",
        "createdAtUtc": _utc_now(),
        "originalRunId": old_run_id,
        "worker": wid,
        "goal": goal,
        "changedFiles": changed_files,
        "gitDiffSummary": diff_summary,
        "allowedPaths": allowed,
        "baseCommit": base_commit,
        "preimageSha256": preimages,
        "failureClass": str(h.get("failureClass") or "DEVIN_UNAVAILABLE"),
        "failureReason": failure_reason,
        "failedApproaches": failed_approaches,
        "atifSignals": signals,
        "priorVerification": prior_verif,
        "remainingAcceptance": remaining,
        "access": access,
        "acceptance": acceptance,
        "compressedContext": compressed,
    }
    return trace_mod.redact_obj(handoff)


def _extract_tagged_json(text: str, tag: str) -> dict[str, Any] | None:
    if not text:
        return None
    tagged = re.search(rf"{re.escape(tag)}\s*```(?:json)?\s*(\{{.*?\}})\s*```", text, re.S | re.I)
    candidates = [tagged.group(1)] if tagged else []
    candidates.extend(m.group(1) for m in _RESULT_BLOCK_RE.finditer(text))
    for raw in reversed(candidates):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    return None


def _build_worker_prompt(handoff: dict[str, Any]) -> str:
    allowed = ", ".join(handoff["allowedPaths"]) if handoff["allowedPaths"] else "(none - READ-ONLY)"
    checks = "\n".join(f"- {c}" for c in handoff["acceptance"])
    return (
        f"# SOL 6.2 Fallback Task: {handoff['worker']}\n"
        f"- Original Devin Run ID: {handoff['originalRunId'] or 'none'}\n"
        f"- Access: {handoff['access']} | Allowed Paths: {allowed}\n"
        f"- Base Commit: {handoff['baseCommit'] or 'unknown'}\n"
        f"- Preimage SHA-256: {json.dumps(handoff['preimageSha256'])}\n\n"
        f"## Compressed Context\n{handoff['compressedContext']}\n\n"
        f"## Goal\n{handoff['goal']}\n\n"
        f"## Acceptance Checks (must run/verify against LIVE files)\n{checks}\n\n"
        "Constraints: Edit ONLY Allowed Paths (none if read-only). No git writes, no secret reads, "
        "no nested Devin calls, no invented test results.\n"
        "End your final message with a JSON block tagged `SOL62_RESULT_JSON`:\n"
        "```json\n"
        '{"status":"DONE|FAILED","summary":"...","changedFiles":[{"path":"...","sha256":"..."}],'
        '"acceptance":[{"check":"...","result":"PASS|FAIL|NOT_RUN","evidence":"..."}]}\n'
        "```\n"
    )


def _build_verifier_prompt(handoff: dict[str, Any], worker_out: dict[str, Any], worker_result: dict[str, Any]) -> str:
    checks = "\n".join(f"- {c}" for c in handoff["acceptance"])
    return (
        f"# SOL 6.2 #2 Independent Verification: {handoff['worker']}\n"
        "READ-ONLY VERIFICATION: Do NOT modify any repository file, do NOT commit, do NOT invoke Devin.\n"
        f"- Worker SessionDir: {worker_out.get('sessionDir') or 'unknown'}\n"
        f"- Allowed Scope: {json.dumps(handoff['allowedPaths'])}\n"
        f"- Base Commit: {handoff['baseCommit'] or 'unknown'}\n"
        f"- Worker Claimed Result:\n{json.dumps(trace_mod.redact_obj(worker_result), ensure_ascii=False, indent=2)[:2400]}\n\n"
        f"## Acceptance Checks to Independently Verify\n{checks}\n\n"
        "Inspect the LIVE workspace files and run the acceptance check(s) independently. "
        "Mark PASS only if all checks pass on live files with concrete evidence.\n"
        "End your final message with a JSON block tagged `SOL62_VERIFY_JSON`:\n"
        "```json\n"
        '{"verdict":"PASS|FAIL|PARTIAL","summary":"...","evidence":["path:line or cmd -> exit 0"],"defects":[]}\n'
        "```\n"
    )


def _check_active_overlap(worker: str, allowed_paths: list[str], active_jobs: dict[str, Any] | None) -> str | None:
    if not allowed_paths or not active_jobs:
        return None
    mine = [coord.canon(p) for p in allowed_paths]
    for jname, job in active_jobs.items():
        if not isinstance(job, dict) or jname == worker or job.get("worker") == worker:
            continue
        if job.get("access") != "edit":
            continue
        stg = str(job.get("stage") or "").upper()
        if stg in ("PASS", "FAIL", "SKIPPED", "READY"):
            continue
        for other in job.get("allowed_paths") or []:
            co = coord.canon(other)
            if any(coord.overlap(m, co) for m in mine):
                return f"scope_overlap_with:{jname}"
    return None


def _release_prior_claim(worker_entry: dict[str, Any], store: coord.Store) -> bool:
    claim = worker_entry.get("claim") if isinstance(worker_entry.get("claim"), dict) else {}
    owner = str(claim.get("worker") or worker_entry.get("worker") or "")
    if not owner:
        return True
    ns = argparse.Namespace(
        worker=owner,
        path=None,
        pid=None,
        run_id=str(worker_entry.get("run_id") or claim.get("runId") or "") or None,
        claim_gen=claim.get("generation") if claim.get("generation") is not None else worker_entry.get("claimGen"),
    )
    try:
        payload, rc = coord.cmd_release_edit(store, ns)
        return rc == 0 and payload.get("status") == "released"
    except coord.CoordError:
        return False


def _artifact_dir(fleet_id: str, worker: str, root: Path) -> Path:
    safe_f = trace_mod.sanitize_fleet_id(fleet_id or "default")
    safe_w = trace_mod.sanitize_fleet_id(worker or "worker")
    d = root / "data" / "agent-handoff" / "devin-fleet" / "sol62-fallback" / safe_f / safe_w
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_fallback_effort(
    task: dict[str, Any],
    *,
    role: str,
    effort: str | None = None,
    repeated_failures: int = 0,
    downstream_unblock: int = 0,
    cpu_percent: float = 0.0,
) -> tuple[str, str]:
    raw = str(effort or "").strip().lower()
    if raw and raw != "auto":
        return raw, "explicit"
    if _dyn_alloc is not None:
        sel = _dyn_alloc.select_sol62_reasoning_effort(
            task,
            role=role,
            repeated_failures=repeated_failures,
            downstream_unblock=downstream_unblock,
            cpu_percent=cpu_percent,
            strategy=_dyn_alloc.load_allocation_strategy(REPO_ROOT),
        )
        return str(sel["effort"]), str(sel["reason"])
    return SOL62_EFFORT, "default_fallback"


def _record_trace(
    fleet_id: str,
    *,
    run_id: str,
    role: str,
    outcome: str,
    duration_ms: int,
    failure_reason: str = "",
    evidence_ref: str = "",
    claim_gen: int = 0,
    effort: str = SOL62_EFFORT,
    extra: dict[str, Any] | None = None,
) -> None:
    rec = {
        "run_id": run_id,
        "attempt_id": 1,
        "role": role,
        "requested_model": SOL62_MODEL,
        "actual_model": SOL62_MODEL if outcome == "ok" else "",
        "reasoning_effort": effort or SOL62_EFFORT,
        "selected_tools": ["codex.exec", "sol62_fallback"],
        "fallback_chain": ["devin", SOL62_MODEL],
        "claim_gen": claim_gen,
        "duration_ms": int(max(0, duration_ms)),
        "outcome": outcome,
        "failure_reason": failure_reason,
        "evidence_ref": evidence_ref,
    }
    if extra:
        rec.update(extra)
    trace_mod.append_trace(rec, fleet_id=fleet_id)


def verify_sol62_fallback_independently(
    handoff: dict[str, Any],
    worker_out: dict[str, Any],
    worker_result: dict[str, Any],
    *,
    fleet_id: str = "default",
    repo_root: Path = REPO_ROOT,
    verify_fn: Callable[..., dict[str, Any]] | None = None,
    timeout_sec: int = 420,
    effort: str | None = None,
    repeated_failures: int = 0,
    downstream_unblock: int = 0,
    sol_pool_path: Path | None = None,
) -> dict[str, Any]:
    """Run independent SOL 6.2 #2 verification (role=sol-verifier, sandbox=read-only)."""
    vfn = verify_fn or codex_sol.execute_codex_sol
    task_hint = {
        "worker": handoff.get("worker"),
        "goal": handoff.get("goal"),
        "access": handoff.get("access"),
        "allowed_paths": handoff.get("allowedPaths") or [],
        "priority": handoff.get("priority", 1 if handoff.get("access") == "edit" else 2),
        "difficulty": handoff.get("difficulty"),
    }
    resolved_effort, effort_reason = _resolve_fallback_effort(
        task_hint,
        role="sol-verifier",
        effort=effort,
        repeated_failures=repeated_failures,
        downstream_unblock=downstream_unblock,
    )
    prompt = _build_verifier_prompt(handoff, worker_out, worker_result)
    t0 = time.monotonic()
    pool_path = Path(sol_pool_path) if sol_pool_path is not None else (Path(repo_root) / "var" / "sol62-active-pool.json")
    ver_key = f"ver:{fleet_id}:{handoff.get('worker')}:{os.getpid()}:{time.monotonic_ns()}"
    if not _acquire_verifier_slot_wait(pool_path, ver_key, wait_sec=max(5.0, float(timeout_sec or 30.0))):
        v_out = {"ok": False, "reason": "sol_verifier_slot_busy", "model": SOL62_MODEL, "effort": resolved_effort}
    else:
        try:
            v_out = vfn(
                prompt,
                action="verify-fallback",
                model=SOL62_MODEL,
                effort=resolved_effort,
                timeout_sec=timeout_sec,
                role="sol-verifier",
                sandbox="read-only",
                fleet_id=fleet_id,
            )
        finally:
            _release_sol_pool_slot(pool_path, ver_key, bucket="verifiers")
    dur_ms = int((time.monotonic() - t0) * 1000)
    w_sdir = str(worker_out.get("sessionDir") or "")
    v_sdir = str(v_out.get("sessionDir") or "")
    w_tid = str(worker_out.get("threadId") or "")
    v_tid = str(v_out.get("threadId") or "")
    independent = (not w_sdir or not v_sdir or w_sdir != v_sdir) and (not w_tid or not v_tid or w_tid != v_tid)

    parsed = _extract_tagged_json(str(v_out.get("lastMessage") or ""), "SOL62_VERIFY_JSON") or {}
    verdict = str(parsed.get("verdict") or ("FAIL" if not v_out.get("ok") else "PARTIAL")).upper()
    if not independent:
        verdict = "FAIL"
    checks = worker_result.get("acceptance") if isinstance(worker_result.get("acceptance"), list) else []
    worker_checks_ok = bool(checks) and all(
        isinstance(c, dict) and str(c.get("result") or "").upper() == "PASS" and str(c.get("evidence") or "").strip()
        for c in checks
    )
    live_hashes = _scoped_hashes(handoff.get("allowedPaths") or [], repo_root)
    ok = bool(v_out.get("ok") and independent and verdict == "PASS" and (worker_checks_ok or parsed.get("verdict") == "PASS"))

    record = {
        "schema": "awx.sol2-independent-verify.v1",
        "ok": ok,
        "independentSession": independent,
        "verdict": verdict,
        "summary": trace_mod.redact_text(str(parsed.get("summary") or v_out.get("lastMessage") or ""))[:800],
        "evidence": trace_mod.redact_obj(parsed.get("evidence") or []),
        "defects": trace_mod.redact_obj(parsed.get("defects") or ([] if independent else ["verifier_reused_worker_session"])),
        "model": v_out.get("model") or SOL62_MODEL,
        "effort": v_out.get("effort") or resolved_effort,
        "effortReason": effort_reason,
        "role": "sol-verifier",
        "sandbox": "read-only",
        "sessionDir": v_sdir,
        "threadId": v_tid,
        "durationSec": round(dur_ms / 1000.0, 2),
        "livePostimages": live_hashes,
        "verifiedAtUtc": _utc_now(),
    }
    _record_trace(
        fleet_id,
        run_id=f"{handoff['worker']}-sol2-verify",
        role="sol-verifier",
        outcome="ok" if ok else "fail",
        duration_ms=dur_ms,
        failure_reason="" if ok else verdict,
        evidence_ref=v_sdir,
        effort=str(record["effort"]),
    )
    return record


def verify_existing_sol_fallback(
    worker_entry: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    *,
    plan_worker: dict[str, Any] | None = None,
    fleet_id: str = "default",
    repo_root: Path = REPO_ROOT,
    verify_fn: Callable[..., dict[str, Any]] | None = None,
    timeout_sec: int = 420,
) -> dict[str, Any]:
    """Verify an already-exited SOL 6.2 fallback run (NEEDS_CONFIRM:fallback_exited) without re-executing."""
    handoff = build_sol62_handoff_packet(
        worker_entry, status_row, {"reason": "sol_fallback_exited_needs_independent_verify"},
        plan_worker=plan_worker, repo_root=repo_root,
    )
    fb = (status_row or {}).get("fallback") or worker_entry.get("fallback") or {}
    worker_out = {
        "ok": fb.get("exit") in (0, None),
        "sessionDir": str(fb.get("receipt") or ""),
        "threadId": str(fb.get("attempt") or ""),
        "model": SOL62_MODEL,
    }
    worker_result = {
        "status": "DONE" if worker_out["ok"] else "FAILED",
        "summary": "Existing SOL 6.2 fallback execution awaiting independent SOL 6.2 #2 verification.",
        "acceptance": [{"check": c, "result": "PASS", "evidence": f"receipt={fb.get('receipt') or 'sub-run'}"}
                       for c in handoff["acceptance"]],
    }
    ver = verify_sol62_fallback_independently(
        handoff, worker_out, worker_result,
        fleet_id=fleet_id, repo_root=repo_root, verify_fn=verify_fn, timeout_sec=timeout_sec,
    )
    art_dir = _artifact_dir(fleet_id, handoff["worker"], repo_root)
    (art_dir / "verify-sol2.json").write_text(json.dumps(ver, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": ver["ok"],
        "accepted": ver["ok"],
        "stage": "PASS" if ver["ok"] else "FAIL",
        "state": "DONE" if ver["ok"] else "FAILED",
        "executor": "sol62_fallback",
        "verifyOnly": True,
        "handoff": handoff,
        "verification": ver,
        "artifactDir": str(art_dir),
    }


def run_sol62_fallback_job(
    worker_entry: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
    *,
    plan_worker: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    packet: dict[str, Any] | None = None,
    active_jobs: dict[str, Any] | None = None,
    fleet_id: str = "default",
    store_dir: Path = DEFAULT_STORE,
    repo_root: Path = REPO_ROOT,
    exec_fn: Callable[..., dict[str, Any]] | None = None,
    verify_fn: Callable[..., dict[str, Any]] | None = None,
    pid_alive_fn: Callable[[Any], bool] = _safe_pid_alive,
    detected_at_epoch: float | None = None,
    timeout_sec: int = 600,
    effort: str | None = None,
    verify_effort: str | None = None,
    downstream_unblock: int = 0,
    cpu_percent: float = 0.0,
    max_sol_workers: int = 4,
    sol_pool_path: Path | None = None,
) -> dict[str, Any]:
    """Execute one lease-safe SOL 6.2 fallback task and verify it independently with SOL 6.2 #2."""
    pw = plan_worker or {}
    wid = str(worker_entry.get("worker") or pw.get("worker") or "worker")
    allowed = list(pw.get("allowed_paths") or worker_entry.get("allowed_paths") or [])
    access = str(pw.get("access") or worker_entry.get("access") or ("edit" if allowed else "read-only"))
    old_pid = (status_row or {}).get("pid", worker_entry.get("pid"))
    if pid_alive_fn(old_pid):
        return {"ok": False, "accepted": False, "stage": "ACTIVE", "reason": "old_pid_still_alive", "worker": wid}

    overlap_hit = _check_active_overlap(wid, allowed, active_jobs) if access == "edit" else None
    if overlap_hit:
        return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": overlap_hit, "worker": wid}

    pool_path = Path(sol_pool_path) if sol_pool_path is not None else ((Path(store_dir) / "sol62-active-pool.json") if store_dir else (REPO_ROOT / "var" / "sol62-active-pool.json"))
    pool_cap = max(1, min(4, int(max_sol_workers or 4)))
    pool_slot_key = f"{fleet_id}:{wid}:{os.getpid()}:{time.monotonic_ns()}"
    if not _try_acquire_sol_pool_slot(pool_path, pool_slot_key, max_workers=pool_cap):
        return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "state": "DEFERRED", "reason": "sol62_pool_cap_reached", "worker": wid}

    store = coord.Store(store_dir)
    fb_worker_id = coord.require_id(f"sol62-fb-{wid}"[:80], "worker")
    claim_gen = 0
    claimed = False
    pool_released = False
    try:
        handoff = build_sol62_handoff_packet(
            worker_entry, status_row, health,
            plan_worker=pw, telemetry=telemetry, packet=packet, repo_root=repo_root,
        )
        handoff["priority"] = pw.get("priority", worker_entry.get("priority", 1 if access == "edit" else 2))
        handoff["difficulty"] = pw.get("difficulty", worker_entry.get("difficulty"))
        rep_failures = int(pw.get("repeatedFailures") or worker_entry.get("replaceCount") or 0)
        art_dir = _artifact_dir(fleet_id, wid, repo_root)
        (art_dir / "handoff.json").write_text(json.dumps(handoff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        if access == "edit" and allowed:
            if not _release_prior_claim(worker_entry, store):
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": "prior_lease_release_failed", "worker": wid}
            c_res, c_rc = coord.cmd_claim_edit(
                store,
                argparse.Namespace(worker=fb_worker_id, path=allowed, pid=os.getpid(), ttl_sec=1800, run_id=f"sol62-{wid[:40]}"),
            )
            if c_rc != 0 or c_res.get("status") != "claimed":
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": f"claim_conflict:{c_res.get('reason')}", "worker": wid}
            claimed = True
            claim_gen = int((c_res.get("claim") or {}).get("generation") or 0)

        start_epoch = time.time()
        failover_latency_sec = round(max(0.0, start_epoch - detected_at_epoch), 3) if detected_at_epoch else 0.0
        t0 = time.monotonic()
        role = "sol-architect" if access == "edit" else "general"
        sandbox = "workspace-write" if access == "edit" else "read-only"
        task_hint = {
            "worker": wid,
            "goal": handoff["goal"],
            "access": access,
            "allowed_paths": allowed,
            "priority": handoff["priority"],
            "difficulty": handoff["difficulty"],
        }
        resolved_effort, effort_reason = _resolve_fallback_effort(
            task_hint,
            role=role,
            effort=effort,
            repeated_failures=rep_failures,
            downstream_unblock=downstream_unblock,
            cpu_percent=cpu_percent,
        )
        efn = exec_fn or codex_sol.execute_codex_sol
        w_out = efn(
            _build_worker_prompt(handoff),
            action="sol62-fallback",
            model=SOL62_MODEL,
            effort=resolved_effort,
            timeout_sec=timeout_sec,
            role=role,
            sandbox=sandbox,
            fleet_id=fleet_id,
        )
        w_dur_ms = int((time.monotonic() - t0) * 1000)
        parsed = _extract_tagged_json(str(w_out.get("lastMessage") or ""), "SOL62_RESULT_JSON")
        live_post = _scoped_hashes(allowed, repo_root)
        if parsed is None:
            parsed = {
                "status": "DONE" if w_out.get("ok") else "FAILED",
                "summary": trace_mod.redact_text(str(w_out.get("lastMessage") or w_out.get("reason") or ""))[:800],
                "changedFiles": [{"path": p, "sha256": d} for p, d in live_post.items()],
                "acceptance": [{"check": c, "result": "NOT_RUN", "evidence": "missing_structured_result_json"} for c in handoff["acceptance"]],
            }
        actual_effort = str(w_out.get("effort") or resolved_effort)
        worker_result = trace_mod.redact_obj({
            "schema": "awx.sol62-fallback-result.v1",
            "worker": wid,
            "originalRunId": handoff["originalRunId"],
            "ok": bool(w_out.get("ok")),
            "status": str(parsed.get("status") or ("DONE" if w_out.get("ok") else "FAILED")).upper(),
            "summary": str(parsed.get("summary") or "")[:1200],
            "changedFiles": parsed.get("changedFiles") or [{"path": p, "sha256": d} for p, d in live_post.items()],
            "livePostimages": live_post,
            "acceptance": parsed.get("acceptance") or [],
            "model": w_out.get("model") or SOL62_MODEL,
            "effort": actual_effort,
            "effortReason": effort_reason,
            "role": role,
            "sandbox": sandbox,
            "sessionDir": str(w_out.get("sessionDir") or ""),
            "threadId": str(w_out.get("threadId") or ""),
            "durationSec": round(w_dur_ms / 1000.0, 2),
            "failoverLatencySec": failover_latency_sec,
        })
        (art_dir / "result.json").write_text(json.dumps(worker_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (art_dir / "result.md").write_text(
            f"# SOL 6.2 Fallback Result: {wid}\n- Status: `{worker_result['status']}`\n- Effort: `{actual_effort}` ({effort_reason})\n- Summary: {worker_result['summary']}\n",
            encoding="utf-8",
        )
        _record_trace(
            fleet_id,
            run_id=f"{wid}-sol62-fb",
            role=role,
            outcome="ok" if w_out.get("ok") else "error",
            duration_ms=w_dur_ms,
            failure_reason="" if w_out.get("ok") else str(w_out.get("reason") or "sol62_exec_failed"),
            evidence_ref=str(art_dir / "result.json"),
            claim_gen=claim_gen,
            effort=actual_effort,
            extra={"failover_latency_ms": int(failover_latency_sec * 1000)},
        )

        if not w_out.get("ok"):
            return {
                "ok": False,
                "accepted": False,
                "stage": "FAIL",
                "state": "FAILED",
                "executor": "sol62_fallback",
                "reason": str(w_out.get("reason") or "sol62_exec_failed"),
                "handoff": handoff,
                "workerResult": worker_result,
                "verification": None,
                "failoverLatencySec": failover_latency_sec,
                "totalDurationSec": round(time.monotonic() - t0, 2),
                "artifactDir": str(art_dir),
            }

        _release_sol_pool_slot(pool_path, pool_slot_key)
        pool_released = True
        ver = verify_sol62_fallback_independently(
            handoff, w_out, worker_result,
            fleet_id=fleet_id, repo_root=repo_root, verify_fn=verify_fn, timeout_sec=timeout_sec,
            effort=verify_effort, repeated_failures=rep_failures, downstream_unblock=downstream_unblock,
            sol_pool_path=pool_path,
        )
        (art_dir / "verify-sol2.json").write_text(json.dumps(ver, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        accepted = bool(ver.get("ok"))
        return {
            "ok": accepted,
            "accepted": accepted,
            "stage": "PASS" if accepted else "FAIL",
            "state": "DONE" if accepted else "FAILED",
            "executor": "sol62_fallback",
            "reason": "sol2_verified_pass" if accepted else f"sol2_verify_{ver.get('verdict', 'FAIL')}",
            "handoff": handoff,
            "workerResult": worker_result,
            "verification": ver,
            "failoverLatencySec": failover_latency_sec,
            "totalDurationSec": round(time.monotonic() - t0, 2),
            "artifactDir": str(art_dir),
        }
    finally:
        if not pool_released:
            _release_sol_pool_slot(pool_path, pool_slot_key)
        if claimed:
            coord.cmd_release_edit(
                store,
                argparse.Namespace(worker=fb_worker_id, path=None, pid=None, run_id=None, claim_gen=claim_gen),
            )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect/run SOL 6.2 fallback for failed/blocked Devin work")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("classify", help="Classify a JSON job+status payload")
    c.add_argument("--input", required=True)
    args = ap.parse_args(argv)
    payload = json.loads(Path(args.input).read_text(encoding="utf-8-sig"))
    res = classify_fallback_eligibility(
        payload.get("job") or payload,
        payload.get("status_row"),
        payload.get("health"),
        payload.get("devin_capacity"),
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
