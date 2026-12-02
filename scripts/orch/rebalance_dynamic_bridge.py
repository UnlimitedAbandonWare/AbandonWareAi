#!/usr/bin/env python3
"""Opt-in bridge from ``devin_fleet_rebalancer`` rows to swap-hazard verdicts.

The rebalancer owns deterministic fleet state transitions. This module only translates
its worker/status-row/telemetry shapes into the reviewed ATIF hazard kernel and adds a
bounded handoff suggestion for replacements. Fail-closed invariants are always enforced
(401/403/429/rate-limit -> ``STOP_NO_RETRY`` and ``DELIVERY_UNKNOWN`` ->
``RECONCILE_DELIVERY``); non-invariant legacy actions are left unchanged unless the
caller explicitly passes ``opt_in=True``.

Stdlib-only, Python 3.11 ``-B`` safe, UTF-8 safe.
"""
from __future__ import annotations

from typing import Any

from scripts.orch.contracts import SwapHazardDecision
from scripts.orch.swap_hazard import evaluate_swap_hazard

BRIDGE_SCHEMA_VERSION = "awx.orch.rebalance-dynamic-bridge.v1"
MAX_HANDOFF_CHARS = 1200
DEFAULT_SPECIALIST_AGENT_ID = "codex:gpt-6.2-sol"

REPLACEMENT_ACTIONS = frozenset({"COMPACT_RESPAWN", "HOT_SWAP_SOL"})
INVARIANT_BLOCK_ACTIONS = frozenset({"STOP_NO_RETRY", "RECONCILE_DELIVERY"})

# These actions already encode a deterministic safety, receipt, terminal, or
# replacement decision. Dynamic EV output may annotate them but must not reverse them.
PROTECTED_LEGACY_ACTIONS = frozenset({
    "STOP_NO_RETRY",
    "RECONCILE_DELIVERY",
    "VERIFY_UNCONFIRMED_DONE",
    "RECONCILE_CONFLICT",
    "HOLD_STATUS_UNOBSERVED",
    "HOLD_RATELIMIT_NEEDS_CONFIRM",
    "KEEP_ACCEPTED",
    "WAIT_DEFERRED_RECHECK",
    "RECOMMEND_COMPACT_REPLACE",
    "COMPACT_AND_RESPAWN",
    "ESCALATE_SOL",
})

_TERMINAL_LIKE_STATES = frozenset({
    "DONE",
    "FAILED",
    "EXITED_UNVERIFIED",
    "BLOCKED",
    "STOPPED",
    "NEEDS_CONFIRM",
    "CANCELLED",
})


def _clean_token(value: Any, fallback: str = "unknown", max_chars: int = 160) -> str:
    """Return a single-line bounded token suitable for a compact handoff."""
    raw = value if value not in (None, "") else fallback
    text = "_".join(str(raw).split())
    text = text.replace(";", "_").replace(",", "_").replace("\r", "_").replace("\n", "_")
    return (text or fallback)[:max_chars]


def _handoff_limit(limit: int | None) -> int:
    try:
        n = int(limit or MAX_HANDOFF_CHARS)
    except (TypeError, ValueError, OverflowError):
        n = MAX_HANDOFF_CHARS
    return max(32, min(MAX_HANDOFF_CHARS, n))


def _fit_handoff(text: str, limit: int | None = MAX_HANDOFF_CHARS) -> str:
    cap = _handoff_limit(limit)
    if len(text) <= cap:
        return text
    return text[:cap].rstrip(";,_ ")


def specialist_payload(specialist_id: str = DEFAULT_SPECIALIST_AGENT_ID) -> dict[str, str]:
    """Describe the specialist used for a HOT_SWAP_SOL recommendation."""
    agent_id = _clean_token(specialist_id, DEFAULT_SPECIALIST_AGENT_ID)
    model = agent_id.split(":", 1)[1] if ":" in agent_id else agent_id
    return {"agentId": agent_id, "model": model}


