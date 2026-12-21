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
import threading
import time
from typing import Any, Callable
from uuid import uuid4

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import agy_codex_sol as codex_sol  # noqa: E402
import central_exec_coordinator as coord  # noqa: E402
import devin_context_reset_plan as reset_plan  # noqa: E402
import fleet_acceptance as coverage
import fleet_exec_trace as trace_mod  # noqa: E402

try:
    import devin_sol_evidence_packet as pkt  # noqa: E402
except ImportError:
    pkt = None

try:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from scripts.orch.dyn import adaptive_allocator as _dyn_alloc  # noqa: E402
    from scripts.orch.dyn import continuity_handoff as _cont_handoff  # noqa: E402
    from scripts.orch.dyn import resilience_governor as _gov  # noqa: E402
except ImportError:
    _dyn_alloc = None
    _cont_handoff = None
    _gov = None

DEFAULT_STORE = REPO_ROOT / "var" / "central-coord"
FALLBACK_ARTIFACTS_ROOT = REPO_ROOT / "data" / "agent-handoff" / "devin-fleet" / "sol62-fallback"
SOL62_MODEL = "gpt-6.2-sol"
SOL62_EFFORT = "high"
MAX_SOL62_TOTAL = 5
MIN_FREE_RAM_GB = 4.0
_LOCAL_VERIFIER_QUEUE = threading.Lock()
_CandidateSnapshot = tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None, str | None]

