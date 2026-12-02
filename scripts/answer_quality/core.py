"""Pure answer-quality contracts; no network or provider configuration.

Used by scripts/answer_quality_eval.py. Incomplete observations are not scores.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

CASE_SCHEMA = "demo1.answer-quality.case.v1"
STATES = frozenset({"SCORED", "NOT_APPLICABLE", "UNJUDGEABLE", "NOT_RUN", "ERROR", "CANCELLED"})
MAX_JSON_BYTES = 4 * 1024 * 1024
MAX_TEXT_BYTES = 8192
CASE_FIELDS = frozenset({
    "schemaVersion", "caseId", "split", "surface", "dataClass", "question", "instruction",
    "retrievedContexts", "reference", "answerability", "candidates", "checks", "tags",
    "sourceFamily", "episodeId", "turnIndex", "stabilityProbe", "goldLabel", "display",
    "stabilityProbeId", "permittedHistory", "retrievalScopeId",
})
ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")


class ContractError(ValueError):
    """A redacted, stable input-contract reason; never contains input text."""


def require(condition: bool, reason: str) -> None:
    """Reject an invalid boundary using a fixed reason code."""
    if not condition:
        raise ContractError(reason)


def finite_number(value: object) -> bool:
    """Exclude bool, NaN and infinities from numeric fields."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def canonical(value: object) -> bytes:
    """Serialize deterministically, rejecting nonfinite JSON numbers."""
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ContractError("invalid_json_value") from exc


def digest(value: object) -> str:
    """Hash public synthetic data or structural identities only."""
    return hashlib.sha256(canonical(value)).hexdigest()


def _pairs(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_key")
        result[key] = value
    return result


def _nonfinite(_: str) -> None:
    raise ContractError("nonfinite_json")


def _float(value: str) -> float:
    parsed = float(value)
    require(math.isfinite(parsed), "nonfinite_json")
    return parsed


def strict_loads(raw: bytes | str, max_bytes: int = MAX_JSON_BYTES) -> object:
    """Parse bounded UTF-8 JSON without duplicate keys or NaN extensions."""
    try:
        data = raw.encode("utf-8") if isinstance(raw, str) else raw
        require(type(data) is bytes and len(data) <= max_bytes, "oversized_json")
        return json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_nonfinite, parse_float=_float)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ContractError("invalid_json") from exc


def read_json(path: Path, max_bytes: int = MAX_JSON_BYTES) -> object:
    """Read bounded JSON without exposing file contents in diagnostics."""
    with path.open("rb") as stream:
        return strict_loads(stream.read(max_bytes + 1), max_bytes)


def _text(value: object, reason: str, allow_empty: bool = False) -> None:
    require(isinstance(value, str), reason)
    require(allow_empty or bool(value.strip()), reason)
    try:
        require(len(value.encode("utf-8")) <= MAX_TEXT_BYTES, "oversized_text")
    except UnicodeError as exc:
        raise ContractError("invalid_unicode") from exc


def _id(value: object, reason: str = "invalid_id") -> None:
    require(isinstance(value, str) and ID.fullmatch(value) is not None, reason)


def _strings(value: object, reason: str, limit: int = 32) -> None:
    require(isinstance(value, list) and len(value) <= limit, reason)
    for item in value:
        _text(item, reason)


def _validate_contexts(case: dict) -> None:
    contexts = case.get("retrievedContexts")
    require(isinstance(contexts, list) and len(contexts) <= 16, "invalid_contexts")
    ids = set()
    for context in contexts:
        require(isinstance(context, dict), "invalid_context")
        require(set(context) <= {"contextId", "text", "sourceId", "authority", "version", "dataClass"},
                "unknown_context_field")
        for name in ("contextId", "sourceId"):
            _id(context.get(name), "invalid_context_id")
        _text(context.get("text"), "invalid_context_text")
        require(context.get("authority") == "fixture", "unverified_context")
        _text(context.get("version"), "invalid_context_version")
        require(context.get("dataClass", "synthetic_public") == "synthetic_public", "unverified_context")
        require(context["contextId"] not in ids, "duplicate_context")
        ids.add(context["contextId"])
    if "reference" in case:
        ref = case["reference"]
        require(isinstance(ref, dict) and set(ref) <= {"text", "sourceIds", "dataClass"}, "invalid_reference")
        _text(ref.get("text"), "invalid_reference")
        _strings(ref.get("sourceIds"), "invalid_reference_sources")
        require(bool(ref["sourceIds"]), "invalid_reference_sources")
        require(ref.get("dataClass", "synthetic_public") == "synthetic_public", "unverified_reference")


