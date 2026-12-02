#!/usr/bin/env python3
"""Validate redacted Spring-to-Python offline execution-trace exports.

The validator is deliberately offline: it reads JSON/NDJSON artifacts, applies the
allowlist and redaction contract, and never calls Spring, Python workers, providers,
or the /chat SSE path.
"""
from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "awx.spring-python-trace-export.v1"
CONTRACT_SCHEMA = "awx.spring-python-trace-contract.v1"
DEFAULT_CONTRACT_PATH = Path(__file__).resolve().parents[1] / "data" / "agent-handoff" / "vibe-arch-evo-20261128" / "reports" / "02_java_python_contract.json"

MAX_RECORD_BYTES = 65_536
MAX_STAGES = 20
MAX_SEARCHES = 12
MAX_TOOLS = 8
MAX_MODEL_ATTEMPTS = 8
MAX_EVENTS = 200
MAX_OPTIONAL_LANES = 8
MAX_COUNT = 1_000_000_000

HASH_RE = re.compile(r"^hash:[0-9a-f]{12}$")
SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
SAFE_LONG_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
SAFE_RELEASE_RE = re.compile(r"^[A-Za-z0-9._:= /-]{1,128}$")
SAFE_SNAPSHOT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
TRACE_ROUTE_RE = re.compile(r"^/api/diagnostics/trace/[A-Za-z0-9_./:-]{1,137}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/+@-]{0,79}$")
ISO_INSTANT_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?Z$"
)
SECRET_VALUE_RE = re.compile(
    r"(?i)(sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{20,}|gsk_[A-Za-z0-9]{20,}|"
    r"pcsk_[A-Za-z0-9_-]{20,}|sb_(?:secret|publishable)_[A-Za-z0-9_-]{10,}|"
    r"authorization\s*:|bearer\s+[A-Za-z0-9._-]{20,}|cookie\s*:|password\s*=|"
    r"api[_-]?key\s*=|secret\s*=)"
)

FACT_FIELDS = frozenset([
    "requestedModel", "observedModel", "observedProvider", "routeId", "observedReason",
    "llm.route", "fallbackCount", "fallbackReason", "answer.mode", "orch.mode",
    "executionMode.effective", "executionMode.reason", "selfask.safetyGate.detail",
    "prompt.targetOutputTokens", "prompt.outputDepth", "ragUsed", "prompt.memoryPresent",
    "prompt.memory.compressor.activated", "prompt.memory.compressor.inputLen",
    "prompt.memory.compressor.outputLen", "llm.call.memoryIncluded", "rag.compress.applied",
    "rag.compress.beforeDocs", "rag.compress.afterDocs", "prompt.historyRendered",
    "extremez.execute.activated", "extremez.execute.skipped", "extremez.execute.reason",
    "guard.action", "guard.final.action", "guard.degradedToEvidence",
    "finalAnswer.releaseAllowed", "finalAnswer.releaseStatus", "finalAnswer.releaseReason",
    "finalAnswer.releaseDetail", "finalAnswer.presentationHeld", "finalAnswer.presentationReason",
    "finalAnswer.verificationStatus", "finalAnswer.evidenceReleaseState",
    "finalAnswer.publicEvidenceCount", "factVerifier.terminalStage", "factVerifier.terminalReason",
    "chat.llm.authOnly", "chat.llm.oauthTransports", "chat.llm.oauthResponses",
    "chat.llm.rejectedTransports", "chat.llm.oauth.draft", "chat.llm.oauth.verification",
    "chat.llm.oauth.query", "chat.llm.oauth.context", "chat.llm.oauth.repair",
    "chat.llm.oauth.other", "claimVerifier.judge.disabledReason", "topicCarry.resolvedSubjectHash",
    "topicCarry.resolvedSubjectLen", "factVerifier.corrective.attempts",
    "factVerifier.corrective.firstStage", "factVerifier.corrective.firstReason",
    "factVerifier.corrective.stopReason", "webSearch.namedOfficialChapterFetch",
    "webSearch.namedOfficialPassageSupplement", "prompt.citableEvidenceCount", "prompt.webCount",
    "prompt.ragCount", "prompt.localDocsCount", "rag.evidence.promotion.citableLocatorCount",
    "rag.evidence.promotion.promotedCount", "rag.evidence.promotion.evidenceGatePassed",
    "rag.evidence.promotion.citationGateMinPassed", "rag.evidence.promotion.disabledReason",
    "web.evidenceSupplier.priorEvidenceReused", "web.evidenceSupplier.priorEvidenceCount",
    "chat.search.autoDecision.reason", "queryTransformer.reason",
    "chatApi.web.prefetch.stream.providerQueryHash", "chatApi.web.prefetch.stream.providerQueryLength",
    "chatApi.web.prefetch.stream.snippetCount", "chatApi.web.prefetch.sync.snippetCount",
    "chatApi.web.prefetch.identityMatch", "webSearch.prefetch.identityMatch",
    "web.evidenceSupplier.planAllowed", "web.evidenceSupplier.budgetAllowed",
    "webSearch.queryAliasDenied", "chat.search.autoDecision.initialWeb",
    "chat.search.autoDecision.source", "chat.search.autoDecision.depth",
    "chat.search.autoDecision.vectorFirst", "chat.search.autoDecision.vectorCovered",
    "chat.search.autoDecision.vectorGapSearch", "chat.search.autoDecision.webVerification",
    "chat.search.autoDecision.draftGapSearch", "chat.search.autoDecision.draftRecoveryAccepted",
    "chat.jev.main.reason", "webSearch.providerPreference", "executionMode.httpAttempts",
    "rag.pipeline.preparation.latencyMs", "rag.pipeline.generation.latencyMs",
    "rag.pipeline.post_generation.latencyMs", "rag.pipeline.verification.latencyMs",
    "rag.pipeline.finalization.latencyMs", "web.await.events.count", "web.await.events.nonOk.count",
    "tool.invoke.receiptCount", "relationReasoning.status", "relationReasoning.nodeCount",
    "relationReasoning.edgeCount", "relationReasoning.depth", "relationReasoning.preparationMillis",
    "relationReasoning.hypothesis1", "relationReasoning.hypothesis2", "relationReasoning.hypothesis3",
    "relationReasoning.supportSearch", "relationReasoning.refuteSearch", "relationReasoning.searchMillis",
    "relationReasoning.connection1", "relationReasoning.connection2", "relationReasoning.connection3",
    "relationReasoning.connection4", "inputTokens", "outputTokens", "totalTokens", "serverElapsedMs",
])