_PROVIDER_LIMIT_RE = re.compile(
    r"(?:\b(?:401|403|429)\b|rate[_-]?limit(?:ed|_no_replay)?|usage[_-]?limit|"
    r"auth[_-]?(?:failed|no[_-]retry|hold)|account_cooldown_wait|model_cooldown_wait|"
    r"free_recovery_wait|provider_http_(?:401|403|429)|stop_no_retry)",
    re.I,
)
_DISPATCH_FAIL_RE = re.compile(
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
    r"(?:native_start_unobserved|native_dedupe_unconfirmed|awaiting_late_publication|"
    r"registration_id_unconfirmed|registration_lookup_unavailable|unknown_run_id|"
    r"dispatch_in_progress|receipt_unreadable|invoke_timeout|registration_receipt_missing|"
    r"continuity_handoff_unavailable|handoff_source_snapshot_changed|sol62_delivery_unreconciled|"
    r"sol62_lease_not_released)",
    re.I,
)
_RESULT_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
_ABS_WIN_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:file:///+[A-Za-z]:[\\/]|[A-Za-z]:(?:\\|/(?!/)))[^\s\"'`<>|)\],;]+|\\\\[^\s\"'`<>|)\],;]+"
)
_ABS_POSIX_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.:/\-])/(?:[A-Za-z0-9._-]+(?:/[^\s\"'`<>|)\],;]*)+|(?:home|Users|tmp|var|etc|opt|usr|root|private|Volumes|mnt|srv|proc|sys|dev)\b)"
)
_SAFE_SESSION_REF_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_WORKER_FINDINGS_EXCERPT_LIMIT = 1800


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
    for rel in paths:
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


def _devin_handoff_blocker(job: dict[str, Any], status: dict[str, Any]) -> str | None:
    if (job.get("bindHold") or status.get("bindHold")
            or str(job.get("stage") or "").upper() in {"BIND_HOLD", "BINDING_HOLD", "SUBMITTING", "UNOBSERVED"}):
        return "reconcile_devin_registration_before_fallback"
    if job.get("requireNativeDevin") is True:
        return "native_devin_acceptance_required"
    if (str(status.get("state") or job.get("state") or "").upper()
            in {"DELIVERY_UNKNOWN", "DISPATCHING", "UNKNOWN", "PENDING", "QUEUED"}
            or job.get("registrationAttempt") in {"invoke_timeout", "receipt_unreadable"} and not job.get("run_id")):
        return "reconcile_live_or_delivery_before_fallback"
    if "campaign_ownership_conflict" in (job.get("blockerReason"), job.get("reason"), status.get("reason")):
        return "campaign_ownership_conflict"
    run_id = job.get("run_id")
    if not run_id and status.get("run_id"):
        return "reconcile_exact_devin_run_before_fallback"
    review = job.get("nativeRateLimitReview")
    if (run_id and isinstance(review, dict) and review.get("sourceRunId") == run_id
            and review.get("state") in {"NATIVE_WAIT", "NATIVE_ACTIVE", "NATIVE_REVIEW_READY",
                                         "NATIVE_REVIEW_HOLD", "NATIVE_BINDING_HOLD", "NATIVE_TIMEOUT_HOLD"}):
        return "reconcile_native_review_before_fallback"
    if run_id and (
        status.get("run_id") != run_id
        or status.get("terminal") is not True
        or status.get("awaitingLatePublication") is True
        or str(status.get("state") or "").upper() not in {
            "DONE", "NEEDS_CONFIRM", "FAILED", "BLOCKED", "STOPPED", "EXITED_UNVERIFIED",
        }
    ):
        return "reconcile_exact_devin_run_before_fallback"
    return None


def _confirmed_devin_cap(cap: dict[str, Any]) -> int | None:
    # An unreadable or unsupported dispatcher snapshot reports numeric zero too.
    if cap.get("stateUnconfirmed") or cap.get("reason") in {"state_unconfirmed", "snapshot_unavailable", "unsupported_snapshot"}:
        return None
    count = cap.get("effectiveModelCap")
    return count if type(count) is int and count >= 0 else None


def classify_fallback_eligibility(
    job: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
    devin_capacity: dict[str, Any] | None = None,
    *,
    prefer_devin_compaction: bool = False,
    native_admission_hold: str | None = None,
) -> dict[str, Any]:
    """Classify failure/hold state cleanly and decide whether SOL 6.2 fallback applies."""
    s = status_row if isinstance(status_row, dict) else {}
    h = health if isinstance(health, dict) else {}
    cap = devin_capacity if isinstance(devin_capacity, dict) else {}
    confirmed_cap = _confirmed_devin_cap(cap)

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
    pid_alive = h.get("pidAlive")
    if pid_alive is None and (s.get("pid") or job.get("pid")):
        pid_alive = _safe_pid_alive(s.get("pid") or job.get("pid"))

    def _with_diag(res: dict[str, Any]) -> dict[str, Any]:
        if _gov is not None:
            merged_row = {**job, **s}
            if h.get("reason") and not merged_row.get("reason"):
                merged_row["reason"] = h.get("reason")
            diag = _gov.classify_failure(merged_row, pid_alive=pid_alive, devin_capacity=cap if confirmed_cap is not None else None)
            res["detailedFailureClass"] = diag["failureClass"]
            if diag.get("retryAfterSec") is not None:
                res["retryAfterSec"] = diag["retryAfterSec"]
            if diag.get("resetAtUtc"):
                res["resetAtUtc"] = diag["resetAtUtc"]
        return res

    handoff_blocker = _devin_handoff_blocker(job, s)
    if handoff_blocker == "reconcile_devin_registration_before_fallback":
        return _with_diag({"eligible": False, "decision": "AMBIGUOUS_HOLD", "failureClass": "AMBIGUOUS_IN_FLIGHT",
                           "retryDevin": False, "reason": "reconcile_devin_registration_before_fallback"})
    if (stage == "PASS" or (state == "DONE" and s.get("accepted") is True)) and coverage.missing(job):
        stop = bool(_PROVIDER_LIMIT_RE.search(combined) or str(s.get("httpStatus") or s.get("statusCode")) in {"401", "403", "429"})
        verify = not stop and coverage.native_review(job, s)
        return _with_diag({"eligible": verify, "decision": "VERIFY_ONLY_SOL2" if verify else "AMBIGUOUS_HOLD",
                           "failureClass": "ACCEPTANCE_CHECKLIST_MISMATCH", "retryDevin": False,
                           "reason": "unregistered_acceptance"})
    if stage in ("PASS", "SKIPPED") or (state == "DONE" and (s.get("accepted") is True or job.get("accepted") is True)):
        return _with_diag({"eligible": False, "decision": "ALREADY_DONE", "failureClass": "NONE", "retryDevin": False, "reason": "already_accepted"})

    if job.get("executor") == "sol62_fallback" and stage in ("ACTIVE", "REVIEW", "SOL_DELIVERY_HOLD"):
        return _with_diag({"eligible": False, "decision": "KEEP_SOL62_IN_FLIGHT", "failureClass": "NONE", "retryDevin": False, "reason": "sol62_in_flight"})

    if handoff_blocker:
        return _with_diag({"eligible": False, "decision": "AMBIGUOUS_HOLD", "failureClass": "AMBIGUOUS_IN_FLIGHT", "retryDevin": False, "reason": handoff_blocker})

    if job.get("executor") == "sol62_fallback" and (
        _PROVIDER_LIMIT_RE.search(job_reason)
        or _PROVIDER_LIMIT_RE.search(str(sol_fb.get("reason") or ""))
        or (not s_reason and _PROVIDER_LIMIT_RE.search(combined))
    ):
        return _with_diag({
            "eligible": False,
            "decision": "STOP_NO_RETRY",
            "failureClass": "SOL_PROVIDER_LIMIT",
            "retryDevin": False,
            "reason": job_reason or reason or "sol_provider_limit_no_retry",
        })

    if state == "NEEDS_CONFIRM" and reason == "fallback_exited" and fb_prov == "sol" and fb.get("exit") in (0, None):
        return _with_diag({
            "eligible": True,
            "decision": "VERIFY_ONLY_SOL2",
            "failureClass": "SOL_FALLBACK_UNVERIFIED",
            "retryDevin": False,
            "reason": "sol_fallback_exited_needs_independent_verify",
        })

    if state == "NEEDS_CONFIRM" and reason == "fallback_exited" and fb_prov not in ("", "sol") and pid_alive is not True and s.get("accepted") is not True:
        return _with_diag({
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "DISPATCH_OR_ASSIGNMENT_FAIL",
            "retryDevin": False,
            "reason": f"non_sol_fallback_exited:{fb_prov}",
        })

    rate_limit_stub = (
        stage == "ACCESS_HOLD"
        and bool(_PROVIDER_LIMIT_RE.search(combined))
        and s.get("accepted") is not True
        and s.get("nativeStarted") is not True
    )
    if state in ("DONE", "NEEDS_CONFIRM") and s.get("returned") is True and not rate_limit_stub:
        return _with_diag({"eligible": False, "decision": "AMBIGUOUS_HOLD", "failureClass": "AMBIGUOUS_IN_FLIGHT",
                           "retryDevin": False, "reason": "review_returned_devin_result_first"})
    started = bool(s.get("started") if "started" in s else job.get("started"))
    healthy_running = (
        state == "RUNNING"
        and (pid_alive is True or (pid_alive is None and started))
        and not _ABNORMAL_TERMINAL_RE.search(combined)
        and not _PROVIDER_LIMIT_RE.search(combined)
    )

    if (
        state in ("DELIVERY_UNKNOWN", "DISPATCHING", "UNKNOWN", "PENDING", "QUEUED")
        or stage in ("SUBMITTING", "UNOBSERVED")
        or _AMBIGUOUS_REASON_RE.search(combined)
        or healthy_running
        or pid_alive is True
    ):
        return _with_diag({
            "eligible": False,
            "decision": "AMBIGUOUS_HOLD",
            "failureClass": "AMBIGUOUS_IN_FLIGHT",
            "retryDevin": False,
            "reason": "reconcile_live_or_delivery_before_fallback",
        })

    if native_admission_hold == "fair_share_wait" or cap.get("reason") == "fair_share_wait":
        return _with_diag({"eligible": False, "decision": "WAIT_IN_FLIGHT", "failureClass": "NONE",
                           "retryDevin": False, "reason": "fair_share_wait"})
    if confirmed_cap is None and (cap or stage in {"READY", "CLAIM_WAIT"}):
        return _with_diag({"eligible": False, "decision": "AMBIGUOUS_HOLD", "failureClass": "AMBIGUOUS_IN_FLIGHT",
                           "retryDevin": False, "reason": "state_unconfirmed"})

    if (
        prefer_devin_compaction
        and action == "COMPACT_AND_RESPAWN"
        and int(job.get("replaceCount") or 0) == 0
        and (confirmed_cap or 0) > 0
        and not _PROVIDER_LIMIT_RE.search(combined)
    ):
        return _with_diag({
            "eligible": False,
            "decision": "COMPACT_TO_FRESH_DEVIN",
            "failureClass": "CONTEXT_POLLUTION",
            "retryDevin": True,
            "reason": "compact_and_respawn_fresh_devin",
        })

    if (
        stage == "ACCESS_HOLD"
        or action == "STOP_NO_RETRY"
        or _PROVIDER_LIMIT_RE.search(combined)
        or str(cap.get("reason") or "") in ("account_cooldown_wait", "model_cooldown_wait", "free_recovery_wait", "auth_hold")
        or (confirmed_cap == 0 and stage in ("READY", "ACCESS_HOLD", "CLAIM_WAIT", "NO_RESULT"))
    ):
        return _with_diag({
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "PROVIDER_LIMIT_OR_COOLDOWN",
            "retryDevin": False,
            "reason": (reason if reason != "fair_share_wait" else "") or str(cap.get("reason") or "provider_limit"),
        })

    if (
        stage == "REGISTRATION_HOLD"
        or _DISPATCH_FAIL_RE.search(combined)
    ):
        return _with_diag({
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "DISPATCH_OR_ASSIGNMENT_FAIL",
            "retryDevin": False,
            "reason": reason or "dispatch_or_registration_failed",
        })

    if (
        stage in ("NO_RESULT", "FAIL")
        or state in ("FAILED", "EXITED_UNVERIFIED", "BLOCKED", "STOPPED")
        or action in ("ESCALATE_SOL", "COMPACT_AND_RESPAWN", "RECOMMEND_COMPACT_REPLACE")
        or _ABNORMAL_TERMINAL_RE.search(combined)
        or (state == "NEEDS_CONFIRM" and reason not in ("", "fallback_exited"))
    ):
        return _with_diag({
            "eligible": True,
            "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "ABNORMAL_EXIT_OR_STALL",
            "retryDevin": False,
            "reason": reason or state or action or "abnormal_exit",
        })

    if native_admission_hold and not (job.get("run_id") or s.get("run_id")) and stage == "READY":
        return _with_diag({
            "eligible": True, "decision": "EXECUTE_SOL62_FALLBACK",
            "failureClass": "NATIVE_ADMISSION_ZERO", "retryDevin": False,
            "reason": native_admission_hold,
        })

    if (confirmed_cap or 0) > 0 and stage in ("READY", "CLAIM_WAIT"):
        return _with_diag({
            "eligible": False,
            "decision": "ROUTE_TO_DEVIN",
            "failureClass": "NONE",
            "retryDevin": True,
            "reason": "devin_capacity_healthy",
        })

    return _with_diag({
        "eligible": False,
        "decision": "WAIT_IN_FLIGHT",
        "failureClass": "NONE",
        "retryDevin": False,
        "reason": reason or state or "in_flight",
    })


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


def _read_sol_pool_slots(pool_path: Path, *, max_age_sec: float = 900.0, bucket: str = "active") -> dict[str, dict[str, Any]]:
    try:
        with coord.Store(pool_path.parent).mutex():
            return _kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket)
    except Exception:
        return _kept_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket)


