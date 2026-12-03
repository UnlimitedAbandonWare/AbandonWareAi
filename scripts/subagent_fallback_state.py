#!/usr/bin/env python3
"""Fallback state machine & safe handoff guard separating auth/rate-limit/timeout/unknown states.

Prevents duplicate dispatches when prior Devin or Grok runs are unconfirmed,
never auto-retries 401/403/429, and produces <=1200-char compacted handoff specs.
Stdlib only; Windows cp949-safe.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from cli_subagent_interface import ErrorClass, SubagentRunReceipt, SubagentTaskSpec, TERMINAL_RUN_STATES
from grok_subagent_receipt import compress_handoff_context

ACTIVE_OR_UNCONFIRMED = frozenset({"PENDING", "DISPATCHING", "RUNNING", "DELIVERY_UNKNOWN", "REMOTE_STATE_UNKNOWN"})


def classify_prior_run_safety(prior_state: dict[str, Any] | None) -> dict[str, Any]:
    """Decide whether a prior Devin/Grok/SOL attempt is safe to hand off or must reconcile first."""
    if not prior_state:
        return {"safeToDispatch": True, "action": "PROCEED", "errorClass": ErrorClass.NONE.value, "reason": "no_prior_run"}

    state = str(prior_state.get("state") or "").upper()
    exit_confirmed = prior_state.get("exitConfirmed")
    if exit_confirmed is None:
        exit_confirmed = prior_state.get("terminal")

    if state in ("PENDING", "DISPATCHING", "RUNNING"):
        return {
            "safeToDispatch": False,
            "action": "WAIT_OR_RECONCILE",
            "errorClass": ErrorClass.DUPLICATE_IN_FLIGHT.value,
            "reason": "prior_run_still_active",
        }
    if state in ("DELIVERY_UNKNOWN", "REMOTE_STATE_UNKNOWN") or exit_confirmed is False:
        return {
            "safeToDispatch": False,
            "action": "RECONCILE_FIRST",
            "errorClass": ErrorClass.REMOTE_STATE_UNKNOWN.value,
            "reason": "reconcile_first_remote_state_unconfirmed",
        }
    if state in TERMINAL_RUN_STATES or exit_confirmed is True:
        return {
            "safeToDispatch": True,
            "action": "HANDOFF_ALLOWED",
            "errorClass": ErrorClass.NONE.value,
            "reason": "prior_run_terminally_confirmed",
        }
    return {
        "safeToDispatch": False,
        "action": "RECONCILE_FIRST",
        "errorClass": ErrorClass.REMOTE_STATE_UNKNOWN.value,
        "reason": "unrecognized_prior_state",
    }


def decide_recovery_transition(
    receipt: SubagentRunReceipt,
    *,
    now_utc: datetime | None = None,
    cooldown_sec: int = 900,
) -> dict[str, Any]:
    """Compute exact state-machine transition for a failed/stopped subagent receipt."""
    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    err = receipt.error_class

    if err == ErrorClass.AUTH_ERROR or receipt.http_status in (401, 403):
        return {
            "errorClass": ErrorClass.AUTH_ERROR.value,
            "retrySameProvider": False,
            "markAuthBlocked": True,
            "cooldownUntilUtc": "",
            "fallbackEligible": True,
            "reconcileFirst": False,
            "reason": "auth_error_no_retry_handoff",
        }
    if err == ErrorClass.RATE_LIMIT or receipt.http_status == 429:
        wait_sec = receipt.retry_after_sec if (receipt.retry_after_sec and receipt.retry_after_sec > 0) else cooldown_sec
        until = (now + timedelta(seconds=max(60, int(wait_sec)))).isoformat()
        return {
            "errorClass": ErrorClass.RATE_LIMIT.value,
            "retrySameProvider": False,
            "markAuthBlocked": False,
            "cooldownUntilUtc": until,
            "retryAfterSec": int(wait_sec),
            "fallbackEligible": True,
            "reconcileFirst": False,
            "reason": "rate_limit_cooldown_handoff",
        }
    if err == ErrorClass.LOCAL_WAIT_TIMEOUT:
        safe = bool(receipt.exit_confirmed)
        return {
            "errorClass": ErrorClass.LOCAL_WAIT_TIMEOUT.value,
            "retrySameProvider": False,
            "markAuthBlocked": False,
            "cooldownUntilUtc": "",
            "fallbackEligible": safe,
            "reconcileFirst": not safe,
            "reason": "local_timeout_confirmed_stop_handoff" if safe else "local_timeout_stop_unconfirmed",
        }
    if err == ErrorClass.REMOTE_STATE_UNKNOWN or not receipt.exit_confirmed:
        return {
            "errorClass": ErrorClass.REMOTE_STATE_UNKNOWN.value,
            "retrySameProvider": False,
            "markAuthBlocked": False,
            "cooldownUntilUtc": "",
            "fallbackEligible": False,
            "reconcileFirst": True,
            "reason": "remote_state_unknown_reconcile_first",
        }
    if err in (ErrorClass.GROQ_API_FORBIDDEN, ErrorClass.BILLING_BLOCKED, ErrorClass.SCOPE_CONFLICT, ErrorClass.DUPLICATE_IN_FLIGHT):
        return {
            "errorClass": err.value,
            "retrySameProvider": False,
            "markAuthBlocked": False,
            "cooldownUntilUtc": "",
            "fallbackEligible": False,
            "reconcileFirst": False,
            "reason": f"hard_stop_{err.value.lower()}",
        }
    return {
        "errorClass": err.value,
        "retrySameProvider": False,
        "markAuthBlocked": False,
        "cooldownUntilUtc": "",
        "fallbackEligible": True,
        "reconcileFirst": False,
        "reason": "execution_error_handoff",
    }


def build_compacted_replacement_spec(
    spec: SubagentTaskSpec,
    receipt: SubagentRunReceipt,
    *,
    verified_facts: list[str] | None = None,
) -> tuple[bool, SubagentTaskSpec | None, str]:
    """Build a compacted <=1200-char replacement SubagentTaskSpec only when safe to hand off."""
    safety = classify_prior_run_safety({
        "state": receipt.state,
        "exitConfirmed": receipt.exit_confirmed,
    })
    if not safety["safeToDispatch"] and receipt.error_class not in (ErrorClass.AUTH_ERROR, ErrorClass.RATE_LIMIT, ErrorClass.LOCAL_WAIT_TIMEOUT):
        return False, None, safety["reason"]
    transition = decide_recovery_transition(receipt)
    if not transition["fallbackEligible"]:
        return False, None, transition["reason"]
    facts = list(verified_facts or [])
    if receipt.summary:
        facts.append(f"priorSummary={receipt.summary[:160]}")
    if receipt.changed_files:
        facts.append("preservedFiles=" + ",".join(str(c.get("path")) for c in receipt.changed_files[:4]))
    compacted = compress_handoff_context(
        old_run_id=receipt.run_id,
        goal=spec.goal,
        reason=transition["reason"],
        verified_facts=facts,
        remaining_acceptance=spec.acceptance,
        preimages=receipt.preimages,
    )
    pinned_model = spec.model if spec.allow_model_switch is False else ""
    new_spec = SubagentTaskSpec(
        goal=spec.goal,
        access=spec.access,
        allowed_paths=spec.allowed_paths,
        acceptance=spec.acceptance,
        context=compacted,
        title=spec.title,
        model=pinned_model,
        allow_model_switch=spec.allow_model_switch,
        allowed_providers=list(spec.allowed_providers),
        priority=spec.priority,
        difficulty=spec.difficulty,
        task_class=spec.task_class,
        commander=spec.commander,
        commander_slot=spec.commander_slot,
        replaces_run_id=receipt.run_id,
        max_turns=spec.max_turns,
        timeout_sec=spec.timeout_sec,
    )
    return True, new_spec, transition["reason"]
