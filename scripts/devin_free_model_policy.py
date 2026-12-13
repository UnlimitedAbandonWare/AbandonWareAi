"""Select a Devin model from a caller-supplied Free catalog snapshot."""

import json
import os
import re
from datetime import datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Literal, TypedDict


# datetime.fromisoformat can normalize out-of-range offset minutes.
_ISO_OFFSET = re.compile(r"(?:Z|[+-](?:[01][0-9]|2[0-3])(?::?[0-5][0-9])?)\Z")
DEFAULT_MANAGED_MODEL = "swe-2-1-max"
MANAGED_MODEL_FAMILIES = {
    DEFAULT_MANAGED_MODEL: "swe-2-1",
    "swe-2-max": "swe-2",
    "swe-2-flash-max": "swe-2-flash",
}


def managed_model_settings(config_file=None):
    if config_file is None:
        config_file = (Path(os.environ.get("USERPROFILE", str(Path.home()))) /
                       "grokbot-tools/devin-dispatch/dispatch.config.json")
    try:
        document = json.loads(Path(config_file).read_text(encoding="utf-8-sig"))
        policy = document["managedLocalModel"]
        model = policy["model"]
        cutoff = policy["freeUntilExclusive"]
        if model in MANAGED_MODEL_FAMILIES and policy["paidFallback"] is False:
            if model == DEFAULT_MANAGED_MODEL and cutoff is None:
                return model, None
            return model, _expiry(cutoff)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None, None


def managed_model_id():
    return managed_model_settings()[0] or DEFAULT_MANAGED_MODEL


def _managed_runtime_policy():
    root = Path(os.environ.get("USERPROFILE") or Path.home()) / "grokbot-tools/devin-dispatch"
    spec = spec_from_file_location("managed_devin_eligibility", root / "swe21_policy.py")
    if spec is None or spec.loader is None:
        raise ImportError("Managed Devin policy unavailable")
    policy = module_from_spec(spec)
    spec.loader.exec_module(policy)
    return policy


def managed_candidate_models():
    """Read the canonical eligibility projection without contacting Devin."""
    try:
        policy = _managed_runtime_policy()
        configured = policy.load_managed_policy()
        return tuple(model for model in policy.ALLOWED_MANAGED_MODELS
                     if not policy.managed_eligibility(model, policy=configured)[0])
    except (ImportError, OSError, ValueError):
        return (DEFAULT_MANAGED_MODEL,)


def managed_cached_free_models(models, cache_path):
    try:
        policy = _managed_runtime_policy()
        entries = [(model, policy.read_cached_model_entry(model, cache_path=cache_path)) for model in models]
    except (ImportError, OSError, ValueError):
        return []
    return [model for model, entry in entries if isinstance(entry, dict) and entry.get("free") is True
            and entry.get("costTier") == "Free" and entry.get("familyUid") == MANAGED_MODEL_FAMILIES.get(model)]


def exact_free_model(catalog, model):
    if model not in MANAGED_MODEL_FAMILIES:
        return False
    try:
        if model not in _free_models(catalog):
            return False
    except ValueError:
        return False
    return any(family.get("family_uid") == MANAGED_MODEL_FAMILIES[model] and
               any(variant["model_uid"] == model for variant in family["variants"])
               for family in catalog["families"])


class Selection(TypedDict):
    model: str | None
    phase: Literal["max", "flash", "fallback"]
    reason: str
    valid_until: datetime | None


def _expiry(value: object) -> datetime:
    if not isinstance(value, str) or not _ISO_OFFSET.search(value.partition("T")[2]):
        raise ValueError("Expected an ISO datetime with a UTC offset")
    return datetime.fromisoformat(value)


def _nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _model_ids(value: object) -> list[str]:
    if not isinstance(value, list) or any(not _nonempty_text(uid) for uid in value):
        raise ValueError("Expected a list of model UIDs")
    return value


