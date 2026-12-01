"""Summarize the G2 CLI backend failover log (var/g2-agent/failover.ndjson).

Example: python -B scripts/g2_cli_health_report.py [--log PATH] [--json]
Reads the allowlisted decision records emitted by G2FailoverLog
(main/java/com/example/lms/g2/agent/cli/G2FailoverLog.java:77-93) and prints a
per-backend markdown table: probe/attempt/ok/fail/timeout/skip/circuit-open
counts, failure-kind mix and p50/p95 backend latency. Exit: 0 ok, 1 no usable
events, 2 invalid input. No network, provider calls, or credential access.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

EVENTS = ("PROBE", "ATTEMPT", "OK", "SKIP_OPEN", "FAIL", "BREAKER_OPEN", "HALF_OPEN", "FALLBACK")
BACKENDS = ("codex", "agy", "devin", "api", "manager", "other")
TERMINAL = {"OK", "FAIL", "FALLBACK"}  # ends one backend's work inside a turn
TURN_END = {"OK", "FALLBACK"}  # manager returns to the caller after these
DEFAULT_LOG = Path("var/g2-agent/failover.ndjson")


def parse_events(path: Path) -> tuple[list[dict[str, Any]], int]:
    """Parse ndjson lines; malformed lines are counted and skipped."""
    events: list[dict[str, Any]] = []
    malformed = 0
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                continue
            if not isinstance(rec, dict) or not isinstance(rec.get("backend"), str) \
                    or not isinstance(rec.get("event"), str):
                malformed += 1
                continue
            events.append(rec)
    return events, malformed


def split_turns(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group events into manager turns per session.

    elapsedMs is per-turn (Deadline.elapsed, G2ConversationManager.java:232), so a
    drop versus the previous event marks a new turn; an OK/FALLBACK event ends one.
    Sessions are split first because interleaved sessions share the file.
    """
    by_session: dict[str, list[dict[str, Any]]] = {}
    for rec in events:
        by_session.setdefault(str(rec.get("sessionHash")), []).append(rec)
    turns: list[list[dict[str, Any]]] = []
    for session_events in by_session.values():
        current: list[dict[str, Any]] = []
        for rec in session_events:
            if current:
                prev = current[-1]
                prev_elapsed = prev.get("elapsedMs") or 0
                elapsed = rec.get("elapsedMs") or 0
                if prev.get("event") in TURN_END or elapsed < prev_elapsed:
                    turns.append(current)
                    current = []
            current.append(rec)
        if current:
            turns.append(current)
    turns.sort(key=lambda t: str(t[0].get("ts")))
    return turns


def percentile(values: list[int], q: float) -> int | None:
    """Nearest-rank percentile; None when the sample is empty."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(q / 100.0 * len(ordered)))
    return ordered[rank - 1]


def _new_backend() -> dict[str, Any]:
    return {
        "events": {name: 0 for name in EVENTS},
        "fail_kinds": {},
        "turns": 0,
        "ok_ms": [],
        "fail_ms": [],
        "fallback_ms": [],
        "timeout_ms": [],
    }


def analyze(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-backend counts and latency samples from parsed events."""
    turns = split_turns(events)
    stats = {name: _new_backend() for name in BACKENDS}
    for turn in turns:
        start_elapsed: dict[str, int] = {}
        seen_in_turn: set[str] = set()
        for rec in turn:
            backend = rec.get("backend")
            if backend not in stats:
                backend = "other"
            st = stats[backend]
            event = rec.get("event")
            elapsed = rec.get("elapsedMs") or 0
            seen_in_turn.add(backend)
            if event in st["events"]:
                st["events"][event] += 1
            else:
                st["events"]["FAIL"] += 1
            if event == "FAIL":
                kind = rec.get("kind") or "OTHER"
                st["fail_kinds"][kind] = st["fail_kinds"].get(kind, 0) + 1
            if event in ("PROBE", "ATTEMPT") and backend not in start_elapsed:
                start_elapsed[backend] = elapsed
            if event in TERMINAL and backend in start_elapsed:
                latency = elapsed - start_elapsed[backend]
                if latency >= 0:
                    if event == "OK":
                        st["ok_ms"].append(latency)
                    elif event == "FAIL":
                        st["fail_ms"].append(latency)
                        if rec.get("kind") == "TIMEOUT":
                            st["timeout_ms"].append(latency)
                    else:
                        st["fallback_ms"].append(latency)
        for backend in seen_in_turn:
            stats[backend]["turns"] += 1
    return {
        "events_total": len(events),
        "sessions": len({str(rec.get("sessionHash")) for rec in events}),
        "turns": len(turns),
        "ts_first": str(events[0].get("ts")) if events else None,
        "ts_last": str(events[-1].get("ts")) if events else None,
        "backends": stats,
    }


def render_markdown(report: dict[str, Any], source: Path, malformed: int) -> str:
    """Render the aggregate as an ASCII-safe markdown table."""
    lines = [
        "# G2 CLI backend health - failover.ndjson",
        "",
        f"- source: `{source}` ({report['events_total']} events, "
        f"{malformed} malformed skipped, {report['sessions']} session(s), "
        f"{report['turns']} turn(s))",
        f"- range: {report['ts_first']} -> {report['ts_last']}",
        "- latency = elapsedMs(terminal) - elapsedMs(first PROBE|ATTEMPT of the "
        "backend in the same turn); BREAKER_OPEN/SKIP_OPEN carry no latency",
        "",
        "| backend | turns | probe | attempt | ok | fail | timeout | skip_open "
        "| breaker_open | half_open | fallback | p50_ok_ms | p95_ok_ms "
        "| p50_fail_ms | p95_fail_ms | top_fail_kinds |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in BACKENDS:
        st = report["backends"][name]
        if st["turns"] == 0 and not any(st["events"].values()):
            continue
        kinds = sorted(st["fail_kinds"].items(), key=lambda kv: -kv[1])
        top = ", ".join(f"{kind}x{count}" for kind, count in kinds[:3]) or "-"
        ev = st["events"]
        lines.append(
            f"| {name} | {st['turns']} | {ev['PROBE']} | {ev['ATTEMPT']} | {ev['OK']} "
            f"| {ev['FAIL']} | {st['fail_kinds'].get('TIMEOUT', 0)} | {ev['SKIP_OPEN']} "
            f"| {ev['BREAKER_OPEN']} | {ev['HALF_OPEN']} | {ev['FALLBACK']} "
            f"| {_fmt(percentile(st['ok_ms'], 50))} | {_fmt(percentile(st['ok_ms'], 95))} "
            f"| {_fmt(percentile(st['fail_ms'], 50))} | {_fmt(percentile(st['fail_ms'], 95))} "
            f"| {top} |"
        )
    lines.append("")
    return "\n".join(lines)


def _fmt(value: int | None) -> str:
    return "-" if value is None else str(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="G2 CLI backend failover health report")
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG, help="ndjson path")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    args = parser.parse_args(argv)
    if not args.log.is_file():
        print(f"g2_cli_health_report: log not found: {args.log}", file=sys.stderr)
        return 2
    try:
        events, malformed = parse_events(args.log)
    except OSError as exc:
        print(f"g2_cli_health_report: unreadable log: {exc}", file=sys.stderr)
        return 2
    if not events:
        print(f"g2_cli_health_report: no usable events in {args.log}", file=sys.stderr)
        return 1
    report = analyze(events)
    if args.json:
        report["malformed"] = malformed
        print(json.dumps(report, ensure_ascii=False, default=list))
    else:
        print(render_markdown(report, args.log, malformed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
