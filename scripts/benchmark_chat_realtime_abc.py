#!/usr/bin/env python3
"""Aggregate realtime /chat benchmark captures for structures A, B, and C.

The runner is offline and dependency-free.  It accepts flattened benchmark
runs (for example baseline_A.json), raw or timestamped SSE captures, JSONL
SSE event captures, capture JSON files, and AnswerExecutionTrace JSON objects
or encoded trace strings.  It never sends a chat request.

Typical use:
  python -B scripts/benchmark_chat_realtime_abc.py \
    --run A=data/agent-handoff/realtime-accel-20261201/baseline_A.json \
    --run B=after_B.json --run C=after_C.json --output abc-report.json
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from statistics import mean

SCHEMA = "awx.chat-realtime-abc-benchmark.v1"
NOT_OBSERVED = "NOT_OBSERVED"
STRUCTURES = ("A", "B", "C")

# Six client-visible stream timings/counts plus seven server execution facts.
KPI_NAMES = (
    "firstByteMs",
    "firstTokenMs",
    "totalMs",
    "tokenEventCount",
    "tokenChars",
    "tokenEmissionSpreadMs",
    "serverElapsedMs",
    "prepMs",
    "genMs",
    "postGenMs",
    "verifyMs",
    "inputTokens",
    "outputTokens",
)

TRACE_FACT_KEYS = {
    "serverElapsedMs": "serverElapsedMs",
    "prepMs": "rag.pipeline.preparation.latencyMs",
    "genMs": "rag.pipeline.generation.latencyMs",
    "postGenMs": "rag.pipeline.post_generation.latencyMs",
    "verifyMs": "rag.pipeline.verification.latencyMs",
    "inputTokens": "inputTokens",
    "outputTokens": "outputTokens",
}

FIELD_ALIASES = {
    "firstByteMs": ("firstByteMs", "firstByteLatencyMs", "timeToFirstByteMs"),
    "firstTokenMs": ("firstTokenMs", "firstTokenLatencyMs", "timeToFirstTokenMs", "ttftMs"),
    "totalMs": ("totalMs", "totalLatencyMs", "wallMs", "finalMs", "elapsedMs"),
    "tokenEventCount": ("tokenEventCount", "tokenEvents", "streamTokenEventCount"),
    "tokenChars": ("tokenChars", "tokenBodyChars", "streamTokenChars"),
    "tokenEmissionSpreadMs": ("tokenEmissionSpreadMs", "tokenSpreadMs", "tokenEmissionWindowMs"),
    "serverElapsedMs": ("serverElapsedMs",),
    "prepMs": ("prepMs", "preparationMs", "preparationLatencyMs"),
    "genMs": ("genMs", "generationMs", "generationLatencyMs"),
    "postGenMs": ("postGenMs", "postGenerationMs", "postGenerationLatencyMs"),
    "verifyMs": ("verifyMs", "verificationMs", "verificationLatencyMs"),
    "inputTokens": ("inputTokens",),
    "outputTokens": ("outputTokens",),
}

SAMPLE_LIST_KEYS = ("results", "measurements", "turns", "samples", "runs", "benchmarkRuns")
EVENT_LIST_KEYS = ("events", "sseEvents", "streamEvents")
SSE_TEXT_KEYS = ("sse", "sseText", "rawSse", "rawSseText", "streamText")
DIRECT_CONTAINER_KEYS = (
    "metrics", "timings", "client", "clientMetrics", "server", "serverMetrics",
    "benchmark", "kpi", "kpis", "capture", "measurement", "final", "facts",
)
STRUCTURE_KEYS = ("structure", "variant", "group", "arm", "configuration", "config")
ID_KEYS = ("id", "scenarioId", "label", "name", "caseId", "questionId", "requestId")

BODY_KEYS = ("data", "delta", "text", "content", "answer", "body", "chunk", "token", "message")
TOKEN_TYPES = {"token", "delta", "provider_delta"}
TERMINAL_TYPES = {"final", "done", "complete", "completed", "terminal", "end", "finish", "close", "error"}
PRE_RESPONSE_TYPES = {"request_start", "client_start", "start"}
RELATIVE_TIME_KEYS = ("tMs", "atMs", "ms", "arrivalMs", "clientElapsedMs", "timeMs")
EPOCH_TIME_KEYS = ("epochMs", "epoch_ms", "timestampMs", "tsMs")

TIMED_PREFIX_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*\|(.*)$")
TRACE_KEY_RE = re.compile(r"executiontrace|chat\.answer\.executiontrace", re.IGNORECASE)
ENCODED_TRACE_RE = re.compile(r"^[A-Za-z0-9_-]+$")
MAX_TRACE_ENCODED_LEN = 10_923
MAX_ARTIFACT_BYTES = 20 * 1024 * 1024


@dataclass
class Sample:
    id: str
    structure: str | None
    metrics: dict[str, int | float | None]
    sources: dict[str, list[str]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def public_metrics(self) -> dict[str, int | float | str]:
        return {name: self.metrics.get(name) if self.metrics.get(name) is not None else NOT_OBSERVED
                for name in KPI_NAMES}

    def missing_kpis(self) -> list[str]:
        return [name for name in KPI_NAMES if self.metrics.get(name) is None]


def empty_metrics() -> dict[str, None]:
    return {name: None for name in KPI_NAMES}


def finite_nonnegative(value) -> int | float | None:
    """Return numeric observed values; strings/bools/NaN/negatives are absent."""
    if type(value) is int and value >= 0:
        return value
    if type(value) is float and math.isfinite(value) and value >= 0:
        return value
    return None


def offer_metric(sample: Sample, name: str, value, source: str) -> bool:
    number = finite_nonnegative(value)
    if number is None or name not in sample.metrics:
        return False
    if sample.metrics[name] is None:
        sample.metrics[name] = number
        sample.sources.setdefault(name, []).append(source)
        return True
    if sample.metrics[name] != number:
        sample.sources.setdefault(name, []).append("conflict-kept-first:" + source)
    return False


def nearest_rank(values: list[int | float], percentile: float) -> int | float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * percentile) - 1)]


def summarize_values(values: list[int | float], total: int | None = None) -> dict:
    observed = len(values)
    missing = (total if total is not None else observed) - observed
    return {
        "observed": observed,
        "missing": missing,
        "mean": mean(values) if values else NOT_OBSERVED,
        "p50": nearest_rank(values, 0.50) if values else NOT_OBSERVED,
        "p95": nearest_rank(values, 0.95) if values else NOT_OBSERVED,
    }


def normalize_structure(value) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    match = re.fullmatch(r"(?:structure|variant|arm|group|config(?:uration)?)?[-_ ]*([abc])", text)
    return match.group(1).upper() if match else None


def infer_structure_from_path(path: Path) -> str | None:
    stem = path.stem
    match = re.search(r"(?:^|[_\-.])([abc])(?:[_\-.]|$)", stem, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    match = re.search(r"(?:structure|variant|arm|group)[-_ ]?([abc])", stem, re.IGNORECASE)
    return match.group(1).upper() if match else None


def metric_items_from_container(container: dict):
    for name, aliases in FIELD_ALIASES.items():
        for key in aliases:
            if key in container:
                yield name, container[key], "field:" + key
                break
    for name, fact_key in TRACE_FACT_KEYS.items():
        if fact_key in container:
            yield name, container[fact_key], "trace-fact:" + fact_key


def decode_encoded_trace(value) -> dict | None:
    if not isinstance(value, str) or not value or len(value) > MAX_TRACE_ENCODED_LEN:
        return None
    if not ENCODED_TRACE_RE.fullmatch(value):
        return None
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        payload = json.loads(decoded.decode("utf-8"))
    except Exception:
        return None
    if isinstance(payload, dict) and isinstance(payload.get("facts"), dict):
        return payload
    return None


def looks_like_trace(value) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("facts"), dict):
        return False
    facts = value["facts"]
    return any(key in facts for key in TRACE_FACT_KEYS.values())


def iter_execution_traces(value, depth: int = 0, seen: set[int] | None = None):
    """Yield AnswerExecutionTrace-shaped objects, including encoded trace strings."""
    if depth > 10:
        return
    if seen is None:
        seen = set()
    if isinstance(value, (dict, list)):
        marker = id(value)
        if marker in seen:
            return
        seen.add(marker)
    if isinstance(value, dict):
        if looks_like_trace(value):
            yield value
            return
        for key, child in value.items():
            if isinstance(child, str):
                key_text = str(key)
                if TRACE_KEY_RE.search(key_text) or len(child) >= 80:
                    decoded = decode_encoded_trace(child)
                    if decoded is not None:
                        yield decoded
                        continue
            if isinstance(child, (dict, list)):
                yield from iter_execution_traces(child, depth + 1, seen)
    elif isinstance(value, list):
        for child in value:
            yield from iter_execution_traces(child, depth + 1, seen)
    elif isinstance(value, str) and len(value) >= 80:
        decoded = decode_encoded_trace(value)
        if decoded is not None:
            yield decoded


def parse_sse_text(text: str) -> list[dict]:
    """Parse standard SSE plus the repo's optional '<ms>|<sse-line>' captures."""
    events = []
    event_name = "message"
    data_lines: list[str] = []
    arrival = None

    def finish(truncated: bool):
        nonlocal event_name, data_lines, arrival
        if data_lines:
            row = {"event": event_name, "data": "\n".join(data_lines), "truncated": truncated}
            if arrival is not None:
                row["arrivalMs"] = arrival
            events.append(row)
        event_name = "message"
        data_lines = []
        arrival = None

    for original in text.splitlines():
        line = original
        if line == "":
            finish(False)
            continue
        line_arrival = None
        prefixed = TIMED_PREFIX_RE.match(line)
        if prefixed:
            try:
                line_arrival = float(prefixed.group(1))
            except ValueError:
                line_arrival = None
            line = prefixed.group(2)
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip() or "message"
        elif line.startswith("data:"):
            value = line[5:]
            if value.startswith(" "):
                value = value[1:]
            data_lines.append(value)
            if line_arrival is not None and arrival is None:
                arrival = line_arrival
        elif line.startswith(("id:", "retry:")):
            continue
    finish(True)
    return events


