#!/usr/bin/env python3
"""Typed /v1/evaluate surface schema for the six dynamic-JEV orchestration questions.

The module is stdlib-only, Python 3.11 ``-B`` safe, UTF-8 safe, and fail-closed:
ZDR-named provider keys are never part of a valid request, the gateway provider
allow-list is exactly ``['typesafe-ai']``, probability distributions must be
consistent within ``EPSILON``, and transport failures use the repo's JEV reason
vocabulary.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import re
import sys
from types import MappingProxyType
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import jev_payload_guard  # noqa: E402
from scripts.orch.contracts import (  # noqa: E402
    JEV_ALLOWED_GATEWAY_PROVIDERS,
    JEV_MODEL_ID,
    JEV_QUESTION_IDS,
    JevQuestionSpec,
    validate_jev_request_wire,
)

EPSILON = 1e-6
QUESTION_TYPE = "choice"

PLAN_GATE_RE = re.compile(
    r"(?i)(?:zero[\s_-]*data[\s_-]*retention|\bzdr\b|\bplan\b|\bpro\b|\benterprise\b)"
)


@dataclass(frozen=True)
class JevQuestionDefinition:
    """Canonical typed definition for one orchestration question."""

    question_id: str
    instructions: str
    criteria: tuple[tuple[str, str], ...]

    def build(self) -> JevQuestionSpec:
        return JevQuestionSpec(
            question_id=self.question_id,
            q_type=QUESTION_TYPE,
            instructions=self.instructions,
            criteria=dict(self.criteria),
        )


_QUESTION_ROWS: tuple[JevQuestionDefinition, ...] = (
    JevQuestionDefinition(
        "route_strategy",
        "Select highest-EV execution route strategy.",
        (
            ("DEVIN_WORKER", "swe-2-1-max Devin workers"),
            ("CODEX_SOL", "Codex SOL 6.2 audit/core"),
            ("HYBRID_PARTY", "Multi-stage party"),
            ("LOCAL_HARNESS", "Focused local test harness"),
        ),
    ),
    JevQuestionDefinition(
        "task_success_likelihood",
        "Estimate first-pass completion likelihood.",
        (
            ("HIGH", "High >=0.75"),
            ("MEDIUM", "Moderate 0.45-0.75"),
            ("LOW", "Low <0.45"),
        ),
    ),
    JevQuestionDefinition(
        "parallel_vs_sequential",
        "Choose execution concurrency mode.",
        (
            ("SINGLE_AGENT", "Single agent"),
            ("PARALLEL_WAVE", "Concurrent wave"),
            ("STAGGERED_BATCH", "Staggered batch"),
            ("SEQUENTIAL_CHAIN", "Sequential chain"),
        ),
    ),
    JevQuestionDefinition(
        "swap_or_keep",
        "Decide whether an active worker continues, resets, or escalates.",
        (
            ("KEEP", "Continue worker"),
            ("SWAP_RESET", "Respawn fresh"),
            ("ESCALATE_SOL", "Escalate to SOL 6.2"),
        ),
    ),
    JevQuestionDefinition(
        "loadout_selection",
        "Pick minimal tailored skill/MCP/verify loadout.",
        (
            ("MINIMAL_FOCUSED", "Minimal read+verify"),
            ("STANDARD_PARTY", "Standard loadout"),
            ("FULL_SUPPORT", "Full pre-support+verify"),
        ),
    ),
    JevQuestionDefinition(
        "priority_recalibration",
        "Recalibrate queue priority by blocker pressure.",
        (
            ("KEEP_PRIORITY", "Maintain tier"),
            ("PROMOTE", "Promote blocker"),
            ("DEFER", "Defer behind unblocked"),
        ),
    ),
)

ORCHESTRATION_QUESTION_DEFINITIONS: Mapping[str, JevQuestionDefinition] = MappingProxyType(
    {row.question_id: row for row in _QUESTION_ROWS}
)


@dataclass(frozen=True)
class JevAnswerObservation:
    """Validated choice answer normalized for orchestration consumers."""

    question_id: str
    choice: str
    probability: float
    probabilities: dict[str, float] = field(compare=False)


@dataclass(frozen=True)
class JevSurfaceResponse:
    """Validated /v1/evaluate response plus cost and token usage metadata."""

    model: str
    answers: dict[str, JevAnswerObservation] = field(compare=False)
    cost_usd: Decimal | None = None
    usage: dict[str, int] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class JevTransportClassification:
    """Transport failure classification using the repo JEV reason vocabulary."""

    verdict: str
    reason: str
    retry_after_ms: int | None = None


def _definition(question_id: str) -> JevQuestionDefinition:
    try:
        return ORCHESTRATION_QUESTION_DEFINITIONS[question_id]
    except KeyError as exc:
        raise ValueError(f"unknown_question_id:{question_id}") from exc


def build_question(question_id: str) -> JevQuestionSpec:
    """Build one canonical typed question spec by orchestration question id."""
    return _definition(str(question_id)).build()


def build_route_strategy_question() -> JevQuestionSpec:
    return build_question("route_strategy")


def build_task_success_likelihood_question() -> JevQuestionSpec:
    return build_question("task_success_likelihood")


def build_parallel_vs_sequential_question() -> JevQuestionSpec:
    return build_question("parallel_vs_sequential")


def build_swap_or_keep_question() -> JevQuestionSpec:
    return build_question("swap_or_keep")


def build_loadout_selection_question() -> JevQuestionSpec:
    return build_question("loadout_selection")


def build_priority_recalibration_question() -> JevQuestionSpec:
    return build_question("priority_recalibration")


def build_orchestration_questions(include_swap: bool = True) -> list[JevQuestionSpec]:
    """Build canonical specs in ``JEV_QUESTION_IDS`` order.

    ``include_swap=False`` omits only ``swap_or_keep`` for batch-planning paths
    that do not yet have an active worker to evaluate.
    """
    ids = [qid for qid in JEV_QUESTION_IDS if include_swap or qid != "swap_or_keep"]
    return [build_question(qid) for qid in ids]


def validate_question_spec(spec: JevQuestionSpec) -> tuple[bool, str]:
    """Validate exact type, id, instructions, and criteria for a typed spec."""
    if not isinstance(spec, JevQuestionSpec):
        return False, "question_spec_type_invalid"
    if spec.question_id not in ORCHESTRATION_QUESTION_DEFINITIONS:
        return False, "unknown_question_id"
    canonical = ORCHESTRATION_QUESTION_DEFINITIONS[spec.question_id]
    if spec.q_type != QUESTION_TYPE:
        return False, "question_type_mismatch"
    if not isinstance(spec.instructions, str) or not spec.instructions.strip():
        return False, "instructions_missing"
    if spec.instructions != canonical.instructions:
        return False, "instructions_mismatch"
    if not isinstance(spec.criteria, dict) or spec.criteria != dict(canonical.criteria):
        return False, "criteria_mismatch"
    return True, "ok"


def _coerce_questions(questions: Iterable[JevQuestionSpec] | JevQuestionSpec | None) -> list[JevQuestionSpec]:
    if questions is None:
        items = build_orchestration_questions()
    elif isinstance(questions, JevQuestionSpec):
        items = [questions]
    else:
        try:
            items = list(questions)
        except TypeError as exc:
            raise ValueError("questions_not_iterable") from exc
    if not items:
        raise ValueError("questions_missing")
    seen: set[str] = set()
    for spec in items:
        ok, reason = validate_question_spec(spec)
        if not ok:
            raise ValueError(f"invalid_question_spec:{reason}")
        if spec.question_id in seen:
            raise ValueError("duplicate_question_id")
        seen.add(spec.question_id)
    return items


def _is_zdr_key(key: Any) -> bool:
    low = str(key).lower()
    return "zdr" in low or "zerodata" in low or "zero_data" in low or "zero-data" in low


def _contains_zdr_key(node: Any) -> bool:
    if isinstance(node, dict):
        for key, value in node.items():
            if _is_zdr_key(key) or _contains_zdr_key(value):
                return True
        return False
    if isinstance(node, (list, tuple)):
        return any(_contains_zdr_key(item) for item in node)
    return False


def validate_surface_request(payload: dict[str, Any]) -> tuple[bool, str]:
    """Strictly validate a /v1/evaluate orchestration request envelope.

    This layers exact surface-schema checks over ``validate_jev_request_wire``:
    provider options are mandatory, the gateway allow-list must be exactly
    ``['typesafe-ai']``, every question wire must match its canonical typed
    schema, ZDR-named keys must be absent everywhere, and the payload guard
    must not find forbidden fields, secrets, PII, or size violations.
    """
    base_ok, base_reason = validate_jev_request_wire(payload)
    if not base_ok:
        return False, base_reason
    provider_options = payload.get("providerOptions")
    if not isinstance(provider_options, dict):
        return False, "provider_options_missing"
    gateway = provider_options.get("gateway")
    if not isinstance(gateway, dict):
        return False, "gateway_missing"
    if gateway.get("only") != list(JEV_ALLOWED_GATEWAY_PROVIDERS):
        return False, "gateway_only_mismatch"
    if _contains_zdr_key(payload):
        return False, "zdr_not_omitted"
    questions = payload.get("questions")
    if not isinstance(questions, dict) or not questions:
        return False, "questions_missing"
    for question_id, wire in questions.items():
        if question_id not in ORCHESTRATION_QUESTION_DEFINITIONS:
            return False, "unknown_question_id"
        if wire != build_question(question_id).to_wire():
            return False, "question_wire_mismatch"
    try:
        raw_size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    except (TypeError, ValueError):
        return False, "payload_not_json_serializable"
    violations = [
        item for item in jev_payload_guard.inspect(payload, raw_size)
        if item.get("kind") != "synthetic-marker"
    ]
    if violations:
        return False, "payload_guard:" + str(violations[0].get("kind"))
    return True, "ok"


def build_evaluate_request(
    state: dict[str, Any],
    questions: Iterable[JevQuestionSpec] | JevQuestionSpec | None = None,
) -> dict[str, Any]:
    """Build a validated /v1/evaluate request with ZDR omitted by construction."""
    if not isinstance(state, dict):
        raise ValueError("state_must_be_dict")
    specs = _coerce_questions(questions)
    payload: dict[str, Any] = {
        "model": JEV_MODEL_ID,
        "state": dict(state),
        "questions": {spec.question_id: spec.to_wire() for spec in specs},
        "providerOptions": {"gateway": {"only": list(JEV_ALLOWED_GATEWAY_PROVIDERS)}},
    }
    ok, reason = validate_surface_request(payload)
    if not ok:
        raise ValueError(f"wire_contract_rejected:{reason}")
    return payload


def _probability(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) and 0.0 <= out <= 1.0 else None


def validate_probability_distribution(
    probabilities: Any,
    choices: Iterable[str],
    choice: str | None = None,
) -> tuple[bool, str]:
    """Validate exact-key normalized probabilities with EPSILON consistency."""
    if not isinstance(probabilities, dict) or not probabilities:
        return False, "probabilities_missing"
    expected = {str(item) for item in choices}
    if any(not isinstance(key, str) for key in probabilities):
        return False, "invalid_probability_key"
    if set(probabilities.keys()) != expected:
        return False, "probabilities_key_mismatch"
    values: dict[str, float] = {}
    for key, raw in probabilities.items():
        value = _probability(raw)
        if value is None:
            return False, "invalid_probability"
        values[key] = value
    if abs(math.fsum(values.values()) - 1.0) > EPSILON:
        return False, "probability_sum_mismatch"
    if choice is not None:
        if choice not in expected:
            return False, "choice_outside_criteria"
        if values[choice] + EPSILON < max(values.values()):
            return False, "choice_not_distribution_max"
    return True, "ok"


def validate_choice_answer(question: JevQuestionSpec, answer: Any) -> tuple[bool, str]:
    """Strictly validate one choice answer against its typed question spec."""
    spec_ok, spec_reason = validate_question_spec(question)
    if not spec_ok:
        return False, f"invalid_question_spec:{spec_reason}"
    if not isinstance(answer, dict):
        return False, "invalid_answer_shape"
    if "type" in answer and answer.get("type") != QUESTION_TYPE:
        return False, "answer_type_mismatch"
    choice = answer.get("choice")
    if not isinstance(choice, str) or not choice:
        return False, "invalid_answer_shape"
    if choice not in question.criteria:
        return False, "choice_outside_criteria"
    dist_ok, dist_reason = validate_probability_distribution(
        answer.get("probabilities"), question.criteria.keys(), choice
    )
    if not dist_ok:
        return False, dist_reason
    if "probability" in answer:
        scalar = _probability(answer.get("probability"))
        if scalar is None:
            return False, "invalid_probability_scalar"
        if abs(scalar - float(answer["probabilities"][choice])) > EPSILON:
            return False, "probability_choice_mismatch"
    return True, "ok"


def validate_response_answers(answers: Any, questions: Iterable[JevQuestionSpec] | JevQuestionSpec) -> tuple[bool, str]:
    """Validate that ``answers`` has exactly the requested question key-set."""
    try:
        specs = _coerce_questions(questions)
    except ValueError as exc:
        return False, str(exc)
    if not isinstance(answers, dict):
        return False, "answers_missing"
    if set(answers.keys()) != {spec.question_id for spec in specs}:
        return False, "answers_key_mismatch"
    for spec in specs:
        ok, reason = validate_choice_answer(spec, answers.get(spec.question_id))
        if not ok:
            return False, reason
    return True, "ok"


def _cost_candidate(payload: dict[str, Any]) -> tuple[bool, Any]:
    if not isinstance(payload, dict):
        return False, None
    metadata = payload.get("providerMetadata")
    if isinstance(metadata, dict) and isinstance(metadata.get("gateway"), dict):
        gateway = metadata["gateway"]
        if "cost" in gateway:
            return True, gateway.get("cost")
    gateway = payload.get("gateway")
    if isinstance(gateway, dict) and "cost" in gateway:
        return True, gateway.get("cost")
    return False, None


def _decimal_cost(value: Any) -> Decimal | None:
    """Mirror the Java gateway contract: cost must be a non-negative textual decimal."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = Decimal(value.strip())
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() and parsed >= 0 else None


