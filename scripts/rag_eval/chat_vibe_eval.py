#!/usr/bin/env python3
"""Offline /chat RAG and trace evaluation harness.

The runner is intentionally stdlib-only.  It accepts JSON or JSONL fixture files
containing either already-normalized synthetic traces or exported redacted
``ChatStreamEvent`` streams, then prints one compact JSON summary.  Supported
input shapes are deliberately permissive because exports have changed over
time:

* ``{"traces": [...]}`` or a bare list of trace objects
* ``{"events": [...]}`` or a bare list of exported stream events
* one trace/event object per JSONL line

A synthetic fusion experiment may carry ``fusion.inputs`` (or ``inputLists``),
``fusion.output`` (or ``outputDocIds``/``fused``), optional ``fusion.weights``
and optional ``fusion.k``.  Exported trace snapshots are read from
``pipelineSnapshot``/``pipeline`` using the public redacted field names such as
``vectorRetrievals``, ``retrievalFusion`` and ``citationCoverage``.

No raw answer text, query text, document text or secret material is emitted;
the summary contains counts, ratios and error codes only.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "chat-vibe-eval/v1"
VALID_FUSION_METHODS = {"RRF", "WEIGHTED_RRF", "SOFTMAX", "FLATTEN_FALLBACK"}
RRF_METHODS = {"RRF", "WEIGHTED_RRF"}
MAX_INPUT_LISTS = 8
DEFAULT_RRF_K = 60
CITATION_RE = re.compile(r"\[\s*(\d{1,4})\s*\]")
SENSITIVE_NAME_PARTS = (".env", "secret", "token", "credential", "auth.json", "keystore")

LATENCY_KEYS = (
    "serverElapsedMs", "server_elapsed_ms", "latencyMs", "latency_ms", "durationMs", "duration_ms",
    "tookMs", "totalMs", "total_ms", "elapsedMs", "elapsed_ms",
)
TRACE_ID_KEYS = (
    "traceTurnId", "trace_turn_id", "traceId", "trace_id", "traceIdHash",
    "requestId", "request_id", "requestIdHash", "id", "sessionId", "session_id", "sessionIdHash",
)
GROUP_TRACE_ID_KEYS = tuple(key for key in TRACE_ID_KEYS if key != "id")
COVERAGE_KEYS = ("citationCoverage", "citation_coverage", "coverage")
INPUT_LIST_KEYS = ("inputs", "inputLists", "input_lists", "sourceLists", "source_lists", "lanes")
OUTPUT_KEYS = ("output", "outputs", "fused", "fusedOutput", "outputDocIds", "output_doc_ids", "rankedDocIds", "ranked")
WEIGHT_KEYS = ("weights", "inputWeights", "input_weights", "sourceWeights", "source_weights")
K_KEYS = ("k", "rrfK", "rrf_k")


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def as_count(value: Any, maximum: int = 1_000_000) -> int | None:
    if is_int(value) and 0 <= value <= maximum:
        return value
    if isinstance(value, float) and value.is_integer() and 0 <= value <= maximum:
        return int(value)
    return None


def as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def percentile(values: Iterable[float], p: float) -> float | None:
    ordered = sorted(float(v) for v in values)
    if not ordered:
        return None
    pos = (len(ordered) - 1) * p
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def round_or_none(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def ratio(numerator: int | float, denominator: int | float) -> float | None:
    return None if denominator == 0 else float(numerator) / float(denominator)


def mean(values: Iterable[float]) -> float | None:
    vals = list(values)
    return None if not vals else sum(vals) / len(vals)


def first_mapping(*values: Any) -> dict[str, Any]:
    for value in values:
        if isinstance(value, dict):
            return value
    return {}


def first_list(*values: Any) -> list[Any]:
    for value in values:
        if isinstance(value, list):
            return value
    return []


def first_scalar(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def first_number(containers: Iterable[dict[str, Any]], keys: Iterable[str]) -> tuple[float | None, str | None]:
    for container in containers:
        if not isinstance(container, dict):
            continue
        for key in keys:
            number = as_float(container.get(key))
            if number is not None:
                return number, key
    return None, None


def deep_overlay(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """Overlay non-null export fields; later non-empty lists replace earlier ones."""
    out = dict(base)
    for key, value in (overlay or {}).items():
        if value is None:
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_overlay(out[key], value)
        elif isinstance(value, list):
            if value or key not in out or out.get(key) in (None, []):
                out[key] = list(value)
        else:
            out[key] = value
    return out


def is_exported_stream_event(value: Any) -> bool:
    """True when the object carries stream-event ownership, not just a snapshot field."""
    if not isinstance(value, dict):
        return False
    if any(key in value for key in ("traceSignal", "statusSignal", "transformerBlocks", "debugFxSignal")):
        return True
    return value.get("type") in {
        "status", "trace", "token", "evidence", "final", "transformer", "scoreDelta", "debug_fx"
    }


def evidence_merge_key(row: Any) -> str:
    if isinstance(row, dict):
        for key in ("marker", "id", "docId", "doc_id"):
            value = row.get(key)
            if value not in (None, ""):
                return f"identity:{value}"
        for key in ("source", "url", "filePath", "file_path"):
            value = row.get(key)
            if value not in (None, ""):
                return f"locator:{value}:{row.get('rank')}"
    try:
        return "row:" + json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    except TypeError:
        return "row:" + str(type(row))


def merge_stream_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    pipeline: dict[str, Any] = {}
    trace_signal: dict[str, Any] = {}
    evidence: list[Any] = []
    answer: str | None = None
    for event in events:
        event_type = event.get("type")
        for key, value in event.items():
            if key in {"pipelineSnapshot", "pipeline", "pipeline_snapshot"} and isinstance(value, dict):
                pipeline = deep_overlay(pipeline, value)
            elif key in {"traceSignal", "trace_signal"} and isinstance(value, dict):
                trace_signal = deep_overlay(trace_signal, value)
            elif key == "evidence" and isinstance(value, list):
                evidence.extend(value)
            elif key in {"type", "html", "statusSignal", "transformerBlocks"}:
                continue
            elif key in {"data", "content", "answer", "finalAnswer"} and isinstance(value, str) and value.strip():
                if event_type in {None, "final", "answer", "complete"}:
                    answer = value
            elif value is not None and merged.get(key) in (None, "", []):
                merged[key] = value
        if event_type == "final" and isinstance(event.get("data"), str) and event.get("data", "").strip():
            answer = event["data"]
    if pipeline:
        merged["pipelineSnapshot"] = pipeline
    if trace_signal:
        merged["traceSignal"] = trace_signal
    if evidence:
        deduped: OrderedDict[str, Any] = OrderedDict()
        for row in evidence:
            deduped[evidence_merge_key(row)] = row
        merged["evidence"] = list(deduped.values())
    if answer is not None:
        merged["data"] = answer
    return merged


def stream_group_key(event: dict[str, Any], fallback: str | None = None) -> str | None:
    pipeline = first_mapping(event.get("pipelineSnapshot"), event.get("pipeline"), event.get("pipeline_snapshot"))
    signal = first_mapping(event.get("traceSignal"), event.get("trace_signal"))
    containers = (event, pipeline, signal)
    for key in GROUP_TRACE_ID_KEYS:
        for container in containers:
            value = container.get(key) if isinstance(container, dict) else None
            if value is not None and not isinstance(value, (dict, list)):
                return str(value)
    return fallback


def group_stream_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    current_key: str | None = None
    for event in events:
        identity = stream_group_key(event)
        if identity is not None:
            current_key = identity
        key = identity or current_key or "__stream__"
        grouped.setdefault(key, []).append(event)
    return [merge_stream_events(rows) for rows in grouped.values()]


def extract_traces(document: Any) -> list[dict[str, Any]]:
    """Return trace-like dictionaries from every supported fixture wrapper."""
    if isinstance(document, list):
        if document and all(is_exported_stream_event(item) for item in document):
            return group_stream_events(document)  # exported SSE capture
        out: list[dict[str, Any]] = []
        for item in document:
            out.extend(extract_traces(item))
        return out
    if not isinstance(document, dict):
        return []
    if isinstance(document.get("traces"), list):
        out: list[dict[str, Any]] = []
        for item in document["traces"]:
            out.extend(extract_traces(item))
        return out
    if isinstance(document.get("events"), list):
        events = [item for item in document["events"] if isinstance(item, dict)]
        if events and all(is_exported_stream_event(item) for item in events):
            return group_stream_events(events)
        out = []
        for item in events:
            out.extend(extract_traces(item))
        return out
    return [document]


def answer_text(raw: dict[str, Any]) -> str | None:
    for key in ("answer", "finalAnswer", "content", "data", "response"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, dict):
            for nested in ("text", "content", "answer", "data"):
                nested_value = value.get(nested)
                if isinstance(nested_value, str) and nested_value.strip():
                    return nested_value
    return None


def normalize_trace(raw: dict[str, Any], source: str = "", ordinal: int = 0) -> dict[str, Any]:
    pipeline = first_mapping(
        raw.get("pipelineSnapshot"), raw.get("pipeline"), raw.get("pipeline_snapshot"), raw
    )
    fusion = first_mapping(
        pipeline.get("retrievalFusion"), pipeline.get("retrieval_fusion"), pipeline.get("fusion"),
        raw.get("retrievalFusion"), raw.get("retrieval_fusion"), raw.get("fusion"),
    )
    vector_rows = first_list(
        pipeline.get("vectorRetrievals"), pipeline.get("vector_retrievals"),
        raw.get("vectorRetrievals"), raw.get("vector_retrievals"),
    )
    evidence = first_list(
        raw.get("evidence"), raw.get("ragEvidence"), raw.get("rag_evidence"),
        pipeline.get("evidence"), pipeline.get("ragEvidence"), pipeline.get("rag_evidence"),
    )
    plan_stages = first_list(pipeline.get("planStages"), pipeline.get("plan_stages"), raw.get("planStages"))

    trace_id = None
    trace_signal = first_mapping(raw.get("traceSignal"), raw.get("trace_signal"))
    identity_containers = (raw, pipeline, trace_signal)
    for key in TRACE_ID_KEYS:
        for container in identity_containers:
            value = container.get(key) if isinstance(container, dict) else None
            if value is not None and not isinstance(value, (dict, list)):
                trace_id = str(value)
                break
        if trace_id is not None:
            break

    execution_trace = first_mapping(
        raw.get("executionTrace"), raw.get("execution_trace"),
        pipeline.get("executionTrace"), pipeline.get("execution_trace"),
    )
    execution_facts = first_mapping(execution_trace.get("facts"))
    containers = [
        raw,
        pipeline,
        execution_facts,
        execution_trace,
        first_mapping(raw.get("observation")),
        first_mapping(pipeline.get("observation")),
        first_mapping(raw.get("timing")),
        first_mapping(pipeline.get("timing")),
    ]
    latency, latency_key = first_number(containers, LATENCY_KEYS)
    if latency is None and execution_facts:
        phase_latencies = []
        for key, value in execution_facts.items():
            if isinstance(key, str) and key.startswith("rag.pipeline.") and key.endswith(".latencyMs"):
                number = as_float(value)
                if number is not None:
                    phase_latencies.append(number)
        if phase_latencies:
            latency, latency_key = sum(phase_latencies), "executionTrace.facts.rag.pipeline.latencyMs.sum"
    execution_stages = first_list(execution_trace.get("stages"))
    latency_stages = plan_stages or execution_stages
    if latency is None and latency_stages:
        durations = []
        for stage in latency_stages:
            if isinstance(stage, dict):
                duration = as_float(stage.get("durationMs"))
                if duration is None:
                    duration = as_float(stage.get("duration_ms"))
                if duration is not None:
                    durations.append(duration)
        if durations:
            latency, latency_key = sum(durations), "planStages.durationMs.sum"

    return {
        "raw": raw,
        "pipeline": pipeline,
        "fusion": fusion,
        "vectorRetrievals": vector_rows,
        "evidence": evidence,
        "planStages": plan_stages,
        "traceId": trace_id,
        "latencyMs": latency,
        "latencyKey": latency_key,
        "answerText": answer_text(raw),
        "source": source,
        "ordinal": ordinal,
    }


def fusion_item_key(item: Any) -> str:
    """Stable comparison key for synthetic fusion rows without emitting content."""
    if isinstance(item, str):
        return " ".join(item.split())
    if isinstance(item, (int, float)) and not isinstance(item, bool):
        return str(item)
    if isinstance(item, dict):
        for key in ("id", "docId", "doc_id", "key", "marker", "url", "source", "sourceId", "source_id"):
            value = item.get(key)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                return " ".join(str(value).split())
        for key in ("text", "content", "passage"):
            value = item.get(key)
            if isinstance(value, str):
                return " ".join(value.split())
        return json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return str(item)


def coerce_input_lists(value: Any) -> list[list[Any]] | None:
    if isinstance(value, dict):
        lane_values = list(value.values())
    elif isinstance(value, list):
        lane_values = value
    else:
        return None
    lanes: list[list[Any]] = []
    for lane in lane_values:
        if isinstance(lane, list):
            lanes.append(lane)
            continue
        if isinstance(lane, dict):
            lane_items = first_list(
                lane.get("results"), lane.get("items"), lane.get("docs"), lane.get("documents"),
                lane.get("docIds"), lane.get("doc_ids"), lane.get("ranked"), lane.get("output"),
            )
            lanes.append(lane_items)
            continue
        return None
    return lanes


def rrf_fuse(
    input_lists: list[list[Any]],
    k: int = DEFAULT_RRF_K,
    weights: list[float] | None = None,
    top_k: int | None = None,
) -> list[tuple[str, float]]:
    """Recompute rank fusion using the production lane semantics.

    Ranks are one-based, duplicate keys vote only once inside a source lane,
    missing/non-positive weights fall back to 1.0, and ties keep first-seen
    order because Python's sort is stable.
    """
    k = max(1, int(k or DEFAULT_RRF_K))
    scores: OrderedDict[str, float] = OrderedDict()
    for lane_index, lane in enumerate(input_lists or []):
        weight = 1.0
        if weights is not None and lane_index < len(weights):
            observed = as_float(weights[lane_index])
            if observed is not None and observed > 0.0:
                weight = observed
        seen_in_lane: set[str] = set()
        rank = 0
        for item in lane or []:
            if item is None:
                continue
            rank += 1
            key = fusion_item_key(item)
            if key in seen_in_lane:
                continue
            seen_in_lane.add(key)
            if key not in scores:
                scores[key] = 0.0
            scores[key] += weight / (float(k) + rank)
    ranked = sorted(scores.items(), key=lambda pair: -pair[1])
    if top_k is not None and top_k > 0:
        return ranked[:top_k]
    return ranked


def breakdown_rows(score_breakdown: Any) -> list[dict[str, Any]]:
    if isinstance(score_breakdown, list):
        return [row for row in score_breakdown if isinstance(row, dict)]
    if isinstance(score_breakdown, dict) and isinstance(score_breakdown.get("rows"), list):
        return [row for row in score_breakdown["rows"] if isinstance(row, dict)]
    return []


def row_value(row: dict[str, Any], camel: str, snake: str) -> Any:
    return row.get(camel) if row.get(camel) is not None else row.get(snake)


def fusion_weights(fusion: dict[str, Any]) -> list[float] | None:
    value = first_scalar(fusion, WEIGHT_KEYS)
    if isinstance(value, dict):
        value = list(value.values())
    if not isinstance(value, list):
        return None
    weights: list[float] = []
    for item in value:
        number = as_float(item)
        weights.append(number if number is not None and number > 0.0 else 1.0)
    return weights


def fusion_k(fusion: dict[str, Any]) -> int:
    value = first_scalar(fusion, K_KEYS)
    count = as_count(value, maximum=1_000_000)
    return max(1, count) if count is not None else DEFAULT_RRF_K


def fusion_inputs(fusion: dict[str, Any]) -> list[list[Any]] | None:
    return coerce_input_lists(first_scalar(fusion, INPUT_LIST_KEYS))


def fusion_output(fusion: dict[str, Any]) -> list[Any] | None:
    value = first_scalar(fusion, OUTPUT_KEYS)
    return value if isinstance(value, list) else None


def check_breakdown_row(
    row: dict[str, Any],
    expected_rank: int,
    method: str,
    k: int,
    weights: list[float] | None,
    tolerance: float = 1e-9,
) -> tuple[list[str], bool, bool]:
    """Validate one redacted RRF row.

    Returns ``(errors, has_terms, weighted_terms_checked)``.  Missing terms are
    an attribution gap, not a fusion arithmetic error, so they do not appear in
    ``errors``.
    """
    errors: list[str] = []
    rank = as_count(row_value(row, "rank", "rank"))
    if rank is None or rank <= 0:
        errors.append("invalid_row_rank")
    elif rank != expected_rank:
        errors.append("nonsequential_row_rank")

    base = as_float(row_value(row, "baseScore", "base_score"))
    final = as_float(row_value(row, "finalScore", "final_score"))
    if base is None:
        errors.append("missing_base_score")
    if final is None:
        errors.append("missing_final_score")
    elif final < 0.0:
        errors.append("negative_final_score")
    if method == "RRF" and base is not None and final is not None:
        if abs(final - base) > tolerance * max(1.0, abs(base)):
            errors.append("final_base_score_mismatch")

    terms = row.get("terms")
    if not isinstance(terms, list) or not terms:
        return errors, False, False

    weighted_checked = method == "RRF"
    term_sum = 0.0
    terms_numeric = True
    for term in terms:
        if not isinstance(term, dict):
            errors.append("invalid_term_row")
            terms_numeric = False
            continue
        input_list = as_count(row_value(term, "inputList", "input_list"))
        input_rank = as_count(row_value(term, "inputRank", "input_rank"))
        score = as_float(term.get("score"))
        if input_list is None or input_list <= 0 or input_list > MAX_INPUT_LISTS:
            errors.append("invalid_term_input_list")
            terms_numeric = False
        if input_rank is None or input_rank <= 0:
            errors.append("invalid_term_input_rank")
            terms_numeric = False
        if score is None:
            errors.append("invalid_term_score")
            terms_numeric = False
            continue
        term_sum += score
        expected = None
        if input_rank is not None and input_rank > 0:
            if method == "RRF":
                expected = 1.0 / (float(k) + input_rank)
            elif method == "WEIGHTED_RRF" and weights is not None and input_list is not None:
                weight = weights[input_list - 1] if 0 < input_list <= len(weights) else 1.0
                expected = weight / (float(k) + input_rank)
                weighted_checked = True
        if expected is not None and abs(score - expected) > tolerance * max(1.0, abs(expected)):
            errors.append("term_weight_mismatch")
    if terms_numeric and base is not None and abs(term_sum - base) > tolerance * max(1.0, abs(term_sum)):
        errors.append("base_score_sum_mismatch")
    return errors, True, weighted_checked


def evaluate_fusion(fusion: dict[str, Any] | None) -> dict[str, Any]:
    result = {
        "present": bool(fusion),
        "consistent": None,
        "errors": Counter(),
        "breakdownRows": 0,
        "breakdownRowsOk": 0,
        "breakdownRowsWithTerms": 0,
        "weightedTermsChecked": 0,
        "recomputed": False,
        "recomputeMatch": None,
    }
    if not fusion:
        result["consistent"] = None
        return result

    errors: Counter[str] = Counter()
    method_value = fusion.get("method")
    method = str(method_value).upper().replace("-", "_") if isinstance(method_value, str) else ""
    if method in {"WEIGHTED", "RRF_WEIGHTED"}:
        method = "WEIGHTED_RRF"
    if method not in VALID_FUSION_METHODS:
        errors["invalid_method"] += 1

    inputs = fusion_inputs(fusion)
    output = fusion_output(fusion)
    nonempty_inputs = as_count(fusion.get("nonemptyInputs"))
    if nonempty_inputs is None:
        nonempty_inputs = as_count(fusion.get("nonempty_inputs"))
    if nonempty_inputs is None and inputs is not None:
        nonempty_inputs = sum(1 for lane in inputs if lane)
    output_count = as_count(fusion.get("outputCount"))
    if output_count is None:
        output_count = as_count(fusion.get("output_count"))
    if output_count is None and output is not None:
        output_count = len(output)
    if nonempty_inputs is None:
        errors["missing_nonempty_inputs"] += 1
    if output_count is None:
        errors["missing_output_count"] += 1
    if nonempty_inputs == 0 and output_count is not None and output_count > 0:
        errors["output_without_nonempty_inputs"] += 1

    k = fusion_k(fusion)
    weights = fusion_weights(fusion)
    rows = breakdown_rows(fusion.get("scoreBreakdown"))
    if not rows:
        rows = breakdown_rows(fusion.get("score_breakdown"))
    result["breakdownRows"] = len(rows)
    if method in RRF_METHODS:
        for index, row in enumerate(rows, start=1):
            row_errors, has_terms, weighted_checked = check_breakdown_row(row, index, method, k, weights)
            for error in row_errors:
                errors[error] += 1
            if not row_errors and has_terms:
                result["breakdownRowsOk"] += 1
            if has_terms:
                result["breakdownRowsWithTerms"] += 1
            if weighted_checked:
                result["weightedTermsChecked"] += 1

    if method in RRF_METHODS and inputs is not None and output is not None:
        expected_rows = rrf_fuse(inputs, k=k, weights=weights if method == "WEIGHTED_RRF" else None, top_k=len(output))
        expected = [key for key, _score in expected_rows]
        observed = [fusion_item_key(item) for item in output]
        result["recomputed"] = True
        result["recomputeMatch"] = expected == observed
        if not result["recomputeMatch"]:
            errors["recomputed_order_mismatch"] += 1
    if output is not None and output_count is not None and output_count != len(output):
        errors["output_count_length_mismatch"] += 1

    result["errors"] = errors
    result["consistent"] = not errors
    return result


def normalized_token(value: Any) -> str | None:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    text = re.sub(r"^(?:cite|citation|source|evidence)\s*[:#-]\s*", "", text)
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    return re.sub(r"\s+", " ", text) or None


def evidence_tokens(evidence: Any) -> set[str]:
    if isinstance(evidence, str):
        normalized = normalized_token(evidence)
        return {normalized} if normalized else set()
    if not isinstance(evidence, dict):
        return set()
    tokens: set[str] = set()
    for key in ("marker", "id", "docId", "doc_id", "sourceId", "source_id", "rank"):
        normalized = normalized_token(evidence.get(key))
        if normalized:
            tokens.add(normalized)
    return tokens


def citation_tokens(citations: Any) -> list[str]:
    if isinstance(citations, dict):
        for key in ("items", "ids", "markers", "citations"):
            if isinstance(citations.get(key), list):
                citations = citations[key]
                break
        else:
            return []
    if not isinstance(citations, list):
        return []
    tokens: list[str] = []
    for item in citations:
        normalized = None
        if isinstance(item, dict):
            for key in ("marker", "id", "docId", "doc_id", "rank", "index"):
                normalized = normalized_token(item.get(key))
                if normalized:
                    break
        else:
            normalized = normalized_token(item)
        if normalized:
            tokens.append(normalized)
    return tokens


def direct_citation_count_value(mapping: dict[str, Any], keys: Iterable[str]) -> int | None:
    for key in keys:
        count = as_count(mapping.get(key), maximum=100_000_000)
        if count is not None:
            return count
    return None


def citation_info(norm: dict[str, Any]) -> dict[str, Any]:
    raw = norm["raw"]
    pipeline = norm["pipeline"]
    evidence = norm["evidence"]

    citation_containers = []
    for key in ("citationStats", "citation_stats", "citations"):
        for container in (raw, pipeline):
            if isinstance(container.get(key), dict):
                citation_containers.append(container[key])

    answer_obj = first_mapping(raw.get("answer"))
    if isinstance(answer_obj.get("citations"), dict):
        citation_containers.append(answer_obj["citations"])
    citation_obj = first_mapping(
        raw.get("citations"), pipeline.get("citations"), answer_obj.get("citations"),
        raw.get("citationStats"), pipeline.get("citationStats"),
    )
    total = direct_citation_count_value(
        citation_obj, ("total", "count", "citationCount", "citation_count")
    ) if citation_obj else None
    matched = direct_citation_count_value(
        citation_obj, ("cited", "matched", "covered", "linked")
    ) if citation_obj else None
    if total is not None and matched is not None and matched <= total:
        return {
            "coverage": None if total == 0 else clamp01(matched / total),
            "total": total,
            "matched": matched,
            "weighted": total > 0,
            "source": "explicit_counts",
        }

    for container in (pipeline, raw):
        for key in ("citationCoverage", "citation_coverage"):
            value = as_float(container.get(key))
            if value is not None:
                return {"coverage": clamp01(value), "total": None, "matched": None, "weighted": False, "source": key}
    for container in citation_containers:
        for key in COVERAGE_KEYS:
            value = as_float(container.get(key))
            if value is not None:
                return {"coverage": clamp01(value), "total": None, "matched": None, "weighted": False, "source": key}

    tokens = (
        citation_tokens(raw.get("citations"))
        or citation_tokens(pipeline.get("citations"))
        or citation_tokens(answer_obj.get("citations"))
    )
    if not tokens:
        text = norm.get("answerText")
        if isinstance(text, str):
            tokens = [match.group(1) for match in CITATION_RE.finditer(text)]
    if tokens and evidence:
        known: set[str] = set()
        for row in evidence:
            known.update(evidence_tokens(row))
        if known:
            matched_count = sum(1 for token in tokens if token in known)
            return {
                "coverage": clamp01(matched_count / len(tokens)),
                "total": len(tokens),
                "matched": matched_count,
                "weighted": True,
                "source": "marker_linkage",
            }
    return {
        "coverage": None,
        "total": len(tokens) if tokens else None,
        "matched": None,
        "weighted": False,
        "source": "unobserved",
    }


def truthy(value: Any) -> bool:
    return value is True or value == "true" or value == 1


def classify_empty_starvation(norm: dict[str, Any]) -> str:
    raw = norm["raw"]
    pipeline = norm["pipeline"]
    fusion = norm["fusion"]
    rows = [row for row in norm["vectorRetrievals"] if isinstance(row, dict)]

    output_count = None
    for container in (fusion, pipeline, raw):
        for key in (
            "outputCount", "output_count", "finalContextCount", "final_context_count",
            "vectorCount", "vector_count"
        ):
            output_count = as_count(container.get(key)) if isinstance(container, dict) else None
            if output_count is not None:
                break
        if output_count is not None:
            break
    output = fusion_output(fusion) if fusion else None
    if output_count is None and output is not None:
        output_count = len(output)

    nonempty_inputs = None
    if fusion:
        nonempty_inputs = as_count(fusion.get("nonemptyInputs"))
        if nonempty_inputs is None:
            nonempty_inputs = as_count(fusion.get("nonempty_inputs"))
    kept_total = 0
    observed_kept = False
    outcomes = []
    for row in rows:
        outcome = row.get("outcome")
        if isinstance(outcome, str):
            outcomes.append(outcome.upper())
        kept = as_count(row.get("keptCount"))
        if kept is None:
            kept = as_count(row.get("kept_count"))
        if kept is not None:
            observed_kept = True
            kept_total += kept
    if nonempty_inputs is None:
        nonempty_inputs = 0
        for row in rows:
            kept = as_count(row.get("keptCount"))
            if kept is None:
                kept = as_count(row.get("kept_count"))
            if str(row.get("outcome", "")).upper() == "OK" or (kept or 0) > 0:
                nonempty_inputs += 1

    explicit_starved = any(
        truthy(container.get(key))
        for container in (raw, pipeline, fusion)
        if isinstance(container, dict)
        for key in ("starved", "starvation", "rrf.fused.starvation")
    )
    has_input_evidence = (nonempty_inputs or 0) > 0 or kept_total > 0

    if explicit_starved or (has_input_evidence and output_count == 0):
        return "starved"
    if output_count is not None and output_count > 0:
        return "nonempty"
    if kept_total > 0:
        return "nonempty"
    if any(outcome == "NOT_RUN" for outcome in outcomes):
        return "skipped"
    if any(outcome == "ERROR" for outcome in outcomes):
        return "error"
    if nonempty_inputs == 0 and output_count == 0:
        return "empty"
    if observed_kept and nonempty_inputs == 0 and output_count in (None, 0):
        return "empty"
    if rows and outcomes and all(outcome in {"ZERO", "FILTER_ZERO"} for outcome in outcomes if outcome):
        return "empty"
    return "unknown"


def evidence_has_provenance(row: Any) -> bool:
    if not isinstance(row, dict):
        return False
    identity = any(row.get(key) not in (None, "") for key in ("marker", "id", "docId", "doc_id"))
    locator = any(
        row.get(key) not in (None, "")
        for key in (
            "source", "filePath", "file_path", "url", "attachment", "sourceId", "source_id"
        )
    )
    return bool(identity and locator)


def evaluate_attribution(
    norm: dict[str, Any],
    fusion_eval: dict[str, Any],
    citations: dict[str, Any],
) -> dict[str, Any]:
    rows = [row for row in norm["vectorRetrievals"] if isinstance(row, dict)]
    vector_ratio = 0.0
    if rows:
        bound = 0
        for row in rows:
            outcome = str(row.get("outcome", "")).upper()
            execution_id = row.get("executionId")
            if execution_id is None:
                execution_id = row.get("execution_id")
            has_execution = isinstance(execution_id, str) and bool(execution_id.strip())
            if row.get("bindingVerified") is True and has_execution and outcome in {"OK", "ZERO", "FILTER_ZERO"}:
                bound += 1
        vector_ratio = bound / len(rows)

    fusion = norm["fusion"]
    pipeline = norm["pipeline"]
    output_count = None
    for container in (fusion, pipeline):
        for key in (
            "outputCount", "output_count", "finalContextCount", "final_context_count",
            "vectorCount", "vector_count"
        ):
            output_count = as_count(container.get(key)) if isinstance(container, dict) else None
            if output_count is not None:
                break
        if output_count is not None:
            break
    if output_count is None and fusion:
        output_rows = fusion_output(fusion)
        if output_rows is not None:
            output_count = len(output_rows)
    has_output = output_count is not None and output_count > 0

    fusion_ratio = 0.0
    if fusion:
        row_count = int(fusion_eval.get("breakdownRows") or 0)
        if row_count:
            fusion_ratio = float(fusion_eval.get("breakdownRowsWithTerms") or 0) / row_count
        elif fusion_inputs(fusion) is not None and fusion_output(fusion) is not None:
            fusion_ratio = 1.0
        elif output_count == 0:
            fusion_ratio = 1.0

    evidence = norm["evidence"]
    evidence_ratio = None
    if evidence:
        evidence_ratio = sum(1 for row in evidence if evidence_has_provenance(row)) / len(evidence)
    elif has_output:
        evidence_ratio = 0.0

    citation_ratio = citations.get("coverage")
    if citation_ratio is None and has_output:
        citation_ratio = 0.0

    components = {
        "identity": 1.0 if norm.get("traceId") else 0.0,
        "vectorBinding": vector_ratio,
        "fusionProvenance": fusion_ratio,
        "evidenceProvenance": evidence_ratio,
        "citationLinkage": citation_ratio,
    }
    present = [float(value) for value in components.values() if value is not None]
    completeness = mean(present)
    return {"components": components, "completeness": completeness}


def evaluate_traces(traces: list[Any], input_info: dict[str, Any] | None = None) -> dict[str, Any]:
    fusion_present = 0
    fusion_consistent = 0
    violations: Counter[str] = Counter()
    breakdown_rows = 0
    breakdown_rows_ok = 0
    breakdown_rows_terms = 0
    weighted_terms_checked = 0
    recomputed = 0
    recomputed_match = 0

    coverage_values: list[float] = []
    weighted_citations = 0
    weighted_cited = 0
    latencies: list[float] = []
    latency_sources: Counter[str] = Counter()
    classes: Counter[str] = Counter()
    completeness_values: list[float] = []
    complete_count = 0
    component_samples: defaultdict[str, list[float]] = defaultdict(list)

    for position, item in enumerate(traces, start=1):
        if isinstance(item, tuple) and len(item) == 3:
            raw_trace, source, ordinal = item
        else:
            raw_trace, source, ordinal = item, "", position
        if not isinstance(raw_trace, dict):
            continue
        norm = normalize_trace(raw_trace, source=source, ordinal=ordinal)
        fusion_eval = evaluate_fusion(norm["fusion"])
        citations = citation_info(norm)
        attribution = evaluate_attribution(norm, fusion_eval, citations)
        empty_class = classify_empty_starvation(norm)

        if fusion_eval["present"]:
            fusion_present += 1
            if fusion_eval["consistent"]:
                fusion_consistent += 1
            violations.update(fusion_eval["errors"])
            breakdown_rows += int(fusion_eval["breakdownRows"])
            breakdown_rows_ok += int(fusion_eval["breakdownRowsOk"])
            breakdown_rows_terms += int(fusion_eval["breakdownRowsWithTerms"])
            weighted_terms_checked += int(fusion_eval["weightedTermsChecked"])
            if fusion_eval["recomputed"]:
                recomputed += 1
                if fusion_eval["recomputeMatch"]:
                    recomputed_match += 1

        if citations.get("coverage") is not None:
            coverage_values.append(float(citations["coverage"]))
        if citations.get("weighted") and citations.get("total") is not None and citations.get("matched") is not None:
            weighted_citations += int(citations["total"])
            weighted_cited += int(citations["matched"])

        if norm.get("latencyMs") is not None:
            latencies.append(float(norm["latencyMs"]))
            latency_sources[str(norm.get("latencyKey") or "unknown")] += 1

        classes[empty_class] += 1

        if attribution.get("completeness") is not None:
            completeness_values.append(float(attribution["completeness"]))
            if float(attribution["completeness"]) >= 0.999999:
                complete_count += 1
        for name, value in attribution["components"].items():
            if value is not None:
                component_samples[name].append(float(value))

    classified = classes["empty"] + classes["starved"] + classes["nonempty"]
    summary = {
        "schema": SCHEMA,
        "input": input_info or {},
        "traces": len(traces),
        "fusion": {
            "traces": fusion_present,
            "missing": len(traces) - fusion_present,
            "consistent": fusion_consistent,
            "consistencyRatio": round_or_none(ratio(fusion_consistent, fusion_present)),
            "breakdownRows": breakdown_rows,
            "breakdownRowsOk": breakdown_rows_ok,
            "breakdownRowsWithTerms": breakdown_rows_terms,
            "weightedTermsChecked": weighted_terms_checked,
            "recomputedTraces": recomputed,
            "recomputedMatch": recomputed_match,
            "violations": dict(sorted(violations.items())),
        },
        "citations": {
            "tracesWithCoverage": len(coverage_values),
            "meanCoverage": round_or_none(mean(coverage_values)),
            "weightedCoverage": round_or_none(ratio(weighted_cited, weighted_citations)),
            "citations": weighted_citations,
            "cited": weighted_cited,
        },
        "latencyMs": {
            "count": len(latencies),
            "p50": round_or_none(percentile(latencies, 0.50), 3),
            "p95": round_or_none(percentile(latencies, 0.95), 3),
            "mean": round_or_none(mean(latencies), 3),
            "min": round_or_none(min(latencies) if latencies else None, 3),
            "max": round_or_none(max(latencies) if latencies else None, 3),
            "sources": dict(sorted(latency_sources.items())),
        },
        "empty": {
            "classified": classified,
            "empty": classes["empty"],
            "starved": classes["starved"],
            "nonempty": classes["nonempty"],
            "skipped": classes["skipped"],
            "error": classes["error"],
            "unknown": classes["unknown"],
            "emptyRate": round_or_none(ratio(classes["empty"], classified)),
            "starvationRate": round_or_none(ratio(classes["starved"], classified)),
        },
        "attribution": {
            "traces": len(completeness_values),
            "meanCompleteness": round_or_none(mean(completeness_values)),
            "complete": complete_count,
            "completeRatio": round_or_none(ratio(complete_count, len(completeness_values))),
            "componentRates": {
                name: round_or_none(mean(values))
                for name, values in sorted(component_samples.items())
            },
        },
    }
    return summary


def sensitive_name(path: Path) -> bool:
    lowered = path.name.lower()
    return any(part in lowered for part in SENSITIVE_NAME_PARTS)


def expand_input_paths(paths: Iterable[str]) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    missing: list[str] = []
    for raw_path in paths:
        path = Path(raw_path)
        if not path.exists():
            missing.append(str(path))
            continue
        if path.is_dir():
            candidates = sorted(list(path.rglob("*.json")) + list(path.rglob("*.jsonl")))
            files.extend(candidate for candidate in candidates if candidate.is_file() and not sensitive_name(candidate))
        elif path.is_file() and not sensitive_name(path):
            files.append(path)
    return files, missing


def read_json_document(path: Path) -> tuple[list[Any], list[str]]:
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return [], ["read_error"]
    if path.suffix.lower() in {".jsonl", ".ndjson"}:
        documents = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                documents.append(json.loads(line))
            except json.JSONDecodeError:
                errors.append(f"jsonl_parse_error_line_{line_number}")
        return documents, errors
    try:
        return [json.loads(text)], errors
    except json.JSONDecodeError:
        # Some ad-hoc exports use JSONL content with a .json suffix.
        documents = []
        line_errors = 0
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                documents.append(json.loads(line))
            except json.JSONDecodeError:
                line_errors += 1
        if documents and not line_errors:
            return documents, errors
        return [], ["json_parse_error"]


def load_traces(paths: Iterable[str]) -> tuple[list[tuple[dict[str, Any], str, int]], dict[str, Any]]:
    files, missing = expand_input_paths(paths)
    traces: list[tuple[dict[str, Any], str, int]] = []
    parse_errors: Counter[str] = Counter()
    documents = 0
    ordinal = 0
    for path in files:
        docs, errors = read_json_document(path)
        parse_errors.update(errors)
        documents += len(docs)
        if docs and all(isinstance(document, dict) and is_exported_stream_event(document) for document in docs):
            extracted = group_stream_events(docs)
        else:
            extracted = []
            for document in docs:
                extracted.extend(extract_traces(document))
        for trace in extracted:
            ordinal += 1
            traces.append((trace, str(path), ordinal))
    info = {
        "files": len(files),
        "documents": documents,
        "traces": len(traces),
        "parseErrors": sum(parse_errors.values()),
        "parseErrorKinds": dict(sorted(parse_errors.items())),
        "missingInputs": missing,
    }
    return traces, info


def compact_json(summary: dict[str, Any], pretty: bool = False) -> str:
    if pretty:
        return json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True)
    return json.dumps(summary, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def strict_exit_code(summary: dict[str, Any]) -> int:
    input_info = summary.get("input") or {}
    if input_info.get("missingInputs") or input_info.get("parseErrors") or not summary.get("traces"):
        return 2
    fusion = summary.get("fusion") or {}
    if fusion.get("violations"):
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline /chat RAG trace fixture evaluator")
    parser.add_argument("fixtures", nargs="+", help="JSON/JSONL fixture files or directories")
    parser.add_argument("--pretty", action="store_true", help="pretty-print the JSON summary")
    parser.add_argument("--strict", action="store_true", help="nonzero exit on input or fusion-consistency failures")
    args = parser.parse_args(argv)

    traces, input_info = load_traces(args.fixtures)
    summary = evaluate_traces(traces, input_info=input_info)
    print(compact_json(summary, pretty=args.pretty))
    if args.strict:
        return strict_exit_code(summary)
    return 0 if traces else 2


if __name__ == "__main__":
    sys.exit(main())