def json_or_text(value):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except Exception:
        return value


def first_time_key(row: dict, keys) -> tuple[int | float | None, str | None]:
    for key in keys:
        number = finite_nonnegative(row.get(key))
        if number is not None:
            return number, key
    return None, None


def normalize_event(raw) -> dict:
    if isinstance(raw, str):
        decoded = json_or_text(raw)
        raw = decoded if isinstance(decoded, dict) else {"event": "message", "data": decoded}

    payload = {}
    scalar_body = None
    if isinstance(raw, dict):
        if isinstance(raw.get("json"), dict):
            payload.update(raw["json"])
        elif isinstance(raw.get("payload"), dict):
            payload.update(raw["payload"])
        elif "data" in raw:
            decoded_data = json_or_text(raw.get("data"))
            if isinstance(decoded_data, dict):
                payload.update(decoded_data)
            else:
                scalar_body = decoded_data if isinstance(decoded_data, str) else None
                payload.update({k: v for k, v in raw.items() if k not in ("json", "payload")})
        else:
            payload.update(raw)

        for key in RELATIVE_TIME_KEYS + EPOCH_TIME_KEYS + ("event", "type"):
            if key in raw and key not in payload:
                payload[key] = raw[key]
        if scalar_body is not None:
            payload["data"] = scalar_body

    event_type = payload.get("type") or payload.get("event") or "message"
    if not isinstance(event_type, str) or not event_type:
        event_type = "message"
    event_type = event_type.strip().lower()

    body = None
    for key in BODY_KEYS:
        value = payload.get(key)
        if isinstance(value, str):
            body = value
            break

    time_ms, time_key = first_time_key(payload, RELATIVE_TIME_KEYS)
    time_kind = "relative" if time_key else None
    if time_ms is None:
        time_ms, time_key = first_time_key(payload, EPOCH_TIME_KEYS)
        time_kind = "epoch" if time_key else None
    return {"type": event_type, "body": body, "timeMs": time_ms, "timeKind": time_kind, "payload": payload}