TYPED_BOOLEAN_FACTS = frozenset([
    "chat.search.autoDecision.initialWeb", "chat.search.autoDecision.vectorFirst",
    "chat.search.autoDecision.vectorCovered", "chat.search.autoDecision.vectorGapSearch",
    "chat.search.autoDecision.webVerification", "chat.search.autoDecision.draftGapSearch",
    "chat.search.autoDecision.draftRecoveryAccepted", "prompt.memory.compressor.activated",
    "llm.call.memoryIncluded", "rag.compress.applied", "chat.llm.authOnly",
    "rag.evidence.promotion.evidenceGatePassed", "rag.evidence.promotion.citationGateMinPassed",
    "chatApi.web.prefetch.identityMatch", "webSearch.prefetch.identityMatch",
    "web.evidenceSupplier.planAllowed", "web.evidenceSupplier.budgetAllowed",
    "webSearch.queryAliasDenied",
])

TYPED_LONG_FACTS = frozenset([
    "executionMode.httpAttempts", "finalAnswer.publicEvidenceCount", "topicCarry.resolvedSubjectLen",
    "rag.evidence.promotion.citableLocatorCount", "rag.evidence.promotion.promotedCount",
    "chat.llm.oauthTransports", "chat.llm.oauthResponses", "chat.llm.rejectedTransports",
    "chat.llm.oauth.draft", "chat.llm.oauth.verification", "chat.llm.oauth.query",
    "chat.llm.oauth.context", "chat.llm.oauth.repair", "chat.llm.oauth.other",
    "prompt.memory.compressor.inputLen", "prompt.memory.compressor.outputLen",
    "rag.compress.beforeDocs", "rag.compress.afterDocs", "chatApi.web.prefetch.stream.snippetCount",
    "chatApi.web.prefetch.sync.snippetCount", "rag.pipeline.preparation.latencyMs",
    "rag.pipeline.generation.latencyMs", "rag.pipeline.post_generation.latencyMs",
    "rag.pipeline.verification.latencyMs", "rag.pipeline.finalization.latencyMs",
    "prompt.targetOutputTokens",
])

BOOLEAN_FACTS = TYPED_BOOLEAN_FACTS | frozenset([
    "ragUsed", "prompt.memoryPresent", "prompt.historyRendered", "extremez.execute.activated",
    "extremez.execute.skipped", "guard.degradedToEvidence", "finalAnswer.releaseAllowed",
    "finalAnswer.presentationHeld", "web.evidenceSupplier.priorEvidenceReused",
])
MODEL_FACTS = frozenset(["requestedModel", "observedModel"])
HASH_FACTS = frozenset([
    "topicCarry.resolvedSubjectHash", "chatApi.web.prefetch.stream.providerQueryHash",
])

