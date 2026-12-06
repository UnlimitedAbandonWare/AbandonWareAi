"""Deterministic 100-point value scorer for legacy component refinement.

The scorer consumes measurements that callers have already collected. It never
probes a live system and never fabricates missing evidence: absent or explicitly
unmeasured inputs contribute zero conservative points, are reported as
UNMEASURED, and block deletion authorization.
"""

from __future__ import annotations

import argparse
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping


RUBRIC_VERSION = "legacy-refinement-value-rubric-v1"
UNMEASURED = "UNMEASURED"
MEASURED = "MEASURED"
DEFAULT_NEUTRAL = "DEFAULT_NEUTRAL"

KEEP_CORE = "KEEP_CORE"
IMPROVE = "IMPROVE"
EXTRACT_CONSOLIDATE_ISOLATE = "EXTRACT/CONSOLIDATE/ISOLATE"
REMOVE_CANDIDATE = "REMOVE_CANDIDATE"

DIMENSIONS = (
    {"key": "functional_contribution", "label": "functional contribution", "max_points": 25},
    {"key": "perf_improvement", "label": "perf improvement", "max_points": 20},
    {"key": "stability_reliability", "label": "stability/reliability", "max_points": 20},
    {"key": "composability_synergy", "label": "composability/synergy", "max_points": 15},
    {"key": "maintainability", "label": "maintainability", "max_points": 10},
    {"key": "reusability", "label": "reusability", "max_points": 10},
)
DIMENSION_KEYS = tuple(dimension["key"] for dimension in DIMENSIONS)
MAX_SCORE = sum(dimension["max_points"] for dimension in DIMENSIONS)

HARD_VETO_KEYS = (
    "required_dependency",
    "security",
    "data_integrity",
    "rollback_viability",
)

METRIC_ALIASES = {
    "functional_contribution": ("functional_contribution", "functional contribution", "functionality"),
    "perf_improvement": ("perf_improvement", "perf improvement", "performance_improvement", "performance improvement"),
    "stability_reliability": ("stability_reliability", "stability/reliability", "stability", "reliability"),
    "composability_synergy": ("composability_synergy", "composability/synergy", "composability", "synergy"),
    "maintainability": ("maintainability",),
    "reusability": ("reusability",),
}

HARD_VETO_ALIASES = {
    "required_dependency": ("required_dependency", "required dependency", "required_dependencies"),
    "security": ("security", "security_risk", "security risk"),
    "data_integrity": ("data_integrity", "data integrity", "data_integrity_risk"),
    "rollback_viability": ("rollback_viability", "rollback viability", "rollback"),
}

POINT_QUANTUM = Decimal("0.01")
_MISSING = object()
_UNMEASURED_TOKENS = {"", "unmeasured", "unknown", "missing", "not_measured", "n_a", "na"}
_PASS_TOKENS = {"pass", "passed", "ok", "clear", "safe", "true"}
_FAIL_TOKENS = {"fail", "failed", "block", "blocked", "veto", "unsafe", "false"}


def _normalize_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def _lookup(mapping: Mapping[str, Any], aliases: tuple[str, ...]) -> Any:
    normalized = {_normalize_key(key): value for key, value in mapping.items()}
    for alias in aliases:
        key = _normalize_key(alias)
        if key in normalized:
            return normalized[key]
    return _MISSING


def _decimal(value: Any, label: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be numeric, not boolean")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} must be numeric") from exc
    if not result.is_finite():
        raise ValueError(f"{label} must be finite")
    return result


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(POINT_QUANTUM, rounding=ROUND_HALF_UP)


def _number_out(value: Decimal) -> int | float:
    quantized = _quantize(value)
    if quantized == quantized.to_integral_value():
        return int(quantized)
    return float(quantized)


def _is_unmeasured_token(value: Any) -> bool:
    if value is None:
        return True
    return isinstance(value, str) and _normalize_key(value) in _UNMEASURED_TOKENS


def _evidence_from(mapping: Mapping[str, Any]) -> Any:
    for key in ("evidence", "evidence_ref", "source"):
        if key in mapping:
            return mapping[key]
    return None


def _metric_container(component: Mapping[str, Any]) -> Mapping[str, Any]:
    for key in ("scores", "metrics", "breakdown", "rubric"):
        value = component.get(key)
        if isinstance(value, Mapping):
            return value
    return component


