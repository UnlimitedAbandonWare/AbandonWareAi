#!/usr/bin/env python3
"""Provider availability and exact-model routing for Agent Eye.

Decisions are advisory. The native dispatchers own admission, reservations,
and cooldown recovery. Refresh the input observations before a new decision.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

DEVIN_FREE_MODEL = "swe-2-1-max"
SOL62_MODEL = "gpt-6.2-sol"
SOL61_MODEL = "gpt-6.1-sol"
DEFAULT_MODEL_ORDER = (DEVIN_FREE_MODEL, SOL62_MODEL)
_DEVIN_MODELS = (DEVIN_FREE_MODEL, "swe-2-max", "swe-2-flash-max")
_SOL_MODELS = (SOL62_MODEL, SOL61_MODEL)
_PROVIDERS = {**dict.fromkeys(_DEVIN_MODELS, "devin"), **dict.fromkeys(_SOL_MODELS, "codex")}
_COOLDOWN_REASONS = ("account_cooldown_wait", "model_cooldown_wait")


@dataclass(frozen=True)
class ModelAvailability:
    available_slots: int
    reason: str
    cooldown_until_utc: str | None = None


@dataclass(frozen=True)
class RouteDecision:
    status: Literal["READY", "WAIT", "BLOCKED"]
    requested_model: str | None
    selected_model: str | None
    reason: str
    candidate_model: str | None = None
    provider: str | None = None
    cooldown_until_utc: str | None = None


def _row(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _utc_deadline(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (OverflowError, ValueError):
        return None


def _devin_availability(
    capacity: Mapping[str, object], model: str, in_flight: int | None, free_verified: bool,
) -> ModelAvailability:
    if capacity.get("model") != model:
        return ModelAvailability(0, "devin_model_unobserved")

    account = _row(capacity.get("admission"))
    model_gate = _row(_row(account.get("models")).get(model))
    recovery = _row(account.get("recovery") or capacity.get("recovery"))
    reason = capacity.get("reason")
    if reason == "auth_hold" or account.get("authHold") is True:
        return ModelAvailability(0, "auth_hold")

    cooldown_gates = [gate for gate in (account, model_gate) if gate.get("state") in _COOLDOWN_REASONS]
    if cooldown_gates or reason in _COOLDOWN_REASONS:
        deadlines = [_utc_deadline(gate.get("dueUtc")) for gate in cooldown_gates]
        if not cooldown_gates:
            deadlines.append(_utc_deadline(capacity.get("cooldownUntilUtc")))
        latest = max((deadline for deadline in deadlines if deadline is not None), default=None)
        cooldown_reason = str(cooldown_gates[0]["state"]) if cooldown_gates else str(reason)
        return ModelAvailability(0, cooldown_reason, latest.isoformat() if latest else None)

    if (reason == "free_recovery_wait" or recovery.get("probePending") is True
            or account.get("state") == "account_recovery_unconfirmed"
            or model_gate.get("state") == "model_recovery_unconfirmed"):
        return ModelAvailability(0, "free_recovery_wait")
    if reason == "free_window_expired_recheck_required":
        return ModelAvailability(0, "free_window_expired_recheck_required")
    if free_verified is not True:
        return ModelAvailability(0, "free_tier_unverified")

    cap = _count(capacity.get("effectiveModelCap"))
    running = _count(in_flight)
    if (cap is None or running is None or reason == "state_unconfirmed"
            or capacity.get("stateUnconfirmed") is True or account.get("stateUnconfirmed") is True
            or account.get("state") == "unknown" or model_gate.get("state") == "unknown"):
        return ModelAvailability(0, "devin_capacity_unobserved")
    slots = max(0, cap - running)
    return ModelAvailability(slots, "available" if slots else "no_devin_slot")


def _codex_availability(
    catalog: Mapping[str, object], model: str, available_slots: int | None,
) -> ModelAvailability:
    models = catalog.get("models")
    if not isinstance(models, Mapping) or not models:
        return ModelAvailability(0, "codex_catalog_unobserved")
    if _row(models.get(model)).get("registered") is not True:
        return ModelAvailability(0, "codex_model_unregistered")
    slots = _count(available_slots)
    if slots is None:
        return ModelAvailability(0, "codex_capacity_unobserved")
    return ModelAvailability(slots, "available" if slots else "no_codex_slot")


def build_provider_availability(
    devin_capacity: Mapping[str, object] | None,
    *,
    devin_in_flight: int | None,
    devin_free_verified: bool,
    sol_catalog: Mapping[str, object] | None,
    codex_available_slots: int | None,
) -> dict[str, ModelAvailability]:
    """Project one dispatcher capacity receipt and the Codex admission/catalog views.

    Use ``read_live_dispatcher_capacity`` for the named Devin model, its
    in-flight count for the same capacity scope, and the native Free-policy
    verdict for that exact model. Use ``inspect_registered_sol_models`` and
    the available Codex slots after existing admission limits and reserves.
    Both SOL models share those slots.
    """
    availability = {
        model: _devin_availability(_row(devin_capacity), model, devin_in_flight, devin_free_verified)
        for model in _DEVIN_MODELS
    }
    availability.update({
        model: _codex_availability(_row(sol_catalog), model, codex_available_slots)
        for model in _SOL_MODELS
    })
    return availability


def select_provider_route(
    availability: Mapping[str, ModelAvailability],
    *,
    requested_model: str | None = None,
    model_order: Sequence[str] = DEFAULT_MODEL_ORDER,
    allow_alternates: bool = False,
) -> RouteDecision:
    """Evaluate an exact pin or the caller's ordered automatic routing policy."""
    if requested_model not in (None, "", "auto", "default"):
        if requested_model not in _PROVIDERS:
            return RouteDecision("BLOCKED", requested_model, None, "unsupported_explicit_model")
        candidates = (requested_model,)
    else:
        candidates = tuple(model_order if allow_alternates is True else model_order[:1])
        if not candidates or any(model not in _PROVIDERS for model in candidates):
            return RouteDecision("BLOCKED", requested_model, None, "invalid_model_order")

    for model in candidates:
        state = availability.get(model, ModelAvailability(0, "model_availability_unobserved"))
        if state.reason == "auth_hold":
            return RouteDecision("BLOCKED", requested_model, None, state.reason, model, _PROVIDERS[model])
        if state.available_slots > 0:
            return RouteDecision("READY", requested_model, model, "available", model, _PROVIDERS[model])

    primary = candidates[0]
    state = availability.get(primary, ModelAvailability(0, "model_availability_unobserved"))
    return RouteDecision(
        "WAIT", requested_model, None, state.reason, primary, _PROVIDERS[primary], state.cooldown_until_utc,
    )


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _self_test() -> None:
    catalog = {"models": {model: {"registered": True} for model in (SOL62_MODEL, SOL61_MODEL)}}
    native = {"model": DEVIN_FREE_MODEL, "effectiveModelCap": 3, "reason": "canonical_ramp"}

    def observe(capacity=native, *, running=1, free=True, sol_slots=1, registry=catalog):
        return build_provider_availability(
            capacity, devin_in_flight=running, devin_free_verified=free,
            sol_catalog=registry, codex_available_slots=sol_slots,
        )

    available = observe()
    _check(available[DEVIN_FREE_MODEL].available_slots == 2, "Devin ramp cap minus running")
    _check(select_provider_route(available).selected_model == DEVIN_FREE_MODEL, "default Devin")
    _check(select_provider_route(available, requested_model=SOL61_MODEL).selected_model == SOL61_MODEL,
           "explicit SOL 6.1")
    exhausted = observe(running=4)
    _check(exhausted[DEVIN_FREE_MODEL].available_slots == 0, "over-cap occupancy clamps to zero")
    _check(select_provider_route(exhausted).reason == "no_devin_slot", "no implicit alternate")
    _check(select_provider_route(exhausted, allow_alternates=True).selected_model == SOL62_MODEL,
           "opt-in default alternate")
    _check(select_provider_route(exhausted, model_order=(DEVIN_FREE_MODEL, SOL61_MODEL),
                                 allow_alternates=True).selected_model == SOL61_MODEL,
           "use only the alternate selected by the caller")
    _check(select_provider_route(available, model_order=(SOL61_MODEL, SOL62_MODEL)).selected_model == SOL61_MODEL,
           "preserve SOL-first order")

    deadline = "2040-01-01T00:00:00+00:00"
    for scope in ("account", "model"):
        gate = {"state": f"{scope}_cooldown_wait", "dueUtc": deadline}
        admission = gate if scope == "account" else {"models": {DEVIN_FREE_MODEL: gate}}
        cooling = observe({**native, "admission": admission})
        pinned = select_provider_route(cooling, requested_model=DEVIN_FREE_MODEL, allow_alternates=True)
        _check(pinned.requested_model == DEVIN_FREE_MODEL and pinned.selected_model is None
               and pinned.reason == f"{scope}_cooldown_wait" and pinned.cooldown_until_utc == deadline,
               f"{scope} cooldown preserves the explicit Devin model")

    recovery = observe({**native, "reason": "free_recovery_wait", "cooldownUntilUtc": "2000-01-01T00:00:00Z"})
    _check(select_provider_route(recovery).reason == "free_recovery_wait", "elapsed cooldown is not recovery")
    auth_hold = observe({**native, "reason": "auth_hold"})
    _check(select_provider_route(auth_hold, allow_alternates=True).status == "BLOCKED", "honor auth hold")
    _check(select_provider_route(observe(free=False)).reason == "free_tier_unverified", "require Free proof")
    _check(select_provider_route(observe(running=None)).reason == "devin_capacity_unobserved", "unknown occupancy")

    only_sol62 = {"models": {SOL62_MODEL: {"registered": True}}}
    pinned = select_provider_route(observe(registry=only_sol62), requested_model=SOL61_MODEL, allow_alternates=True)
    _check(pinned.requested_model == SOL61_MODEL and pinned.selected_model is None
           and pinned.reason == "codex_model_unregistered", "unregistered explicit SOL does not switch versions")
    _check(select_provider_route(observe(sol_slots=0), requested_model=SOL62_MODEL).reason == "no_codex_slot",
           "Codex registration alone does not confer a slot")
    _check(select_provider_route(observe(registry=None), requested_model=SOL62_MODEL).reason == "codex_catalog_unobserved",
           "missing model catalog does not imply registration")
    pinned = select_provider_route(available, requested_model="swe-2-1-lightning", allow_alternates=True)
    _check(pinned.status == "BLOCKED" and pinned.requested_model == "swe-2-1-lightning"
           and pinned.selected_model is None, "unsupported paid model is not substituted")
    legacy = "swe-2-max"
    legacy_state = observe({**native, "model": legacy})
    _check(select_provider_route(legacy_state, requested_model=legacy).selected_model == legacy,
           "verified legacy Free designation is preserved")
    _check(select_provider_route(legacy_state).selected_model is None, "legacy observation cannot admit promo model")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
    print("PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
