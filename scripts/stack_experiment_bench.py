"""Deterministic baseline-vs-candidate comparator for cross-stack experiments.

The comparator accepts benchmark rows for Java Spring, Python, and Node.js,
matches baseline and candidate rows by workload, and decides whether the
candidate may be promoted.  Latency inputs are execution measurements before
cross-process hop overhead.  Candidate totals always add IPC latency, HTTP hop
latency, and an operational-complexity penalty before comparison.

Canonical input rows carry experimentId/workloadId, stack, latencyMs,
accuracy, and citationParity.  Optional fields include ipcLatencyMs,
httpHopLatencyMs, operationalComplexity, costUsd, throughputRps, and weight.
The default complexity charge is 10 ms for each candidate complexity unit
above the paired baseline; callers can override the unit charge or supply an
explicit operationalComplexityPenaltyMs measurement.

No network, wall-clock, random, or third-party dependency is used.  Equal
inputs therefore produce byte-identical reports independent of row order.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

SCHEMA = "demo1.stack-experiment-bench.v1"
PROMOTE = "PROMOTE"
HOLD = "HOLD"
ROLLBACK = "ROLLBACK_TO_INCUMBENT"

DEFAULT_COMPLEXITY_UNIT_PENALTY_MS = 10.0
ROUND_DIGITS = 6

_STACK_ALIASES = {
    "java": "java-spring",
    "javaspring": "java-spring",
    "spring": "java-spring",
    "springboot": "java-spring",
    "python": "python",
    "python3": "python",
    "py": "python",
    "node": "nodejs",
    "nodejs": "nodejs",
    "node js": "nodejs",
    "javascript": "nodejs",
    "js": "nodejs",
}
_STACK_SORT = {"java-spring": 0, "python": 1, "nodejs": 2}

_ID_FIELDS = ("experimentId", "experiment_id", "id", "benchmarkId", "benchmark_id")
_WORKLOAD_FIELDS = ("workloadId", "workload_id", "workload", "caseId", "case_id", "name")
_STACK_FIELDS = ("stack", "runtime", "language", "platform")
_LATENCY_ALIASES = ("latencyMs", "executionLatencyMs", "durationMs", "elapsedMs")
_IPC_ALIASES = ("ipcLatencyMs", "ipcMs", "crossProcessIpcLatencyMs", "crossProcessLatencyMs")
_HTTP_ALIASES = ("httpHopLatencyMs", "httpHopMs", "httpLatencyMs", "networkHopLatencyMs")
_COMPLEXITY_ALIASES = ("operationalComplexity", "operationalComplexityUnits", "complexityUnits", "processCount")
_COMPLEXITY_PENALTY_ALIASES = ("operationalComplexityPenaltyMs", "complexityPenaltyMs")
_ACCURACY_ALIASES = ("accuracy", "accuracyRatio", "accuracyPct")
_CITATION_ALIASES = ("citationParity", "citationParityRatio", "citationParityPct", "citationAccuracy")
_COST_ALIASES = ("costUsd", "costUSD", "cost")
_THROUGHPUT_ALIASES = ("throughputRps", "throughputPerSecond", "requestsPerSecond")
_WEIGHT_ALIASES = ("weight", "sampleCount", "samples")


class BenchInputError(ValueError):
    """Raised when an input file or row is structurally unusable."""


def _round(value):
    if value is None:
        return None
    rounded = round(float(value), ROUND_DIGITS)
    return 0.0 if rounded == 0 else rounded


def _finite_float(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BenchInputError(f"{field} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise BenchInputError(f"{field} must be a finite number")
    return number


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise BenchInputError(f"{field} must be a non-empty string")
    return value.strip()


def _first_text(record, names, field):
    for name in names:
        if name in record and record[name] is not None:
            return _text(record[name], field)
    return None


def canonical_stack(value):
    """Return the canonical stack token for supported benchmark runtimes."""
    text = _text(value, "stack")
    key = text.strip().casefold().replace("_", "-")
    compact = "".join(ch for ch in key if ch.isalnum())
    for candidate in (key, key.replace("-", " "), compact):
        if candidate in _STACK_ALIASES:
            return _STACK_ALIASES[candidate]
    supported = ", ".join(sorted(set(_STACK_ALIASES.values())))
    raise BenchInputError(f"unsupported stack {text!r}; supported stacks: {supported}")


def _metric_mapping(record):
    merged = {}
    for nested_name in ("metrics", "measurements", "results"):
        nested = record.get(nested_name)
        if isinstance(nested, dict):
            merged.update(nested)
            break
    for key, value in record.items():
        if key not in {"metrics", "measurements", "results"} and key not in merged:
            merged[key] = value
    return merged


def _aliased_raw_detail(metrics, aliases):
    found = [(name, metrics[name]) for name in aliases if name in metrics and metrics[name] is not None]
    if not found:
        return None, None
    first_name, first_value = found[0]
    for name, value in found[1:]:
        if value != first_value:
            raise BenchInputError(f"conflicting aliases {first_name!r} and {name!r}")
    return first_name, first_value


def _aliased_raw(metrics, aliases):
    _name, value = _aliased_raw_detail(metrics, aliases)
    return value


def _aliased_number(metrics, aliases, field, *, minimum=0.0, default=None):
    raw = _aliased_raw(metrics, aliases)
    if raw is None:
        return default
    number = _finite_float(raw, field)
    if minimum is not None and number < minimum:
        raise BenchInputError(f"{field} must be >= {minimum}")
    return number


def _ratio(raw, field, *, explicit_percent=False):
    if isinstance(raw, bool):
        number = 1.0 if raw else 0.0
    else:
        number = _finite_float(raw, field)
    if explicit_percent:
        if 0.0 <= number <= 100.0:
            return number / 100.0
        raise BenchInputError(f"{field} percent must be in [0,100]")
    if 0.0 <= number <= 1.0:
        return number
    if 1.0 < number <= 100.0:
        return number / 100.0
    raise BenchInputError(f"{field} must be a ratio in [0,1] or percent in [0,100]")


def _aliased_ratio(metrics, aliases, field):
    name, raw = _aliased_raw_detail(metrics, aliases)
    return None if raw is None else _ratio(raw, field, explicit_percent=bool(name and name.endswith("Pct")))


def normalize_experiment(record, fallback_id=None):
    """Normalize one raw experiment row into the comparator's metric schema.

    Required identity fields are a workload identifier and a supported stack.
    Required measured values may be absent; absence is evidence-incomplete and
    yields HOLD rather than silently zero-filling quality measurements.
    """
    if not isinstance(record, dict):
        raise BenchInputError("experiment row must be an object")
    metrics = _metric_mapping(record)
    experiment_id = _first_text(record, _ID_FIELDS, "experimentId") or fallback_id
    if experiment_id is not None:
        experiment_id = _text(experiment_id, "experimentId")
    workload_id = _first_text(record, _WORKLOAD_FIELDS, "workloadId") or experiment_id
    if workload_id is None:
        raise BenchInputError("experiment row requires experimentId or workloadId")
    workload_id = _text(workload_id, "workloadId")
    if experiment_id is None:
        experiment_id = workload_id
    stack_raw = _first_text(record, _STACK_FIELDS, "stack")
    if stack_raw is None:
        raise BenchInputError(f"experiment {experiment_id!r} requires stack")
    stack = canonical_stack(stack_raw)

    latency = _aliased_number(metrics, _LATENCY_ALIASES, "latencyMs")
    ipc = _aliased_number(metrics, _IPC_ALIASES, "ipcLatencyMs", default=0.0)
    http = _aliased_number(metrics, _HTTP_ALIASES, "httpHopLatencyMs", default=0.0)
    complexity = _aliased_number(metrics, _COMPLEXITY_ALIASES, "operationalComplexity", default=1.0)
    complexity_penalty = _aliased_number(
        metrics, _COMPLEXITY_PENALTY_ALIASES, "operationalComplexityPenaltyMs"
    )
    weight = _aliased_number(metrics, _WEIGHT_ALIASES, "weight", minimum=None, default=1.0)
    if weight <= 0:
        raise BenchInputError("weight must be > 0")
    accuracy = _aliased_ratio(metrics, _ACCURACY_ALIASES, "accuracy")
    citation = _aliased_ratio(metrics, _CITATION_ALIASES, "citationParity")
    cost = _aliased_number(metrics, _COST_ALIASES, "costUsd")
    throughput = _aliased_number(metrics, _THROUGHPUT_ALIASES, "throughputRps")

    return {
        "experimentId": experiment_id,
        "workloadId": workload_id,
        "stack": stack,
        "latencyMs": latency,
        "ipcLatencyMs": ipc,
        "httpHopLatencyMs": http,
        "operationalComplexity": complexity,
        "operationalComplexityPenaltyMs": complexity_penalty,
        "accuracy": accuracy,
        "citationParity": citation,
        "costUsd": cost,
        "throughputRps": throughput,
        "weight": weight,
    }


def _looks_like_experiment(payload):
    return isinstance(payload, dict) and any(key in payload for key in _ID_FIELDS + _WORKLOAD_FIELDS)


def normalize_experiments(payload):
    """Normalize a list, mapping, wrapper object, or single experiment object."""
    if isinstance(payload, list):
        rows = payload
        return [normalize_experiment(row) for row in rows]
    if not isinstance(payload, dict):
        raise BenchInputError("experiment input must be a JSON object or array")
    for wrapper in ("experiments", "runs", "results", "rows"):
        if isinstance(payload.get(wrapper), list):
            return [normalize_experiment(row) for row in payload[wrapper]]
    if _looks_like_experiment(payload):
        return [normalize_experiment(payload)]
    if payload and all(isinstance(value, dict) for value in payload.values()):
        rows = []
        for key in sorted(payload):
            rows.append(normalize_experiment(payload[key], fallback_id=key))
        return rows
    raise BenchInputError("experiment input contains no experiment rows")


def read_json_payload(path):
    """Read a UTF-8 JSON document or JSON-lines experiment file."""
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError as document_error:
        rows = []
        try:
            for line in text.splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        except json.JSONDecodeError:
            raise BenchInputError(f"{path}: invalid JSON") from document_error
        if rows and all(isinstance(row, dict) for row in rows):
            return rows
        raise BenchInputError(f"{path}: invalid JSON") from document_error


def load_experiments(path):
    return normalize_experiments(read_json_payload(path))


def _stack_sort_key(stack):
    return (_STACK_SORT.get(stack, len(_STACK_SORT)), stack)


def _index(rows):
    by_composite = {}
    by_workload = {}
    for row in rows:
        composite = (row["workloadId"], row["stack"])
        by_composite.setdefault(composite, []).append(row)
        by_workload.setdefault(row["workloadId"], []).append(row)
    return by_composite, by_workload


def _pair_sort_key(pair):
    baseline, candidate, _match_type = pair
    return (
        baseline["workloadId"],
        _stack_sort_key(baseline["stack"]),
        _stack_sort_key(candidate["stack"]),
        baseline["experimentId"],
        candidate["experimentId"],
    )


def pair_experiments(baseline_rows, candidate_rows):
    """Match rows by workload+stack, with one-to-one cross-stack fallback.

    Exact workload+stack matches are preferred.  When a workload has exactly
    one unmatched row on each side, those rows are paired as an explicit
    cross-stack comparison.  Ambiguous duplicates are never paired silently.
    """
    baseline_composite, _baseline_workloads = _index(baseline_rows)
    candidate_composite, _candidate_workloads = _index(candidate_rows)
    pairs = []
    issues = []
    matched_baseline = set()
    matched_candidate = set()

    for key in sorted(set(baseline_composite) & set(candidate_composite)):
        left = baseline_composite[key]
        right = candidate_composite[key]
        workload, stack = key
        if len(left) == len(right) == 1:
            pairs.append((left[0], right[0], "same-stack"))
            matched_baseline.add(key)
            matched_candidate.add(key)
        else:
            issues.append(f"duplicate-match-key:{workload}:{stack}")

    remaining_baseline = [
        row for key, rows in sorted(baseline_composite.items()) if key not in matched_baseline for row in rows
    ]
    remaining_candidate = [
        row for key, rows in sorted(candidate_composite.items()) if key not in matched_candidate for row in rows
    ]
    left_by_workload = {}
    right_by_workload = {}
    for row in remaining_baseline:
        left_by_workload.setdefault(row["workloadId"], []).append(row)
    for row in remaining_candidate:
        right_by_workload.setdefault(row["workloadId"], []).append(row)

    consumed_left = set()
    consumed_right = set()
    for workload in sorted(set(left_by_workload) & set(right_by_workload)):
        left = left_by_workload[workload]
        right = right_by_workload[workload]
        if len(left) == len(right) == 1:
            pairs.append((left[0], right[0], "cross-stack"))
            consumed_left.add(id(left[0]))
            consumed_right.add(id(right[0]))

    for row in remaining_baseline:
        key = (row["workloadId"], row["stack"])
        if key not in matched_baseline and id(row) not in consumed_left:
            issues.append(f"unmatched-baseline:{row['workloadId']}:{row['stack']}:{row['experimentId']}")
    for row in remaining_candidate:
        key = (row["workloadId"], row["stack"])
        if key not in matched_candidate and id(row) not in consumed_right:
            issues.append(f"unmatched-candidate:{row['workloadId']}:{row['stack']}:{row['experimentId']}")

    pairs.sort(key=_pair_sort_key)
    return pairs, sorted(set(issues))


def _sum_present(rows, side, field):
    values = [row[side][field] for row in rows if row[side].get(field) is not None]
    return math.fsum(values) if values else None


def _paired_sum(rows, field):
    values = []
    for row in rows:
        if row["baseline"].get(field) is not None and row["candidate"].get(field) is not None:
            values.append((row["baseline"][field], row["candidate"][field]))
    if not values:
        return None, None
    return math.fsum(baseline for baseline, _candidate in values), math.fsum(candidate for _baseline, candidate in values)


def compare_pair(baseline, candidate, *, complexity_unit_penalty_ms=DEFAULT_COMPLEXITY_UNIT_PENALTY_MS,
                 latency_tolerance_ms=0.0, quality_tolerance=0.0):
    """Compare one matched pair and return rounded paired deltas."""
    missing = []
    for side_name, row in (("baseline", baseline), ("candidate", candidate)):
        for field in ("latencyMs", "accuracy", "citationParity"):
            if row[field] is None:
                missing.append(f"{side_name}-{field}")

    baseline_ipc = baseline["ipcLatencyMs"] or 0.0
    baseline_http = baseline["httpHopLatencyMs"] or 0.0
    candidate_ipc = candidate["ipcLatencyMs"] or 0.0
    candidate_http = candidate["httpHopLatencyMs"] or 0.0
    excess_complexity = max(
        0.0, (candidate["operationalComplexity"] or 0.0) - (baseline["operationalComplexity"] or 0.0)
    )
    if candidate["operationalComplexityPenaltyMs"] is not None:
        complexity_penalty = candidate["operationalComplexityPenaltyMs"]
    else:
        complexity_penalty = excess_complexity * complexity_unit_penalty_ms

    baseline_total = None
    candidate_total = None
    latency_delta = None
    latency_improvement = None
    latency_improvement_pct = None
    if baseline["latencyMs"] is not None and candidate["latencyMs"] is not None:
        baseline_total = baseline["latencyMs"] + baseline_ipc + baseline_http
        candidate_total = candidate["latencyMs"] + candidate_ipc + candidate_http + complexity_penalty
        latency_delta = candidate_total - baseline_total
        latency_improvement = baseline_total - candidate_total
        if baseline_total != 0:
            latency_improvement_pct = 100.0 * latency_improvement / baseline_total
        elif latency_improvement == 0:
            latency_improvement_pct = 0.0

    accuracy_delta = None
    citation_delta = None
    if baseline["accuracy"] is not None and candidate["accuracy"] is not None:
        accuracy_delta = candidate["accuracy"] - baseline["accuracy"]
    if baseline["citationParity"] is not None and candidate["citationParity"] is not None:
        citation_delta = candidate["citationParity"] - baseline["citationParity"]

    cost_delta = None
    throughput_delta = None
    if baseline["costUsd"] is not None and candidate["costUsd"] is not None:
        cost_delta = candidate["costUsd"] - baseline["costUsd"]
    if baseline["throughputRps"] is not None and candidate["throughputRps"] is not None:
        throughput_delta = candidate["throughputRps"] - baseline["throughputRps"]

    regressions = []
    improvements = []
    if accuracy_delta is not None:
        if accuracy_delta < -quality_tolerance:
            regressions.append("accuracy")
        elif accuracy_delta > quality_tolerance:
            improvements.append("accuracy")
    if citation_delta is not None:
        if citation_delta < -quality_tolerance:
            regressions.append("citationParity")
        elif citation_delta > quality_tolerance:
            improvements.append("citationParity")
    if latency_delta is not None:
        if latency_delta > latency_tolerance_ms:
            regressions.append("latencyMs")
        elif latency_delta < -latency_tolerance_ms:
            improvements.append("latencyMs")
    if cost_delta is not None:
        if cost_delta > 0.0:
            regressions.append("costUsd")
        elif cost_delta < 0.0:
            improvements.append("costUsd")
    if throughput_delta is not None:
        if throughput_delta < 0.0:
            regressions.append("throughputRps")
        elif throughput_delta > 0.0:
            improvements.append("throughputRps")

    return {
        "workloadId": baseline["workloadId"],
        "baselineExperimentId": baseline["experimentId"],
        "candidateExperimentId": candidate["experimentId"],
        "baselineStack": baseline["stack"],
        "candidateStack": candidate["stack"],
        "stackMatch": baseline["stack"] == candidate["stack"],
        "weight": _round(min(baseline["weight"], candidate["weight"])),
        "baseline": {
            "executionLatencyMs": _round(baseline["latencyMs"]),
            "ipcLatencyMs": _round(baseline_ipc),
            "httpHopLatencyMs": _round(baseline_http),
            "adjustedLatencyMs": _round(baseline_total),
            "accuracy": _round(baseline["accuracy"]),
            "citationParity": _round(baseline["citationParity"]),
            "operationalComplexity": _round(baseline["operationalComplexity"]),
            "costUsd": _round(baseline["costUsd"]),
            "throughputRps": _round(baseline["throughputRps"]),
        },
        "candidate": {
            "executionLatencyMs": _round(candidate["latencyMs"]),
            "ipcLatencyMs": _round(candidate_ipc),
            "httpHopLatencyMs": _round(candidate_http),
            "operationalComplexityPenaltyMs": _round(complexity_penalty),
            "adjustedLatencyMs": _round(candidate_total),
            "accuracy": _round(candidate["accuracy"]),
            "citationParity": _round(candidate["citationParity"]),
            "operationalComplexity": _round(candidate["operationalComplexity"]),
            "costUsd": _round(candidate["costUsd"]),
            "throughputRps": _round(candidate["throughputRps"]),
        },
        "deltas": {
            "latencyMs": _round(latency_delta),
            "latencyImprovementMs": _round(latency_improvement),
            "latencyImprovementPct": _round(latency_improvement_pct),
            "accuracy": _round(accuracy_delta),
            "accuracyPp": _round(None if accuracy_delta is None else accuracy_delta * 100.0),
            "citationParity": _round(citation_delta),
            "citationParityPp": _round(None if citation_delta is None else citation_delta * 100.0),
            "operationalComplexity": _round(
                (candidate["operationalComplexity"] or 0.0) - (baseline["operationalComplexity"] or 0.0)
            ),
            "costUsd": _round(cost_delta),
            "throughputRps": _round(throughput_delta),
        },
        "missing": missing,
        "regressions": regressions,
        "improvements": improvements,
    }


def _metric_regression_rows(rows):
    return [row for row in rows if row["regressions"]]


def _total_latency(rows, side):
    values = [row[side]["adjustedLatencyMs"] for row in rows if row[side]["adjustedLatencyMs"] is not None]
    return math.fsum(values) if values else None


def _aggregate_weighted(rows, field):
    items = []
    for row in rows:
        baseline = row["baseline"].get(field)
        candidate = row["candidate"].get(field)
        if baseline is not None and candidate is not None:
            items.append((baseline, row["weight"] or 1.0, candidate))
    if not items:
        return None, None
    total_weight = math.fsum(weight for _baseline, weight, _candidate in items)
    baseline_mean = math.fsum(baseline * weight for baseline, weight, _candidate in items) / total_weight
    candidate_mean = math.fsum(candidate * weight for _baseline, weight, candidate in items) / total_weight
    return baseline_mean, candidate_mean


def compare_experiments(baseline_payload, candidate_payload, *, complexity_unit_penalty_ms=DEFAULT_COMPLEXITY_UNIT_PENALTY_MS,
                        latency_tolerance_ms=0.0, quality_tolerance=0.0,
                        min_latency_improvement_pct=0.0):
    """Compare two experiment sets and return the deterministic report.

    Verdict order is intentionally conservative: an observed regression always
    rolls back; incomplete matching or required evidence holds; only a no-
    regression candidate with a measurable paired improvement is promoted.
    """
    for name, value, minimum in (
        ("complexity_unit_penalty_ms", complexity_unit_penalty_ms, 0.0),
        ("latency_tolerance_ms", latency_tolerance_ms, 0.0),
        ("quality_tolerance", quality_tolerance, 0.0),
        ("min_latency_improvement_pct", min_latency_improvement_pct, 0.0),
    ):
        if _finite_float(value, name) < minimum:
            raise BenchInputError(f"{name} must be >= {minimum}")

    baseline_rows = normalize_experiments(baseline_payload)
    candidate_rows = normalize_experiments(candidate_payload)
    matched, match_issues = pair_experiments(baseline_rows, candidate_rows)
    rows = [
        compare_pair(
            baseline,
            candidate,
            complexity_unit_penalty_ms=complexity_unit_penalty_ms,
            latency_tolerance_ms=latency_tolerance_ms,
            quality_tolerance=quality_tolerance,
        )
        for baseline, candidate, match_type in matched
    ]
    for row, (_baseline, _candidate, match_type) in zip(rows, matched):
        row["matchType"] = match_type
    rows.sort(key=lambda row: (row["workloadId"], _stack_sort_key(row["baselineStack"]),
                               _stack_sort_key(row["candidateStack"]), row["baselineExperimentId"],
                               row["candidateExperimentId"]))

    regression_rows = _metric_regression_rows(rows)
    incomplete_rows = [row for row in rows if row["missing"]]
    regression_metrics = sorted({metric for row in regression_rows for metric in row["regressions"]})

    baseline_total = _total_latency(rows, "baseline")
    candidate_total = _total_latency(rows, "candidate")
    latency_delta = None
    latency_improvement = None
    latency_improvement_pct = None
    if baseline_total is not None and candidate_total is not None:
        latency_delta = candidate_total - baseline_total
        latency_improvement = baseline_total - candidate_total
        if baseline_total != 0:
            latency_improvement_pct = 100.0 * latency_improvement / baseline_total
        elif latency_improvement == 0:
            latency_improvement_pct = 0.0

    baseline_accuracy, candidate_accuracy = _aggregate_weighted(rows, "accuracy")
    baseline_citation, candidate_citation = _aggregate_weighted(rows, "citationParity")
    accuracy_delta = None if baseline_accuracy is None else candidate_accuracy - baseline_accuracy
    citation_delta = None if baseline_citation is None else candidate_citation - baseline_citation

    cost_baseline, cost_candidate = _paired_sum(rows, "costUsd")
    cost_delta = None
    if cost_baseline is not None and cost_candidate is not None:
        cost_delta = cost_candidate - cost_baseline
    baseline_throughput, candidate_throughput = _aggregate_weighted(rows, "throughputRps")
    throughput_delta = None if baseline_throughput is None else candidate_throughput - baseline_throughput

    clear_latency = (
        latency_improvement is not None
        and latency_improvement > latency_tolerance_ms
        and latency_improvement_pct is not None
        and latency_improvement_pct >= min_latency_improvement_pct
    )
    clear_quality = (
        (accuracy_delta is not None and accuracy_delta > quality_tolerance)
        or (citation_delta is not None and citation_delta > quality_tolerance)
    )
    clear_optional = (
        (cost_delta is not None and cost_delta < 0.0)
        or (throughput_delta is not None and throughput_delta > 0.0)
    )

    reason_codes = []
    if regression_metrics:
        verdict = ROLLBACK
        reason_codes.extend(f"regression:{metric}" for metric in regression_metrics)
    elif match_issues or incomplete_rows or not rows:
        verdict = HOLD
        reason_codes.extend(match_issues)
        if incomplete_rows:
            reason_codes.append("incomplete-required-evidence")
        if not rows:
            reason_codes.append("no-matched-pairs")
    elif clear_latency or clear_quality or clear_optional:
        verdict = PROMOTE
        reason_codes.append("clear-paired-improvement")
    else:
        verdict = HOLD
        reason_codes.append("no-clear-improvement")

    improvement_pairs = sum(
        1 for row in rows if row["improvements"] and not row["regressions"] and not row["missing"]
    )
    tie_pairs = sum(
        1 for row in rows if not row["improvements"] and not row["regressions"] and not row["missing"]
    )
    accuracy_zero_regression = bool(rows) and not any(
        any(item.endswith("-accuracy") for item in row["missing"]) or "accuracy" in row["regressions"]
        for row in rows
    )
    citation_zero_regression = bool(rows) and not any(
        any(item.endswith("-citationParity") for item in row["missing"]) or "citationParity" in row["regressions"]
        for row in rows
    )
    report = {
        "schemaVersion": SCHEMA,
        "verdict": verdict,
        "reasonCodes": sorted(set(reason_codes)),
        "policy": {
            "complexityUnitPenaltyMs": _round(complexity_unit_penalty_ms),
            "latencyToleranceMs": _round(latency_tolerance_ms),
            "qualityTolerance": _round(quality_tolerance),
            "minLatencyImprovementPct": _round(min_latency_improvement_pct),
            "qualityRegressionRule": "zero-regression",
        },
        "pairCount": len(rows),
        "stacks": sorted(
            {stack for row in rows for stack in (row["baselineStack"], row["candidateStack"])},
            key=_stack_sort_key,
        ),
        "pairedOutcomes": {
            "improvementPairs": improvement_pairs,
            "regressionPairs": len(regression_rows),
            "incompletePairs": len(incomplete_rows),
            "tiePairs": tie_pairs,
        },
        "acceptanceCriteria": {
            "crossProcessIpcHttpHopLatencyIncludedInCandidateTotals": True,
            "operationalComplexityPenaltyAppliedToCandidateTotals": True,
            "accuracyZeroRegressionVerified": accuracy_zero_regression,
            "citationParityZeroRegressionVerified": citation_zero_regression,
            "deterministicPairedDeltasEmitted": True,
        },
        "totals": {
            "baseline": {
                "executionLatencyMs": _round(_sum_present(rows, "baseline", "executionLatencyMs")),
                "ipcLatencyMs": _round(_sum_present(rows, "baseline", "ipcLatencyMs")),
                "httpHopLatencyMs": _round(_sum_present(rows, "baseline", "httpHopLatencyMs")),
                "adjustedLatencyMs": _round(baseline_total),
                "accuracyMean": _round(baseline_accuracy),
                "citationParityMean": _round(baseline_citation),
                "costUsd": _round(cost_baseline),
                "throughputRpsMean": _round(baseline_throughput),
            },
            "candidate": {
                "executionLatencyMs": _round(_sum_present(rows, "candidate", "executionLatencyMs")),
                "ipcLatencyMs": _round(_sum_present(rows, "candidate", "ipcLatencyMs")),
                "httpHopLatencyMs": _round(_sum_present(rows, "candidate", "httpHopLatencyMs")),
                "operationalComplexityPenaltyMs": _round(
                    _sum_present(rows, "candidate", "operationalComplexityPenaltyMs")
                ),
                "adjustedLatencyMs": _round(candidate_total),
                "accuracyMean": _round(candidate_accuracy),
                "citationParityMean": _round(candidate_citation),
                "costUsd": _round(cost_candidate),
                "throughputRpsMean": _round(candidate_throughput),
            },
        },
        "deltas": {
            "latencyMs": _round(latency_delta),
            "latencyImprovementMs": _round(latency_improvement),
            "latencyImprovementPct": _round(latency_improvement_pct),
            "accuracy": _round(accuracy_delta),
            "accuracyPp": _round(None if accuracy_delta is None else accuracy_delta * 100.0),
            "citationParity": _round(citation_delta),
            "citationParityPp": _round(None if citation_delta is None else citation_delta * 100.0),
            "costUsd": _round(cost_delta),
            "throughputRps": _round(throughput_delta),
        },
        "matchIssues": match_issues,
        "pairs": rows,
    }
    return report


def _arm_payload(payload, arm):
    if not isinstance(payload, dict) or arm not in payload:
        raise BenchInputError(f"combined input requires top-level {arm!r}")
    return payload[arm]


def compare_files(baseline_path, candidate_path, **kwargs):
    """Load two experiment files and return a comparison report."""
    return compare_experiments(load_experiments(baseline_path), load_experiments(candidate_path), **kwargs)


def compare_combined_file(path, **kwargs):
    """Load one object with top-level baseline and candidate arrays."""
    payload = read_json_payload(path)
    return compare_experiments(_arm_payload(payload, "baseline"), _arm_payload(payload, "candidate"), **kwargs)


def _json_dump(report):
    return json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", nargs="?", help="baseline experiment JSON/JSONL file")
    parser.add_argument("candidate", nargs="?", help="candidate experiment JSON/JSONL file")
    parser.add_argument("--baseline", dest="baseline_option", help="baseline experiment JSON/JSONL file")
    parser.add_argument("--candidate", dest="candidate_option", help="candidate experiment JSON/JSONL file")
    parser.add_argument("--input", dest="combined", help="combined JSON file with baseline/candidate arrays")
    parser.add_argument("--out", help="optional output path for the deterministic JSON report")
    parser.add_argument("--complexity-unit-penalty-ms", type=float, default=DEFAULT_COMPLEXITY_UNIT_PENALTY_MS)
    parser.add_argument("--latency-tolerance-ms", type=float, default=0.0)
    parser.add_argument("--quality-tolerance", type=float, default=0.0)
    parser.add_argument("--min-latency-improvement-pct", type=float, default=0.0)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    kwargs = {
        "complexity_unit_penalty_ms": args.complexity_unit_penalty_ms,
        "latency_tolerance_ms": args.latency_tolerance_ms,
        "quality_tolerance": args.quality_tolerance,
        "min_latency_improvement_pct": args.min_latency_improvement_pct,
    }
    baseline_path = args.baseline_option or args.baseline
    candidate_path = args.candidate_option or args.candidate
    try:
        if args.combined:
            if baseline_path or candidate_path:
                raise BenchInputError("--input cannot be combined with separate baseline/candidate files")
            report = compare_combined_file(args.combined, **kwargs)
        else:
            if not baseline_path or not candidate_path:
                raise BenchInputError("baseline and candidate files are required")
            report = compare_files(baseline_path, candidate_path, **kwargs)
    except (BenchInputError, OSError) as error:
        print(f"stack_experiment_bench: {error}", file=sys.stderr)
        return 2

    rendered = _json_dump(report)
    if args.out:
        try:
            Path(args.out).write_text(rendered, encoding="utf-8", newline="\n")
        except OSError as error:
            print(f"stack_experiment_bench: {error}", file=sys.stderr)
            return 2
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