def _veto_container(component: Mapping[str, Any]) -> Mapping[str, Any]:
    for key in ("hard_vetoes", "hardVetoes", "veto_gates", "gates"):
        value = component.get(key)
        if isinstance(value, Mapping):
            return value
    return {}


def _parse_point_measurement(raw: Any, label: str, max_points: int) -> tuple[Decimal | None, bool, Any]:
    evidence = None
    value = raw
    if raw is _MISSING or _is_unmeasured_token(raw):
        return None, False, evidence

    if isinstance(raw, Mapping):
        evidence = _evidence_from(raw)
        status = raw.get("status")
        if raw.get("measured") is False or (status is not None and _normalize_key(status) in _UNMEASURED_TOKENS):
            return None, False, evidence
        value = _MISSING
        for field in ("points", "score", "value", "raw_points"):
            if field in raw:
                value = raw[field]
                break
        if value is _MISSING or _is_unmeasured_token(value):
            return None, False, evidence

    points = _decimal(value, label)
    maximum = Decimal(max_points)
    if points < 0 or points > maximum:
        raise ValueError(f"{label} must be between 0 and {max_points} points")
    return _quantize(points), True, evidence


def _parse_amplifier(raw: Any) -> tuple[Decimal | None, bool, Any]:
    evidence = None
    value = raw
    if raw is _MISSING or _is_unmeasured_token(raw):
        return None, False, evidence

    if isinstance(raw, Mapping):
        evidence = _evidence_from(raw)
        status = raw.get("status")
        if raw.get("measured") is False or (status is not None and _normalize_key(status) in _UNMEASURED_TOKENS):
            return None, False, evidence
        value = _MISSING
        for field in ("multiplier", "amplifier", "factor", "value"):
            if field in raw:
                value = raw[field]
                break
        if value is _MISSING or _is_unmeasured_token(value):
            return None, False, evidence

    amplifier = _decimal(value, "synergy amplifier")
    if amplifier < 1:
        raise ValueError("synergy amplifier must be at least 1.0")
    return _quantize(amplifier), True, evidence


def _extract_synergy_amplifier(component: Mapping[str, Any]) -> dict[str, Any]:
    raw = _MISSING
    for key in ("synergy_amplifier", "synergyAmplifier"):
        if key in component:
            raw = component[key]
            break
    if raw is _MISSING:
        synergy = component.get("synergy")
        if isinstance(synergy, Mapping):
            raw = _lookup(synergy, ("amplifier", "multiplier", "factor"))
    if raw is _MISSING:
        amplifiers = component.get("amplifiers")
        if isinstance(amplifiers, Mapping):
            raw = _lookup(amplifiers, ("synergy", "composability_synergy"))

    if raw is _MISSING:
        return {
            "status": DEFAULT_NEUTRAL,
            "amplifier": Decimal("1"),
            "measured": True,
            "input_present": False,
            "evidence": None,
        }

    amplifier, measured, evidence = _parse_amplifier(raw)
    return {
        "status": MEASURED if measured else UNMEASURED,
        "amplifier": amplifier if measured else Decimal("1"),
        "measured": measured,
        "input_present": True,
        "evidence": evidence,
    }


def _parse_gate_status(raw: Any, gate: str) -> tuple[str, Any]:
    if raw is _MISSING or _is_unmeasured_token(raw):
        return UNMEASURED, None
    if isinstance(raw, bool):
        return ("PASS" if raw else "FAIL"), None
    if isinstance(raw, str):
        token = _normalize_key(raw)
        if token in _PASS_TOKENS:
            return "PASS", None
        if token in _FAIL_TOKENS:
            return "FAIL", None
        if token in _UNMEASURED_TOKENS:
            return UNMEASURED, None
        raise ValueError(f"{gate} hard-veto status is not recognized: {raw!r}")
    if not isinstance(raw, Mapping):
        raise ValueError(f"{gate} hard-veto status must be pass/fail/unmeasured evidence")

    evidence = _evidence_from(raw)
    if raw.get("measured") is False:
        return UNMEASURED, evidence
    if "status" in raw:
        status, _ = _parse_gate_status(raw["status"], gate)
        return status, evidence
    if "passed" in raw:
        return ("PASS" if raw["passed"] is True else "FAIL"), evidence
    for key in ("blocking", "veto"):
        if key in raw and isinstance(raw[key], bool):
            return ("FAIL" if raw[key] else "PASS"), evidence

    if gate == "required_dependency" and isinstance(raw.get("required"), bool):
        return ("FAIL" if raw["required"] else "PASS"), evidence
    if gate == "security":
        for key in ("risk", "vulnerable", "exploitable"):
            if isinstance(raw.get(key), bool):
                return ("FAIL" if raw[key] else "PASS"), evidence
    if gate == "data_integrity":
        for key in ("risk", "integrity_risk", "loss_possible"):
            if isinstance(raw.get(key), bool):
                return ("FAIL" if raw[key] else "PASS"), evidence
    if gate == "rollback_viability" and isinstance(raw.get("viable"), bool):
        return ("PASS" if raw["viable"] else "FAIL"), evidence
    return UNMEASURED, evidence


