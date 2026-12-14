"""Count-only context monitoring for the existing managed fleet."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess

import devin_atif_telemetry as atif


DEFAULT_COMPACT_TOKENS = 262_000
ASTRA_COMPACT_TOKENS = 160_000
ASTRA_CONSERVE_COMPACT_TOKENS = 144_000
SOL_FULL_LOAD_COMPACT_TOKENS = 372_000
SOL_OUTPUT_RESERVE = 128_000
CATALOG_TTL = 900
OBSERVATION_MAX_AGE = 120
CONTEXT_FAILURE = re.compile(
    r"context.length.exceeded|context.window.exceeded|context.overflow|prompt.too.long", re.I
)


def positive_tokens(value):
    return value if type(value) is int and value > 0 else None


def compact_limit(window, reserved_output):
    """Reserve the model's response headroom before applying the ceiling."""
    window, reserve = positive_tokens(window), positive_tokens(reserved_output)
    if window is None or reserve is None or reserve >= window:
        return None
    return min(DEFAULT_COMPACT_TOKENS, window - reserve)


def sol_compact_limit(model):
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    catalog = read_object(root / "models_cache.json")
    rows = catalog.get("models")
    matches = [row for row in rows if isinstance(row, dict) and row.get("slug") == model] if isinstance(rows, list) else []
    if len(matches) == 1:
        entry = matches[0]
        window = positive_tokens(entry.get("context_window"))
        effective = positive_tokens(entry.get("effective_context_window_percent"))
        reserve = positive_tokens(entry.get("max_output_tokens")) or SOL_OUTPUT_RESERVE
        if window and effective and effective <= 100:
            limit = compact_limit(window * effective // 100, reserve)
            if limit is not None:
                return limit
            # For an invalid or unusually small budget, let Codex use its model default.
            return None
    return DEFAULT_COMPACT_TOKENS


def model_aware_compact_limit(model, *, full_load=False, stamina_tier="NORMAL"):
    """Compute model-differential auto-compact limit (Astra <=160k vs SOL 6.2 full-load 372k)."""
    slug = str(model or "").strip().lower()
    if not slug:
        return DEFAULT_COMPACT_TOKENS
    if "astra" in slug:
        return ASTRA_CONSERVE_COMPACT_TOKENS if str(stamina_tier).upper() in ("CONSERVE", "CRITICAL_STAMINA") else ASTRA_COMPACT_TOKENS
    if full_load and ("-sol" in slug or slug in ("gpt-6.2-sol", "gpt-6.1-sol")):
        root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        catalog = read_object(root / "models_cache.json")
        rows = catalog.get("models")
        matches = [row for row in rows if isinstance(row, dict) and row.get("slug") == model] if isinstance(rows, list) else []
        if len(matches) == 1:
            entry = matches[0]
            window = positive_tokens(entry.get("context_window"))
            reserve = positive_tokens(entry.get("max_output_tokens")) or SOL_OUTPUT_RESERVE
            if window and reserve < window:
                return min(SOL_FULL_LOAD_COMPACT_TOKENS, window - reserve)
        return SOL_FULL_LOAD_COMPACT_TOKENS
    return sol_compact_limit(model)


def read_object(path):
    try:
        if path.stat().st_size > 8 * 1024 * 1024:
            return {}
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def devin_limits():
    """Load the local account catalog once per fleet refresh period."""
    executable = shutil.which("devin.exe") or shutil.which("devin")
    if not executable:
        return {}
    try:
        proc = subprocess.run([executable, "models", "list", "--format", "json"],
                              capture_output=True, text=True, encoding="utf-8", timeout=5,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode:
            return {}
        families = json.loads(proc.stdout)["families"]
        limits, seen = {}, set()
        from devin_free_model_policy import MANAGED_MODEL_FAMILIES

        for family in families:
            for row in family["variants"]:
                model = row.get("model_uid")
                if model not in MANAGED_MODEL_FAMILIES:
                    continue
                if model in seen:
                    return {}
                seen.add(model)
                window, reserve = row.get("max_context_tokens"), row.get("max_output_tokens")
                if row.get("cost_tier") == "Free" and compact_limit(window, reserve) is not None:
                    limits[model] = {"window": window, "reserve": reserve}
        return limits
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired):
        return {}


def refresh_limits(state, now):
    snapshot = state.get("contextCatalog", {})
    if not 0 <= now - snapshot.get("checkedAt", 0) < CATALOG_TTL:
        snapshot = {"checkedAt": now, "models": devin_limits()}
        state["contextCatalog"] = snapshot
    return snapshot["models"]


def devin_sample(row, catalog, now, previous=None):
    """Use only session-bound exports and the latest per-request input count."""
    raw_dir, session = row.get("devin_run_dir"), row.get("sessionId")
    model, label = row.get("modelArg"), row.get("agentModelName")
    if (not raw_dir or not session or model not in catalog or not isinstance(label, str)
            or re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") != model):
        return None
    path = Path(raw_dir) / "conversation.export"
    session_sha = hashlib.sha256(session.encode("utf-8")).hexdigest()
    caps = catalog[model]
    limit = compact_limit(caps.get("window"), caps.get("reserve"))
    try:
        snapshot = path.stat()
        if snapshot.st_size > 8 * 1024 * 1024:
            return None
        if not row.get("terminal") and not 0 <= now - snapshot.st_mtime <= OBSERVATION_MAX_AGE:
            return None
        sample_stamp = [snapshot.st_mtime_ns, snapshot.st_size]
        if (previous and previous.get("exportStamp") == sample_stamp
                and previous.get("sessionSha256") == session_sha and previous.get("model") == model
                and previous.get("threshold") == limit):
            return previous
        telemetry = atif.parse_atif_file(path)
        if snapshot.st_mtime_ns != path.stat().st_mtime_ns:
            return None
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    if (not telemetry.get("ok") or telemetry.get("session_id") != session
            or telemetry.get("agent_model") != label):
        return None
    signals = []
    if telemetry.get("tool_repeat_streak", 0) >= 3:
        signals.append("repeated-tool")
    if telemetry.get("trailing_error_streak", 0) >= 3:
        signals.append("repeated-error")
    if telemetry.get("latest_scope_drift") is True:
        signals.append("scope-drift")
    return {"sample": telemetry["total_steps"],
            "sessionSha256": session_sha, "exportStamp": sample_stamp,
            "inputTokens": telemetry.get("last_prompt_tokens"), "threshold": limit,
            "nativeCompaction": "unobserved", "signals": signals,
            "model": model, "source": "devin-atif-latest-prompt"}


def observe(job, observation):
    """Track distinct samples per attempt and clear persistent signals on recovery."""
    if observation is None:
        return False
    previous = job.get("context", {})
    same_session = previous.get("sessionSha256") == observation.get("sessionSha256")
    if same_session and previous.get("sample", -1) >= observation["sample"]:
        return False
    active, limit = observation["inputTokens"], observation["threshold"]
    signals = observation["signals"]
    threshold_hit = active is not None and limit is not None and active >= limit
    # Only quality signals from a subsequent observation can establish persistence.
    persistent = same_session and bool(set(signals) & set(previous.get("signals", [])))
    job["context"] = {**observation, "thresholdHit": threshold_hit,
                      "checkpointNeeded": bool(threshold_hit or signals),
                      "persistentQuality": persistent}
    return True


def preserve_parent_budget_across_compaction(
    job: dict,
    *,
    prior_job: dict | None = None,
    now_epoch: float | None = None,
    reserve_sec: float = 90.0,
) -> dict:
    """Preserve original approved parent deadline across compaction / slot replacement; fail-closed if upstream budget provenance is missing."""
    import time as _time
    now_ts = float(now_epoch) if now_epoch is not None else _time.time()
    prior_pb = (prior_job.get("parentBudget") if isinstance(prior_job, dict) and isinstance(prior_job.get("parentBudget"), dict) else {})
    existing = job.get("parentBudget") if isinstance(job.get("parentBudget"), dict) else {}
    inherited = job.get("inheritedParentBudget") if isinstance(job.get("inheritedParentBudget"), dict) else {}

    has_replacement_marker = any(
        job.get(k) for k in ("replaces", "replacesRunId", "replacementFor", "replacementSlot", "isReplacement")
    )
    if has_replacement_marker:
        # Fail-closed: a replacement slot MUST carry explicit prior_job or inheritedParentBudget provenance;
        # self-declared deadlineEpoch / parentDeadlineEpoch on the replacement job alone is NEVER trusted!
        has_upstream_provenance = bool(
            prior_pb
            or inherited
            or (isinstance(prior_job, dict) and (prior_job.get("parentDeadlineEpoch") is not None or prior_job.get("parentBudgetSec") is not None))
        )
    else:
        has_upstream_provenance = bool(
            prior_pb
            or existing
            or inherited
            or (isinstance(prior_job, dict) and (prior_job.get("parentDeadlineEpoch") is not None or prior_job.get("parentBudgetSec") is not None))
            or job.get("parentDeadlineEpoch") is not None
            or job.get("deadlineEpoch") is not None
            or (job.get("parentBudgetSec") is not None and (job.get("parentStartedEpoch") is not None or job.get("startedEpoch") is not None))
        )
    if not has_upstream_provenance:
        blocked = {
            "status": "BLOCKED_MISSING_PARENT_BUDGET",
            "approvalId": str(prior_pb.get("approvalId") or existing.get("approvalId") or inherited.get("approvalId") or ""),
            "startedEpoch": round(now_ts, 2),
            "totalBudgetSec": 0.0,
            "deadlineEpoch": round(now_ts, 2),
            "remainingSec": 0.0,
            "usableRemainingSec": 0.0,
            "reserveSec": round(max(0.0, float(reserve_sec)), 2),
            "resetOnCompaction": False,
            "executionAllowed": False,
        }
        job["parentBudget"] = blocked
        return blocked

    started_candidates = [
        v for v in (
            prior_pb.get("startedEpoch"),
            existing.get("startedEpoch"),
            inherited.get("startedEpoch"),
            prior_job.get("parentStartedEpoch") if isinstance(prior_job, dict) else None,
            prior_job.get("startedEpoch") if isinstance(prior_job, dict) else None,
            job.get("parentStartedEpoch"),
            job.get("originalStartedEpoch"),
            None if has_replacement_marker else job.get("startedEpoch"),
        )
        if v is not None
    ]
    started = min(float(v) for v in started_candidates) if started_candidates else now_ts

    total_candidates = [
        v for v in (
            prior_pb.get("totalBudgetSec"),
            existing.get("totalBudgetSec"),
            inherited.get("totalBudgetSec"),
            prior_job.get("parentBudgetSec") if isinstance(prior_job, dict) else None,
            None if has_replacement_marker else job.get("parentBudgetSec"),
        )
        if v is not None
    ]
    total = max(1.0, min(float(v) for v in total_candidates)) if total_candidates else 0.0

    deadline_candidates = []
    if total > 0.0:
        deadline_candidates.append(started + total)
    trusted_deadlines = (
        (
            prior_pb.get("deadlineEpoch"),
            inherited.get("deadlineEpoch"),
            prior_job.get("parentDeadlineEpoch") if isinstance(prior_job, dict) else None,
        )
        if has_replacement_marker
        else (
            prior_pb.get("deadlineEpoch"),
            existing.get("deadlineEpoch"),
            inherited.get("deadlineEpoch"),
            prior_job.get("parentDeadlineEpoch") if isinstance(prior_job, dict) else None,
            job.get("parentDeadlineEpoch"),
            job.get("deadlineEpoch"),
        )
    )
    for d_val in trusted_deadlines:
        if d_val is not None:
            deadline_candidates.append(float(d_val))
    deadline = min(deadline_candidates) if deadline_candidates else now_ts

    approval_id = str(
        prior_pb.get("approvalId")
        or existing.get("approvalId")
        or inherited.get("approvalId")
        or (prior_job.get("approvalId") if isinstance(prior_job, dict) else "")
        or job.get("approvalId")
        or "approved-parent-budget"
    ).strip()

    remaining = max(0.0, round(deadline - now_ts, 2))
    usable = max(0.0, round(remaining - max(0.0, float(reserve_sec)), 2))
    preserved = {
        "status": "OK" if usable > 0.0 else "PARENT_BUDGET_EXHAUSTED",
        "approvalId": approval_id,
        "startedEpoch": round(started, 2),
        "totalBudgetSec": round(total if total > 0.0 else max(0.0, deadline - started), 2),
        "deadlineEpoch": round(deadline, 2),
        "remainingSec": remaining,
        "usableRemainingSec": usable,
        "reserveSec": round(max(0.0, float(reserve_sec)), 2),
        "resetOnCompaction": False,
        "executionAllowed": usable > 0.0,
    }
    job["parentBudget"] = preserved
    return preserved


def apply_slot_result_guarding_late_arrivals(
    slot: dict,
    incoming: dict,
    *,
    now_epoch: float | None = None,
) -> dict:
    """Accept result ONLY from non-empty matching active runId with valid non-expired parentBudget; quarantine all late/unattributed arrivals."""
    import time as _time
    now_ts = float(now_epoch) if now_epoch is not None else _time.time()
    active_run = str(slot.get("activeRunId") or slot.get("run_id") or "").strip()
    arriving_run = str(incoming.get("runId") or incoming.get("run_id") or "").strip()
    already_committed = bool(slot.get("finalCommitted"))
    pb = slot.get("parentBudget")
    missing_budget = not isinstance(pb, dict) or not pb
    rem_sec = float(pb.get("remainingSec", 0.0)) if isinstance(pb, dict) and pb.get("remainingSec") is not None else 0.0
    deadline_ep = float(pb["deadlineEpoch"]) if isinstance(pb, dict) and pb.get("deadlineEpoch") is not None else None
    parent_expired = (
        missing_budget
        or rem_sec <= 0.0
        or (deadline_ep is not None and now_ts >= deadline_ep)
        or bool(incoming.get("lateAfterDeadline"))
    )
    missing_or_mismatched_run = (not arriving_run) or (not active_run) or (active_run != arriving_run)

    if already_committed or parent_expired or missing_or_mismatched_run:
        reason = (
            "already_committed" if already_committed
            else ("missing_parent_budget" if missing_budget
                  else ("parent_expired" if parent_expired
                        else ("missing_run_id" if not arriving_run else "superseded_by_replacement")))
        )
        quarantined = list(slot.get("quarantinedLateResults") or [])
        quarantined.append({"runId": arriving_run, "reason": reason})
        slot["quarantinedLateResults"] = quarantined
        return {"adopted": False, "spawnFollowUp": False, "status": "QUARANTINED_LATE_RESULT", "reason": reason}

    slot["committedResult"] = incoming.get("summary")
    slot["committedRunId"] = arriving_run
    slot["finalCommitted"] = True
    return {"adopted": True, "spawnFollowUp": False, "status": "ADOPTED_ACTIVE_OWNER", "reason": "ok"}


def terminal_record(row, root, allowed_roots=()):
    """Require the exact managed recorder and confirmed process-tree cleanup."""
    if row.get("terminal") is not True or row.get("started") is not True:
        return None
    raw = row.get("devin_run_dir")
    if not raw or not row.get("dispatchRunId"):
        return None
    folder = Path(raw)
    meta = read_object(folder / "meta.json")
    record = read_object(folder / "runner-output" / "run.json")
    owner = record.get("ownerRun") or {}
    rec_cwd = os.path.normcase(os.path.abspath(record.get("cwd") or "")) if record.get("cwd") else ""
    valid_roots = [os.path.normcase(os.path.abspath(str(root)))]
    for extra in allowed_roots or ():
        if extra:
            valid_roots.append(os.path.normcase(os.path.abspath(str(extra))))
    cwd_ok = bool(rec_cwd) and any(
        rec_cwd == base or rec_cwd.startswith(base.rstrip("\\/") + os.sep) for base in valid_roots
    )
    if (os.path.normcase(meta.get("runDir") or "") != os.path.normcase(str(folder))
            or not cwd_ok
            or record.get("scope") != "devin-dispatch"
            or record.get("status") not in {"completed", "passed", "failed", "interrupted"}
            or record.get("runId") != row["dispatchRunId"] or owner.get("runId") != record["runId"]
            or owner.get("tool") != "run_verified_command"):
        return None
    exit_proof, cleanup = record.get("processExit") or {}, record.get("ownedCleanup") or {}
    if (type(record.get("pid")) is not int or record["pid"] <= 0
            or exit_proof.get("pid") != record["pid"] or exit_proof.get("confirmed") is not True
            or exit_proof.get("scope") != "launched_process"
            or (record.get("status") == "interrupted" and
                (cleanup.get("reason") != "owned_cleanup_confirmed"
                 or cleanup.get("runId") != record["runId"] or cleanup.get("launchedPid") != record["pid"]))):
        return None
    return record["runId"]