def normalize_event_times(events: list[dict]) -> None:
    epoch_values = [row["timeMs"] for row in events if row["timeKind"] == "epoch" and row["timeMs"] is not None]
    if not epoch_values:
        return
    origin = min(epoch_values)
    for row in events:
        if row["timeKind"] == "epoch" and row["timeMs"] is not None:
            row["timeMs"] = row["timeMs"] - origin
            row["timeKind"] = "relative-normalized-epoch"


def event_metrics(events) -> tuple[dict, list[dict], dict]:
    normalized = [normalize_event(row) for row in events]
    normalize_event_times(normalized)
    metrics = empty_metrics()

    wire_rows = [row for row in normalized if row["type"] not in PRE_RESPONSE_TYPES]
    if wire_rows and wire_rows[0]["timeMs"] is not None:
        metrics["firstByteMs"] = wire_rows[0]["timeMs"]

    token_rows = [row for row in normalized if row["type"] in TOKEN_TYPES]
    if normalized:
        metrics["tokenEventCount"] = len(token_rows)
        metrics["tokenChars"] = sum(len(row["body"] or "") for row in token_rows)

    first_nonempty_token = next((row for row in token_rows if row["body"] and row["body"].strip()), None)
    if first_nonempty_token is not None and first_nonempty_token["timeMs"] is not None:
        metrics["firstTokenMs"] = first_nonempty_token["timeMs"]

    if len(token_rows) == 1 and token_rows[0]["timeMs"] is not None:
        metrics["tokenEmissionSpreadMs"] = 0
    elif len(token_rows) > 1 and token_rows[0]["timeMs"] is not None and token_rows[-1]["timeMs"] is not None:
        metrics["tokenEmissionSpreadMs"] = token_rows[-1]["timeMs"] - token_rows[0]["timeMs"]

    terminal_rows = [row for row in normalized if row["type"] in TERMINAL_TYPES]
    if terminal_rows and terminal_rows[0]["timeMs"] is not None:
        metrics["totalMs"] = terminal_rows[0]["timeMs"]

    diagnostics = {
        "eventCount": len(normalized),
        "timedEventCount": sum(row["timeMs"] is not None for row in normalized),
        "tokenEventCount": len(token_rows),
        "terminalEventCount": len(terminal_rows),
    }
    return metrics, normalized, diagnostics