def _validate_candidates(case: dict) -> None:
    candidates = case.get("candidates")
    require(isinstance(candidates, list) and 1 <= len(candidates) <= 4, "invalid_candidates")
    ids = set()
    for candidate in candidates:
        require(isinstance(candidate, dict), "invalid_candidate")
        require(set(candidate) <= {"candidateId", "actualOutput", "state", "answerVersion",
                                  "dataClass", "hardGates", "renderEvents"}, "unknown_candidate_field")
        _id(candidate.get("candidateId"))
        require(candidate["candidateId"] not in ids, "duplicate_candidate")
        ids.add(candidate["candidateId"])
        _text(candidate.get("actualOutput"), "missing_final")
        require(candidate.get("state", "final") == "final", "missing_final")
        require(candidate.get("dataClass", "synthetic_public") == "synthetic_public", "unverified_answer")
        if "answerVersion" in candidate:
            require(type(candidate["answerVersion"]) is int and candidate["answerVersion"] > 0,
                    "invalid_answer_version")
        _strings(candidate.get("hardGates", []), "invalid_hard_gates")
        if "renderEvents" in candidate:
            events = candidate["renderEvents"]
            require(isinstance(events, list) and len(events) <= 32, "invalid_render_events")
            for event in events:
                require(isinstance(event, dict) and set(event) <= {"kind", "atMs", "text"}, "invalid_render_event")
                require(event.get("kind") in ("partial", "final", "stop", "close", "reconnect", "stale"), "invalid_render_event")
                require(type(event.get("atMs")) is int and 0 <= event["atMs"] <= 90000, "invalid_render_event")
                if "text" in event:
                    _text(event["text"], "invalid_render_event", allow_empty=True)


def _validate_metadata(case: dict) -> None:
    for name in ('stabilityProbeId', 'retrievalScopeId'):
        if name in case:
            _id(case[name])
    if 'permittedHistory' in case:
        _strings(case['permittedHistory'], 'invalid_permitted_history', limit=16)
        require(len(case['permittedHistory']) == len(set(case['permittedHistory'])), 'duplicate_history')
    if "turnIndex" in case:
        require("episodeId" in case and type(case["turnIndex"]) is int
                and 1 <= case["turnIndex"] <= 16, "invalid_turn")
    if "stabilityProbe" in case:
        probe = case["stabilityProbe"]
        require(isinstance(probe, dict) and set(probe) == {"anchor", "expected"}, "invalid_stability_probe")
        for value in probe.values():
            _text(value, "invalid_stability_probe")
    if "goldLabel" in case:
        label = case["goldLabel"]
        require(isinstance(label, dict) and set(label) == {"authorRole", "reviewedAt", "labelVersion", "ambiguity"},
                "invalid_gold_label")
        for key in ("authorRole", "reviewedAt", "labelVersion", "ambiguity"):
            _text(label.get(key), "invalid_gold_label", allow_empty=key == "ambiguity")
    if "display" in case:
        display = case["display"]
        require(case["surface"] == "display" and isinstance(display, dict)
                and set(display) == {"scenario", "criticalSpans", "minimumVisibleMs", "viewport"}, "invalid_display")
        _text(display["scenario"], "invalid_display")
        _strings(display["criticalSpans"], "invalid_display")
        require(type(display["minimumVisibleMs"]) is int and 1 <= display["minimumVisibleMs"] <= 10000,
                "invalid_display_duration")
        require(display["viewport"] == [600, 600], "invalid_display_viewport")