PROMOTION_REASONS = frozenset([
    "promoted", "no_citable_locator", "evidence_gate_blocked", "citation_gate_blocked",
    "gate_exception", "service_unavailable", "caller_failure", "unknown",
])
OUTPUT_DEPTHS = frozenset(["brief", "standard", "deep", "ultra"])
SEARCH_GATE_DETAILS = frozenset([
    "hint_disabled", "nightmare_mode", "aux_llm_down", "cheap_search_mode", "interrupted",
    "budget_expired",
])
QUERY_BYPASS_REASONS = frozenset([
    "retrieval_off_direct", "infer_intent_failed", "empty_result", "cancelled", "timeout",
    "breaker_open", "rejected", "transform_exception",
])
RELATION_HYPOTHESES = frozenset([
    "POSSIBLE_LINK_NEEDS_DIRECT_EVIDENCE", "SHARED_FACTOR_NEEDS_EVIDENCE",
    "INDEPENDENT_EVENTS_ALTERNATIVE",
])
RELATION_SEARCH_OUTCOMES = frozenset(["FOUND", "EMPTY", "UNAVAILABLE", "DEADLINE"])
FACT_ENUMS = {
    "selfask.safetyGate.detail": SEARCH_GATE_DETAILS,
    "prompt.outputDepth": OUTPUT_DEPTHS,
    "rag.evidence.promotion.disabledReason": PROMOTION_REASONS,
    "queryTransformer.reason": QUERY_BYPASS_REASONS,
    "relationReasoning.status": frozenset(["graph_prepared"]),
    "relationReasoning.depth": frozenset(["COMPACT", "STANDARD", "EXPANDED"]),
    "relationReasoning.hypothesis1": RELATION_HYPOTHESES,
    "relationReasoning.hypothesis2": RELATION_HYPOTHESES,
    "relationReasoning.hypothesis3": RELATION_HYPOTHESES,
    "relationReasoning.supportSearch": RELATION_SEARCH_OUTCOMES,
    "relationReasoning.refuteSearch": RELATION_SEARCH_OUTCOMES,
}

ENDPOINT = r"(?:[UP][1-9]|[WVD][1-9][0-9]?)"
RELATION_CONNECTION_RE = re.compile(
    r"^(?:(?:DATE_MENTION_ORDER|RELATED|POTENTIAL_CONFLICT|OPEN_LINK):" + ENDPOINT + ":" + ENDPOINT
    + r"|TWO_HOP:" + ENDPOINT + ":" + ENDPOINT + ":" + ENDPOINT + r")$"
)

STAGE_FIELDS = frozenset([
    "seq", "stage", "step", "component", "status", "durationMs", "returnedCount",
    "queryHash", "queryLen", "failureAction", "reason",
])
SEARCH_FIELDS = frozenset([
    "engine", "provider", "stage", "step", "cause", "outcome", "waitedMs", "timeoutMs",
    "resultCount", "httpStatus", "queryHash", "queryLen", "requestCount", "latencyMs",
    "failureReason", "fallbackReason", "cacheHit",
])
TOOL_FIELDS = frozenset(["tool", "status", "durationMs", "reason"])
MODEL_ATTEMPT_FIELDS = frozenset([
    "sequence", "lane", "outcome", "terminal", "failureClass", "attemptObserved",
    "deliveryObserved", "observedAtElapsedMs",
])
MODEL_ATTEMPT_LANES = frozenset(["primary", "fallback"])
MODEL_ATTEMPT_OUTCOMES = frozenset(["success", "failed", "cancelled"])
MODEL_ATTEMPT_TERMINALS = frozenset([
    "none", "success", "cancelled", "timeout", "error", "request_budget_exhausted",
    "configuration_error", "upstream_5xx", "blank_response", "model_unavailable",
])
MODEL_ATTEMPT_FAILURE_CLASSES = frozenset([
    "none", "auth_missing", "health_down", "model_missing", "vram_oom", "timeout_soft",
    "soft_circuit_open", "rate_limit_cooldown", "cancelled_neutral", "provider_error",
    "context_too_small", "embedding_dim_mismatch", "local_unsupported_managed_rag",
    "stream_error", "response_model_unverified", "disabled", "unknown",
])

ROOT_FIELDS = frozenset([
    "schema", "exportedAt", "capturedAt", "answerCompletedAt", "producer", "correlation",
    "execution", "heartbeat", "events", "availability",
])
ROOT_REQUIRED = frozenset([
    "schema", "exportedAt", "capturedAt", "producer", "correlation", "execution", "availability",
])
PRODUCER_FIELDS = frozenset(["service", "runtimeRelease"])
RUNTIME_RELEASE_FIELDS = frozenset(["buildId", "tag", "worktree", "agent", "classpathKind"])
CORRELATION_FIELDS = frozenset([
    "snapshotId", "assistantMessageIdHash", "sessionIdHash", "requestIdHash", "traceIdHash",
])
EXECUTION_FIELDS = frozenset(["facts", "stages", "searches", "tools", "modelAttempts"])

CHAT_HARMONY_FIELDS = frozenset([
    "status", "latestReason", "latestDegraded", "latestAgentVisible", "latestDebugAction",
    "latestDebugReason", "latestTraceRoute",
])
TRACE_MEMORY_FIELDS = frozenset([
    "status", "latestStage", "latestPhase", "latestVirtualCheckpointKey",
    "latestVirtualCheckpointStage", "latestVirtualCheckpointPhase", "latestCheckpointHistorySize",
    "latestFingerprintChanged", "latestTriggered", "latestRecoveryAction", "latestRecoveryRoute",
    "latestRecoveryRouteDecision", "latestQuarantine", "suspectPayloadIsolated", "latestRisk",
    "latestCfvmOffered", "latestCfvmPatternId", "latestTraceRoute", "latestCheckpointJsonRoute",
])
HEARTBEAT_FIELDS = frozenset([
    "statusBand", "reasonCode", "nextAction", "ageMs", "chatHarmony", "traceMemory",
    "optionalLanes", "runtimeRelease",
])
OPTIONAL_LANE_FIELDS = frozenset(["lane", "status", "reason", "nextAction"])
EVENT_FIELDS = frozenset([
    "id", "ts", "level", "probe", "fingerprint", "requestIdHash", "traceIdHash", "messageHash",
])
AVAILABILITY_FIELDS = frozenset(["trace", "events", "evidence", "prompt", "run"])
SOURCE_STATUS_FIELDS = frozenset(["status", "reason", "storageScope", "historyComplete"])
SOURCE_STATUSES = frozenset(["available", "partial", "unavailable", "excluded"])