def suggest_compact_handoff(
    decision: SwapHazardDecision,
    worker: dict[str, Any] | None = None,
    *,
    specialist_id: str = DEFAULT_SPECIALIST_AGENT_ID,
    limit: int = MAX_HANDOFF_CHARS,
) -> str:
    """Build a bounded replacement handoff beginning with ``replaces=<id>``.

    The hint intentionally carries identifiers, action mode, specialist, and hazard
    signal names only. It does not copy prompts, free-form reasons, file contents, or
    other potentially sensitive worker text.
    """
    if decision.action not in REPLACEMENT_ACTIONS:
        return ""
    w = worker if isinstance(worker, dict) else {}
    run_id = _clean_token(decision.run_id or w.get("run_id") or decision.worker or "unknown")
    parts = [f"replaces={run_id}"]
    if decision.action == "HOT_SWAP_SOL":
        parts.append("mode=hot_swap_sol")
        parts.append(f"specialist={_clean_token(specialist_id, DEFAULT_SPECIALIST_AGENT_ID)}")
    else:
        parts.append("mode=compact_respawn")
    signals = [_clean_token(sig, "", 96) for sig in (decision.signals or [])[:10] if str(sig).strip()]
    if signals:
        parts.append("signals=" + ",".join(signals))
    parts.append("scope_only")
    return _fit_handoff("; ".join(parts), limit)


def evaluate_rebalance_hazard(
    worker: dict[str, Any] | None = None,
    status_row: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    *,
    signals: dict[str, Any] | None = None,
    remaining_budget_sec: float = 1800.0,
    specialist_id: str = DEFAULT_SPECIALIST_AGENT_ID,
    handoff_limit: int = MAX_HANDOFF_CHARS,
) -> SwapHazardDecision:
    """Evaluate rebalancer-shaped inputs as a ``SwapHazardDecision``.

    ATIF normalization and EV math stay in ``scripts.orch.swap_hazard`` /
    ``scripts.orch.dyn.pacing_hazard``. This bridge only adds the handoff contract.
    """
    decision = evaluate_swap_hazard(
        worker,
        status_row,
        telemetry,
        signals=signals,
        remaining_budget_sec=remaining_budget_sec,
    )
    decision.compressed_context_hint = suggest_compact_handoff(
        decision,
        worker,
        specialist_id=specialist_id,
        limit=handoff_limit,
    )
    return decision


def map_hazard_to_rebalancer_action(
    hazard_action: str,
    legacy_action: str = "",
    state: str = "",
) -> str:
    """Map hazard-kernel vocabulary into existing rebalancer action vocabulary."""
    hazard = str(hazard_action or "").upper()
    legacy = str(legacy_action or "").upper()
    live_state = str(state or "").upper()
    if hazard in INVARIANT_BLOCK_ACTIONS:
        return hazard
    if hazard == "VERIFY_FIRST":
        return "VERIFY_UNCONFIRMED_DONE"
    if hazard == "COMPACT_RESPAWN":
        if legacy in ("COMPACT_AND_RESPAWN", "RECOMMEND_COMPACT_REPLACE"):
            return legacy
        if live_state in _TERMINAL_LIKE_STATES:
            return "COMPACT_AND_RESPAWN"
        return "RECOMMEND_COMPACT_REPLACE"
    if hazard == "HOT_SWAP_SOL":
        return "ESCALATE_SOL"
    return legacy


def decision_to_enrichment(
    decision: SwapHazardDecision,
    *,
    legacy_action: str = "",
    rebalancer_action: str = "",
    opt_in: bool = False,
    invariant_override: bool = False,
    specialist_id: str = DEFAULT_SPECIALIST_AGENT_ID,
) -> dict[str, Any]:
    """Serialize a decision with the bridge metadata consumed by fleet reports."""
    row = decision.to_dict()
    row["schemaVersion"] = BRIDGE_SCHEMA_VERSION
    row["legacyAction"] = legacy_action
    row["dynamicAction"] = decision.action
    row["rebalancerAction"] = rebalancer_action or legacy_action
    row["optIn"] = bool(opt_in)
    row["invariantOverride"] = bool(invariant_override)
    row["handoffChars"] = len(decision.compressed_context_hint or "")
    if decision.action == "HOT_SWAP_SOL":
        row["specialist"] = specialist_payload(specialist_id)
    return row


