"""Allowlisted JSON/JSONL/SSE metadata -> in-memory DuckDB SQL. No raw text."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

COLUMNS = {"request_id": "VARCHAR", "stage": "VARCHAR", "elapsed_ms": "DOUBLE",
           "provider": "VARCHAR", "status": "INTEGER", "reason_code": "VARCHAR",
           "evidence_count": "INTEGER", "session_id": "VARCHAR", "path": "VARCHAR"}


def label(value):
    value = str(value or "")
    return value if re.fullmatch(r"[\w.:-]{1,120}", value) else None


def number(value):
    return float(value) if type(value) in (int, float) and 0 <= value <= 1e12 else None


def project(row):
    def pick(*names):
        return next((row[n] for n in names if row.get(n) is not None), None)
    return {"request_id": label(pick("requestId", "traceId", "request_id", "correlationId")),
            "stage": label(pick("stage", "phase", "event", "kind", "name")),
            "elapsed_ms": number(pick("elapsedMs", "durationMs", "elapsed_ms", "latencyMs")),
            "provider": label(pick("provider", "providerId")),
            "status": number(pick("status", "httpStatus", "statusCode")),
            "reason_code": label(pick("reasonCode", "disabledReason", "reason_code", "failureClass")),
            "evidence_count": number(pick("evidenceCount", "resultCount", "evidence_count")),
            "session_id": label(pick("sessionId", "session_id")), "path": None}


def validate_input(path):
    parts = [p.casefold() for p in path.resolve().parts]
    if any(p in (".secrets", ".auth", "cookies") or p.startswith(".env") for p in parts):
        raise ValueError("sensitive-input-refused")
    if re.search(r"(?i)(auth|cookie|token|secret|credential|storage.?state|^state\.)", path.name):
        raise ValueError("sensitive-input-refused")
    if path.suffix.lower() not in (".json", ".jsonl", ".ndjson", ".sse"):
        raise ValueError("unsupported-input")


def validate_sql(sql):
    # Only the normalized events table is accessible; external access is also disabled.
    if not re.match(r"(?is)^\s*select\b", sql) or re.search(r";|--|/\*|\*/|['\"`]|\\", sql):
        raise ValueError("only-bounded-select-allowed")
    if re.search(r"(?i)\b(read_\w+|glob|http\w*|attach|copy|install|load|pragma|create|delete|update|insert|call)\b", sql):
        raise ValueError("external-or-mutating-sql-refused")
    if len(sql) > 4000:
        raise ValueError("sql-too-large")


def records(value, inherited=None):
    if not isinstance(value, dict):
        return
    inherited = inherited or {}
    merged = {**inherited, **value}
    streams = value.get("streamMetadata")
    if not merged.get("requestId") and isinstance(streams, list) and streams:
        merged["requestId"] = streams[0].get("requestId")
    if "firstBodyMs" in value:
        merged.setdefault("stage", "ui-total")
        yield project({**merged, "stage": "ui-first-body", "elapsedMs": value["firstBodyMs"]})
    current = project(merged)
    if any(v is not None for v in current.values()):
        yield current
    parent = {k: value.get(k, inherited.get(k)) for k in ("requestId", "traceId", "sessionId", "provider")}
    for key in ("events", "stages", "steps", "trace", "diagnostics", "latency", "timings", "cases", "streamMetadata", "phaseIntervals"):
        child = value.get(key)
        for entry in child if isinstance(child, list) else [child]:
            if isinstance(entry, dict):
                yield from records(entry, parent)


def read_rows(path):
    validate_input(path)
    if path.stat().st_size > 50 * 1024 * 1024:
        raise ValueError("input-over-50MiB")
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".json":
        value = json.loads(text)
        values = value if isinstance(value, list) else [value]
    else:
        values = []
        for line in text.splitlines():
            line = line.removeprefix("data:").strip()
            if line.startswith("{"):
                try:
                    values.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    for value in values:
        yield from records(value)


def query(paths, sql):
    import duckdb
    validate_sql(sql)
    with duckdb.connect(":memory:", config={"enable_external_access": "false"}) as db:
        db.execute("CREATE TABLE events (" + ",".join(f"{k} {v}" for k, v in COLUMNS.items()) + ")")
        rows = [tuple(row[k] for k in COLUMNS) for p in paths for row in read_rows(p)]
        if rows:
            db.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)", rows)
        result = db.execute(sql)
        return {"status": "OBSERVED" if rows else "NO_DATA", "inputRows": len(rows),
                "columns": [d[0] for d in result.description], "rows": result.fetchmany(200)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--query", default="stage-latency")
    ap.add_argument("--sql")
    args = ap.parse_args()
    saved = json.loads(Path(__file__).with_name("queries.json").read_text(encoding="utf-8"))
    print(json.dumps(query(args.inputs, args.sql or saved[args.query]), ensure_ascii=False))


if __name__ == "__main__":
    main()