STRUCTURAL_KEYS = (
    set(ROOT_FIELDS) | set(PRODUCER_FIELDS) | set(RUNTIME_RELEASE_FIELDS) | set(CORRELATION_FIELDS)
    | set(EXECUTION_FIELDS) | set(STAGE_FIELDS) | set(SEARCH_FIELDS) | set(TOOL_FIELDS)
    | set(MODEL_ATTEMPT_FIELDS) | set(CHAT_HARMONY_FIELDS) | set(TRACE_MEMORY_FIELDS)
    | set(HEARTBEAT_FIELDS) | set(OPTIONAL_LANE_FIELDS) | set(EVENT_FIELDS)
    | set(AVAILABILITY_FIELDS) | set(SOURCE_STATUS_FIELDS)
)
ALLOWED_KEY_NAMES_NORMALIZED = {
    key.strip().lower().replace("_", "").replace("-", "")
    for key in (set(FACT_FIELDS) | STRUCTURAL_KEYS)
}


@dataclass
class ValidationReport:
    ok: bool
    records: int
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "records": self.records, "errors": self.errors}


def _norm_key(key: str) -> str:
    return key.strip().lower().replace("_", "").replace("-", "")


def _is_iso_instant(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    match = ISO_INSTANT_RE.match(value)
    if not match:
        return False
    try:
        datetime(*[int(match.group(i)) for i in range(1, 7)])
    except ValueError:
        return False
    return True


def _is_count(value: Any, maximum: int = MAX_COUNT, minimum: int = 0) -> bool:
    return type(value) is int and minimum <= value <= maximum


def _is_safe_label(value: Any, long: bool = False) -> bool:
    if not isinstance(value, str):
        return False
    return bool((SAFE_LONG_LABEL_RE if long else SAFE_LABEL_RE).fullmatch(value))


def _is_release_scalar(value: Any) -> bool:
    return isinstance(value, str) and bool(SAFE_RELEASE_RE.fullmatch(value)) and bool(value.strip())


def _is_hash(value: Any) -> bool:
    return isinstance(value, str) and bool(HASH_RE.fullmatch(value))


def _looks_count_key(key: str) -> bool:
    lower = key.lower()
    return key in TYPED_LONG_FACTS or lower.endswith((
        "count", "len", "length", "ms", "millis", "tokens", "attempts",
    ))


def _check_keys(obj: dict[str, Any], allowed: frozenset[str], required: frozenset[str], path: str, errors: list[str]) -> None:
    for key in sorted(required - set(obj)):
        errors.append(f"{path}: missing required key {key}")
    for key in sorted(set(obj) - allowed):
        errors.append(f"{path}.{key}: key is not allowlisted")


def _validate_hash(value: Any, path: str, errors: list[str]) -> None:
    if not _is_hash(value):
        errors.append(f"{path}: expected hash:[0-9a-f]{{12}}")


def _validate_label(value: Any, path: str, errors: list[str], long: bool = False) -> None:
    if not _is_safe_label(value, long=long):
        errors.append(f"{path}: expected bounded safe label")


def _validate_count(value: Any, path: str, errors: list[str], maximum: int = MAX_COUNT, minimum: int = 0) -> None:
    if not _is_count(value, maximum=maximum, minimum=minimum):
        errors.append(f"{path}: expected integer count in {minimum}..{maximum}")


def _validate_fact(key: str, value: Any, path: str, errors: list[str]) -> None:
    if key in BOOLEAN_FACTS:
        if type(value) is not bool:
            errors.append(f"{path}: expected boolean")
        return
    if key in MODEL_FACTS:
        if not isinstance(value, str) or not MODEL_RE.fullmatch(value):
            errors.append(f"{path}: expected bounded model label")
        return
    if key in HASH_FACTS or key.endswith("Hash"):
        _validate_hash(value, path, errors)
        return
    if key in FACT_ENUMS:
        if value not in FACT_ENUMS[key]:
            errors.append(f"{path}: value is outside the producer enum")
        return
    if key.startswith("relationReasoning.connection"):
        if not isinstance(value, str) or not RELATION_CONNECTION_RE.fullmatch(value):
            errors.append(f"{path}: expected bounded relation edge receipt")
        return
    if _looks_count_key(key):
        _validate_count(value, path, errors)
        return
    if type(value) is bool:
        errors.append(f"{path}: boolean is not declared for this fact")
        return
    if type(value) is int:
        errors.append(f"{path}: numeric fact is not declared as a count")
        return
    _validate_label(value, path, errors)


def _validate_facts(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    for key in sorted(set(value) - FACT_FIELDS):
        errors.append(f"{path}.{key}: key is not allowlisted")
    if "serverElapsedMs" not in value:
        errors.append(f"{path}.serverElapsedMs: missing required producer fact")
    if "ragUsed" not in value:
        errors.append(f"{path}.ragUsed: missing required producer fact")
    for key, item in value.items():
        if key in FACT_FIELDS:
            _validate_fact(key, item, f"{path}.{key}", errors)


def _validate_seq(value: Any, path: str, errors: list[str]) -> None:
    _validate_count(value, path, errors, maximum=1_024, minimum=1)


def _validate_stage_row(row: Any, path: str, errors: list[str]) -> None:
    if not isinstance(row, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(row, STAGE_FIELDS, frozenset(["seq", "stage", "status"]), path, errors)
    for key, value in row.items():
        item_path = f"{path}.{key}"
        if key == "seq":
            _validate_seq(value, item_path, errors)
        elif key in {"durationMs", "returnedCount", "queryLen"}:
            _validate_count(value, item_path, errors)
        elif key == "queryHash":
            _validate_hash(value, item_path, errors)
        elif key in STAGE_FIELDS:
            _validate_label(value, item_path, errors)


def _validate_search_row(row: Any, path: str, errors: list[str]) -> None:
    if not isinstance(row, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(row, SEARCH_FIELDS, frozenset(), path, errors)
    if not row:
        errors.append(f"{path}: empty rows are not exported")
    for key, value in row.items():
        item_path = f"{path}.{key}"
        if key in {"waitedMs", "timeoutMs", "resultCount", "queryLen", "requestCount", "latencyMs"}:
            _validate_count(value, item_path, errors)
        elif key == "httpStatus":
            _validate_count(value, item_path, errors, maximum=599, minimum=100)
        elif key == "queryHash":
            _validate_hash(value, item_path, errors)
        elif key == "cacheHit":
            if type(value) is not bool:
                errors.append(f"{item_path}: expected boolean")
        elif key in SEARCH_FIELDS:
            _validate_label(value, item_path, errors)


def _validate_tool_row(row: Any, path: str, errors: list[str]) -> None:
    if not isinstance(row, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(row, TOOL_FIELDS, frozenset(), path, errors)
    if not row:
        errors.append(f"{path}: empty rows are not exported")
    for key, value in row.items():
        item_path = f"{path}.{key}"
        if key == "durationMs":
            _validate_count(value, item_path, errors)
        elif key in TOOL_FIELDS:
            _validate_label(value, item_path, errors)


def _validate_model_attempt_row(row: Any, path: str, errors: list[str]) -> None:
    required = frozenset(["sequence", "lane", "outcome", "terminal", "attemptObserved", "deliveryObserved", "observedAtElapsedMs"])
    if not isinstance(row, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(row, MODEL_ATTEMPT_FIELDS, required, path, errors)
    for key, value in row.items():
        item_path = f"{path}.{key}"
        if key == "sequence":
            _validate_seq(value, item_path, errors)
        elif key == "lane" and value not in MODEL_ATTEMPT_LANES:
            errors.append(f"{item_path}: value is outside the producer enum")
        elif key == "outcome" and value not in MODEL_ATTEMPT_OUTCOMES:
            errors.append(f"{item_path}: value is outside the producer enum")
        elif key == "terminal" and value not in MODEL_ATTEMPT_TERMINALS:
            errors.append(f"{item_path}: value is outside the producer enum")
        elif key == "failureClass" and value not in MODEL_ATTEMPT_FAILURE_CLASSES:
            errors.append(f"{item_path}: value is outside the producer enum")
        elif key in {"attemptObserved", "deliveryObserved"}:
            if type(value) is not bool:
                errors.append(f"{item_path}: expected boolean")
        elif key == "observedAtElapsedMs":
            _validate_count(value, item_path, errors, maximum=86_400_000)


def _validate_rows(value: Any, path: str, errors: list[str], maximum: int, row_validator) -> None:
    if not isinstance(value, list):
        errors.append(f"{path}: expected array")
        return
    if len(value) > maximum:
        errors.append(f"{path}: array exceeds producer bound {maximum}")
    for index, row in enumerate(value[:maximum + 1], start=1):
        row_validator(row, f"{path}[{index}]", errors)


def _validate_execution(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(value, EXECUTION_FIELDS, EXECUTION_FIELDS, path, errors)
    if isinstance(value.get("facts"), dict) or "facts" in value:
        _validate_facts(value.get("facts"), f"{path}.facts", errors)
    _validate_rows(value.get("stages"), f"{path}.stages", errors, MAX_STAGES, _validate_stage_row)
    _validate_rows(value.get("searches"), f"{path}.searches", errors, MAX_SEARCHES, _validate_search_row)
    _validate_rows(value.get("tools"), f"{path}.tools", errors, MAX_TOOLS, _validate_tool_row)
    _validate_rows(value.get("modelAttempts"), f"{path}.modelAttempts", errors, MAX_MODEL_ATTEMPTS, _validate_model_attempt_row)


def _validate_diagnostic_scalar(field_name: str, value: Any, path: str, errors: list[str]) -> None:
    if type(value) is bool:
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if math.isfinite(float(value)) and 0 <= float(value) <= 1_000_000:
            return
        errors.append(f"{path}: expected finite non-negative diagnostic number")
        return
    if field_name in {"latestTraceRoute", "latestCheckpointJsonRoute"}:
        if not isinstance(value, str) or not TRACE_ROUTE_RE.fullmatch(value):
            errors.append(f"{path}: expected fixed diagnostics trace route")
        return
    _validate_label(value, path, errors)


def _validate_diagnostic_block(value: Any, path: str, errors: list[str], allowed: frozenset[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(value, allowed, frozenset(), path, errors)
    for key, item in value.items():
        if key in allowed:
            _validate_diagnostic_scalar(key, item, f"{path}.{key}", errors)


def _validate_runtime_release(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(value, RUNTIME_RELEASE_FIELDS, RUNTIME_RELEASE_FIELDS, path, errors)
    for key, item in value.items():
        item_path = f"{path}.{key}"
        if key == "classpathKind":
            if item not in {"jar", "classes-dir"}:
                errors.append(f"{item_path}: value is outside the producer enum")
        elif key in RUNTIME_RELEASE_FIELDS and not _is_release_scalar(item):
            errors.append(f"{item_path}: expected bounded release scalar")


def _validate_heartbeat(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(value, HEARTBEAT_FIELDS, frozenset(["statusBand", "reasonCode", "nextAction", "ageMs", "runtimeRelease"]), path, errors)
    if value.get("statusBand") not in {"OK", "WARN"}:
        errors.append(f"{path}.statusBand: value is outside the producer enum")
    if value.get("reasonCode") not in {"ready", "degraded", "heartbeat_unavailable"}:
        errors.append(f"{path}.reasonCode: value is outside the producer enum")
    if value.get("nextAction") not in {"none", "retry_later", "retry_heartbeat"}:
        errors.append(f"{path}.nextAction: value is outside the producer enum")
    _validate_count(value.get("ageMs"), f"{path}.ageMs", errors, maximum=30_000)
    _validate_runtime_release(value.get("runtimeRelease"), f"{path}.runtimeRelease", errors)
    if "chatHarmony" in value:
        _validate_diagnostic_block(value.get("chatHarmony"), f"{path}.chatHarmony", errors, CHAT_HARMONY_FIELDS)
    if "traceMemory" in value:
        _validate_diagnostic_block(value.get("traceMemory"), f"{path}.traceMemory", errors, TRACE_MEMORY_FIELDS)
    if "optionalLanes" in value:
        lanes = value.get("optionalLanes")
        if not isinstance(lanes, list):
            errors.append(f"{path}.optionalLanes: expected array")
        else:
            if len(lanes) > MAX_OPTIONAL_LANES:
                errors.append(f"{path}.optionalLanes: array exceeds producer bound {MAX_OPTIONAL_LANES}")
            for index, lane in enumerate(lanes[:MAX_OPTIONAL_LANES + 1], start=1):
                lane_path = f"{path}.optionalLanes[{index}]"
                if not isinstance(lane, dict):
                    errors.append(f"{lane_path}: expected object")
                    continue
                _check_keys(lane, OPTIONAL_LANE_FIELDS, frozenset(), lane_path, errors)
                if not lane:
                    errors.append(f"{lane_path}: empty lanes are not exported")
                for key, item in lane.items():
                    if key in OPTIONAL_LANE_FIELDS:
                        _validate_diagnostic_scalar(key, item, f"{lane_path}.{key}", errors)


def _validate_event(row: Any, path: str, errors: list[str]) -> None:
    required = frozenset(["id", "ts", "level", "probe", "fingerprint", "messageHash"])
    if not isinstance(row, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(row, EVENT_FIELDS, required, path, errors)
    for key, value in row.items():
        item_path = f"{path}.{key}"
        if key == "ts":
            if not _is_iso_instant(value):
                errors.append(f"{item_path}: expected ISO-8601 UTC instant")
        elif key in {"requestIdHash", "traceIdHash"}:
            _validate_hash(value, item_path, errors)
        elif key == "messageHash":
            if value != "none" and not _is_hash(value):
                errors.append(f"{item_path}: expected hash:[0-9a-f]{{12}} or none")
        elif key in {"id", "fingerprint"}:
            _validate_label(value, item_path, errors, long=True)
        elif key in EVENT_FIELDS:
            _validate_label(value, item_path, errors)


def _validate_events(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, list):
        errors.append(f"{path}: expected array")
        return
    if len(value) > MAX_EVENTS:
        errors.append(f"{path}: array exceeds producer bound {MAX_EVENTS}")
    for index, row in enumerate(value[:MAX_EVENTS + 1], start=1):
        _validate_event(row, f"{path}[{index}]", errors)


def _validate_source_status(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(value, SOURCE_STATUS_FIELDS, SOURCE_STATUS_FIELDS, path, errors)
    if value.get("status") not in SOURCE_STATUSES:
        errors.append(f"{path}.status: value is outside the producer enum")
    _validate_label(value.get("reason"), f"{path}.reason", errors)
    _validate_label(value.get("storageScope"), f"{path}.storageScope", errors)
    if type(value.get("historyComplete")) is not bool:
        errors.append(f"{path}.historyComplete: expected boolean")


def _validate_availability(value: Any, path: str, errors: list[str]) -> None:
    if not isinstance(value, dict):
        errors.append(f"{path}: expected object")
        return
    _check_keys(value, AVAILABILITY_FIELDS, frozenset(["trace", "events", "evidence", "prompt"]), path, errors)
    for key, item in value.items():
        if key in AVAILABILITY_FIELDS:
            _validate_source_status(item, f"{path}.{key}", errors)


def _is_secret_key(key: str) -> bool:
    norm = _norm_key(key)
    leaf = norm.rsplit(".", 1)[-1]
    if norm in ALLOWED_KEY_NAMES_NORMALIZED:
        return False
    return (
        leaf in {"authorization", "apikey", "secret", "password", "cookie", "token"}
        or leaf.endswith("accesstoken")
        or leaf.endswith("refreshtoken")
        or leaf.endswith("bearertoken")
        or leaf.endswith("clientsecret")
        or leaf.endswith("servicerolekey")
        or leaf.endswith("openaikey")
        or norm.endswith(".apikey")
        or "authorization" in norm
        or "ownertoken" in norm
    )


def _is_raw_content_key(key: str) -> bool:
    norm = _norm_key(key)
    if norm in ALLOWED_KEY_NAMES_NORMALIZED:
        return False
    leaf = norm.rsplit(".", 1)[-1]
    fragments = (
        "rawquery", "effectivequery", "httpquery", "userquery", "rawtext", "origtext",
        "usermessage", "textpreview", "useragent", "httpua", "payload", "snippet", "html",
    )
    return any(fragment in norm for fragment in fragments) or leaf in {
        "query", "content", "body", "message", "answer", "text",
    }


def _scan_forbidden(value: Any, path: str, errors: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            key_text = str(key)
            child = f"{path}.{key_text}"
            if _is_secret_key(key_text):
                errors.append(f"{child}: secret-like key is forbidden")
            if _is_raw_content_key(key_text):
                errors.append(f"{child}: raw-content-like key is forbidden")
            _scan_forbidden(item, child, errors)
    elif isinstance(value, list):
        for index, item in enumerate(value, start=1):
            _scan_forbidden(item, f"{path}[{index}]", errors)
    elif isinstance(value, str):
        if len(value) > 512:
            errors.append(f"{path}: string exceeds the 512 character export ceiling")
        if SECRET_VALUE_RE.search(value):
            errors.append(f"{path}: secret-shaped value is forbidden")
        if "\x00" in value or "\ufffd" in value:
            errors.append(f"{path}: NUL or replacement character is forbidden")
    elif isinstance(value, float) and not math.isfinite(value):
        errors.append(f"{path}: non-finite floating point values are forbidden")


def validate_record(record: Any, index: int = 1) -> list[str]:
    path = f"record[{index}]"
    errors: list[str] = []
    if not isinstance(record, dict):
        return [f"{path}: expected object"]
    _scan_forbidden(record, path, errors)
    _check_keys(record, ROOT_FIELDS, ROOT_REQUIRED, path, errors)
    if record.get("schema") != SCHEMA:
        errors.append(f"{path}.schema: expected {SCHEMA}")
    for key in ("exportedAt", "capturedAt", "answerCompletedAt"):
        if key in record and not _is_iso_instant(record.get(key)):
            errors.append(f"{path}.{key}: expected ISO-8601 UTC instant")

    producer = record.get("producer")
    if not isinstance(producer, dict):
        errors.append(f"{path}.producer: expected object")
    else:
        _check_keys(producer, PRODUCER_FIELDS, PRODUCER_FIELDS, f"{path}.producer", errors)
        if producer.get("service") != "spring-chat":
            errors.append(f"{path}.producer.service: expected spring-chat")
        _validate_runtime_release(producer.get("runtimeRelease"), f"{path}.producer.runtimeRelease", errors)

    correlation = record.get("correlation")
    if not isinstance(correlation, dict):
        errors.append(f"{path}.correlation: expected object")
    else:
        _check_keys(
            correlation, CORRELATION_FIELDS,
            frozenset(["snapshotId", "assistantMessageIdHash", "sessionIdHash", "requestIdHash", "traceIdHash"]),
            f"{path}.correlation", errors,
        )
        snapshot_id = correlation.get("snapshotId")
        if not isinstance(snapshot_id, str) or not SAFE_SNAPSHOT_ID_RE.fullmatch(snapshot_id):
            errors.append(f"{path}.correlation.snapshotId: expected bounded snapshot id")
        for key in ("assistantMessageIdHash", "sessionIdHash", "requestIdHash", "traceIdHash"):
            if key in correlation:
                _validate_hash(correlation.get(key), f"{path}.correlation.{key}", errors)

    _validate_execution(record.get("execution"), f"{path}.execution", errors)
    if "heartbeat" in record:
        _validate_heartbeat(record.get("heartbeat"), f"{path}.heartbeat", errors)
    if "events" in record:
        _validate_events(record.get("events"), f"{path}.events", errors)
    _validate_availability(record.get("availability"), f"{path}.availability", errors)

    try:
        encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        errors.append(f"{path}: record is not canonical JSON serializable")
    else:
        if len(encoded) > MAX_RECORD_BYTES:
            errors.append(f"{path}: canonical record exceeds {MAX_RECORD_BYTES} bytes")
    return errors


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant {value}")


def _loads_json(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_json_constant)


def validate_payload(text: str, source: str = "<memory>") -> ValidationReport:
    errors: list[str] = []
    records: list[Any] = []
    stripped = text.strip()
    if not stripped:
        return ValidationReport(False, 0, [f"{source}: empty input"])
    try:
        parsed = _loads_json(stripped)
        if isinstance(parsed, dict):
            records = [parsed]
        elif isinstance(parsed, list):
            records = parsed
        else:
            errors.append(f"{source}: top-level JSON must be an object or array")
    except (json.JSONDecodeError, ValueError):
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                records.append(_loads_json(line))
            except (json.JSONDecodeError, ValueError) as exc:
                errors.append(f"{source}:{line_number}: invalid NDJSON record ({exc.__class__.__name__})")
    if not records and not errors:
        errors.append(f"{source}: no records found")
    for index, record in enumerate(records, start=1):
        errors.extend(validate_record(record, index=index))
    return ValidationReport(not errors, len(records), errors)


def validate_file(path: str | Path) -> ValidationReport:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return ValidationReport(False, 0, [f"{file_path}: read failed ({exc.__class__.__name__})"])
    return validate_payload(text, source=str(file_path))


def validate_contract(contract: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(contract, dict):
        return ["contract: expected object"]
    if contract.get("schemaVersion") != CONTRACT_SCHEMA:
        errors.append(f"contract.schemaVersion: expected {CONTRACT_SCHEMA}")
    if contract.get("zeroHotPathIpc") is not True:
        errors.append("contract.zeroHotPathIpc: expected true")
    allowlisted = contract.get("allowlistedFields")
    if not isinstance(allowlisted, list) or len(allowlisted) < 5 or not all(isinstance(item, str) for item in allowlisted):
        errors.append("contract.allowlistedFields: expected at least five string field names")
    guarantees = contract.get("hotPathGuarantees")
    if not isinstance(guarantees, dict):
        errors.append("contract.hotPathGuarantees: expected object")
    else:
        if guarantees.get("pythonCallsInChatSse") != 0:
            errors.append("contract.hotPathGuarantees.pythonCallsInChatSse: expected 0")
        if guarantees.get("springToPythonInlineCalls") != 0:
            errors.append("contract.hotPathGuarantees.springToPythonInlineCalls: expected 0")
        if guarantees.get("sseStreamingMayBlockOnExport") is not False:
            errors.append("contract.hotPathGuarantees.sseStreamingMayBlockOnExport: expected false")
        if guarantees.get("pythonMayWriteBackToSpring") is not False:
            errors.append("contract.hotPathGuarantees.pythonMayWriteBackToSpring: expected false")
    field_allowlist = contract.get("fieldAllowlist")
    if not isinstance(field_allowlist, dict):
        errors.append("contract.fieldAllowlist: expected object")
    else:
        for name, expected in (
            ("facts", FACT_FIELDS), ("stages", STAGE_FIELDS), ("searches", SEARCH_FIELDS),
            ("tools", TOOL_FIELDS), ("modelAttempts", MODEL_ATTEMPT_FIELDS),
            ("heartbeatChatHarmony", CHAT_HARMONY_FIELDS), ("heartbeatTraceMemory", TRACE_MEMORY_FIELDS),
            ("events", EVENT_FIELDS),
        ):
            actual = field_allowlist.get(name)
            if not isinstance(actual, list) or set(actual) != set(expected):
                errors.append(f"contract.fieldAllowlist.{name}: does not match validator allowlist")
    return errors


def validate_contract_file(path: str | Path) -> ValidationReport:
    file_path = Path(path)
    try:
        contract = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return ValidationReport(False, 0, [f"{file_path}: read failed ({exc.__class__.__name__})"])
    errors = validate_contract(contract)
    return ValidationReport(not errors, 1 if not errors else 0, errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate offline redacted Spring trace exports.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    validate_parser = subparsers.add_parser("validate", help="validate a JSON or NDJSON export artifact")
    validate_parser.add_argument("path")
    contract_parser = subparsers.add_parser("check-contract", help="validate the machine-readable contract document")
    contract_parser.add_argument("path", nargs="?", default=str(DEFAULT_CONTRACT_PATH))
    args = parser.parse_args(argv)

    if args.command == "validate":
        report = validate_file(args.path)
    else:
        report = validate_contract_file(args.path)
    print(json.dumps(report.as_dict(), ensure_ascii=False, sort_keys=True))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