def enrich_rebalance_health(
    worker: dict[str, Any],
    status_row: dict[str, Any] | None,
    legacy_health: dict[str, Any] | None,
    telemetry: dict[str, Any] | None = None,
    *,
    opt_in: bool = False,
    remaining_budget_sec: float = 1800.0,
    specialist_id: str = DEFAULT_SPECIALIST_AGENT_ID,
    handoff_limit: int = MAX_HANDOFF_CHARS,
) -> dict[str, Any]:
    """Return a copy of a rebalancer health row annotated with hazard evidence.

    Default mode is non-invasive: the legacy top-level action is preserved except for
    fail-closed invariant blocks. With ``opt_in=True``, a dynamic replacement verdict
    may upgrade an otherwise in-flight row to the corresponding legacy rebalancer
    action while protected deterministic actions still win.
    """
    out = dict(legacy_health or {})
    legacy_action = str(out.get("action") or "")
    s = status_row if isinstance(status_row, dict) else {}
    state = str(out.get("state") or s.get("state") or (worker or {}).get("state") or "").upper()
    decision = evaluate_rebalance_hazard(
        worker,
        status_row,
        telemetry,
        remaining_budget_sec=remaining_budget_sec,
        specialist_id=specialist_id,
        handoff_limit=handoff_limit,
    )

    invariant_override = False
    applied_dynamic = False
    if decision.action in INVARIANT_BLOCK_ACTIONS:
        out["action"] = decision.action
        out["readyToRespawn"] = False
        out["retrySafe"] = False
        invariant_override = True
    elif decision.action == "VERIFY_FIRST":
        out["action"] = "VERIFY_UNCONFIRMED_DONE"
        out["readyToRespawn"] = False
        invariant_override = True
    elif opt_in and legacy_action not in PROTECTED_LEGACY_ACTIONS and decision.action in REPLACEMENT_ACTIONS:
        mapped = map_hazard_to_rebalancer_action(decision.action, legacy_action, state)
        if mapped and mapped != legacy_action:
            out["action"] = mapped
            out["readyToRespawn"] = False
            out["retrySafe"] = False
            applied_dynamic = True

    final_action = str(out.get("action") or legacy_action)
    out["swapHazard"] = decision_to_enrichment(
        decision,
        legacy_action=legacy_action,
        rebalancer_action=final_action,
        opt_in=opt_in,
        invariant_override=invariant_override,
        specialist_id=specialist_id,
    )
    out["dynamicBridge"] = {
        "schemaVersion": BRIDGE_SCHEMA_VERSION,
        "optIn": bool(opt_in),
        "applied": applied_dynamic,
        "legacyAction": legacy_action,
        "hazardAction": decision.action,
        "rebalancerAction": final_action,
        "handoffChars": len(decision.compressed_context_hint or ""),
    }
    return out


# Descriptive aliases keep the bridge easy to discover without owning a second implementation.
evaluate_worker_hazard = evaluate_rebalance_hazard
enrich_health = enrich_rebalance_health


__all__ = [
    "BRIDGE_SCHEMA_VERSION",
    "DEFAULT_SPECIALIST_AGENT_ID",
    "INVARIANT_BLOCK_ACTIONS",
    "MAX_HANDOFF_CHARS",
    "PROTECTED_LEGACY_ACTIONS",
    "REPLACEMENT_ACTIONS",
    "decision_to_enrichment",
    "enrich_health",
    "enrich_rebalance_health",
    "evaluate_rebalance_hazard",
    "evaluate_worker_hazard",
    "map_hazard_to_rebalancer_action",
    "specialist_payload",
    "suggest_compact_handoff",
]