def _free_models(catalog: object) -> set[str]:
    if not isinstance(catalog, dict) or not isinstance(catalog.get("families"), list):
        raise ValueError("invalid_catalog")

    tiers: dict[str, str] = {}
    for family in catalog["families"]:
        if not isinstance(family, dict) or not isinstance(family.get("variants"), list):
            raise ValueError("invalid_catalog")
        for variant in family["variants"]:
            if not isinstance(variant, dict):
                raise ValueError("invalid_catalog")
            uid, tier = variant.get("model_uid"), variant.get("cost_tier")
            if not _nonempty_text(uid) or not _nonempty_text(tier):
                raise ValueError("invalid_catalog")
            if uid in tiers:
                raise ValueError("duplicate_model_uid")
            tiers[uid] = tier
    return {uid for uid, tier in tiers.items() if tier == "Free"}


def select_model(policy: object, catalog: object, now: datetime) -> Selection:
    """Use the active window's first eligible model from the supplied snapshot."""
    result: Selection = {
        "model": None, "phase": "fallback", "reason": "invalid_policy", "valid_until": None,
    }
    if not isinstance(now, datetime) or now.utcoffset() is None:
        result["reason"] = "invalid_now"
        return result
    if not isinstance(policy, dict) or policy.get("paidFallback") is not False:
        return result
    try:
        max_until = _expiry(policy.get("maxUntilExclusive"))
        flash_until = _expiry(policy.get("flashUntilExclusive"))
        max_models = _model_ids(policy.get("maxModels"))
        flash_models = _model_ids(policy.get("flashModels"))
        fallback_models = _model_ids(policy.get("fallbackModels"))
    except ValueError:
        return result
    if max_until > flash_until:
        return result

    if now < max_until:
        result["phase"], result["valid_until"] = "max", max_until
        ordered_models = max_models
    elif now < flash_until:
        result["phase"], result["valid_until"] = "flash", flash_until
        ordered_models = flash_models
    else:
        ordered_models = fallback_models

    try:
        free_models = _free_models(catalog)
    except ValueError as exc:
        result["reason"] = str(exc)
        return result
    if result["phase"] == "fallback":
        free_models.difference_update(flash_models)

    for uid in ordered_models:
        if uid in free_models:
            result["model"], result["reason"] = uid, "selected"
            return result
    result["reason"] = "no_free_model"
    return result


def select_model_elastic(
    policy: object,
    catalog: object,
    now: datetime,
    *,
    live_catalog_fn=None,
) -> dict:
    """Elastic Free-model selection: after window expiry, re-verify live catalog Free tier before blocking.

    Never disables Devin solely by calendar date if a live catalog snapshot still lists
    an eligible model with cost_tier == 'Free', and never falls back to paid tiers.
    """
    base = dict(select_model(policy, catalog, now))
    base["paidFallbackBlocked"] = True
    if base.get("model"):
        base["elasticPostWindow"] = False
        return base
    if base.get("reason") not in ("no_free_model",):
        base["elasticPostWindow"] = False
        return base
    if not isinstance(policy, dict) or policy.get("paidFallback") is not False:
        return base
    live_cat = live_catalog_fn() if callable(live_catalog_fn) else catalog
    try:
        free_models = _free_models(live_cat)
    except ValueError:
        base["reason"] = "post_window_probe_unavailable"
        base["elasticPostWindow"] = True
        return base
    candidates = list(policy.get("maxModels") or []) + list(policy.get("flashModels") or []) + list(policy.get("fallbackModels") or [])
    for uid in candidates:
        if uid in free_models:
            return {
                "model": uid,
                "phase": "max" if uid in (policy.get("maxModels") or []) else "fallback",
                "reason": "free_live_reverified_post_window",
                "valid_until": None,
                "paidFallbackBlocked": True,
                "elasticPostWindow": True,
            }
    base["reason"] = "post_window_not_free"
    base["elasticPostWindow"] = True
    return base
