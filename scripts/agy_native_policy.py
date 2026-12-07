"""Native development preferences for the official Antigravity and Codex Desktop clients.

The caller supplies an observed usage receipt. The policy neither queries nor starts a client.
A recommendation never changes campaign ownership.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

COMMANDER_THRESHOLD_PCT = 30
CARBON = "gemini-4-carbon"
HYDROGEN = "gemini-4-hydrogen"
CODEX_SOL = "gpt-6.2-sol"
OBSERVATION_SOURCES = ("official-usage", "official-picker", "local-receipt")
_NEON_EFFORT = r"low|medium|high|xhigh|extra(?:[-_ ]high)?"
_EXCLUDED_NATIVE_MODEL = re.compile(
    r"(?:^|[:/])gemini[-_ ]4[-_ ]neon(?:$|[-_ .(])"
    rf"|^agy:neon(?:[-_ ](?:(?:{_NEON_EFFORT})|\((?:{_NEON_EFFORT})\)))?$",
    re.IGNORECASE,
)


def native_model_excluded(*identifiers: str) -> bool:
    """Match retired native Gemini model IDs, including historical capability aliases."""
    return any(_EXCLUDED_NATIVE_MODEL.search(str(value or "").strip()) for value in identifiers)


def default_orchestrator_pair() -> dict[str, str]:
    return {"requestedModel": CARBON, "requestedPlannerEffort": "high", "requestedExecutorModel": HYDROGEN}


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def capture_current_observation(value: Any, *, now: datetime) -> dict:
    """Timestamp an operator's direct one-shot observation in the current command."""
    if (not isinstance(value, dict) or value.get("source") not in OBSERVATION_SOURCES
            or "observedAtUtc" in value or "validUntilUtc" in value):
        raise ValueError("invalid-current-native-observation")
    return {**value, "observedAtUtc": now.isoformat()}


def _current_observation(value: Any, now: datetime, observed_now: bool) -> dict:
    if not isinstance(value, dict) or value.get("source") not in OBSERVATION_SOURCES:
        return {}
    observed = _parse_time(value.get("observedAtUtc"))
    expires = _parse_time(value.get("validUntilUtc"))
    if observed_now and observed == now and "validUntilUtc" not in value:
        return value
    return value if observed is not None and expires is not None and observed <= now < expires else {}


def _remaining_pct(observation: dict) -> int | float | None:
    values = [observation.get(key) for key in ("fiveHourRemainingPct", "weeklyRemainingPct")]
    valid = [value for value in values if type(value) in (int, float) and 0 <= value <= 100]
    return min(valid, default=None)


def evaluate_native_policy(
    observation: dict | None = None, *, current_commander: str = "agy",
    safe_boundary: bool = False, bounded_work: bool = False, now: datetime | None = None,
    observed_now: bool = False,
) -> dict[str, Any]:
    """Use the most limiting valid observed window and keep the owner while usage is unknown."""
    if current_commander not in ("agy", "codex"):
        raise ValueError("unknown-native-commander")
    obs = _current_observation(observation, now or datetime.now(timezone.utc), observed_now)
    remaining = _remaining_pct(obs)
    carbon = obs.get("carbonAvailable")
    hydrogen = obs.get("hydrogenAvailable")
    exhausted = obs.get("sharedGeminiExhausted") is True or remaining == 0
    hydrogen_allowed = hydrogen is not False and not exhausted

    owner = current_commander
    if exhausted:
        owner, reason = "codex", "shared_gemini_exhausted"
    elif carbon is False:
        owner, reason = "codex", "carbon_unavailable"
    elif remaining is None:
        reason = "quota_unknown"
    elif remaining < COMMANDER_THRESHOLD_PCT:
        owner, reason = "codex", "quota_below_threshold"
    elif owner == "codex":
        if safe_boundary and carbon is True:
            owner, reason = "agy", "quota_recovered_safe_boundary"
        else:
            reason = "retain_codex_until_safe_recovery"
    else:
        reason = "quota_above_or_at_threshold"

    model = CARBON if owner == "agy" else CODEX_SOL
    if bounded_work and hydrogen_allowed and (owner == "agy" or hydrogen is True):
        model = HYDROGEN
    return {
        "recommendedCommander": owner,
        "remainingPct": remaining,
        "requestedModel": model,
        "hydrogenAllowed": hydrogen_allowed,
        "reason": reason,
    }