def _resolve_gate_status(vetoes: Mapping[str, Any], gate: str) -> tuple[str, Any]:
    """Use the most restrictive reported status across a gate's aliases."""
    aliases = {_normalize_key(alias) for alias in HARD_VETO_ALIASES[gate]}
    precedence = {"PASS": 0, UNMEASURED: 1, "FAIL": 2}
    # Sort aliases so reports with equal status always select the same evidence.
    outcomes = (
        _parse_gate_status(vetoes[key], gate)
        for key in sorted(vetoes, key=str)
        if _normalize_key(key) in aliases
    )
    return max(outcomes, key=lambda outcome: precedence[outcome[0]], default=(UNMEASURED, None))


def classify_score(total_score: Any) -> str:
    """Map a 0..100 rubric score to its exact score-band action."""
    score = _decimal(total_score, "total score")
    if score < 0 or score > MAX_SCORE:
        raise ValueError(f"total score must be between 0 and {MAX_SCORE}")
    if score >= 80:
        return KEEP_CORE
    if score >= 60:
        return IMPROVE
    if score >= 40:
        return EXTRACT_CONSOLIDATE_ISOLATE
    return REMOVE_CANDIDATE


def action_for_score(total_score: Any) -> str:
    """Compatibility alias for classify_score."""
    return classify_score(total_score)