def parse_json_lines(text: str) -> list | None:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            return None
    return rows if rows else None


def looks_like_event_row(row) -> bool:
    if not isinstance(row, dict):
        return False
    if any(key in row for key in SAMPLE_LIST_KEYS + ("executionTrace", "facts", "final", "results")):
        return False
    return any(key in row for key in ("event", "type", "data", "json", "payload", "ms", "tMs", "atMs"))


def artifact_candidate(base_dir: Path, value) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    lowered = raw.lower()
    if ".env" in lowered or "secret" in lowered or "token" in lowered or "credential" in lowered:
        return None
    allowed = (".events.jsonl", ".sse.raw", ".sse", ".txt", ".jsonl", ".json")
    if not lowered.endswith(allowed):
        return None
    candidate = Path(raw)
    candidates = [candidate] if candidate.is_absolute() else [base_dir / candidate, Path.cwd() / candidate]
    for option in candidates:
        try:
            resolved = option.resolve()
            if resolved.is_file() and resolved.stat().st_size <= MAX_ARTIFACT_BYTES:
                return resolved
        except OSError:
            continue
    return None


def event_rows_from_text(text: str):
    rows = parse_json_lines(text)
    if rows is not None and all(looks_like_event_row(row) for row in rows):
        return rows
    return parse_sse_text(text)


def add_event_metrics(sample: Sample, events, source: str) -> None:
    if not events:
        return
    metrics, normalized, diagnostics = event_metrics(events)
    for name in KPI_NAMES[:6]:
        offer_metric(sample, name, metrics.get(name), source)
    for event in normalized:
        for trace in iter_execution_traces(event.get("payload")):
            add_trace_metrics(sample, trace, source + ":executionTrace")
    sample.sources.setdefault("diagnostics", []).append(
        source + ":events={eventCount},timed={timedEventCount},tokens={tokenEventCount},terminal={terminalEventCount}".format(**diagnostics)
    )


def add_trace_metrics(sample: Sample, trace: dict, source: str) -> None:
    facts = trace.get("facts") if isinstance(trace.get("facts"), dict) else {}
    for name, fact_key in TRACE_FACT_KEYS.items():
        offer_metric(sample, name, facts.get(fact_key), source + ":facts." + fact_key)


def add_direct_metrics(sample: Sample, row: dict) -> None:
    containers = [row]
    for key in DIRECT_CONTAINER_KEYS:
        if isinstance(row.get(key), dict):
            containers.append(row[key])
    for container in containers:
        for name, value, source in metric_items_from_container(container):
            offer_metric(sample, name, value, source)


def read_linked_events(row: dict, base_dir: Path) -> list[tuple[str, list]]:
    artifacts = row.get("artifacts")
    if not isinstance(artifacts, dict):
        return []
    found = []
    for key in ("events", "raw"):
        path = artifact_candidate(base_dir, artifacts.get(key))
        if path is None:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        found.append(("artifact:" + path.name, event_rows_from_text(text)))
    return found


