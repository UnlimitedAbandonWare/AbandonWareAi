#!/usr/bin/env python3
"""chat_trace_ndjson_analyzer.py -- offline redacted NDJSON trace analyzer.

Reads operational JSON-lines traces such as
var/chat-vibe-refresh/logs/launch.ndjson (schema awx.chat-refresh-trace.v1)
or synthetic execution fixtures with build/apply rows.  The report aggregates
per-phase duration percentiles (notably build/apply p50/p95), classifies
failures, and names the strongest offline-automation bottleneck candidates.

The tool is read-only: it opens only the selected input file, never probes the
network, never reads secret files, redacts token-like strings, and omits values
under query/prompt/content-like keys.  Exit codes: 0 = rows analyzed,
3 = missing/unreadable/empty input (no_data), 1 = tool usage error.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

try:  # imported as scripts.chat_trace_ndjson_analyzer
    from scripts.log_redact import redact_text as _log_redact_text
except ImportError:  # run as python -B scripts/chat_trace_ndjson_analyzer.py
    from log_redact import redact_text as _log_redact_text

SCHEMA = "awx.chat-trace-ndjson-analysis.v1"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "var" / "chat-vibe-refresh" / "logs" / "launch.ndjson"

DURATION_KEYS = (
    "durationMs", "duration_ms", "durationMillis", "elapsedMs", "elapsed_ms",
    "latencyMs", "latency_ms",
)
PHASE_KEYS = ("phase", "stage", "step", "operation", "op", "action", "event", "name")
ERROR_KEYS = ("errorMessage", "error_message", "error", "failureReason", "failure_reason")
EXIT_KEYS = ("exitCode", "exit_code", "exit", "returnCode", "returncode")
STATUS_KEYS = ("outcome", "status")
TRACE_KEYS = ("traceId", "trace_id", "run_id", "runId", "id")
BUILD_KEYS = ("buildId", "build_id")

SECRET_KEY_PARTS = (
    "apikey", "accesskey", "secret", "password", "passwd", "credential",
    "authorization", "cookie", "bearer", "privatekey", "clientsecret",
    "refreshtoken", "accesstoken", "sessionkey",
)
CONTENT_KEYS = {
    "query", "userquery", "rawquery", "prompt", "userprompt", "question",
    "userquestion", "messages", "messagecontent", "content", "inputtext",
    "questiontext", "userdata", "usertext",
}


def percentile(values: Iterable[float], p: float) -> float | None:
    ordered = sorted(float(v) for v in values)
    if not ordered:
        return None
    pos = (len(ordered) - 1) * p
    lo, hi = math.floor(pos), math.ceil(pos)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def round3(value: float | None) -> float | None:
    return None if value is None else round(float(value), 3)


def as_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        out = float(value)
    elif isinstance(value, str):
        try:
            out = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def key_norm(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def secret_key(key: Any) -> bool:
    norm = key_norm(key)
    return any(part in norm for part in SECRET_KEY_PARTS) or norm.endswith("token")


def content_key(key: Any) -> bool:
    return key_norm(key) in CONTENT_KEYS


def merge_counts(target: dict[str, int], source: dict[str, int]) -> dict[str, int]:
    for key, value in source.items():
        if key == "total":
            continue
        target[key] = target.get(key, 0) + int(value)
    target["total"] = sum(v for k, v in target.items() if k != "total")
    return target


def redact_value(value: Any, counts: dict[str, int], key: Any = None) -> Any:
    if key is not None and secret_key(key):
        counts["secretKeysMasked"] = counts.get("secretKeysMasked", 0) + 1
        counts["total"] = counts.get("total", 0) + 1
        return "[REDACTED]"
    if key is not None and content_key(key):
        counts["userContentKeysMasked"] = counts.get("userContentKeysMasked", 0) + 1
        counts["total"] = counts.get("total", 0) + 1
        return "[OMITTED]"
    if isinstance(value, str):
        out, redactions = _log_redact_text(value)
        merge_counts(counts, redactions)
        if len(out) > 1000:
            counts["oversizeStringsTruncated"] = counts.get("oversizeStringsTruncated", 0) + 1
            counts["total"] = counts.get("total", 0) + 1
            out = out[:997] + "..."
        return out
    if isinstance(value, dict):
        return {str(k): redact_value(v, counts, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_value(v, counts) for v in value]
    return value


def redact_record(row: dict[str, Any], counts: dict[str, int]) -> dict[str, Any]:
    redacted = redact_value(row, counts)
    return redacted if isinstance(redacted, dict) else {}


def read_ndjson(path: str | Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    p = Path(path)
    stats: dict[str, Any] = {
        "exists": p.is_file(), "bytes": 0, "lines": 0, "blankLines": 0,
        "records": 0, "parseErrors": 0, "nonObjectRows": 0, "readErrors": [],
        "redactions": {"total": 0},
    }
    rows: list[dict[str, Any]] = []
    if not stats["exists"]:
        return rows, stats
    try:
        stats["bytes"] = p.stat().st_size
        with p.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                stats["lines"] += 1
                text = line.strip()
                if not text:
                    stats["blankLines"] += 1
                    continue
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError:
                    stats["parseErrors"] += 1
                    continue
                if not isinstance(obj, dict):
                    stats["nonObjectRows"] += 1
                    continue
                rows.append(redact_record(obj, stats["redactions"]))
        stats["records"] = len(rows)
    except OSError as exc:
        stats["readErrors"].append(type(exc).__name__)
    return rows, stats


def first_string(row: dict[str, Any], keys: Iterable[str]) -> str | None:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def first_number(row: dict[str, Any], keys: Iterable[str]) -> float | None:
    for key in keys:
        value = as_float(row.get(key))
        if value is not None:
            return value
    return None


def duration_ms(row: dict[str, Any]) -> float | None:
    value = first_number(row, DURATION_KEYS)
    return value if value is not None and value >= 0 else None


def canonical_phase_text(norm: str) -> str | None:
    if any(word in norm for word in ("build", "compile", "gradle", "javac")):
        return "build"
    if any(word in norm for word in ("apply", "deploy", "install", "swap")):
        return "apply"
    if any(word in norm for word in ("launch", "spawn", "start")):
        return "launch"
    if any(word in norm for word in ("verify", "health", "smoke")):
        return "verify"
    if "test" in norm:
        return "test"
    return None


def normalize_phase(row: dict[str, Any]) -> str:
    values = []
    for key in PHASE_KEYS:
        raw = row.get(key)
        if isinstance(raw, str) and raw.strip():
            norm = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
            if norm:
                values.append((key, norm))
    if not values:
        return "unknown"
    for key, norm in values:
        if key == "phase":
            canonical = canonical_phase_text(norm)
            if canonical:
                return canonical
    for _key, norm in values:
        canonical = canonical_phase_text(norm)
        if canonical:
            return canonical
    return values[0][1][:40]


def classify_error_text(text: str) -> str:
    low = text.lower()
    if re.search(r"timeout|timed out|deadline|exceeded .*time|time .*exceeded", low):
        return "timeout"
    if re.search(r"\b429\b|rate.?limit|quota", low):
        return "rate-limit"
    if re.search(r"\b(?:401|403|unauthorized|forbidden|auth|authentication|authorization)(?:\s+failed)?\b", low):
        return "auth"
    if re.search(r"network|connect(?:ion)? (?:refused|reset|failed)|socket|dns|unreachable", low):
        return "network"
    if re.search(r"oserror|ioerror|errno|no such file|file not found|permission denied|access denied", low):
        return "os-io"
    if re.search(r"gradle|compile|compilation|build failed|javac", low):
        return "build-failure"
    return "error-message"


def classify_failure(row: dict[str, Any]) -> str | None:
    error = first_string(row, ERROR_KEYS)
    if error:
        return classify_error_text(error)
    for key in STATUS_KEYS:
        value = row.get(key)
        if not isinstance(value, str):
            continue
        low = value.strip().lower()
        if not low or low in ("ok", "success", "successful", "pass", "passed", "done"):
            continue
        if any(word in low for word in ("fail", "error", "timeout", "cancel", "blocked", "denied")):
            classified = classify_error_text(low)
            return classified if classified != "error-message" else "reported-failure"
    if row.get("spawned") is False:
        return "spawn-failed"
    exit_code = first_number(row, EXIT_KEYS)
    if exit_code is not None and int(exit_code) != 0:
        return "exit-nonzero"
    return None


def empty_phase_summary() -> dict[str, Any]:
    return {
        "count": 0, "durationCount": 0, "failures": 0,
        "p50Ms": None, "p95Ms": None, "meanMs": None, "minMs": None, "maxMs": None,
    }


def summarize_phase(rows: list[dict[str, Any]]) -> dict[str, Any]:
    durations = [duration_ms(row) for row in rows]
    durations = [value for value in durations if value is not None]
    out = empty_phase_summary()
    out["count"] = len(rows)
    out["durationCount"] = len(durations)
    out["failures"] = sum(1 for row in rows if classify_failure(row))
    if durations:
        out.update({
            "p50Ms": round3(percentile(durations, 0.50)),
            "p95Ms": round3(percentile(durations, 0.95)),
            "meanMs": round3(sum(durations) / len(durations)),
            "minMs": round3(min(durations)),
            "maxMs": round3(max(durations)),
        })
    return out


def first_value(row: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return value
    return None


def compact_error(row: dict[str, Any]) -> str | None:
    error = first_string(row, ERROR_KEYS)
    if error is None:
        return None
    return re.sub(r"\s+", " ", error)[:180]


def automation_hint(phase: str) -> str:
    if phase == "build":
        return ("offline automation: group build rows by buildId/target, compare focused test "
                "selectors and Gradle output freshness before changing source or cache policy")
    if phase == "apply":
        return ("offline automation: split apply timing into stop/start/health-verify subspans "
                "and compare exitCode/result rows by target before changing restart logic")
    if phase == "launch":
        return ("offline automation: correlate spawned=false and OSError rows with script/path "
                "shape; do not retry auth-like failures")
    return ("offline automation: aggregate this phase by traceId/buildId/target and add explicit "
            "subphase duration fields where the p95 remains dominant")


def safe_path(path: str | Path) -> str:
    p = Path(path)
    try:
        text = p.resolve().relative_to(ROOT.resolve()).as_posix()
    except (OSError, ValueError):
        text = str(path)
    redacted, _counts = _log_redact_text(text)
    return redacted


def failure_record(row: dict[str, Any], classification: str) -> dict[str, Any]:
    return {
        "at": first_value(row, ("at", "ts", "timestamp", "time")),
        "phase": normalize_phase(row),
        "classification": classification,
        "durationMs": round3(duration_ms(row)),
        "traceId": first_value(row, TRACE_KEYS),
        "buildId": first_value(row, BUILD_KEYS),
        "target": row.get("target"),
        "exitCode": first_number(row, EXIT_KEYS),
        "error": compact_error(row),
    }


def analyze_records(
    records: Iterable[dict[str, Any]],
    *,
    source: str | None = None,
    input_stats: dict[str, Any] | None = None,
    max_failures: int = 20,
    top: int = 3,
) -> dict[str, Any]:
    redactions: dict[str, int] = {"total": 0}
    rows: list[dict[str, Any]] = []
    non_objects = 0
    for record in records or []:
        if not isinstance(record, dict):
            non_objects += 1
            continue
        rows.append(redact_record(record, redactions))

    stats = dict(input_stats or {})
    base_redactions = dict(stats.get("redactions") or {"total": 0})
    merge_counts(base_redactions, redactions)
    stats["redactions"] = base_redactions
    stats.setdefault("exists", True)
    stats.setdefault("lines", len(rows))
    stats["records"] = len(rows)
    stats["nonObjectRows"] = int(stats.get("nonObjectRows", 0)) + non_objects

    phases: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        phases.setdefault(normalize_phase(row), []).append(row)
    phase_summary = {phase: summarize_phase(items) for phase, items in sorted(phases.items())}

    failures: list[tuple[dict[str, Any], str]] = []
    failure_classes: dict[str, int] = {}
    for row in rows:
        classification = classify_failure(row)
        if not classification:
            continue
        failures.append((row, classification))
        failure_classes[classification] = failure_classes.get(classification, 0) + 1

    build_summary = dict(phase_summary.get("build", empty_phase_summary()))
    apply_summary = dict(phase_summary.get("apply", empty_phase_summary()))

    bottlenecks: list[dict[str, Any]] = []
    ranked = [
        (phase, summary) for phase, summary in phase_summary.items()
        if summary["durationCount"] and summary["p95Ms"] is not None
    ]
    ranked.sort(key=lambda item: (float(item[1]["p95Ms"]), float(item[1]["meanMs"] or 0)), reverse=True)
    if ranked:
        total_p95 = sum(float(summary["p95Ms"]) for _phase, summary in ranked)
        phase, summary = ranked[0]
        bottlenecks.append({
            "kind": "phase-p95",
            "phase": phase,
            "p95Ms": summary["p95Ms"],
            "durationCount": summary["durationCount"],
            "shareOfPhaseP95": round(float(summary["p95Ms"]) / total_p95, 4) if total_p95 else None,
            "evidence": "highest p95 duration among observed phases",
            "automationHint": automation_hint(phase),
        })

    slow_rows = sorted(
        (row for row in rows if duration_ms(row) is not None),
        key=lambda row: float(duration_ms(row) or 0), reverse=True,
    )[:max(0, top)]
    for row in slow_rows:
        bottlenecks.append({
            "kind": "slowest-record",
            "phase": normalize_phase(row),
            "durationMs": round3(duration_ms(row)),
            "traceId": first_value(row, TRACE_KEYS),
            "buildId": first_value(row, BUILD_KEYS),
            "target": row.get("target"),
            "at": first_value(row, ("at", "ts", "timestamp", "time")),
            "automationHint": "offline automation: use this redacted trace identity only as a grouping key; inspect same-phase sibling rows, not user content",
        })

    if failure_classes:
        top_class, top_count = sorted(failure_classes.items(), key=lambda item: (-item[1], item[0]))[0]
        bottlenecks.append({
            "kind": "failure-class",
            "classification": top_class,
            "count": top_count,
            "shareOfFailures": round(top_count / len(failures), 4),
            "automationHint": "offline automation: classify before retrying; auth/rate-limit classes require policy or credential ownership outside this analyzer",
        })

    hints: list[str] = []
    for item in bottlenecks:
        hint = item.get("automationHint")
        if isinstance(hint, str) and hint not in hints:
            hints.append(hint)
    if not rows:
        hints.append("offline automation: no rows were available; pass --input or run the emitting workflow first")
    elif not any(summary["durationCount"] for summary in phase_summary.values()):
        hints.append("offline automation: rows lack numeric durationMs/duration_ms fields; add durations before percentile tuning")

    return {
        "schemaVersion": SCHEMA,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "status": "ok" if rows else "no_data",
        "input": {
            "path": source,
            "exists": bool(stats.get("exists")),
            "bytes": int(stats.get("bytes", 0) or 0),
            "lines": int(stats.get("lines", 0) or 0),
            "blankLines": int(stats.get("blankLines", 0) or 0),
            "records": len(rows),
            "parseErrors": int(stats.get("parseErrors", 0) or 0),
            "nonObjectRows": int(stats.get("nonObjectRows", 0) or 0),
            "readErrors": list(stats.get("readErrors", []) or []),
            "redactions": stats["redactions"],
        },
        "buildApply": {"build": build_summary, "apply": apply_summary},
        "phases": phase_summary,
        "failureCount": len(failures),
        "failureClasses": failure_classes,
        "failures": [failure_record(row, cls) for row, cls in failures[:max(0, max_failures)]],
        "bottlenecks": bottlenecks,
        "automationHints": hints,
    }


def analyze_file(path: str | Path, *, max_failures: int = 20, top: int = 3) -> dict[str, Any]:
    rows, stats = read_ndjson(path)
    return analyze_records(
        rows,
        source=safe_path(path),
        input_stats=stats,
        max_failures=max_failures,
        top=top,
    )


def render_text(report: dict[str, Any]) -> str:
    lines = [
        f"chat-trace-ndjson-analysis schema={report['schemaVersion']} status={report['status']}",
        "input: {} exists={} records={} parseErrors={} redactions={}".format(
            report["input"].get("path"), report["input"].get("exists"),
            report["input"].get("records"), report["input"].get("parseErrors"),
            report["input"].get("redactions", {}).get("total", 0)),
    ]
    for phase in ("build", "apply"):
        summary = report["buildApply"][phase]
        lines.append(
            f"{phase}: count={summary['count']} durationCount={summary['durationCount']} "
            f"p50Ms={summary['p50Ms']} p95Ms={summary['p95Ms']} meanMs={summary['meanMs']} failures={summary['failures']}"
        )
    if report["failureClasses"]:
        classes = ",".join(f"{key}={value}" for key, value in sorted(report["failureClasses"].items()))
        lines.append(f"failureClasses: {classes}")
    else:
        lines.append("failureClasses: none")
    if report["bottlenecks"]:
        first = report["bottlenecks"][0]
        if first.get("kind") == "phase-p95":
            lines.append(f"bottleneck: phase={first['phase']} p95Ms={first['p95Ms']} shareOfPhaseP95={first['shareOfPhaseP95']}")
        else:
            lines.append(f"bottleneck: {first.get('kind')}")
    else:
        lines.append("bottleneck: none (no duration rows)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="chat_trace_ndjson_analyzer")
    parser.add_argument("path", nargs="?", help="NDJSON input path (defaults to launch.ndjson)")
    parser.add_argument("--input", dest="input_path", help="NDJSON input path; overrides positional path")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--max-failures", type=int, default=20)
    parser.add_argument("--top", type=int, default=3)
    args = parser.parse_args(argv)

    path = args.input_path or args.path or DEFAULT_INPUT
    report = analyze_file(path, max_failures=args.max_failures, top=args.top)
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(render_text(report))
    return 0 if report["status"] == "ok" else 3


if __name__ == "__main__":
    raise SystemExit(main())