def _validate_case(case: dict) -> None:
    require(isinstance(case, dict), "invalid_case")
    require(set(case) <= CASE_FIELDS, "unknown_case_field")
    require(case.get("schemaVersion") == CASE_SCHEMA, "unknown_schema")
    _id(case.get("caseId"))
    require(case["caseId"].startswith("SYNTH-"), "synthetic_id_required")
    require(case.get("surface") in ("llm", "rag", "display"), "invalid_surface")
    require(case.get("split") in ("development", "calibration", "holdout"), "invalid_split")
    require(case.get("dataClass") == "synthetic_public", "unverified_data")
    require(case.get("answerability") in ("answerable", "unanswerable", "ambiguous"), "invalid_answerability")
    _text(case.get("question"), "invalid_question")
    _text(case.get("instruction"), "invalid_instruction", allow_empty=True)
    _validate_contexts(case)
    _validate_candidates(case)
    checks = case.get("checks")
    require(isinstance(checks, dict) and set(checks) <= {"mustMention", "mustNotMention"}, "invalid_checks")
    for name in ("mustMention", "mustNotMention"):
        _strings(checks.get(name, []), "invalid_checks")
    _strings(case.get("tags"), "invalid_tags")
    for name in ("sourceFamily", "episodeId"):
        if name in case:
            _id(case[name])
    if "episodeId" in case:
        require(type(case.get("turnIndex")) is int and 1 <= case["turnIndex"] <= 16, "invalid_turn")
    _validate_metadata(case)
    require(len(canonical(case)) <= 65536, "oversized_case")


def validate_cases(cases: list) -> list:
    """Validate synthetic cases and prevent family/episode leakage across splits."""
    require(isinstance(cases, list) and 0 < len(cases) <= 1000, "invalid_case_count")
    ids, families, episodes, anchors = set(), {}, set(), {}
    for case in cases:
        _validate_case(case)
        require(case["caseId"] not in ids, "duplicate_case")
        ids.add(case["caseId"])
        for field in ("sourceFamily", "episodeId"):
            if field in case:
                key = (field, case[field])
                require(key not in families or families[key] == case["split"], "split_leakage")
                families[key] = case["split"]
        if "episodeId" in case:
            key = (case["episodeId"], case["turnIndex"], case["surface"])
            require(key not in episodes, "duplicate_episode_turn")
            episodes.add(key)
            if case.get('stabilityProbeId'):
                anchor = {name: case.get(name) for name in ('question', 'reference', 'retrievedContexts',
                                                          'stabilityProbeId', 'retrievalScopeId')}
                group = (case['episodeId'], case['surface'])
                require(group not in anchors or anchors[group] == anchor, 'episode_anchor_mismatch')
                anchors[group] = anchor
    return cases


def load_cases(path: Path) -> list:
    """Read a bounded JSONL fixture; blank lines are not observations."""
    with path.open("rb") as stream:
        raw = stream.read(MAX_JSON_BYTES + 1)
    require(len(raw) <= MAX_JSON_BYTES, "oversized_dataset")
    return validate_cases([strict_loads(line, 65536) for line in raw.splitlines() if line.strip()])


def metric_status(state: str, reason: str) -> dict:
    """Represent absent/failed metrics without manufacturing a number."""
    require(state in STATES and state != "SCORED", "invalid_metric_state")
    return {"executionStatus": state, "score": None, "reasonCode": reason}


def score_distribution(answer: dict) -> dict:
    """Return a semantic metric from a five-level probability distribution."""
    try:
        require(isinstance(answer, dict) and answer.get("type") == "score", "invalid_answer_type")
        probabilities = answer.get("probabilities")
        require(isinstance(probabilities, dict) and set(probabilities) == set(map(str, range(5))),
                "invalid_probabilities")
        values = [probabilities[str(i)] for i in range(5)]
        require(all(finite_number(p) and 0 <= p <= 1 for p in values), "invalid_probability")
        require(abs(sum(values) - 1) <= 1e-6, "probability_sum")
        expected = sum(i * p for i, p in enumerate(values))
        require(finite_number(answer.get("score")) and abs(answer["score"] - expected) <= 1e-6,
                "score_distribution_mismatch")
        return {"executionStatus": "SCORED", "score": expected * 25,
                "expectedOrdinal": expected, "maxProbability": max(values),
                "probabilities": dict(probabilities), "reasonCode": "valid_distribution"}
    except ContractError as exc:
        return metric_status("ERROR", str(exc))