def gateway_cost_status(payload: dict[str, Any]) -> tuple[Decimal | None, str]:
    """Return ``(cost, ok|cost_missing|cost_invalid)`` for gateway cost metadata."""
    present, raw = _cost_candidate(payload)
    if not present:
        return None, "cost_missing"
    parsed = _decimal_cost(raw)
    if parsed is None:
        return None, "cost_invalid"
    return parsed, "ok"


def parse_gateway_cost(payload: dict[str, Any]) -> Decimal | None:
    """Parse non-negative gateway cost as ``Decimal`` from either supported location."""
    cost, status = gateway_cost_status(payload)
    return cost if status == "ok" else None


def parse_usage(payload: dict[str, Any]) -> dict[str, int]:
    """Parse non-negative integer token usage counters without inventing missing data."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return {}
    out: dict[str, int] = {}
    for key in ("inputTokens", "outputTokens", "totalTokens"):
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            out[key] = value
    return out


def _reported_model_matches(reported: Any) -> tuple[bool, str]:
    if not isinstance(reported, str) or not reported.strip():
        return False, "model_unverified"
    alias = JEV_MODEL_ID.rsplit("/", 1)[-1]
    if reported.lower() in (JEV_MODEL_ID.lower(), alias.lower()):
        return True, "ok"
    return False, "wrong_model"


def validate_evaluate_response(
    payload: Any,
    questions: Iterable[JevQuestionSpec] | JevQuestionSpec,
) -> tuple[bool, str]:
    """Strictly validate a /v1/evaluate response for the requested questions."""
    if not isinstance(payload, dict):
        return False, "invalid_response"
    model_ok, model_reason = _reported_model_matches(payload.get("model"))
    if not model_ok:
        return False, model_reason
    if "answers" not in payload or not isinstance(payload.get("answers"), dict):
        return False, "answers_missing"
    return validate_response_answers(payload.get("answers"), questions)


def parse_evaluate_response(
    payload: dict[str, Any],
    questions: Iterable[JevQuestionSpec] | JevQuestionSpec,
) -> JevSurfaceResponse:
    """Validate and parse a response into typed answer observations."""
    specs = _coerce_questions(questions)
    ok, reason = validate_evaluate_response(payload, specs)
    if not ok:
        raise ValueError(reason)
    observations: dict[str, JevAnswerObservation] = {}
    for spec in specs:
        answer = payload["answers"][spec.question_id]
        probabilities = {str(key): float(value) for key, value in answer["probabilities"].items()}
        scalar = answer.get("probability")
        probability = float(scalar) if scalar is not None else probabilities[answer["choice"]]
        observations[spec.question_id] = JevAnswerObservation(
            question_id=spec.question_id,
            choice=answer["choice"],
            probability=probability,
            probabilities=probabilities,
        )
    return JevSurfaceResponse(
        model=JEV_MODEL_ID,
        answers=observations,
        cost_usd=parse_gateway_cost(payload),
        usage=parse_usage(payload),
    )


def _body_text(body: Any) -> str:
    if isinstance(body, (bytes, bytearray)):
        return bytes(body).decode("utf-8", errors="replace")
    if isinstance(body, str):
        return body
    try:
        return json.dumps(body, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(body)


def _error_detail(body: Any) -> str:
    raw = _body_text(body)
    try:
        root = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw
    if not isinstance(root, dict):
        return raw
    error = root.get("error")
    if isinstance(error, str):
        return error
    if isinstance(error, dict):
        return " ".join(str(error.get(key, "")) for key in ("message", "code", "type"))
    return str(root.get("message", raw))


def retry_after_ms(headers: Mapping[str, Any] | None) -> int:
    """Parse Retry-After seconds as milliseconds; malformed/missing means 30000."""
    raw: Any = None
    if isinstance(headers, Mapping):
        for key, value in headers.items():
            if str(key).lower() == "retry-after":
                raw = value
                break
    try:
        return max(0, int(str(raw).strip())) * 1000
    except (TypeError, ValueError):
        return 30000


def classify_transport_failure(
    status: int,
    body: Any = b"",
    headers: Mapping[str, Any] | None = None,
) -> JevTransportClassification:
    """Classify non-200 /v1/evaluate transport outcomes without retrying them."""
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    if code == 401:
        return JevTransportClassification("error", "auth_invalid")
    if code == 402:
        return JevTransportClassification("blocked", "billing-blocked")
    if code == 403:
        reason = "plan_gate" if PLAN_GATE_RE.search(_error_detail(body)) else "permission_denied"
        return JevTransportClassification("blocked", reason)
    if code == 429:
        return JevTransportClassification("error", "rate_limited", retry_after_ms(headers))
    if 500 <= code <= 599:
        return JevTransportClassification("error", "upstream_error")
    if 300 <= code < 400:
        return JevTransportClassification("error", "redirect")
    return JevTransportClassification("error", f"http_{code}")


__all__ = [
    "EPSILON",
    "JEV_MODEL_ID",
    "JEV_QUESTION_IDS",
    "JevAnswerObservation",
    "JevQuestionDefinition",
    "JevSurfaceResponse",
    "JevTransportClassification",
    "ORCHESTRATION_QUESTION_DEFINITIONS",
    "PLAN_GATE_RE",
    "QUESTION_TYPE",
    "build_evaluate_request",
    "build_loadout_selection_question",
    "build_orchestration_questions",
    "build_parallel_vs_sequential_question",
    "build_priority_recalibration_question",
    "build_question",
    "build_route_strategy_question",
    "build_swap_or_keep_question",
    "build_task_success_likelihood_question",
    "classify_transport_failure",
    "gateway_cost_status",
    "parse_evaluate_response",
    "parse_gateway_cost",
    "parse_usage",
    "retry_after_ms",
    "validate_choice_answer",
    "validate_evaluate_response",
    "validate_probability_distribution",
    "validate_question_spec",
    "validate_response_answers",
    "validate_surface_request",
]