def make_sample(row, sample_id: str, structure: str | None, source_name: str, base_dir: Path) -> Sample:
    sample = Sample(sample_id, structure, empty_metrics())
    if isinstance(row, str):
        decoded_trace = decode_encoded_trace(row)
        if decoded_trace is not None:
            add_trace_metrics(sample, decoded_trace, "encoded-executionTrace")
        else:
            add_event_metrics(sample, parse_sse_text(row), source_name + ":sse")
        return sample
    if not isinstance(row, dict):
        sample.warnings.append("unsupported-row-type")
        return sample

    add_direct_metrics(sample, row)
    for trace in iter_execution_traces(row):
        add_trace_metrics(sample, trace, "executionTrace")

    for key in EVENT_LIST_KEYS:
        if isinstance(row.get(key), list):
            add_event_metrics(sample, row[key], key)
    for key in SSE_TEXT_KEYS:
        if isinstance(row.get(key), str):
            add_event_metrics(sample, parse_sse_text(row[key]), key)
    for source, events in read_linked_events(row, base_dir):
        add_event_metrics(sample, events, source)
    return sample


def row_id(row, fallback: str) -> str:
    if isinstance(row, dict):
        for key in ID_KEYS:
            value = row.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value)
    return fallback


def row_structure(row) -> str | None:
    if not isinstance(row, dict):
        return None
    for key in STRUCTURE_KEYS:
        found = normalize_structure(row.get(key))
        if found:
            return found
    return None


def extract_samples(payload, source_path: Path, forced_structure: str | None = None) -> list[Sample]:
    base_dir = source_path.resolve().parent
    samples: list[Sample] = []

    def add_row(row, index: int, inherited_structure: str | None, label: str):
        structure = forced_structure or inherited_structure or row_structure(row) or infer_structure_from_path(source_path)
        sample = make_sample(row, row_id(row, f"{label}-{index}"), structure, label, base_dir)
        samples.append(sample)

    def add_payload(obj, inherited_structure: str | None, label: str):
        if isinstance(obj, list):
            if obj and all(looks_like_event_row(row) for row in obj):
                add_row({"events": obj}, 1, inherited_structure, label)
            else:
                for index, row in enumerate(obj, 1):
                    add_payload(row, inherited_structure, f"{label}-{index}" if isinstance(row, (dict, list)) else label)
            return
        if not isinstance(obj, dict):
            add_row(obj, 1, inherited_structure, label)
            return

        current_structure = row_structure(obj) or inherited_structure
        structure_map = obj.get("structures") or obj.get("variants") or obj.get("groups")
        if isinstance(structure_map, dict):
            for key, child in structure_map.items():
                add_payload(child, normalize_structure(key) or current_structure, label + "-" + str(key))
            return
        direct_keys = set(obj.keys()) & set(STRUCTURES)
        if direct_keys and len(direct_keys) == len(obj.keys()):
            for key in sorted(direct_keys):
                add_payload(obj[key], key, label + "-" + key)
            return

        for key in SAMPLE_LIST_KEYS:
            if isinstance(obj.get(key), list):
                rows = obj[key]
                for index, row in enumerate(rows, 1):
                    if isinstance(row, dict):
                        merged = dict(row)
                        for carry in ("events", "artifacts"):
                            if carry not in merged and carry in obj:
                                merged[carry] = obj[carry]
                        add_row(merged, index, current_structure, label)
                    else:
                        add_row(row, index, current_structure, label)
                return

        add_row(obj, 1, current_structure, label)

    add_payload(payload, forced_structure, source_path.stem)
    return samples


def read_input_file(path: Path, forced_structure: str | None = None) -> list[Sample]:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        rows = parse_json_lines(text)
        if rows is not None:
            payload = rows
        else:
            payload = {"events": parse_sse_text(text)}
    return extract_samples(payload, path, forced_structure)


def load_inputs(specs: list[tuple[str | None, Path]]) -> tuple[dict[str, list[Sample]], list[str]]:
    groups = {name: [] for name in STRUCTURES}
    warnings = []
    for forced, path in specs:
        if not path.is_file():
            raise ValueError(f"input file not found: {path}")
        samples = read_input_file(path, forced)
        for sample in samples:
            if sample.structure not in STRUCTURES:
                warnings.append(f"{path}:sample {sample.id} has no A/B/C structure and was skipped")
                continue
            groups[sample.structure].append(sample)
            warnings.extend(f"{path}:{sample.id}:{warning}" for warning in sample.warnings)
    return groups, warnings


def unique_index(samples: list[Sample], label: str, warnings: list[str]) -> dict[str, Sample]:
    indexed = {}
    for sample in samples:
        if sample.id in indexed:
            warnings.append(f"duplicate sample id {sample.id!r} in structure {label}; first occurrence used for pairing")
            continue
        indexed[sample.id] = sample
    return indexed