def _read_sol_pool_count(pool_path: Path, *, max_age_sec: float = 900.0, bucket: str = "active") -> int:
    return len(_read_sol_pool_slots(pool_path, max_age_sec=max_age_sec, bucket=bucket))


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


def _sol_in_flight(jobs, pool_file, active_sol_fn):
    local = [j for j in (jobs or {}).values() if isinstance(j, dict)
             and j.get("executor") == "sol62_fallback" and j.get("stage") in ("ACTIVE", "REVIEW")]
    if active_sol_fn is not None:
        return len(local) + max(0, int(active_sol_fn()))

    slots = _read_sol_pool_slots(pool_file)
    shared_owners = set()
    # Progress namespaces worker IDs by manifest; PID confirms the matching supervisor.
    for key, slot in slots.items():
        owner = re.fullmatch(r".+:(fc-[0-9a-f]{16}-[^:]+):([1-9][0-9]*):[0-9]+", key)
        if owner and owner[2] == str(slot.get("pid")):
            shared_owners.add((owner[1], int(owner[2])))
    local_owners = {(j.get("worker"), j["solFallbackPid"]) for j in local
                    if isinstance(j.get("worker"), str) and type(j.get("solFallbackPid")) is int}
    return len(local) + len(slots) - len(local_owners & shared_owners)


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
    pool_file = Path(sol_pool_path) if sol_pool_path is not None else (REPO_ROOT / "var" / "sol62-active-pool.json")
    in_flight_sol = _sol_in_flight(jobs, pool_file, active_sol_fn)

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
        pool_demand_rows = (
            [*enriched, *([{"priority": 2, "downstreamUnblockCount": 0}] * in_flight_sol)]
            if (enriched and in_flight_sol > 0) else enriched
        )
        pool_budget = _dyn_alloc.compute_sol62_pool_budget(
            pool_demand_rows,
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
    acceptance = coverage.required(worker_entry, pw) or ["Verify target behavior -> exit 0"]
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
    completed_checks = []
    remaining = list(acceptance)
    next_step = f"Execute remaining check: {remaining[0]}" if remaining else "Finalize verification"
    retry_history = list(worker_entry.get("retryHistory") or [])
    if failure_reason and not any(isinstance(r, dict) and r.get("reason") == failure_reason for r in retry_history):
        retry_history.append({"class": str(h.get("failureClass") or "DEVIN_UNAVAILABLE"), "reason": failure_reason[:120], "atUtc": _utc_now()})
    claim_obj = worker_entry.get("claim") if isinstance(worker_entry.get("claim"), dict) else {}
    ownership = {
        "currentOwner": "sol-6.2",
        "priorOwner": str(worker_entry.get("executor") or "devin"),
        "claimId": claim_obj.get("id") or "",
        "claimGen": claim_obj.get("generation") if claim_obj.get("generation") is not None else worker_entry.get("claimGen"),
        "leaseReleased": bool(worker_entry.get("released")),
        "worktreePath": worker_entry.get("worktreePath") or "",
        "conflictGuardPaths": list(allowed),
    }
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
            "nextCheck": next_step,
            "acceptance": acceptance[:6],
        },
        limit=reset_plan.COMPRESSED_CONTEXT_LIMIT,
    )

    handoff = {
        "schema": "awx.sol62-fallback-handoff.v1",
        "direction": "devin_to_sol62",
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
        "retryHistory": retry_history[-10:],
        "completedChecks": completed_checks,
        "nextStep": next_step,
        "ownership": ownership,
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
    marker = re.escape(tag)
    candidates = re.findall(rf"(?:{marker}\s*```(?:json)?|```[ \t]*{marker})\s*(.*?)```", text, re.S | re.I)
    if not candidates:
        candidates = _RESULT_BLOCK_RE.findall(text)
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


def _redact_verifier_text(text: str) -> str:
    cleaned = str(trace_mod.redact_text(text) or "")
    cleaned = _ABS_WIN_PATH_RE.sub("[REDACTED_PATH]", cleaned)
    cleaned = _ABS_POSIX_PATH_RE.sub("[REDACTED_PATH]", cleaned)
    return cleaned


def _redact_verifier_obj(val: Any) -> Any:
    redacted = trace_mod.redact_obj(val)
    if isinstance(redacted, str):
        return _redact_verifier_text(redacted)
    if isinstance(redacted, list):
        return [_redact_verifier_obj(item) for item in redacted]
    if isinstance(redacted, dict):
        return {k: _redact_verifier_obj(v) for k, v in redacted.items()}
    return redacted


def _safe_verifier_session_dir(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return "unknown"
    redacted = _redact_verifier_text(text)
    if redacted != text or "[REDACTED]" in redacted or "[REDACTED_PATH]" in redacted:
        return redacted
    if _SAFE_SESSION_REF_RE.fullmatch(text) and ".." not in text:
        return text
    return "[REDACTED_PATH]"


def _worker_findings_excerpt(worker_out: dict[str, Any]) -> str:
    raw = str(worker_out.get("lastMessage") or "").strip()
    if not raw:
        return "(no worker findings in lastMessage)"
    redacted = _redact_verifier_text(raw).replace("\r\n", "\n").replace("\r", "\n")
    if len(redacted) <= _WORKER_FINDINGS_EXCERPT_LIMIT:
        return redacted
    suffix = "\n… [truncated]"
    return redacted[:max(0, _WORKER_FINDINGS_EXCERPT_LIMIT - len(suffix))].rstrip() + suffix


def _build_verifier_prompt(handoff: dict[str, Any], worker_out: dict[str, Any], worker_result: dict[str, Any]) -> str:
    checks = "\n".join(f"- {c}" for c in handoff["acceptance"])
    findings_excerpt = _worker_findings_excerpt(worker_out)
    safe_session_dir = _safe_verifier_session_dir(worker_out.get("sessionDir"))
    safe_result = _redact_verifier_obj(worker_result)
    return (
        f"# SOL 6.2 #2 Independent Verification: {handoff['worker']}\n"
        "READ-ONLY VERIFICATION: Do NOT modify any repository file, do NOT commit, do NOT invoke Devin.\n"
        f"- Worker SessionDir: {safe_session_dir}\n"
        f"- Allowed Scope: {json.dumps(handoff['allowedPaths'])}\n"
        f"- Base Commit: {handoff['baseCommit'] or 'unknown'}\n"
        f"- Worker Claimed Result:\n{json.dumps(safe_result, ensure_ascii=False, indent=2)[:2400]}\n\n"
        f"## Worker Findings Excerpt (redacted; worker claims are not evidence)\n{findings_excerpt}\n\n"
        f"## Acceptance Checks to Independently Verify\n{checks}\n\n"
        "Inspect the LIVE workspace files and run the acceptance check(s) independently. "
        "Return every original check verbatim with its result and evidence. "
        "Mark PASS only if all checks pass on live files with concrete evidence.\n"
        "End your final message with a JSON block tagged `SOL62_VERIFY_JSON`:\n"
        "```json\n"
        '{"verdict":"PASS|FAIL|PARTIAL","summary":"...","evidence":["path:line or cmd -> exit 0"],'
        '"checks":[{"check":"...","result":"PASS|FAIL|NOT_RUN","evidence":"..."}],"defects":[]}\n'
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


def _release_claim_exact(store: coord.Store, receipt: dict[str, Any], *, owner_stopped: bool) -> bool:
    ns = argparse.Namespace(
        worker=receipt["worker"],
        path=receipt["paths"],
        pid=None,
        run_id=receipt["run_id"],
        claim_gen=receipt["claimGen"],
        claim_acquired_at=receipt["acquiredAt"],
        task_id=receipt["taskId"],
        registration_attempt_id=receipt["registrationAttemptId"],
        require_full_scope=True,
        require_owner_stopped=owner_stopped,
    )
    try:
        payload, rc = coord.cmd_release_edit(store, ns)
        return (rc == 0 and payload.get("status") == "released" and payload.get("worker") == ns.worker
                and sorted(payload.get("released") or []) == ns.path and payload.get("remaining") == [])
    except coord.CoordError:
        return False


def _claim_receipt(claim: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    return {"worker": claim.get("worker"), "run_id": run_id, "claimGen": claim.get("generation"),
            "acquiredAt": claim.get("acquiredAt"), "taskId": claim.get("taskId"),
            "registrationAttemptId": claim.get("registrationAttemptId"),
            "paths": sorted({coord.canon(p) for p in claim.get("paths") or []})}


def _claim_fallback_scope(store, worker, paths, run_id):
    # Keep the run ID stable for fleet_run_lookup, while fencing each claim attempt.
    attempt_id = f"sol-{uuid4().hex}"
    reply, rc = coord.cmd_claim_edit(store, argparse.Namespace(
        worker=worker, path=paths, pid=os.getpid(), ttl_sec=1800, task_id=worker,
        registration_attempt_id=attempt_id,
    ))
    if rc != 0 or reply.get("status") != "claimed":
        return None, f"claim_conflict:{reply.get('reason')}"
    reservation = reply["claim"]
    bound = coord.bind_delegated_edit_run_outcome(
        store.dir, worker, paths, reservation, run_id, registration_attempt_id=attempt_id,
    )
    if bound.get("ok") is True and bound.get("status") == "bound":
        return bound["claim"], None
    _release_claim_exact(store, _claim_receipt(reservation, None), owner_stopped=False)
    return None, f"claim-bind-failed:{bound.get('reason')}"


def _release_prior_claim(job: dict[str, Any], store: coord.Store, allowed: list[str]) -> bool:
    claim = job.get("claim") if isinstance(job.get("claim"), dict) else {}
    worker = job.get("worker")
    run_id = job.get("run_id")
    try:
        if not claim and not job.get("claimGen") and not run_id:
            with store.mutex():
                return not any(row.get("worker") == worker for row in store.load()["claims"])
        receipt = _claim_receipt(claim, run_id)
        if (not worker or receipt["worker"] != worker or not receipt["acquiredAt"]
                or type(receipt["claimGen"]) is not int or receipt["claimGen"] < 1
                or claim.get("runId") not in (None, run_id)
                or not receipt["paths"] or receipt["paths"] != sorted({coord.canon(p) for p in allowed})):
            return False
        if job.get("released") is True:
            if job.get("releaseReceipt") != receipt:
                return False
            with store.mutex():
                return store.state_path.is_file() and not any(row.get("worker") == worker for row in store.load()["claims"])
        return _release_claim_exact(store, receipt, owner_stopped=True)
    except (coord.CoordError, TypeError, ValueError):
        return False


def _takeover_blocker(
    job: dict[str, Any], status: dict[str, Any], spec: dict[str, Any], health: dict[str, Any],
    expected_run_id: str | None, pid_alive: Callable[[Any], bool],
    refresh: Callable[[], _CandidateSnapshot | None] | None,
) -> str | None:
    if refresh is not None:
        fresh = refresh()
        if fresh is None:
            return "fallback_candidate_unconfirmed"
        live_job, status, cap, admission_hold = fresh
        if (live_job.get("run_id") != expected_run_id or live_job.get("worker") != job.get("worker")
                or any(live_job.get(key) != job.get(key) for key in ("claim", "claimGen", "allowed_paths"))):
            return "fallback_candidate_changed"
        job = live_job
    if job.get("run_id") != expected_run_id:
        return "fallback_candidate_changed"
    if any(pid_alive(pid) for pid in (status.get("pid"), job.get("pid")) if pid):
        return "old_pid_still_alive"
    job = {**job, "requireNativeDevin": spec.get("requireNativeDevin") or job.get("requireNativeDevin")}
    if blocker := _devin_handoff_blocker(job, status):
        return blocker
    if refresh is not None:
        # For an unopened task, the old decision reason is a snapshot of admission.
        fresh_health = {} if not expected_run_id and job.get("stage") in {"READY", "CLAIM_WAIT"} else health
        classification = classify_fallback_eligibility(job, status, fresh_health, cap, native_admission_hold=admission_hold)
        if classification["decision"] != "EXECUTE_SOL62_FALLBACK":
            return classification["reason"]
    return None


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
    return SOL62_EFFORT, "selector_unavailable"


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
    observed_model: str = "",
    extra: dict[str, Any] | None = None,
) -> None:
    rec = {
        "run_id": run_id,
        "attempt_id": 1,
        "role": role,
        "requested_model": SOL62_MODEL,
        "actual_model": observed_model,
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
    before_verify = _scoped_hashes(handoff.get("allowedPaths") or [], repo_root)
    t0 = time.monotonic()
    pool_path = Path(sol_pool_path) if sol_pool_path is not None else (Path(repo_root) / "var" / "sol62-active-pool.json")
    ver_key = f"ver:{fleet_id}:{handoff.get('worker')}:{os.getpid()}:{time.monotonic_ns()}"
    # A sibling in this process should not consume the cross-process admission wait.
    with _LOCAL_VERIFIER_QUEUE:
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
                    fleet_id=fleet_id, subscription_only=True,
                )
            finally:
                _release_sol_pool_slot(pool_path, ver_key, bucket="verifiers")
    dur_ms = int((time.monotonic() - t0) * 1000)
    w_sdir = str(worker_out.get("sessionDir") or "").strip()
    v_sdir = str(v_out.get("sessionDir") or "").strip()
    w_tid = str(worker_out.get("threadId") or "").strip()
    v_tid = str(v_out.get("threadId") or "").strip()
    identity_pairs = [(left, right) for left, right in ((w_sdir, v_sdir), (w_tid, v_tid)) if left and right]
    independent = bool(identity_pairs) and all(left != right for left, right in identity_pairs)

    parsed = _extract_tagged_json(str(v_out.get("lastMessage") or ""), "SOL62_VERIFY_JSON") or {}
    verdict = str(parsed.get("verdict") or "").upper()
    evidence = parsed.get("evidence")
    has_evidence = isinstance(evidence, list) and bool(evidence) and all(
        isinstance(item, str) and item.strip() for item in evidence
    )
    defects = list(parsed["defects"]) if isinstance(parsed.get("defects"), list) else []
    rows = parsed.get("checks")
    checks_valid = (
        isinstance(rows, list)
        and all(isinstance(row, dict) and isinstance(row.get("check"), str)
                and row.get("result") == "PASS"
                and isinstance(row.get("evidence"), str) and row["evidence"].strip()
                for row in rows)
        and sorted(row["check"] for row in rows) == sorted(handoff["acceptance"])
    )
    checks_invalid = bool(handoff["acceptance"]) and verdict == "PASS" and not checks_valid
    if not identity_pairs:
        defects.append("verifier_identity_unconfirmed")
    elif not independent:
        defects.append("verifier_reused_worker_session")
    if verdict == "PASS" and (not has_evidence or checks_invalid):
        defects.append("verifier_evidence_missing")
    hold_reason = None
    if v_out.get("timedOut") is True:
        hold_reason = "sol_verifier_delivery_unreconciled"
    elif v_out.get("reason") == "sol_verifier_slot_busy":
        hold_reason = "sol_verifier_slot_busy"
    elif v_out.get("ok") is not True:
        hold_reason = "sol_verifier_execution_unconfirmed"
    elif identity_pairs and not independent:
        verdict = "FAIL"
    elif not independent or verdict not in {"PASS", "FAIL"} or not has_evidence or checks_invalid:
        hold_reason = "sol_verifier_evidence_unconfirmed"
    if hold_reason:
        verdict = "UNCONFIRMED"
    live_hashes = _scoped_hashes(handoff.get("allowedPaths") or [], repo_root)
    if verdict == "PASS" and live_hashes != before_verify:
        verdict, hold_reason = "UNCONFIRMED", "sol_verifier_postimage_changed"
    ok = bool(v_out.get("ok") and verdict == "PASS")

    record = {
        "schema": "awx.sol2-independent-verify.v1",
        "ok": ok,
        "independentSession": independent and not hold_reason,
        "verdict": verdict,
        **({"holdReason": hold_reason} if hold_reason else {}),
        "summary": trace_mod.redact_text(str(parsed.get("summary") or v_out.get("lastMessage") or ""))[:800],
        "evidence": trace_mod.redact_obj(evidence) if has_evidence else [],
        **({"checks": trace_mod.redact_obj(rows)} if isinstance(rows, list) else {}),
        "defects": trace_mod.redact_obj(defects),
        "model": v_out.get("model") or SOL62_MODEL,
        "observedModel": v_out.get("observedModel") or "",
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
        outcome="hold" if hold_reason else ("ok" if ok else "fail"),
        duration_ms=dur_ms,
        failure_reason="" if ok else (hold_reason or verdict),
        evidence_ref=v_sdir,
        effort=str(record["effort"]),
        observed_model=record["observedModel"],
    )
    return record


def _verified_stage(verification):
    if verification.get("holdReason"):
        return "SOL_DELIVERY_HOLD", "REVIEW_UNCONFIRMED"
    return ("PASS", "DONE") if verification["ok"] else ("FAIL", "FAILED")


def verify_existing_sol_fallback(
    worker_entry: dict[str, Any],
    status_row: dict[str, Any] | None = None,
    *,
    plan_worker: dict[str, Any] | None = None,
    fleet_id: str = "default",
    repo_root: Path = REPO_ROOT,
    verify_fn: Callable[..., dict[str, Any]] | None = None,
    timeout_sec: int = 420,
    sol_pool_path: Path | None = None,
) -> dict[str, Any]:
    """Verify an already-exited SOL 6.2 fallback run (NEEDS_CONFIRM:fallback_exited) without re-executing."""
    handoff = build_sol62_handoff_packet(
        worker_entry, status_row, {"reason": "sol_fallback_exited_needs_independent_verify"},
        plan_worker=plan_worker, repo_root=repo_root,
    )
    observed = status_row or {}
    evidence_dir = observed.get("fallbackEvidence")
    worker_dir = None
    if (observed.get("run_id") and observed["run_id"] == worker_entry.get("run_id") and observed.get("terminal") is True
            and observed.get("returned") is True and observed.get("fallbackProvider") == "sol"
            and isinstance(evidence_dir, str) and evidence_dir):
        candidate = Path(evidence_dir)
        base = Path(repo_root) / "var" / "grokbot-codex-runs"
        try:
            if candidate.is_absolute() and candidate.parent == base and candidate.resolve() == candidate and candidate.is_dir():
                worker_dir = candidate
        except (OSError, RuntimeError, ValueError):
            pass
    native = coverage.native_review(worker_entry, observed)
    if worker_dir is None and not native:
        return {"ok": False, "accepted": False, "stage": "SOL_DELIVERY_HOLD", "state": "REVIEW_UNCONFIRMED",
                "reason": "sol_worker_identity_unconfirmed", "executor": "sol62_fallback", "verifyOnly": True,
                "handoff": handoff}
    worker_out = ({"ok": True, "threadId": observed["sessionId"]} if native else
                  {"ok": True, "sessionDir": str(worker_dir), "model": SOL62_MODEL})
    worker_result = {
        "status": "NEEDS_CONFIRM",
        "summary": "Verify all checks independently against current evidence for the returned work.",
        "acceptance": [{"check": c, "result": "NOT_RUN"} for c in handoff["acceptance"]],
    }
    ver = verify_sol62_fallback_independently(
        handoff, worker_out, worker_result,
        fleet_id=fleet_id, repo_root=repo_root, verify_fn=verify_fn, timeout_sec=timeout_sec,
        sol_pool_path=sol_pool_path,
    )
    art_dir = _artifact_dir(fleet_id, handoff["worker"], repo_root)
    (art_dir / "verify-sol2.json").write_text(json.dumps(ver, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stage, state = _verified_stage(ver)
    return {
        "ok": ver["ok"],
        "accepted": ver["ok"],
        "stage": stage,
        "state": state,
        **({"reason": ver["holdReason"]} if ver.get("holdReason") else {}),
        "executor": "sol62_fallback",
        "verifyOnly": True,
        "nativeReview": native,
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
    refresh_candidate: Callable[[], _CandidateSnapshot | None] | None = None,
) -> dict[str, Any]:
    """Execute one lease-safe SOL 6.2 fallback task and verify it independently with SOL 6.2 #2."""
    pw = plan_worker or {}
    wid = str(worker_entry.get("worker") or pw.get("worker") or "worker")
    allowed = list(pw.get("allowed_paths") or worker_entry.get("allowed_paths") or [])
    access = str(pw.get("access") or worker_entry.get("access") or ("edit" if allowed else "read-only"))
    expected_run_id = worker_entry.get("run_id")
    old_pid = (status_row or {}).get("pid", worker_entry.get("pid"))
    if pid_alive_fn(old_pid):
        return {"ok": False, "accepted": False, "stage": "ACTIVE", "reason": "old_pid_still_alive", "worker": wid}

    overlap_hit = _check_active_overlap(wid, allowed, active_jobs) if access == "edit" else None
    if overlap_hit:
        return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": overlap_hit, "worker": wid}
    blocker = _devin_handoff_blocker({**worker_entry, "requireNativeDevin": pw.get("requireNativeDevin")
                                      or worker_entry.get("requireNativeDevin")}, status_row or {})
    if blocker:
        return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": blocker, "worker": wid}

    pool_path = Path(sol_pool_path) if sol_pool_path is not None else ((Path(store_dir) / "sol62-active-pool.json") if store_dir else (REPO_ROOT / "var" / "sol62-active-pool.json"))
    pool_cap = max(1, min(4, int(max_sol_workers or 4)))
    pool_slot_key = f"{fleet_id}:{wid}:{os.getpid()}:{time.monotonic_ns()}"
    if not _try_acquire_sol_pool_slot(pool_path, pool_slot_key, max_workers=pool_cap):
        return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "state": "DEFERRED", "reason": "sol62_pool_cap_reached", "worker": wid}

    store = coord.Store(store_dir)
    fb_worker_id = coord.require_id(f"sol62-fb-{wid}"[:80], "worker")
    sol_claim = None
    pool_released = False
    delivery_unknown = False
    try:
        handoff = build_sol62_handoff_packet(
            worker_entry, status_row, health,
            plan_worker=pw, telemetry=telemetry, packet=packet, repo_root=repo_root,
        )
        handoff["priority"] = pw.get("priority", worker_entry.get("priority", 1 if access == "edit" else 2))
        handoff["difficulty"] = pw.get("difficulty", worker_entry.get("difficulty"))
        rep_failures = int(pw.get("repeatedFailures") or worker_entry.get("replaceCount") or 0)
        blocker = _takeover_blocker(worker_entry, status_row or {}, pw, health or {},
                                    expected_run_id, pid_alive_fn, refresh_candidate)
        if blocker:
            return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": blocker, "worker": wid}

        if access == "edit" and allowed:
            if _scoped_hashes(allowed, repo_root) != handoff["preimageSha256"]:
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": "handoff_source_snapshot_changed", "worker": wid}
            if not _release_prior_claim(worker_entry, store, allowed):
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": "prior_lease_release_failed", "worker": wid}
            sol_claim, hold = _claim_fallback_scope(store, fb_worker_id, allowed, f"sol62-{wid[:40]}")
            if hold:
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": hold, "worker": wid}

        art_dir = _artifact_dir(fleet_id, wid, repo_root)
        (art_dir / "handoff.json").write_text(json.dumps(handoff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
            fleet_id=fleet_id, subscription_only=True,
        )
        delivery_unknown = w_out.get("timedOut") is True
        w_dur_ms = int((time.monotonic() - t0) * 1000)
        parsed = _extract_tagged_json(str(w_out.get("lastMessage") or ""), "SOL62_RESULT_JSON")
        live_post = _scoped_hashes(allowed, repo_root)
        if parsed is None:
            parsed = {
                "status": "NEEDS_CONFIRM" if w_out.get("ok") else "FAILED",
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
            "status": "UNCONFIRMED" if delivery_unknown else str(parsed.get("status") or ("NEEDS_CONFIRM" if w_out.get("ok") else "FAILED")).upper(),
            "summary": str(parsed.get("summary") or "")[:1200],
            "changedFiles": parsed.get("changedFiles") or [{"path": p, "sha256": d} for p, d in live_post.items()],
            "livePostimages": live_post,
            "acceptance": parsed.get("acceptance") or [],
            "model": w_out.get("model") or SOL62_MODEL,
            "observedModel": w_out.get("observedModel") or "",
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
            claim_gen=sol_claim["generation"] if sol_claim else 0,
            effort=actual_effort,
            observed_model=worker_result["observedModel"],
            extra={"failover_latency_ms": int(failover_latency_sec * 1000)},
        )

        if not w_out.get("ok"):
            return {
                "ok": False,
                "accepted": False,
                "stage": "SOL_DELIVERY_HOLD" if delivery_unknown else "FAIL",
                "state": "DELIVERY_UNKNOWN" if delivery_unknown else "FAILED",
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
        stage, state = _verified_stage(ver)
        return {
            "ok": accepted,
            "accepted": accepted,
            "stage": stage,
            "state": state,
            "executor": "sol62_fallback",
            "reason": ver.get("holdReason") or ("sol2_verified_pass" if accepted else f"sol2_verify_{ver.get('verdict', 'FAIL')}"),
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
        if sol_claim and not delivery_unknown:
            _release_claim_exact(store, _claim_receipt(sol_claim, sol_claim.get("runId")), owner_stopped=False)


def _build_bundle_prompt(bundle: dict[str, Any], handoffs: list[dict[str, Any]]) -> str:
    sections = []
    for ho in handoffs:
        allowed = ", ".join(ho["allowedPaths"]) if ho["allowedPaths"] else "(read-only)"
        checks = "; ".join(ho["remainingAcceptance"])
        sections.append(f"- Job `{ho['worker']}` (origRun={ho['originalRunId'] or 'none'}, paths={allowed}): {ho['goal']}\n  Checks: {checks}")
    return (
        f"# SOL 6.2 Consolidated Fallback Bundle: {bundle['bundleId']}\n"
        f"- Access: {bundle['access']} | Allowed Paths: {json.dumps(bundle.get('mergedAllowedPaths') or [])}\n\n"
        "## Member Tasks\n" + "\n".join(sections) + "\n\n"
        "Edit ONLY Allowed Paths. Complete all member tasks cleanly and verify each member's checks.\n"
        "End with `SOL62_BUNDLE_RESULT_JSON`:\n```json\n"
        '{"status":"DONE|FAILED","summary":"...","members":{"<worker>":{"status":"DONE|FAILED","summary":"...","changedFiles":[{"path":"...","sha256":"..."}],"acceptance":[{"check":"...","result":"PASS|FAIL","evidence":"..."}]}}}\n```\n'
    )


def _bundle_acceptance(members: dict[str, Any], handoffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    acceptance = []
    for handoff in handoffs:
        row = members.get(handoff["worker"])
        checks = row.get("acceptance") if isinstance(row, dict) and row.get("status") == "DONE" else None
        if not isinstance(checks, list) or not all(
            isinstance(c, dict) and c.get("result") == "PASS" and str(c.get("evidence") or "").strip()
            for c in checks
        ):
            return []
        if sorted(str(c.get("check") or "") for c in checks) != sorted(handoff["acceptance"]):
            return []
        acceptance.extend(checks)
    return acceptance


def run_sol62_bundled_fallback(
    bundle: dict[str, Any], *, active_jobs: dict[str, Any] | None = None,
    fleet_id: str = "default", store_dir: Path = DEFAULT_STORE, repo_root: Path = REPO_ROOT,
    exec_fn: Callable[..., dict[str, Any]] | None = None, verify_fn: Callable[..., dict[str, Any]] | None = None,
    pid_alive_fn: Callable[[Any], bool] = _safe_pid_alive, max_sol_workers: int = 4,
    sol_pool_path: Path | None = None, timeout_sec: int = 600,
    refresh_member: Callable[[str], _CandidateSnapshot | None] | None = None,
) -> dict[str, Any]:
    """Execute multiple compatible fallback tasks in one SOL 6.2 session + independent SOL #2 verify."""
    bid = str(bundle.get("bundleId") or bundle.get("worker") or "bundle")
    members = list(bundle.get("members") or [])
    access = str(bundle.get("access") or "read-only")
    merged_paths = list(bundle.get("mergedAllowedPaths") or [])
    expected_run_ids = [(m.get("job") or m.get("w") or {}).get("run_id") for m in members]
    for m in members:
        w, sr = m.get("job") or m.get("w") or {}, m.get("status_row") or m.get("s_row") or {}
        if coverage.expanded(w) or coverage.expanded(m.get("spec") or m.get("pw") or {}):
            return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": "requires_individual_review",
                    "bundleId": bid, "memberResults": {}}
        spec = m.get("spec") or m.get("pw") or {}
        if blocker := _devin_handoff_blocker({**w, "requireNativeDevin": spec.get("requireNativeDevin") or w.get("requireNativeDevin")}, sr):
            return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": blocker, "bundleId": bid, "memberResults": {}}
        if pid_alive_fn(sr.get("pid", w.get("pid"))):
            return {"ok": False, "accepted": False, "stage": "ACTIVE", "reason": "old_pid_still_alive", "bundleId": bid, "memberResults": {}}
        if access == "edit":
            hit = _check_active_overlap(str(w.get("worker") or ""), (m.get("spec") or m.get("pw") or {}).get("allowed_paths") or [], active_jobs)
            if hit:
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": hit, "bundleId": bid, "memberResults": {}}

    pool_path = Path(sol_pool_path) if sol_pool_path is not None else (Path(store_dir) / "sol62-active-pool.json")
    pool_key = f"{fleet_id}:{bid}:{os.getpid()}:{time.monotonic_ns()}"
    if not _try_acquire_sol_pool_slot(pool_path, pool_key, max_workers=max(1, min(4, int(max_sol_workers or 4)))):
        return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "state": "DEFERRED", "reason": "sol62_pool_cap_reached", "bundleId": bid, "memberResults": {}}

    store, sol_claim, pool_released = coord.Store(store_dir), None, False
    delivery_unknown = False
    fb_wid = coord.require_id(f"sol62-fb-{bid}"[:80], "worker")
    try:
        handoffs = [
            build_sol62_handoff_packet(m.get("job") or m.get("w") or {}, m.get("status_row") or m.get("s_row"), m.get("eligibility") or {}, plan_worker=m.get("spec") or m.get("pw"), repo_root=repo_root)
            for m in members
        ]
        for m, handoff, expected_run in zip(members, handoffs, expected_run_ids):
            w, sr = m.get("job") or m.get("w") or {}, m.get("status_row") or m.get("s_row") or {}
            spec = m.get("spec") or m.get("pw") or {}
            member_id = str(m.get("jobId") or handoff["worker"])
            refresh = (lambda member_id=member_id: refresh_member(member_id)) if refresh_member else None
            blocker = _takeover_blocker(w, sr, spec, m.get("item") or {}, expected_run, pid_alive_fn, refresh)
            if blocker:
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": blocker,
                        "bundleId": bid, "memberResults": {}}
            if access == "edit" and _scoped_hashes(handoff["allowedPaths"], repo_root) != handoff["preimageSha256"]:
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": "handoff_source_snapshot_changed",
                        "bundleId": bid, "memberResults": {}}
        if access == "edit" and merged_paths:
            for m, handoff in zip(members, handoffs):
                if not _release_prior_claim(m.get("job") or m.get("w") or {}, store, handoff["allowedPaths"]):
                    return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": "prior_lease_release_failed", "bundleId": bid, "memberResults": {}}
            sol_claim, hold = _claim_fallback_scope(store, fb_wid, merged_paths, f"sol62-{bid[:40]}")
            if hold:
                return {"ok": False, "accepted": False, "stage": "CLAIM_WAIT", "reason": hold, "bundleId": bid, "memberResults": {}}

        t0 = time.monotonic()
        role = "sol-architect" if access == "edit" else "general"
        sandbox = "workspace-write" if access == "edit" else "read-only"
        eff, _ = _resolve_fallback_effort({"worker": bid, "access": access, "allowed_paths": merged_paths}, role=role)
        w_out = (exec_fn or codex_sol.execute_codex_sol)(
            _build_bundle_prompt(bundle, handoffs), action="sol62-bundle-fallback", model=SOL62_MODEL,
            effort=eff, timeout_sec=timeout_sec, role=role, sandbox=sandbox,
            fleet_id=fleet_id, subscription_only=True,
        )
        delivery_unknown = w_out.get("timedOut") is True
        if delivery_unknown:
            return {"ok": False, "accepted": False, "stage": "SOL_DELIVERY_HOLD", "state": "DELIVERY_UNKNOWN",
                    "reason": w_out.get("reason") or "sol_delivery_unreconciled", "bundleId": bid,
                    "artifactDir": w_out.get("sessionDir"), "memberResults": {},
                    "workerResult": {key: w_out.get(key) for key in ("sessionDir", "threadId", "model", "effort")}}
        parsed = _extract_tagged_json(str(w_out.get("lastMessage") or ""), "SOL62_BUNDLE_RESULT_JSON") or {}
        _release_sol_pool_slot(pool_path, pool_key)
        pool_released = True

        bundle_ho = {"worker": bid, "access": access, "allowedPaths": merged_paths, "baseCommit": _current_head(repo_root), "acceptance": bundle.get("mergedAcceptance") or ["Verify bundle -> exit 0"], "priority": bundle.get("priority", 2)}
        m_map = parsed.get("members") if isinstance(parsed.get("members"), dict) else {}
        checks = _bundle_acceptance(m_map, handoffs)
        if w_out.get("ok") and parsed.get("status") == "DONE" and checks:
            ver = verify_sol62_fallback_independently(
                bundle_ho, w_out, {"status": "DONE", "acceptance": checks}, fleet_id=fleet_id,
                repo_root=repo_root, verify_fn=verify_fn, timeout_sec=timeout_sec, sol_pool_path=pool_path,
            )
        else:
            ver = {"ok": False, "verdict": "FAIL", "reason": "bundle_member_acceptance_missing"}
        ok = bool(ver.get("ok"))
        stage, state = _verified_stage(ver)
        member_results = {}
        for m, ho in zip(members, handoffs):
            jid = str(m.get("jobId") or ho["worker"])
            mrow = m_map.get(ho["worker"]) or m_map.get(jid) or {}
            if not isinstance(mrow, dict):
                mrow = {}
            m_ok = ok and mrow.get("status") == "DONE"
            member_results[jid] = {
                "ok": m_ok, "accepted": m_ok, "stage": stage, "state": state,
                "executor": "sol62_fallback", "bundleId": bid, "reason": ver.get("holdReason") or ("sol2_bundle_verified_pass" if m_ok else "sol2_bundle_failed"),
                "workerResult": {"model": w_out.get("model") or SOL62_MODEL, "observedModel": w_out.get("observedModel") or "", "effort": w_out.get("effort") or eff, "sessionDir": w_out.get("sessionDir") or "", "threadId": w_out.get("threadId") or "", "summary": mrow.get("summary") or parsed.get("summary") or ""},
                "verification": ver, "totalDurationSec": round(time.monotonic() - t0, 2),
            }
        return {"ok": ok, "accepted": ok, "stage": stage, "bundleId": bid, "memberResults": member_results, "verification": ver}
    finally:
        if not pool_released:
            _release_sol_pool_slot(pool_path, pool_key)
        if sol_claim and not delivery_unknown:
            _release_claim_exact(store, _claim_receipt(sol_claim, sol_claim.get("runId")), owner_stopped=False)


def handoff_sol62_to_devin(
    worker_entry: dict[str, Any], *, fleet_id: str = "default", job_id: str = "",
    status_row: dict[str, Any] | None = None,
    plan_worker: dict[str, Any] | None = None, packet: dict[str, Any] | None = None,
    completed_checks: list[Any] | None = None, next_step: str = "",
    store_dir: Path = DEFAULT_STORE, repo_root: Path = REPO_ROOT, lease_released: bool = False,
) -> dict[str, Any]:
    """Build and persist a SOL 6.2 -> Devin continuation handoff + Devin spec."""
    if _cont_handoff is None:
        raise RuntimeError("continuity_handoff_unavailable")
    jid = job_id or str(worker_entry.get("worker") or "job")
    handoff = _cont_handoff.build_handoff_packet(
        direction="sol62_to_devin", fleet_id=fleet_id, job_id=jid, worker_entry=worker_entry,
        status_row=status_row, plan_worker=plan_worker, packet=packet, repo_root=repo_root,
        completed_checks=completed_checks, next_step=next_step, lease_released=lease_released,
    )
    spec = _cont_handoff.build_sol62_to_devin_spec(handoff)
    _cont_handoff.ContinuityLedger(store_dir).record_handoff(handoff)
    return {"handoff": handoff, "devinSpec": spec}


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
