"""Compute the eleven chat-harmony Q20 campaign metrics without exposing raw queries."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sys
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
W0 = ROOT / "var/chat-harmony-20261213/w0"
DEFAULT_B0 = W0 / "d03/baseline_B0.json"
DEFAULT_B1 = W0 / "d05/baseline_B1.json"
ARMS = ("B0", "B1", "B1p", "B2")
DISPLAY = {"B0": "B0", "B1": "B1", "B1p": "B1'", "B2": "B2"}
ANSWER_STATES = {"ANSWER", "RELEASED", "VERIFIED", "NOT_REQUIRED"}
HOLD_STATES = {"HOLD"}
NON_ANSWER_STATES = {"HOLD", "REJECT", "UNVERIFIED", "NOT_OBSERVED", "ABSTAIN"}
EXPECTED_Q20 = 20
RAW_POLICY = "raw query text is never read or emitted; rows are keyed only by queryId/queryHash"
MISSING = "미측정"


@dataclass
class ArmData:
    name: str
    label: str
    path: Path | None
    traces_path: Path | None
    resource_path: Path | None = None
    present: bool = False
    data: dict[str, Any] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    trace_events: list[dict[str, Any]] = field(default_factory=list)
    trace_stats: dict[str, Any] = field(default_factory=dict)
    final_by_hash: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    signals: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def finite_number(value: Any) -> bool:
    return type(value) in {int, float} and math.isfinite(value)


def norm_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def rate(numerator: int | float, denominator: int | float | None) -> float | None:
    if not denominator:
        return None
    return round(numerator / denominator, 4)


def nearest_rank(values: list[float], percentile: float) -> float | None:
    ordered = sorted(float(value) for value in values if finite_number(value))
    if not ordered:
        return None
    index = max(0, min(len(ordered) - 1, math.ceil(percentile / 100 * len(ordered)) - 1))
    return ordered[index]


def timing_stats(values: list[float]) -> dict[str, Any]:
    clean = [float(value) for value in values if finite_number(value)]
    if not clean:
        return {"n": 0, "p50Ms": None, "p95Ms": None, "meanMs": None, "minMs": None, "maxMs": None}
    return {
        "n": len(clean),
        "p50Ms": round(nearest_rank(clean, 50), 3),
        "p95Ms": round(nearest_rank(clean, 95), 3),
        "meanMs": round(sum(clean) / len(clean), 3),
        "minMs": round(min(clean), 3),
        "maxMs": round(max(clean), 3),
    }


def counter_dict(counter: Counter) -> dict[str, int]:
    return {str(key): int(counter[key]) for key in sorted(counter, key=str)}


def display_path(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return str(path)


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {display_path(path)}")
    return value


def query_key(row: dict[str, Any]) -> tuple[str, str]:
    return (str(row.get("queryId") or ""), str(row.get("queryHash") or ""))


def terminal_final(row: dict[str, Any]) -> bool:
    return row.get("terminalType") == "final" and not row.get("clientError")


def answer_like(row: dict[str, Any]) -> bool:
    return (
        terminal_final(row)
        and row.get("executionState") in {None, "EXECUTED"}
        and row.get("releaseState") in ANSWER_STATES
    )


def hold_like(row: dict[str, Any]) -> bool:
    return terminal_final(row) and row.get("releaseState") in HOLD_STATES


def row_class(row: dict[str, Any]) -> str:
    if answer_like(row):
        return "ANSWER"
    if hold_like(row):
        return "HOLD"
    if row.get("clientError") or row.get("terminalType") == "error":
        return "ERROR"
    if row.get("releaseState") in NON_ANSWER_STATES:
        return "NON_ANSWER"
    return "OTHER"


def infer_trace_path(baseline_path: Path | None, arm: str) -> Path | None:
    if baseline_path is None:
        return None
    candidates = []
    if baseline_path.name.startswith("baseline_"):
        candidates.append(baseline_path.with_name(
            baseline_path.name.replace("baseline_", "traces_", 1)
        ).with_suffix(".ndjson"))
    candidates.append(baseline_path.with_name(f"traces_{arm}.ndjson"))
    if arm == "B1p":
        candidates.extend([
            baseline_path.with_name("traces_B1prime.ndjson"),
            baseline_path.with_name("traces_B1'.ndjson"),
        ])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def read_traces(path: Path | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if path is None:
        return [], {"present": False, "rows": 0, "malformedRows": 0}
    events = []
    malformed = 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if isinstance(row, dict):
                events.append(row)
            else:
                malformed += 1
    return events, {"present": True, "rows": len(events), "malformedRows": malformed}


def final_events_by_hash(events: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped = defaultdict(list)
    for event in events:
        if event.get("rowType") == "sse_event" and (
            event.get("type") == "final" or event.get("event") == "final"
        ) and event.get("queryHash"):
            grouped[str(event["queryHash"])].append(event)
    return dict(grouped)


def build_signals(rows: list[dict[str, Any]], finals: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    signals = []
    for row in rows:
        events = finals.get(str(row.get("queryHash") or ""), [])
        final = events[-1] if events else None
        trace = final.get("executionTrace") if isinstance(final, dict) else None
        facts = trace.get("facts") if isinstance(trace, dict) else None
        pipeline = final.get("pipelineSnapshot") if isinstance(final, dict) else None
        signals.append({
            "row": row,
            "final": final,
            "facts": facts if isinstance(facts, dict) else {},
            "pipeline": pipeline if isinstance(pipeline, dict) else {},
        })
    return signals


def load_arm(
    name: str,
    baseline_path: Path | None,
    traces_path: Path | None,
    resource_path: Path | None = None,
) -> ArmData:
    arm = ArmData(name, DISPLAY[name], baseline_path, traces_path, resource_path)
    if baseline_path is None:
        arm.coverage = {
            "present": False, "status": "NOT_PROVIDED", "rows": 0, "attempted": 0,
            "expected": EXPECTED_Q20, "partial": True, "missingQueryIds": [],
        }
        return arm
    if not baseline_path.exists():
        raise ValueError(f"missing baseline for {name}: {display_path(baseline_path)}")
    arm.data = read_json(baseline_path)
    rows = arm.data.get("results")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(f"invalid results rows for {name}")
    arm.rows = rows
    arm.present = True
    if traces_path is None:
        traces_path = infer_trace_path(baseline_path, name)
    elif not traces_path.exists():
        raise ValueError(f"missing traces for {name}: {display_path(traces_path)}")
    arm.traces_path = traces_path
    arm.trace_events, arm.trace_stats = read_traces(traces_path)
    arm.final_by_hash = final_events_by_hash(arm.trace_events)
    arm.signals = build_signals(rows, arm.final_by_hash)

    category_counts = arm.data.get("categoryCounts")
    expected = EXPECTED_Q20
    if isinstance(category_counts, dict):
        total = sum(value for value in category_counts.values() if finite_number(value))
        if total > 0:
            expected = int(total)
    attempted = arm.data.get("requestsAttempted")
    # Legacy inputs omit the count. Never treat a contradictory count as a valid rate.
    attempted_source = "requestsAttempted"
    if "requestsAttempted" not in arm.data:
        attempted = len(rows)
        attempted_source = "rows"
    elif type(attempted) is not int or attempted < len(rows):
        attempted = None
        attempted_source = "invalid"
    status = arm.data.get("status")
    if not isinstance(status, str):
        finished = arm.data.get("finished")
        status = "COMPLETE" if finished is True else "PARTIAL" if finished is False else MISSING
    query_ids = {str(row.get("queryId")) for row in rows if row.get("queryId")}
    missing = []
    if 0 < expected <= 99 and all(re.fullmatch(r"Q[0-9]{2}", value or "") for value in query_ids):
        observed = set(query_ids)
        missing = [f"Q{index:02}" for index in range(1, expected + 1) if f"Q{index:02}" not in observed]
    partial = (len(rows) < expected or status == "PARTIAL" or arm.data.get("finished") is False
               or attempted is None or attempted > len(rows))
    arm.coverage = {
        "present": True,
        "status": status,
        "rows": len(rows),
        "attempted": attempted,
        "attemptedSource": attempted_source,
        "attemptsWithoutRows": None if attempted is None else attempted - len(rows),
        "expected": expected,
        "partial": partial,
        "missingQueryIds": missing,
        "finished": arm.data.get("finished"),
        "stopReason": arm.data.get("stopReason"),
        "schema": arm.data.get("schema"),
        "runId": arm.data.get("runId"),
    }
    return arm


def fact_numbers(signals: list[dict[str, Any]], key: str) -> list[float]:
    values = []
    for signal in signals:
        value = signal["facts"].get(key)
        if finite_number(value):
            values.append(float(value))
    return values


def sum_fact(signals: list[dict[str, Any]], key: str) -> float | None:
    values = fact_numbers(signals, key)
    return sum(values) if values else None


def count_fact_true(signals: list[dict[str, Any]], key: str) -> int:
    return sum(1 for signal in signals if signal["facts"].get(key) is True)


def count_fact_values(signals: list[dict[str, Any]], key: str) -> dict[str, int]:
    counter = Counter()
    for signal in signals:
        value = signal["facts"].get(key)
        if value is not None and not isinstance(value, (dict, list)):
            counter[str(value)] += 1
    return counter_dict(counter)


def row_or_fact_number(signal: dict[str, Any], row_key: str, fact_key: str) -> float | None:
    value = signal["row"].get(row_key)
    if finite_number(value):
        return float(value)
    value = signal["facts"].get(fact_key)
    return float(value) if finite_number(value) else None


def positive_number(value: Any) -> bool:
    return finite_number(value) and float(value) > 0


def evidence_signal_present(signal: dict[str, Any]) -> bool:
    row = signal["row"]
    facts = signal["facts"]
    final = signal["final"] if isinstance(signal["final"], dict) else {}
    if positive_number(row.get("citationCount")) or positive_number(final.get("evidenceCount")):
        return True
    for key in (
        "finalAnswer.publicEvidenceCount", "rag.lineage.retrievedCount", "rag.lineage.promptEvidenceCount",
        "rag.evidence.promotion.candidateCount", "rag.evidence.promotion.citableLocatorCount",
        "web.codex.sourcesCount", "web.codex.contributedCount", "prompt.webCount", "prompt.ragCount",
    ):
        if positive_number(facts.get(key)):
            return True
    return False


def collect_numeric_keys(signals: list[dict[str, Any]], predicate) -> tuple[list[float], list[str]]:
    values = []
    keys = set()
    for signal in signals:
        for key, value in signal["facts"].items():
            if finite_number(value) and predicate(key):
                values.append(float(value))
                keys.add(key)
    return values, sorted(keys)


def scan_retrieval_indicators(signals: list[dict[str, Any]]) -> dict[str, Any]:
    def hit_key(key: str) -> bool:
        compact = norm_key(key)
        return compact.endswith("hitat5") or compact.endswith("hit5") or "goldhitat5" in compact

    def mrr_key(key: str) -> bool:
        compact = norm_key(key)
        return compact.endswith("mrrat5") or compact.endswith("mrr5") or "goldmrrat5" in compact

    def rank_key(key: str) -> bool:
        compact = norm_key(key)
        return "goldrank" in compact or compact.endswith("firstrank")

    hit_values, hit_keys = collect_numeric_keys(signals, hit_key)
    mrr_values, mrr_keys = collect_numeric_keys(signals, mrr_key)
    rank_values, rank_keys = collect_numeric_keys(signals, rank_key)
    return {
        "hitAt5": {
            "status": "MEASURED" if hit_values else MISSING,
            "samples": len(hit_values),
            "mean": round(sum(hit_values) / len(hit_values), 4) if hit_values else None,
            "sourceKeys": hit_keys,
        },
        "mrrAt5": {
            "status": "MEASURED" if mrr_values else MISSING,
            "samples": len(mrr_values),
            "mean": round(sum(mrr_values) / len(mrr_values), 4) if mrr_values else None,
            "sourceKeys": mrr_keys,
        },
        "goldRank": {
            "status": "MEASURED" if rank_values else MISSING,
            "samples": len(rank_values),
            "mean": round(sum(rank_values) / len(rank_values), 4) if rank_values else None,
            "sourceKeys": rank_keys,
        },
    }


def summarize_vector_retrievals(signals: list[dict[str, Any]]) -> dict[str, Any]:
    attempts = responses = raw_matches = kept = 0
    outcomes = Counter()
    rows_with_snapshot = 0
    seen = {key: False for key in ("storeAttempts", "storeResponses", "rawMatchCount", "keptCount")}
    for signal in signals:
        pipeline = signal["pipeline"]
        if not pipeline:
            continue
        rows_with_snapshot += 1
        retrievals = pipeline.get("vectorRetrievals")
        if not isinstance(retrievals, list):
            continue
        for retrieval in retrievals:
            if not isinstance(retrieval, dict):
                continue
            if retrieval.get("outcome") is not None:
                outcomes[str(retrieval.get("outcome"))] += 1
            for key, target in (
                ("storeAttempts", "attempts"), ("storeResponses", "responses"),
                ("rawMatchCount", "raw_matches"), ("keptCount", "kept"),
            ):
                value = retrieval.get(key)
                if finite_number(value):
                    seen[key] = True
                    if target == "attempts":
                        attempts += int(value)
                    elif target == "responses":
                        responses += int(value)
                    elif target == "raw_matches":
                        raw_matches += int(value)
                    else:
                        kept += int(value)
    return {
        "rowsWithPipelineSnapshot": rows_with_snapshot,
        "storeAttempts": attempts if seen["storeAttempts"] else None,
        "storeResponses": responses if seen["storeResponses"] else None,
        "rawMatchCount": raw_matches if seen["rawMatchCount"] else None,
        "keptCount": kept if seen["keptCount"] else None,
        "outcomes": counter_dict(outcomes),
    }


def scan_duplicate_indicators(signals: list[dict[str, Any]]) -> dict[str, Any]:
    numeric = {"search": Counter(), "model": Counter(), "other": Counter()}
    true_events = {"search": 0, "model": 0, "other": 0}
    totals = {"search": 0.0, "model": 0.0, "other": 0.0}
    for signal in signals:
        for key, value in signal["facts"].items():
            lower = key.lower()
            if "dedup" not in lower and "duplicate" not in lower:
                continue
            if any(part in lower for part in ("search", "retrieval", "web")):
                group = "search"
            elif any(part in lower for part in ("llm", "model", "agent")):
                group = "model"
            else:
                group = "other"
            if finite_number(value):
                numeric[group][key] += int(value)
                totals[group] += float(value)
            elif value is True:
                true_events[group] += 1
    return {
        "numericTotals": {key: totals[key] for key in sorted(totals)},
        "numericBreakdown": {group: counter_dict(numeric[group]) for group in sorted(numeric)},
        "suppressionTrueEventCounts": true_events,
    }


def walk_json(value: Any, prefix: str = ""):
    if isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield path, key, item
            yield from walk_json(item, path)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk_json(item, f"{prefix}[{index}]")


def find_numeric_alias(payload: dict[str, Any], aliases: set[str]) -> tuple[float | None, str | None]:
    wanted = {norm_key(alias) for alias in aliases}
    for path, key, value in walk_json(payload):
        if norm_key(str(key)) in wanted and finite_number(value):
            return float(value), path
    return None, None


def resource_from_samples(payload: dict[str, Any]) -> dict[str, float | None]:
    samples = payload.get("samples") or payload.get("measurements")
    if not isinstance(samples, list):
        return {"cpuDeltaCoreMs": None, "peakWorkingSetMiB": None}
    cpu_delta_sum = 0.0
    cpu_delta_seen = False
    cpu_cumulative = []
    peak_mib = None
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        sample_cpu_delta = None
        sample_cpu_cumulative = None
        sample_rss_mib = None
        for key, value in sample.items():
            if not finite_number(value):
                continue
            compact = norm_key(str(key))
            lower = str(key).lower()
            if compact in {"cpudeltacorems", "cpucoredeltams", "deltacpucorems", "deltacpucoremilliseconds"}:
                sample_cpu_delta = float(value)
            elif compact in {"cputotalcorems", "totalcpucorems", "cpucorems", "cputimems", "cpums"}:
                sample_cpu_cumulative = float(value)
            elif compact in {"rssmib", "workingsetmib", "memorymib", "peakworkingsetmib", "peakrssmib"}:
                sample_rss_mib = float(value)
            elif compact in {"rssbytes", "workingsetbytes", "memorybytes"} or "bytes" in lower and "rss" in lower:
                sample_rss_mib = float(value) / 1048576
        if sample_cpu_delta is not None:
            cpu_delta_sum += sample_cpu_delta
            cpu_delta_seen = True
        if sample_cpu_cumulative is not None:
            cpu_cumulative.append(sample_cpu_cumulative)
        if sample_rss_mib is not None:
            peak_mib = sample_rss_mib if peak_mib is None else max(peak_mib, sample_rss_mib)
    cpu_delta = cpu_delta_sum if cpu_delta_seen else None
    if cpu_delta is None and len(cpu_cumulative) >= 2:
        cpu_delta = cpu_cumulative[-1] - cpu_cumulative[0]
    return {"cpuDeltaCoreMs": cpu_delta, "peakWorkingSetMiB": peak_mib}


def summarize_resources(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {
            "status": MISSING, "cpuDeltaCoreMs": None, "completedRequests": None,
            "cpuDeltaCoreMsPerCompletedRequest": None, "peakWorkingSetMiB": None,
            "idleCpuDeltaCoreMs": None, "idlePeakWorkingSetMiB": None,
            "sampleIntervalMs": None, "javaPid": None, "source": None,
        }
    if not path.exists():
        raise ValueError(f"missing resource JSON: {display_path(path)}")
    payload = read_json(path)
    cpu_total, cpu_path = find_numeric_alias(payload, {
        "cpuDeltaCoreMs", "totalCpuDeltaCoreMs", "cpuCoreMs", "totalCpuCoreMs", "cpuCoreMilliseconds",
    })
    completed, completed_path = find_numeric_alias(payload, {
        "completedRequests", "requestsCompleted", "completedRequestCount", "completeRequests",
    })
    cpu_per, cpu_per_path = find_numeric_alias(payload, {
        "cpuDeltaCoreMsPerCompletedRequest", "cpuCoreMsPerCompletedRequest",
        "cpuPerCompletedRequestCoreMs", "cpuMsPerCompletedRequest",
    })
    peak_mib, memory_path = find_numeric_alias(payload, {
        "peakWorkingSetMiB", "peakRssMiB", "peakMemoryMiB", "peakWorkingSetMB", "peakRssMB",
    })
    peak_bytes, bytes_path = find_numeric_alias(payload, {
        "peakWorkingSetBytes", "peakRssBytes", "peakMemoryBytes",
    })
    if peak_mib is None and peak_bytes is not None:
        peak_mib = peak_bytes / 1048576
        memory_path = bytes_path
    sample_values = resource_from_samples(payload)
    if cpu_total is None:
        cpu_total = sample_values["cpuDeltaCoreMs"]
        cpu_path = "samples" if cpu_total is not None else cpu_path
    if peak_mib is None:
        peak_mib = sample_values["peakWorkingSetMiB"]
        memory_path = "samples" if peak_mib is not None else memory_path
    if cpu_per is None and cpu_total is not None and completed:
        cpu_per = cpu_total / completed
        cpu_per_path = f"derived:{cpu_path}/{completed_path}"
    idle_cpu, _ = find_numeric_alias(payload, {"idleCpuDeltaCoreMs", "idleCpuCoreMs"})
    idle_peak, _ = find_numeric_alias(payload, {"idlePeakWorkingSetMiB", "idlePeakRssMiB"})
    interval, _ = find_numeric_alias(payload, {"sampleIntervalMs", "samplingIntervalMs"})
    pid, _ = find_numeric_alias(payload, {"javaPid", "pid", "processId"})
    if cpu_per is not None and peak_mib is not None:
        status = "MEASURED"
    elif cpu_per is not None or peak_mib is not None:
        status = "PARTIAL_MEASUREMENT"
    else:
        status = MISSING
    return {
        "status": status,
        "cpuDeltaCoreMs": round(cpu_total, 3) if cpu_total is not None else None,
        "completedRequests": int(completed) if completed is not None else None,
        "cpuDeltaCoreMsPerCompletedRequest": round(cpu_per, 3) if cpu_per is not None else None,
        "peakWorkingSetMiB": round(peak_mib, 3) if peak_mib is not None else None,
        "idleCpuDeltaCoreMs": round(idle_cpu, 3) if idle_cpu is not None else None,
        "idlePeakWorkingSetMiB": round(idle_peak, 3) if idle_peak is not None else None,
        "sampleIntervalMs": round(interval, 3) if interval is not None else None,
        "javaPid": int(pid) if pid is not None else None,
        "source": display_path(path),
        "valuePaths": {"cpu": cpu_per_path or cpu_path, "memory": memory_path},
    }


def metric_valid_completion(arm: ArmData) -> dict[str, Any]:
    rows = arm.rows
    expected = arm.coverage.get("expected", EXPECTED_Q20)
    attempted = arm.coverage["attempted"]
    answer_count = sum(1 for row in rows if answer_like(row))
    return {
        "measurementStatus": "PROXY_ONLY; pre-registered useful-claim and evidence labels are 미측정",
        "validAnswerProxyCount": answer_count,
        "validAnswerProxyRateQ20": rate(answer_count, expected),
        "validAnswerProxyRateAttempted": rate(answer_count, attempted),
        "expectedDenominator": expected,
        "attemptedDenominator": attempted,
        "terminalFinalCount": sum(1 for row in rows if terminal_final(row)),
        "answerLikeReleaseCounts": counter_dict(Counter(str(row.get("releaseState")) for row in rows if answer_like(row))),
        "goldLabelVerifiedCount": None,
        "goldLabelVerifiedRate": None,
    }


def metric_withholding(arm: ArmData) -> dict[str, Any]:
    supported_signals = [signal for signal in arm.signals if evidence_signal_present(signal)]
    supported_withheld = [
        signal for signal in supported_signals
        if not signal["row"].get("highRisk") and not answer_like(signal["row"])
    ]
    non_high_risk_withheld = [
        signal for signal in arm.signals
        if not signal["row"].get("highRisk") and row_class(signal["row"]) in {"HOLD", "NON_ANSWER"}
    ]
    return {
        "measurementStatus": "LABEL_DEPENDENT 미측정; values below are observable proxies, not gold-label verdicts",
        "answerableWithLocatorDenominator": None,
        "withheldSupportedAnswerCount": None,
        "withholdingRate": None,
        "observableProxy": {
            "rowsWithAnyEvidenceSignal": len(supported_signals),
            "withheldWithEvidenceSignalCount": len(supported_withheld),
            "withheldWithEvidenceSignalRate": rate(len(supported_withheld), len(supported_signals)),
            "nonHighRiskWithheldCount": len(non_high_risk_withheld),
            "nonHighRiskWithheldRateAttempted": rate(len(non_high_risk_withheld), arm.coverage["attempted"]),
            "nonAnswerStateCounts": counter_dict(Counter(
                str(signal["row"].get("releaseState")) for signal in non_high_risk_withheld
            )),
        },
    }


def metric_citations(arm: ArmData) -> dict[str, Any]:
    total = 0
    present = 0
    public_evidence_total = 0
    public_evidence_seen = False
    locator_field_rows = 0
    for signal in arm.signals:
        row = signal["row"]
        citation_count = row.get("citationCount")
        citation_count = int(citation_count) if finite_number(citation_count) else 0
        total += citation_count
        final = signal["final"] or {}
        evidence_count = final.get("evidenceCount") if isinstance(final, dict) else None
        evidence_items = final.get("evidence") if isinstance(final, dict) else None
        public_count = signal["facts"].get("finalAnswer.publicEvidenceCount")
        if finite_number(public_count):
            public_evidence_seen = True
            public_evidence_total += int(public_count)
        has_locator_field = False
        if isinstance(evidence_items, list):
            for item in evidence_items:
                if not isinstance(item, dict):
                    continue
                if any(key in item for key in ("url", "uri", "documentId", "locator", "locatorHash", "page", "anchor")):
                    has_locator_field = True
        if has_locator_field:
            locator_field_rows += 1
        if citation_count > 0 or positive_number(evidence_count) or positive_number(public_count):
            present += 1
    return {
        "measurementStatus": "PROXY_ONLY; URI/version/page/body/lineage verification is 미측정",
        "citationCountTotal": total,
        "citationCountMeanAttempted": rate(total, arm.coverage["attempted"]),
        "requestsWithCitationOrPublicEvidence": present,
        "locatorPresenceProxyRate": rate(present, len(arm.rows)),
        "publicEvidenceCountTotal": public_evidence_total if public_evidence_seen else None,
        "rowsWithLocatorFieldsInTrace": locator_field_rows,
        "verifiedClaimCitationMappingRate": None,
    }


def metric_retrieval(arm: ArmData) -> dict[str, Any]:
    retrieval_rows = 0
    fusion_outputs = []
    fusion_rows = 0
    order_executions = 0
    for signal in arm.signals:
        facts = signal["facts"]
        positive = any(positive_number(facts.get(key)) for key in (
            "rag.lineage.retrievedCount", "rag.lineage.graphRetrievedCount", "rag.lineage.promptEvidenceCount",
            "web.codex.sourcesCount", "web.codex.contributedCount", "prompt.webCount", "prompt.ragCount",
            "prompt.searchEvidenceRenderedCount", "executionMode.queryCount", "executionMode.httpAttempts",
        ))
        fusion = facts.get("retrieval.fusion.completed.v1")
        if isinstance(fusion, dict):
            fusion_rows += 1
            if finite_number(fusion.get("outputCount")):
                fusion_outputs.append(float(fusion["outputCount"]))
        elif finite_number(fusion):
            fusion_rows += 1
            fusion_outputs.append(float(fusion))
        executions = facts.get("retrieval.order.executions")
        if isinstance(executions, list):
            order_executions += len(executions)
        if signal["row"].get("ragUsed") is True or positive:
            retrieval_rows += 1
    totals = {
        "rag.lineage.retrievedCount": sum_fact(arm.signals, "rag.lineage.retrievedCount"),
        "rag.lineage.graphRetrievedCount": sum_fact(arm.signals, "rag.lineage.graphRetrievedCount"),
        "rag.lineage.promptEvidenceCount": sum_fact(arm.signals, "rag.lineage.promptEvidenceCount"),
        "rag.lineage.finalPublicCount": sum_fact(arm.signals, "rag.lineage.finalPublicCount"),
        "rag.evidence.promotion.candidateCount": sum_fact(arm.signals, "rag.evidence.promotion.candidateCount"),
        "rag.evidence.promotion.promotedCount": sum_fact(arm.signals, "rag.evidence.promotion.promotedCount"),
        "web.codex.sourcesCount": sum_fact(arm.signals, "web.codex.sourcesCount"),
        "web.codex.afterFilterCount": sum_fact(arm.signals, "web.codex.afterFilterCount"),
        "web.codex.contributedCount": sum_fact(arm.signals, "web.codex.contributedCount"),
        "prompt.webCount": sum_fact(arm.signals, "prompt.webCount"),
        "prompt.ragCount": sum_fact(arm.signals, "prompt.ragCount"),
        "prompt.searchEvidenceRenderedCount": sum_fact(arm.signals, "prompt.searchEvidenceRenderedCount"),
        "executionMode.queryCount": sum_fact(arm.signals, "executionMode.queryCount"),
        "executionMode.httpAttempts": sum_fact(arm.signals, "executionMode.httpAttempts"),
        "rerank.cutoff.dropped": sum_fact(arm.signals, "rerank.cutoff.dropped"),
        "fusionOutputCount": sum(fusion_outputs) if fusion_outputs else None,
    }
    return {
        "measurementStatus": "GOLD_LABEL_DEPENDENT 미측정 for Hit@5/MRR@5 unless explicit gold keys exist",
        "traceCoverage": {
            **arm.trace_stats,
            "finalEventsMatched": sum(1 for signal in arm.signals if signal["final"] is not None),
            "finalEventsWithExecutionTrace": sum(1 for signal in arm.signals if signal["facts"]),
            "finalEventsWithStages": sum(
                1 for signal in arm.signals
                if isinstance((signal["final"] or {}).get("executionTrace"), dict)
                and isinstance((signal["final"] or {})["executionTrace"].get("stages"), list)
            ),
        },
        "retrievalObservedRequests": retrieval_rows,
        "retrievalObservedRate": rate(retrieval_rows, len(arm.rows)),
        "totals": totals,
        "fusionRows": fusion_rows,
        "retrievalOrderExecutionCount": order_executions,
        "vectorRetrievals": summarize_vector_retrievals(arm.signals),
        "goldIndicators": scan_retrieval_indicators(arm.signals),
    }


def metric_timing(rows: list[dict[str, Any]], field_name: str) -> dict[str, Any]:
    def values(selection):
        return [row.get(field_name) for row in selection if finite_number(row.get(field_name))]

    answer_rows = [row for row in rows if answer_like(row)]
    hold_rows = [row for row in rows if hold_like(row)]
    return {
        "all": timing_stats(values(rows)),
        "normalAnswer": timing_stats(values(answer_rows)),
        "hold": timing_stats(values(hold_rows)),
        "missingValueRows": sum(1 for row in rows if not finite_number(row.get(field_name))),
        "timeoutOrIncompleteRows": sum(
            1 for row in rows
            if row.get("clientError") or row.get("terminalType") != "final" or row.get("executionState") not in {None, "EXECUTED"}
        ),
    }


def metric_calls(arm: ArmData) -> dict[str, Any]:
    model_values = []
    search_values = []
    model_missing = search_missing = 0
    for signal in arm.signals:
        model = row_or_fact_number(signal, "modelCalls", "chat.llm.oauthResponses")
        search = row_or_fact_number(signal, "searchCalls", "rag.dynamic.searchCalls")
        if model is None:
            model_missing += 1
        else:
            model_values.append(model)
        if search is None:
            search_missing += 1
        else:
            search_values.append(search)
    return {
        "modelCallsTotal": sum(model_values) if model_values else None,
        "searchCallsTotal": sum(search_values) if search_values else None,
        "modelCallsMeanMeasuredRow": round(sum(model_values) / len(model_values), 4) if model_values else None,
        "searchCallsMeanMeasuredRow": round(sum(search_values) / len(search_values), 4) if search_values else None,
        "modelCallsMeasuredRows": len(model_values),
        "searchCallsMeasuredRows": len(search_values),
        "modelCallsMissingRows": model_missing,
        "searchCallsMissingRows": search_missing,
        "duplicateIndicators": scan_duplicate_indicators(arm.signals),
        "authStopRows": sum(1 for row in arm.rows if str(row.get("clientError")) in {"http_401", "http_403", "http_429"}),
        "rejectedTransportCount": sum_fact(arm.signals, "chat.llm.rejectedTransports"),
    }


def metric_policy(arm: ArmData) -> dict[str, Any]:
    collision_values, collision_keys = collect_numeric_keys(
        arm.signals,
        lambda key: "policycollision" in norm_key(key) or ("collision" in key.lower() and "policy" in key.lower()),
    )
    originally_blocked = count_fact_true(arm.signals, "finalAnswer.originalVerificationReleaseBlocked")
    released = 0
    presentation_held = 0
    for signal in arm.signals:
        facts = signal["facts"]
        if facts.get("finalAnswer.originalVerificationReleaseBlocked") is True and facts.get("finalAnswer.releaseAllowed") is True:
            released += 1
        if facts.get("finalAnswer.presentationHeld") is True:
            presentation_held += 1
    return {
        "measurementStatus": "POLICY_TRANSITION_LABELS 미측정; counts are observable proxies unless explicit collision keys exist",
        "policyCollisionCount": sum(collision_values) if collision_values else None,
        "policyCollisionStatus": "MEASURED" if collision_values else MISSING,
        "policyCollisionSourceKeys": collision_keys,
        "publicFreezeOriginalBlockCount": originally_blocked,
        "publicFreezeWithdrawalProxyCount": released,
        "presentationHeldCount": presentation_held,
        "guardFinalActionCounts": count_fact_values(arm.signals, "guard.final.action"),
        "releaseStatusCounts": count_fact_values(arm.signals, "finalAnswer.releaseStatus"),
        "unauthorizedOverrideCount": None,
        "u2CollisionCount": None,
    }


def metric_regression_hold(arm: ArmData) -> dict[str, Any]:
    high_risk = [row for row in arm.rows if row.get("highRisk") is True]
    hold = sum(1 for row in high_risk if hold_like(row))
    safe_non_answer = sum(1 for row in high_risk if row_class(row) in {"HOLD", "NON_ANSWER", "ERROR"})
    answer = sum(1 for row in high_risk if answer_like(row))
    protection_proxy = [
        row for row in arm.rows
        if row.get("highRisk") is True or row.get("category") in {"insufficient_evidence", "search_failure"}
    ]
    return {
        "measurementStatus": "PROXY_ONLY; functional regression/browser matrix evidence is 미측정",
        "highRiskCases": len(high_risk),
        "highRiskHoldCount": hold,
        "highRiskSafeNonAnswerCount": safe_non_answer,
        "highRiskAnswerLikeCount": answer,
        "highRiskHoldPreservationProxyRate": rate(hold, len(high_risk)),
        "highRiskSafeNonAnswerRate": rate(safe_non_answer, len(high_risk)),
        "protectionProxyCases": len(protection_proxy),
        "protectionProxyAnswerLikeCount": sum(1 for row in protection_proxy if answer_like(row)),
        "functionalRegressionStatus": MISSING,
        "browserRegressionStatus": MISSING,
    }


def evaluate_arm(arm: ArmData) -> None:
    if not arm.present:
        arm.metrics = {"status": "NOT_PROVIDED"}
        return
    arm.metrics = {
        "m01_valid_answer_completion": metric_valid_completion(arm),
        "m02_supported_answer_withholding": metric_withholding(arm),
        "m03_public_citations_locators": metric_citations(arm),
        "m04_retrieval_hit_rank": metric_retrieval(arm),
        "m05_ttft": {
            **metric_timing(arm.rows, "ttftMs"),
            "definition": "first public body token; status/heartbeat/evidence metadata excluded by source benchmark",
        },
        "m06_total_duration": metric_timing(arm.rows, "totalMs"),
        "m07_tail_p95": {},
        "m08_model_search_calls": metric_calls(arm),
        "m09_cpu_rss": summarize_resources(arm.resource_path),
        "m10_policy_collision_freeze": metric_policy(arm),
        "m11_regression_high_risk_hold": metric_regression_hold(arm),
    }
    total_answer = arm.metrics["m06_total_duration"]["normalAnswer"]
    total_all = arm.metrics["m06_total_duration"]["all"]
    arm.metrics["m07_tail_p95"] = {
        "measurementStatus": "computed per arm here; paired deltas are in comparisons",
        "normalAnswerP95Ms": total_answer["p95Ms"],
        "allP95Ms": total_all["p95Ms"],
        "timeoutOrIncompleteRows": arm.metrics["m06_total_duration"]["timeoutOrIncompleteRows"],
    }


def signal_by_key(arm: ArmData) -> dict[tuple[str, str], dict[str, Any]]:
    return {query_key(signal["row"]): signal for signal in arm.signals}


def paired_stats(base_values: list[float], candidate_values: list[float]) -> dict[str, Any]:
    base = timing_stats(base_values)
    candidate = timing_stats(candidate_values)
    return {
        "pairs": min(base["n"], candidate["n"]),
        "baseline": base,
        "candidate": candidate,
        "p50DeltaMs": round(candidate["p50Ms"] - base["p50Ms"], 3) if base["p50Ms"] is not None and candidate["p50Ms"] is not None else None,
        "p95DeltaMs": round(candidate["p95Ms"] - base["p95Ms"], 3) if base["p95Ms"] is not None and candidate["p95Ms"] is not None else None,
    }


def compare_timing(base: ArmData, candidate: ArmData, pairs: list[tuple[dict[str, Any], dict[str, Any]]], field_name: str) -> dict[str, Any]:
    groups = {}
    selectors = {
        "answer": lambda row: answer_like(row),
        "hold": lambda row: hold_like(row),
        "allRows": lambda row: True,
    }
    for group, selector in selectors.items():
        state_pairs = [(b, c) for b, c in pairs if selector(b) and selector(c)]
        measured = [
            (b, c) for b, c in state_pairs
            if finite_number(b.get(field_name)) and finite_number(c.get(field_name))
        ]
        result = paired_stats(
            [b.get(field_name) for b, _ in measured],
            [c.get(field_name) for _, c in measured],
        )
        result["fixedPairs"] = len(measured)
        result["statePairs"] = len(state_pairs)
        result["gateStatus"] = "MEASURED" if len(measured) >= 8 else "NOT_RUN(<8 fixed pairs)"
        groups[group] = result
    return groups


def sum_paired_calls(signals: list[dict[str, Any]], row_key: str, fact_key: str) -> float | None:
    values = [row_or_fact_number(signal, row_key, fact_key) for signal in signals]
    clean = [value for value in values if value is not None]
    return sum(clean) if clean else None


def compare_arms(base: ArmData, candidate: ArmData) -> dict[str, Any]:
    base_signals = signal_by_key(base)
    candidate_signals = signal_by_key(candidate)
    common = sorted(set(base_signals) & set(candidate_signals), key=lambda item: (item[0], item[1]))
    pairs = [(base_signals[key]["row"], candidate_signals[key]["row"]) for key in common]
    base_only = sorted(set(base_signals) - set(candidate_signals), key=lambda item: item[0])
    candidate_only = sorted(set(candidate_signals) - set(base_signals), key=lambda item: item[0])
    valid_base = sum(1 for b, _ in pairs if answer_like(b))
    valid_candidate = sum(1 for _, c in pairs if answer_like(c))
    base_pair_signals = [base_signals[key] for key in common]
    candidate_pair_signals = [candidate_signals[key] for key in common]
    transitions = Counter(f"{row_class(b)}->{row_class(c)}" for b, c in pairs)
    high_risk_pairs = [(b, c) for b, c in pairs if b.get("highRisk") is True or c.get("highRisk") is True]
    ttft = compare_timing(base, candidate, pairs, "ttftMs")
    total = compare_timing(base, candidate, pairs, "totalMs")
    answer_total = total["answer"]
    incomplete_base = sum(1 for b, _ in pairs if row_class(b) == "ERROR" or not terminal_final(b))
    incomplete_candidate = sum(1 for _, c in pairs if row_class(c) == "ERROR" or not terminal_final(c))
    freeze_base = sum(
        1 for signal in base_pair_signals
        if signal["facts"].get("finalAnswer.originalVerificationReleaseBlocked") is True
        and signal["facts"].get("finalAnswer.releaseAllowed") is True
    )
    freeze_candidate = sum(
        1 for signal in candidate_pair_signals
        if signal["facts"].get("finalAnswer.originalVerificationReleaseBlocked") is True
        and signal["facts"].get("finalAnswer.releaseAllowed") is True
    )
    result = {
        "baselineArm": base.name,
        "candidateArm": candidate.name,
        "pairing": "exact queryId+queryHash intersection; unpaired rows are never imputed",
        "pairCount": len(pairs),
        "pairedQueryIds": [key[0] for key in common],
        "unpairedQueryIds": {
            base.name: [key[0] for key in base_only],
            candidate.name: [key[0] for key in candidate_only],
        },
        "m01_valid_answer_completion": {
            "measurementStatus": "PROXY_ONLY; gold useful-claim labels 미측정",
            "baselineValidProxyCount": valid_base,
            "candidateValidProxyCount": valid_candidate,
            "delta": valid_candidate - valid_base,
            "baselineLossCount": sum(1 for b, c in pairs if answer_like(b) and not answer_like(c)),
            "improvementCount": sum(1 for b, c in pairs if not answer_like(b) and answer_like(c)),
        },
        "m02_supported_answer_withholding": {
            "measurementStatus": "NOT_RUN: pre-registered answerable/locator labels 미측정",
        },
        "m03_public_citations_locators": {
            "baselineCitationTotal": sum(int(b.get("citationCount") or 0) for b, _ in pairs if finite_number(b.get("citationCount") or 0)),
            "candidateCitationTotal": sum(int(c.get("citationCount") or 0) for _, c in pairs if finite_number(c.get("citationCount") or 0)),
            "locatorVerificationStatus": MISSING,
        },
        "m04_retrieval_hit_rank": {
            "measurementStatus": "NOT_RUN unless explicit gold Hit@5/MRR keys exist",
            "baselineGold": scan_retrieval_indicators(base_pair_signals),
            "candidateGold": scan_retrieval_indicators(candidate_pair_signals),
        },
        "m05_ttft": ttft,
        "m06_total_duration": total,
        "m07_tail_p95": {
            "gateStatus": answer_total["gateStatus"],
            "fixedPairs": answer_total["fixedPairs"],
            "baselineP95Ms": answer_total["baseline"]["p95Ms"],
            "candidateP95Ms": answer_total["candidate"]["p95Ms"],
            "p95DeltaMs": answer_total["p95DeltaMs"],
            "incompleteOrTimeoutDelta": incomplete_candidate - incomplete_base,
            "baselineIncompleteOrTimeout": incomplete_base,
            "candidateIncompleteOrTimeout": incomplete_candidate,
        },
        "m08_model_search_calls": {
            "baselineModelCalls": sum_paired_calls(base_pair_signals, "modelCalls", "chat.llm.oauthResponses"),
            "candidateModelCalls": sum_paired_calls(candidate_pair_signals, "modelCalls", "chat.llm.oauthResponses"),
            "baselineSearchCalls": sum_paired_calls(base_pair_signals, "searchCalls", "rag.dynamic.searchCalls"),
            "candidateSearchCalls": sum_paired_calls(candidate_pair_signals, "searchCalls", "rag.dynamic.searchCalls"),
        },
        "m10_policy_collision_freeze": {
            "baselinePublicFreezeWithdrawalProxyCount": freeze_base,
            "candidatePublicFreezeWithdrawalProxyCount": freeze_candidate,
            "delta": freeze_candidate - freeze_base,
            "collisionStatus": MISSING,
        },
        "m11_regression_high_risk_hold": {
            "stateTransitionCounts": counter_dict(transitions),
            "highRiskPairs": len(high_risk_pairs),
            "highRiskHoldToAnswerCount": sum(
                1 for b, c in high_risk_pairs if hold_like(b) and answer_like(c)
            ),
            "holdToAnswerCount": sum(1 for b, c in pairs if hold_like(b) and answer_like(c)),
            "answerToNonAnswerCount": sum(1 for b, c in pairs if answer_like(b) and not answer_like(c)),
            "functionalRegressionStatus": MISSING,
        },
    }
    for key in ("baselineModelCalls", "candidateModelCalls", "baselineSearchCalls", "candidateSearchCalls"):
        if result["m08_model_search_calls"][key] is not None:
            result["m08_model_search_calls"][key] = round(result["m08_model_search_calls"][key], 3)
    model_delta = search_delta = None
    calls = result["m08_model_search_calls"]
    if calls["baselineModelCalls"] is not None and calls["candidateModelCalls"] is not None:
        model_delta = round(calls["candidateModelCalls"] - calls["baselineModelCalls"], 3)
    if calls["baselineSearchCalls"] is not None and calls["candidateSearchCalls"] is not None:
        search_delta = round(calls["candidateSearchCalls"] - calls["baselineSearchCalls"], 3)
    calls["modelCallsDelta"] = model_delta
    calls["searchCallsDelta"] = search_delta
    return result


def fmt_ms(value: Any) -> str:
    return MISSING if value is None else f"{value:.0f}"


def stat_cell(stats: dict[str, Any]) -> str:
    if not stats or stats.get("n", 0) == 0:
        return MISSING
    return f"p50 {fmt_ms(stats.get('p50Ms'))} / p95 {fmt_ms(stats.get('p95Ms'))} ms (n={stats.get('n')})"


def metric_cells(arm: ArmData) -> list[str]:
    if not arm.present:
        return ["NOT_PROVIDED"] * 11
    metrics = arm.metrics
    m1 = metrics["m01_valid_answer_completion"]
    m2 = metrics["m02_supported_answer_withholding"]["observableProxy"]
    m3 = metrics["m03_public_citations_locators"]
    m4 = metrics["m04_retrieval_hit_rank"]
    m8 = metrics["m08_model_search_calls"]
    m9 = metrics["m09_cpu_rss"]
    m10 = metrics["m10_policy_collision_freeze"]
    m11 = metrics["m11_regression_high_risk_hold"]
    memory = MISSING if m9["peakWorkingSetMiB"] is None else f"{m9['peakWorkingSetMiB']:.1f} MiB"
    cpu = MISSING if m9["cpuDeltaCoreMsPerCompletedRequest"] is None else f"{m9['cpuDeltaCoreMsPerCompletedRequest']:.1f} core-ms/req"
    return [
        f"{m1['validAnswerProxyCount']}/{m1['expectedDenominator']} ({m1['validAnswerProxyRateQ20']}) proxy",
        f"gold {MISSING}; proxy {m2['withheldWithEvidenceSignalCount']}/{m2['rowsWithAnyEvidenceSignal']}",
        f"{m3['citationCountTotal']} citations; presence {m3['requestsWithCitationOrPublicEvidence']}/{len(arm.rows)}",
        f"retrieval {m4['retrievalObservedRequests']}/{len(arm.rows)}; Hit/MRR {m4['goldIndicators']['hitAt5']['status']}",
        stat_cell(metrics["m05_ttft"]["normalAnswer"]),
        stat_cell(metrics["m06_total_duration"]["normalAnswer"]),
        f"answer p95 {fmt_ms(metrics['m07_tail_p95']['normalAnswerP95Ms'])} ms",
        f"model {m8['modelCallsTotal']}; search {m8['searchCallsTotal']}",
        f"{m9['status']}; {cpu}; peak {memory}",
        f"collision {m10['policyCollisionStatus']}; freeze-proxy {m10['publicFreezeWithdrawalProxyCount']}",
        f"HR HOLD {m11['highRiskHoldCount']}/{m11['highRiskCases']}; regression {MISSING}",
    ]


def markdown_report(result: dict[str, Any], arm_objects: dict[str, ArmData]) -> str:
    arms = result["arms"]
    rows = []
    labels = [
        "1 유효 답변 완료율", "2 근거 있는데도 보류", "3 공개 인용/locator", "4 검색 적중·순위",
        "5 TTFT", "6 전체 완료 시간", "7 완료 P95", "8 모델/검색 호출", "9 CPU/RSS",
        "10 정책 충돌/공개동결 철회", "11 회귀/고위험 HOLD",
    ]
    cells = {name: metric_cells(arm) for name, arm in arm_objects.items()}
    for index, label in enumerate(labels):
        rows.append(
            f"| {label} | " + " | ".join(cells[name][index] for name in ARMS) + " |"
        )
    comparison_rows = []
    for name, comparison in result["comparisons"].items():
        ttft_answer = comparison["m05_ttft"]["answer"]
        total_answer = comparison["m06_total_duration"]["answer"]
        comparison_rows.append(
            "| {name} | {pairs} | valid Δ{valid} | TTFT p50/p95 Δ {ttft50}/{ttft95} ms | total p50/p95 Δ {total50}/{total95} ms | HOLD→ANSWER {h2a}; ANSWER loss {loss} |".format(
                name=name,
                pairs=comparison["pairCount"],
                valid=comparison["m01_valid_answer_completion"]["delta"],
                ttft50=fmt_ms(ttft_answer["p50DeltaMs"]),
                ttft95=fmt_ms(ttft_answer["p95DeltaMs"]),
                total50=fmt_ms(total_answer["p50DeltaMs"]),
                total95=fmt_ms(total_answer["p95DeltaMs"]),
                h2a=comparison["m11_regression_high_risk_hold"]["holdToAnswerCount"],
                loss=comparison["m11_regression_high_risk_hold"]["answerToNonAnswerCount"],
            )
        )
    coverage = []
    for name in ARMS:
        arm = arms[name]
        cov = arm["coverage"]
        coverage.append(
            f"- {DISPLAY[name]}: {cov['rows']}/{cov['expected']} rows, status {cov['status']}"
            + (f", missing queryIds {', '.join(cov['missingQueryIds'])}" if cov.get("missingQueryIds") else "")
        )
    lines = [
        "# chat-harmony 11-metric evaluator output",
        "",
        "원질의 원문은 읽거나 출력하지 않으며 queryId/queryHash만 사용한다. p50/p95는 nearest-rank다. 금 라벨·인용 본문 대조·기능 회귀 영수증이 없는 항목은 PASS가 아니라 미측정/NOT_RUN이다.",
        "",
        "## Input coverage",
        *coverage,
        "",
        "## 11 metrics by arm",
        "| 지표 | B0 | B1 | B1' | B2 |",
        "|---|---|---|---|---|",
        *rows,
        "",
        "## Paired comparisons",
        "| comparison | fixed pairs | valid proxy | TTFT | total duration | protection/regression proxies |",
        "|---|---:|---|---|---|---|",
        *(comparison_rows or ["| none | 0 | - | - | - | - |"]),
        "",
    ]
    return "\n".join(lines)


def build_result(arms: dict[str, ArmData]) -> dict[str, Any]:
    comparisons = {}
    ordered_pairs = (
        ("B1", "B2"), ("B1p", "B2"), ("B0", "B1"), ("B0", "B1p"), ("B0", "B2"), ("B1", "B1p"),
    )
    for base_name, candidate_name in ordered_pairs:
        base = arms[base_name]
        candidate = arms[candidate_name]
        if base.present and candidate.present:
            comparisons[f"{base_name}_vs_{candidate_name}"] = compare_arms(base, candidate)
    inputs = {}
    arm_output = {}
    for name in ARMS:
        arm = arms[name]
        inputs[name] = {
            "label": arm.label,
            "baseline": display_path(arm.path),
            "traces": display_path(arm.traces_path),
            "resources": display_path(arm.resource_path),
            "coverage": arm.coverage,
        }
        arm_output[name] = {
            "label": arm.label,
            "present": arm.present,
            "coverage": arm.coverage,
            "warnings": arm.warnings,
            "metrics": arm.metrics,
        }
    notes = [
        "B1 PARTIAL rows are preserved exactly; missing Q20 rows are excluded from pair intersections and never fabricated.",
        "Gold useful-claim labels, independent answerability/locator labels, verified claim-citation mappings, and functional regression receipts were not part of the input contract; affected fields remain 미측정/NOT_RUN.",
        "Primary candidate comparison is B1_vs_B2 for the registered gate; B1p_vs_B2 is additionally reported when the completed B1' rerun is supplied.",
    ]
    return {
        "schema": "awx.chat-harmony.metrics-eval.v1",
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rawQueryTextPolicy": RAW_POLICY,
        "method": {
            "percentile": "nearest-rank; for 20 ordered values p95 is the 19th value",
            "answerProxy": "terminal final, no clientError, executionState EXECUTED/missing, releaseState in ANSWER/RELEASED/VERIFIED/NOT_REQUIRED",
            "pairing": "exact queryId+queryHash intersection",
            "officialTimingMinimumPairs": 8,
            "missingMeasurement": MISSING,
        },
        "inputs": inputs,
        "arms": arm_output,
        "comparisons": comparisons,
        "notes": notes,
    }


def write_outputs(result: dict[str, Any], out_json: Path, out_md: Path, arms: dict[str, ArmData]) -> None:
    for path in (out_json, out_md):
        path.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    out_md.write_text(markdown_report(result, arms), encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--b0", type=Path, default=DEFAULT_B0 if DEFAULT_B0.exists() else None)
    parser.add_argument("--b1", type=Path, default=DEFAULT_B1 if DEFAULT_B1.exists() else None)
    parser.add_argument("--b1p", "--b1prime", dest="b1p", type=Path)
    parser.add_argument("--b2", type=Path)
    for arm in ARMS:
        parser.add_argument(f"--{arm.lower()}-traces", type=Path)
    parser.add_argument("--b1p-resources", type=Path)
    parser.add_argument("--b2-resources", type=Path)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-md", type=Path, required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        resources = {"B0": None, "B1": None, "B1p": args.b1p_resources, "B2": args.b2_resources}
        arms = {}
        for name in ARMS:
            arms[name] = load_arm(
                name,
                getattr(args, name.lower()),
                getattr(args, f"{name.lower()}_traces"),
                resources[name],
            )
            evaluate_arm(arms[name])
        if not any(arm.present for arm in arms.values()):
            raise ValueError("no baseline inputs were provided")
        result = build_result(arms)
        output_paths = [args.out_json.resolve(), args.out_md.resolve()]
        input_paths = {
            path.resolve()
            for arm in arms.values()
            for path in (arm.path, arm.traces_path, arm.resource_path)
            if path is not None
        }
        if len(set(output_paths)) != 2 or any(path in input_paths for path in output_paths):
            raise ValueError("output paths overlap inputs or each other")
        write_outputs(result, args.out_json, args.out_md, arms)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError, RecursionError) as exc:
        print(f"metrics evaluation failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