def compare_pair(left_name: str, left_samples: list[Sample], right_name: str,
                 right_samples: list[Sample], warnings: list[str]) -> dict:
    left = unique_index(left_samples, left_name, warnings)
    right = unique_index(right_samples, right_name, warnings)
    common = sorted(set(left) & set(right))
    kpis = {}
    for name in KPI_NAMES:
        triples = [(left[key].metrics.get(name), right[key].metrics.get(name))
                   for key in common]
        pairs = [(a, b) for a, b in triples if a is not None and b is not None]
        deltas = [b - a for a, b in pairs]
        summary = summarize_values(deltas, len(common))
        summary["leftMean"] = mean(a for a, _ in pairs) if pairs else NOT_OBSERVED
        summary["rightMean"] = mean(b for _, b in pairs) if pairs else NOT_OBSERVED
        kpis[name] = summary
    return {
        "deltaDefinition": f"{right_name} - {left_name}; only same-ID samples observed on both sides",
        "pairableSampleCount": len(common),
        "kpis": kpis,
    }


def summarize_group(samples: list[Sample]) -> dict:
    return {
        "sampleCount": len(samples),
        "kpis": {
            name: summarize_values([sample.metrics[name] for sample in samples if sample.metrics.get(name) is not None], len(samples))
            for name in KPI_NAMES
        },
        "samples": [
            {
                "id": sample.id,
                "metrics": sample.public_metrics(),
                "missingKpis": sample.missing_kpis(),
                "sources": sample.sources,
            }
            for sample in samples
        ],
    }


def build_report(groups: dict[str, list[Sample]], warnings: list[str]) -> dict:
    compare_warnings = []
    report = {
        "schema": SCHEMA,
        "kpiCount": len(KPI_NAMES),
        "kpiNames": list(KPI_NAMES),
        "percentileMethod": "nearest-rank ceil(p*n) over finite non-negative observed values",
        "notObserved": NOT_OBSERVED,
        "structures": {name: summarize_group(groups.get(name, [])) for name in STRUCTURES},
        "comparisons": {},
        "warnings": warnings + compare_warnings,
    }
    for left, right in (("A", "B"), ("A", "C"), ("B", "C")):
        report["comparisons"][f"{left}_vs_{right}"] = compare_pair(
            left, groups.get(left, []), right, groups.get(right, []), compare_warnings)
    report["warnings"] = warnings + compare_warnings
    return report


def parse_run_spec(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("--run must use STRUCTURE=PATH")
    structure, raw_path = value.split("=", 1)
    normalized = normalize_structure(structure)
    if normalized not in STRUCTURES:
        raise argparse.ArgumentTypeError("structure must be A, B, or C")
    return normalized, Path(raw_path)


def collect_cli_inputs(args) -> list[tuple[str | None, Path]]:
    specs: list[tuple[str | None, Path]] = []
    for structure, path in (args.run or []):
        specs.append((structure, path))
    for structure, path in (("A", args.a), ("B", args.b), ("C", args.c)):
        if path is not None:
            specs.append((structure, path))
    for path in args.paths:
        specs.append((None, path))
    return specs


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", type=parse_run_spec,
                        help="structure-labelled input, for example A=baseline_A.json; repeatable")
    parser.add_argument("--a", type=Path, help="structure A input file")
    parser.add_argument("--b", type=Path, help="structure B input file")
    parser.add_argument("--c", type=Path, help="structure C input file")
    parser.add_argument("--output", type=Path, help="write full JSON report here instead of stdout")
    parser.add_argument("paths", nargs="*", type=Path,
                        help="unlabelled input(s); structure is taken from content or filenames such as baseline_A.json")
    args = parser.parse_args(argv)

    specs = collect_cli_inputs(args)
    if not specs:
        parser.exit(2, "input error: provide at least one --run, --a/--b/--c, or positional input\n")
    try:
        groups, warnings = load_inputs(specs)
        if not any(groups.values()):
            raise ValueError("no samples assigned to structures A, B, or C")
        report = build_report(groups, warnings)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        parser.exit(2, f"input error: {exc}\n")

    output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding="utf-8", newline="\n")
        except OSError as exc:
            parser.exit(2, f"output error: {exc}\n")
        print(json.dumps({
            "schema": SCHEMA,
            "output": str(args.output),
            "sampleCounts": {name: len(groups.get(name, [])) for name in STRUCTURES},
        }, ensure_ascii=False))
    else:
        print(output, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