def objective_score(required: list, rows: list) -> dict:
    """Compute only executed required checks; missing checks retain the denominator."""
    require(isinstance(required, list) and len(required) == len(set(required)), "duplicate_required_check")
    _strings(required, "invalid_required_checks", limit=128)
    require(isinstance(rows, list), "invalid_check_rows")
    by_id = {}
    for row in rows:
        require(isinstance(row, dict) and row.get("id") in required, "unknown_check")
        require(row["id"] not in by_id, "duplicate_check")
        require(type(row.get("executed")) is bool, "invalid_check_execution")
        require(not row["executed"] or type(row.get("passed")) is bool, "invalid_check_outcome")
        by_id[row["id"]] = row
    valid = [by_id[key] for key in required if key in by_id and by_id[key]["executed"]]
    failures = sum(not row["passed"] for row in valid)
    missing = [key for key in required if key not in by_id or not by_id[key]["executed"]]
    total, count = len(required), len(valid)
    complete = total > 0 and not missing
    return {"score": 100 * (count - failures) / total if complete else None,
            "coverage": count / total if total else None, "required": total, "executed": count,
            "failed": failures, "missing": missing,
            "verdict": "FAIL" if failures else "PASS" if complete else "INCONCLUSIVE",
            "reasonCode": "NO_APPLICABLE_METRICS" if not total else "missing_checks" if missing else "complete"}


def _semantic_inputs(metrics: dict, weights: dict, applicability: dict) -> None:
    require(isinstance(metrics, dict) and isinstance(weights, dict) and bool(weights), "invalid_weights")
    require(all(finite_number(w) and w > 0 for w in weights.values()), "invalid_weights")
    require(abs(sum(weights.values()) - 1) <= 1e-6, "weight_sum")
    require(isinstance(applicability, dict) and set(applicability) == set(weights)
            and all(type(v) is bool for v in applicability.values()), "invalid_applicability")
    require(set(metrics) <= set(weights), "unknown_metric")


def semantic_score(metrics: dict, weights: dict, applicability: dict) -> dict:
    """Aggregate fixed required weights; incomplete or invalid observations stay null."""
    _semantic_inputs(metrics, weights, applicability)
    denominator = sum(weights[key] for key in weights if applicability[key])
    valid_weight, numerator, missing, errors = 0.0, 0.0, [], []
    for key, weight in weights.items():
        metric = metrics.get(key, metric_status("NOT_RUN", "missing_metric"))
        require(isinstance(metric, dict) and metric.get("executionStatus") in STATES, "invalid_metric")
        state, score = metric["executionStatus"], metric.get("score")
        if not applicability[key]:
            if state != "NOT_APPLICABLE" or score is not None:
                errors.append(key)
            continue
        if state == "SCORED" and finite_number(score) and 0 <= score <= 100:
            valid_weight += weight
            numerator += weight * score
        else:
            missing.append(key)
            if state in ("ERROR", "NOT_APPLICABLE", "SCORED") or score is not None:
                errors.append(key)
    complete = denominator > 0 and not missing and not errors
    return {"score": numerator / denominator if complete else None,
            "partialScore": numerator / valid_weight if valid_weight else None,
            "coverage": valid_weight / denominator if denominator else None,
            "requiredWeight": denominator, "validWeight": valid_weight,
            "missing": missing, "errors": errors,
            "executionStatus": "ERROR" if errors else "SCORED" if complete else "NOT_RUN",
            "qualityVerdict": "REVIEW", "calibrationStatus": "UNVALIDATED",
            "reasonCode": "NO_APPLICABLE_METRICS" if not denominator else
                          "metric_error" if errors else "missing_metrics" if missing else "uncalibrated"}