def evaluate_component(component: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate one component mapping against the deterministic value rubric.

    Canonical input shape::

        {
            "component_id": "example",
            "scores": {"functional_contribution": 20, ...},
            "hard_vetoes": {"security": "pass", ...},
            "synergy_amplifier": {"multiplier": 1.5, "evidence": "..."},
        }

    Flat dimension keys are also accepted when no scores/metrics/breakdown
    mapping is present. Missing values are never inferred; they are UNMEASURED.
    """
    if not isinstance(component, Mapping):
        raise TypeError("component must be a mapping")

    metrics = _metric_container(component)
    vetoes = _veto_container(component)
    amplifier = _extract_synergy_amplifier(component)

    breakdown: dict[str, dict[str, Any]] = {}
    measured_dimensions: list[str] = []
    unmeasured_dimensions: list[str] = []
    total = Decimal("0")

    for dimension in DIMENSIONS:
        key = dimension["key"]
        label = dimension["label"]
        max_points = dimension["max_points"]
        raw = _lookup(metrics, METRIC_ALIASES[key])
        points, measured, evidence = _parse_point_measurement(raw, label, max_points)
        maximum = Decimal(max_points)

        entry: dict[str, Any] = {
            "label": label,
            "points": 0,
            "max_points": max_points,
            "measured": measured,
            "status": MEASURED if measured else UNMEASURED,
            "evidence": evidence,
        }

        if measured:
            assert points is not None
            contribution = points
            if key == "composability_synergy":
                raw_points = points
                uncapped = raw_points * amplifier["amplifier"]
                capped = uncapped > maximum
                contribution = maximum if capped else uncapped
                contribution = _quantize(contribution)
                entry.update({
                    "raw_points": _number_out(raw_points),
                    "amplifier": _number_out(amplifier["amplifier"]),
                    "uncapped_points": _number_out(uncapped),
                    "amplified_points": _number_out(contribution),
                    "cap_applied": capped,
                    "override_applied": contribution != raw_points,
                })
            entry["points"] = _number_out(contribution)
            total += contribution
            measured_dimensions.append(key)
        else:
            unmeasured_dimensions.append(key)
            if key == "composability_synergy":
                entry.update({
                    "raw_points": None,
                    "amplifier": _number_out(amplifier["amplifier"]),
                    "uncapped_points": None,
                    "amplified_points": 0,
                    "cap_applied": False,
                    "override_applied": False,
                })

        breakdown[key] = entry

    total = _quantize(total)
    action = classify_score(total)

    gates: dict[str, dict[str, Any]] = {}
    blocking_gates: list[str] = []
    unmeasured_gates: list[str] = []
    for gate in HARD_VETO_KEYS:
        status, evidence = _resolve_gate_status(vetoes, gate)
        gates[gate] = {
            "status": status,
            "measured": status != UNMEASURED,
            "blocking": status == "FAIL",
            "evidence": evidence,
        }
        if status == "FAIL":
            blocking_gates.append(gate)
        elif status == UNMEASURED:
            unmeasured_gates.append(gate)

    hard_veto_blocked = bool(blocking_gates or unmeasured_gates)
    hard_vetoes = {
        "all_measured": not unmeasured_gates,
        "all_passed": not blocking_gates and not unmeasured_gates,
        "blocked": hard_veto_blocked,
        "blocking": blocking_gates,
        "unmeasured": unmeasured_gates,
        "gates": gates,
    }

    composability = breakdown["composability_synergy"]
    synergy = {
        "status": amplifier["status"],
        "amplifier": _number_out(amplifier["amplifier"]),
        "applied_to": "composability_synergy",
        "input_present": amplifier["input_present"],
        "raw_points": composability["raw_points"],
        "uncapped_points": composability["uncapped_points"],
        "amplified_points": composability["amplified_points"],
        "cap_applied": composability["cap_applied"],
        "override_applied": composability["override_applied"],
        "evidence": amplifier["evidence"],
    }

    blockers: list[str] = []
    if action != REMOVE_CANDIDATE:
        blockers.append("score_band_not_remove_candidate")
    blockers.extend(f"hard_veto_fail:{gate}" for gate in blocking_gates)
    blockers.extend(f"hard_veto_unmeasured:{gate}" for gate in unmeasured_gates)
    blockers.extend(f"dimension_unmeasured:{dimension}" for dimension in unmeasured_dimensions)
    if amplifier["status"] == UNMEASURED:
        blockers.append("evidence_unmeasured:synergy_amplifier")

    unmeasured_blocked = bool(unmeasured_dimensions or unmeasured_gates or amplifier["status"] == UNMEASURED)
    deletion = {
        "authorized": action == REMOVE_CANDIDATE and not blockers,
        "blockers": blockers,
        "hard_veto_blocked": hard_veto_blocked,
        "unmeasured_blocked": unmeasured_blocked,
    }

    return {
        "rubric_version": RUBRIC_VERSION,
        "component_id": component.get("component_id", component.get("id", component.get("name"))),
        "max_score": MAX_SCORE,
        "total_score": _number_out(total),
        "score_basis": "measured_points_only_unmeasured_as_zero",
        "action": action,
        "score_band": action,
        "breakdown": breakdown,
        "measured_dimensions": measured_dimensions,
        "unmeasured_dimensions": unmeasured_dimensions,
        "synergy_amplifier": synergy,
        "hard_vetoes": hard_vetoes,
        "deletion": deletion,
    }


def evaluate_components(components: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [evaluate_component(component) for component in components]


def evaluate_payload(payload: Any) -> Any:
    if isinstance(payload, Mapping) and isinstance(payload.get("components"), list):
        return evaluate_components(payload["components"])
    if isinstance(payload, list):
        return evaluate_components(payload)
    if isinstance(payload, Mapping):
        return evaluate_component(payload)
    raise TypeError("input JSON must be a component object, a list, or an object with components")


def _load_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON file containing one component, a list, or {'components': [...]}")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args()

    result = evaluate_payload(_load_json(args.input))
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
        return

    rows = result if isinstance(result, list) else [result]
    for row in rows:
        print(
            f"{row['component_id'] or '<unnamed>'}: {row['total_score']}/{row['max_score']} "
            f"{row['action']} deletion_authorized={row['deletion']['authorized']}"
        )


if __name__ == "__main__":
    main()
