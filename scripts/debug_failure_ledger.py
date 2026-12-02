#!/usr/bin/env python3
"""Build a local, privacy-preserving ledger of Java debug failures.

Usage: python -B scripts/debug_failure_ledger.py --since-hours 72
Writes LEDGER.jsonl, TOP.md and SCAN.json; stdout is a count-only JSON card.
Exit 0 means collection completed, 1 means incomplete coverage, 2 invalid input.
No servers, providers, process cleanup, database or session files are modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import agent_failure_mode_advise as mode_advisor


SCHEMA = "awx.debug-failure-ledger.v1"
RUN_FILES = frozenset({"events.jsonl", "stdout.jsonl", "output.jsonl", "codex.jsonl",
                       "transcript.jsonl", "stdout.txt", "stderr.txt", "stdout.log",
                       "stderr.log", "conversation.export", "result.json", "result.md",
                       "last_message.md"})
BLOCKED_PARTS = frozenset({".secrets", ".git", "node_modules", "__pycache__"})
MESSAGE_HEADER = re.compile(r"^=== MESSAGE \d+ - ([\w-]+) ===\s*$")


@dataclass(frozen=True)
class Rule:
    """Keep all exported summaries and hypotheses independent of raw text."""

    category: str
    pattern: str
    summary: str
    hypothesis: str
    proposal: str


RULES = (
    Rule("compile_failure", r"Compilation failed[;:]|COMPILATION FAILED|Execution failed for task ['\"][^'\"]*compile(?:Test)?(?:Java|Kotlin)|error: (?:cannot find symbol|package .+ does not exist|incompatible types)",
         "Java/Gradle compilation failure", "Source, classpath or generated inputs may disagree.",
         "Keep the first compiler diagnostic and exact task/output directory in the existing build receipt."),
    Rule("port_in_use", r"(?:java\.net\.)?BindException|Address already in use|Web server failed to start\. Port \d+ was already in use|port[ -]in[ -]use|EADDRINUSE",
         "Server port bind failed", "Another listener or a parallel start may own the requested port.",
         "SOL-B: reuse leased test ports and identify the listener before any owned-process action."),
    Rule("stale_artifact", r"stale[ _-]+(?:jar|class|classes|artifact)|(?:source|build|runtime)[^\n]{0,70}hash mismatch|NoSuchMethodError|UnsupportedClassVersionError",
         "Stale or incompatible JVM artifact signal", "Compiled or served bytecode may differ from the expected source or Java version.",
         "SOL-B: bind source, built jar/class and running process receipts before accepting runtime proof."),
    Rule("gradle_lock_daemon", r"Timeout waiting to lock|Could not (?:acquire|lock)[^\n]{0,80}(?:lock|cache)|Gradle[^\n]{0,50}daemon[^\n]{0,60}(?:disappeared|crash|busy|stopped unexpectedly)|DaemonDisappearedException|Cannot lock[^\n]{0,80}(?:Gradle|cache|build)",
         "Gradle lock or daemon failure", "Concurrent Gradle work may share a cache/output lock, or a daemon may have exited.",
         "SOL-B: retain isolated project cache/output directories and report the first lock or daemon boundary."),
    Rule("restart_collision_18180", r"(?:18180[^\n]{0,100}(?:restart collision|reload lock|restart conflict)|(?:restart collision|reload lock|restart conflict)[^\n]{0,100}18180)",
         "Main-port restart contention was reported", "Multiple restart attempts may overlap on the primary runtime.",
         "SOL-B: correlate owned restart receipts; route reload requests to the designated runtime lane."),
    Rule("concurrent_file_overwrite", r"(?:preimage (?:changed|mismatch)|changed preimage|another agent (?:overwrote|overwritten)|same file[^\n]{0,50}(?:overwrit|concurrent)|Failed to find expected lines|source[-_ ]lease[-_ ](?:conflict|collision))",
         "Source preimage or writer conflict signal", "A stale patch base or another writer may have changed the target; a second writer is not proven.",
         "Keep target-level leases and compare the immediate preimage before patch application."),
    Rule("flaky_test", r"flaky[ _-]test|test[^\n]{0,70}passed on (?:re[- ]?run|retry)|(?:re[- ]?run|retry)[^\n]{0,50}passed[^\n]{0,30}test",
         "Explicit test flakiness report", "Test order, timing or shared state may cause intermittent outcomes; confirm with paired runs.",
         "Capture paired failure/pass receipts with identical inputs before labelling a test flaky."),
    Rule("residual_process", r"orphan(?:ed)?[^\n]{0,40}(?:java|JVM|process)|(?:java|JVM|test)[^\n]{0,70}process[^\n]{0,40}(?:still running|left behind|did not (?:exit|terminate))|stale[-_ ]process|process cleanup unconfirmed|descendants_unconfirmed",
         "Residual process or unconfirmed descendant cleanup", "A launcher or test may have exited without confirmed descendant cleanup.",
         "Reuse owned-process-reaper receipts; report unconfirmed descendants without killing an unverified PID."),
    Rule("test_failure", r"\w+Test\s*>[^\n]{0,160}\bFAILED\b|Execution failed for task ['\"][^'\"]*(?:test|Test)['\"]|org\.(?:opentest4j|junit)\.[\w.]+(?:Error|Exception)",
         "JVM test failure without flakiness proof", "An assertion, fixture contract or test environment may fail deterministically.",
         "Preserve the first failing test and classify fixture versus product failure before any retry."),
)
COMPILED_RULES = tuple((rule, re.compile(rule.pattern, re.I)) for rule in RULES)
RULE_BY_ID = {rule.category: rule for rule in RULES}


@dataclass(frozen=True)
class ScanConfig:
    """Bound local collection; roots can be replaced with synthetic fixtures."""

    root: Path
    sessions: Path
    codex_runs: Path
    devin_runs: Path
    handoffs: Path
    output: Path
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    since_hours: float = 72
    max_files: int = 10000
    max_total_bytes: int = 2 * 1024**3
    max_line_bytes: int = 8 * 1024**2


def _safe_path(path: Path) -> str:
    text = str(path).replace("\\", "/")
    if re.search(r"[\r\n|`<>]|(?:sk-|Bearer\s|token=|secret=)", text, re.I):
        return "redacted-path-" + hashlib.sha256(text.encode()).hexdigest()[:16]
    return text


def _blocked(path: Path) -> bool:
    return any(part.casefold() in BLOCKED_PARTS or part.casefold().startswith(".env")
               or part.casefold() == "auth.json" for part in path.parts)


def _linked(path: Path) -> bool:
    info = path.lstat()
    return path.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return result if result.tzinfo else result.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _texts(value: object, depth: int = 0) -> list[str]:
    """Unwrap output envelopes; never descend into command or prompt fields."""
    if depth > 8:
        return []
    if isinstance(value, str):
        if value.lstrip().startswith(("{", "[")):
            try:
                decoded = json.loads(value)
                nested = _texts(decoded, depth + 1)
                if nested:
                    return nested
            except (ValueError, RecursionError):
                pass
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in _texts(item, depth + 1)]
    if isinstance(value, dict):
        if "output" in value:
            return _texts(value["output"], depth + 1)
        if value.get("type") == "text":
            return _texts(value.get("text"), depth + 1)
        if "content" in value:
            return _texts(value["content"], depth + 1)
    return []


def _tool_result(record: dict) -> tuple[list[str], str] | None:
    payload = record.get("payload", {})
    if record.get("type") == "response_item" and isinstance(payload, dict):
        if payload.get("type") in {"function_call_output", "custom_tool_call_output"}:
            return _texts(payload.get("output")), str(payload.get("call_id", ""))
    item = record.get("item", {})
    if record.get("type") == "item.completed" and isinstance(item, dict):
        if item.get("type") == "command_execution":
            return _texts(item.get("aggregated_output")), str(item.get("id", ""))
    if record.get("role") == "tool":
        return _texts(record.get("content")), str(record.get("tool_call_id", ""))
    return None


def _discover(config: ScanConfig, coverage: dict) -> list[tuple[str, Path]]:
    found = []
    cutoff = (config.now - timedelta(hours=config.since_hours)).timestamp()
    sources = (("codex_session", config.sessions), ("codex_run", config.codex_runs),
               ("devin_run", config.devin_runs), ("devin_analysis", config.handoffs))
    for source, root in sources:
        info = coverage["sources"][source] = {"root": _safe_path(root), "eligible": 0}
        if not root.exists():
            info["status"] = "missing_optional" if source == "devin_analysis" else "missing"
            if source != "devin_analysis":
                coverage["complete"] = False
            continue
        if _blocked(root) or _linked(root):
            info["status"] = "refused_unsafe_root"
            coverage["complete"] = False
            continue
        info["status"] = "scanned"
        def onerror(_error: OSError) -> None:
            coverage["unreadable_paths"] += 1
            coverage["complete"] = False
        for parent, dirs, files in os.walk(root, followlinks=False, onerror=onerror):
            base = Path(parent)
            dirs[:] = sorted(d for d in dirs if not _blocked(base / d) and not _linked(base / d)
                             and (source != "devin_analysis" or base != root or d.startswith("devin-dbgfail-")))
            for name in sorted(files):
                path = base / name
                allowed = (name.startswith("rollout-") and name.endswith(".jsonl")
                           if source == "codex_session" else name in RUN_FILES
                           if source != "devin_analysis" else name in {"FOR_GROK.md", "result.json"})
                if not allowed or _blocked(path):
                    continue
                try:
                    if _linked(path) or not stat.S_ISREG(path.stat().st_mode):
                        continue
                    if path.stat().st_mtime < cutoff:
                        continue
                    found.append((source, path))
                    info["eligible"] += 1
                except OSError:
                    onerror(OSError())
    found.sort(key=lambda pair: (pair[0], str(pair[1])))
    if len(found) > config.max_files:
        coverage["limits_hit"].append("file_limit")
        coverage["complete"] = False
    return found[:config.max_files]


def _category_matches(text: str) -> list[Rule]:
    # A source listing is evidence about code, not execution of that code.
    lines = [line for line in text.splitlines() if not re.match(
        r"^\s*(?:[\"']|assert\b|self\.assert|Rule\(|re\.compile|[+-]\s*[\"'])", line)]
    return [rule for rule, pattern in COMPILED_RULES if any(pattern.search(line) for line in lines)]


def _finding(rule: Rule, source: str, path: Path, line: int, context: dict) -> dict:
    signature = rule.category + "\n" + context["text"]
    return {"schemaVersion": SCHEMA, "category": rule.category, "source": source,
            "evidence_kind": context["kind"], "summary": rule.summary,
            "timestamp": context["when"].isoformat(), "time_basis": context["basis"],
            "evidence": {"path": _safe_path(path), "line": line},
            "signal_hash": hashlib.sha256(signature.encode()).hexdigest()[:20]}


def _imported_categories(record: object) -> set[str]:
    if isinstance(record, list):
        return set().union(*(_imported_categories(item) for item in record)) if record else set()
    if not isinstance(record, dict):
        return set()
    result = {record["category"]} if record.get("category") in RULE_BY_ID else set()
    for key in ("findings", "failures", "issues", "categories", "results"):
        value = record.get(key)
        if isinstance(value, list):
            result.update(item for item in value if isinstance(item, str) and item in RULE_BY_ID)
        if isinstance(value, (dict, list)):
            result.update(_imported_categories(value))
    return result


def _scan_file(source: str, path: Path, config: ScanConfig, coverage: dict) -> list[dict]:
    findings, seen = [], set()
    fallback = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    cutoff = config.now - timedelta(hours=config.since_hours)
    reported = source == "devin_analysis" or path.name in {"result.json", "result.md", "last_message.md"}
    role = "unknown"
    with path.open("rb") as stream:
        for number, raw in enumerate(iter(lambda: stream.readline(config.max_line_bytes + 1), b""), 1):
            coverage["bytes_read"] += len(raw)
            if coverage["bytes_read"] > config.max_total_bytes:
                coverage["limits_hit"].append("byte_limit")
                coverage["complete"] = False
                break
            if len(raw) > config.max_line_bytes:
                coverage["oversized_lines"] += 1
                coverage["complete"] = False
                while raw and not raw.endswith(b"\n"):
                    raw = stream.readline(config.max_line_bytes + 1)
                    coverage["bytes_read"] += len(raw)
                continue
            text = raw.decode("utf-8-sig", errors="replace").rstrip("\r\n")
            if "\ufffd" in text:
                coverage["decode_errors"] += 1
                coverage["complete"] = False
            when, basis, identity = fallback, "file_mtime", str(number)
            categories = set()
            if path.suffix == ".jsonl" or path.name == "result.json":
                try:
                    record = json.loads(text)
                except (ValueError, RecursionError):
                    coverage["malformed_records"] += 1
                    coverage["complete"] = False
                    continue
                if not isinstance(record, dict):
                    continue
                timestamp = _timestamp(record.get("timestamp") or record.get("ts"))
                if timestamp:
                    when, basis = timestamp, "record_timestamp"
                if when < cutoff or when > config.now + timedelta(minutes=5):
                    coverage["old_records"] += 1
                    continue
                if reported:
                    categories = _imported_categories(record)
                    text = "reported-category"
                else:
                    output = _tool_result(record)
                    if output is None:
                        continue
                    texts, call_id = output
                    text, identity = "\n".join(texts), call_id or str(number)
                    coverage["tool_results"] += 1
            elif path.name == "conversation.export":
                header = MESSAGE_HEADER.match(text)
                if header:
                    role, identity = header.group(1).lower(), str(number)
                    continue
                if role not in {"tool", "tool_result", "function"}:
                    continue
            rules = [RULE_BY_ID[key] for key in sorted(categories)] if categories else _category_matches(text)
            for rule in rules:
                key = (rule.category, "reported" if reported else identity)
                if key in seen:
                    continue
                seen.add(key)
                context = {"text": text, "kind": "reported" if reported else "tool_output",
                           "when": when, "basis": basis}
                findings.append(_finding(rule, source, path, number, context))
    return findings


def _crosscheck(findings: list[dict]) -> dict:
    result = {}
    for category in sorted({row["category"] for row in findings}):
        rows = [row for row in findings if row["category"] == category]
        sources = sorted({row["source"] for row in rows})
        signals = {row["signal_hash"] for row in rows if row["evidence_kind"] == "tool_output"}
        has_analysis = any(row["source"] == "devin_analysis" for row in rows)
        verdict = "category_agreement_only" if has_analysis and signals else (
            "signal_overlap_only" if len(sources) > 1 and len(signals) == 1 else "not_independent_proof")
        result[category] = {"sources": sources, "distinct_signals": len(signals), "verdict": verdict}
    return result


def catalog_advice(category: str, modes: list[dict]) -> list[dict]:
    """Reuse the curated advisor with fixed, non-private category summaries."""
    rule = RULE_BY_ID[category]
    matches = mode_advisor.advise(category + " " + rule.summary, modes, 2)["matches"]
    # Only known catalog identifiers leave this boundary, never catalog prose.
    return [{"id": match["id"], "score": match["score"]} for match in matches
            if re.fullmatch(r"[\w.-]{1,100}", str(match.get("id", "")))]


def scan(config: ScanConfig) -> dict:
    """Read allowlisted local evidence and return summaries plus honest coverage."""
    coverage = {"complete": True, "sources": {}, "files_scanned": 0, "bytes_read": 0,
                "tool_results": 0, "old_records": 0, "malformed_records": 0,
                "oversized_lines": 0, "decode_errors": 0, "unreadable_paths": 0, "limits_hit": []}
    findings = []
    for source, path in _discover(config, coverage):
        if "byte_limit" in coverage["limits_hit"]:
            break
        try:
            findings.extend(_scan_file(source, path, config, coverage))
            coverage["files_scanned"] += 1
        except OSError:
            coverage["unreadable_paths"] += 1
            coverage["complete"] = False
    findings.sort(key=lambda row: (row["category"], row["source"], row["evidence"]["path"], row["evidence"]["line"]))
    return {"schemaVersion": SCHEMA, "generated_at": config.now.isoformat(),
            "since_hours": config.since_hours, "findings": findings, "coverage": coverage,
            "crosscheck": _crosscheck(findings)}


def write_report(report: dict, config: ScanConfig) -> None:
    """Write only fixed summaries, safe paths, hashes and aggregated counters."""
    config.output.mkdir(parents=True, exist_ok=True)
    rows = report["findings"]
    counts = Counter(row["category"] for row in rows)
    metadata = {key: value for key, value in report.items() if key != "findings"}
    metadata["counts"] = dict(counts.most_common())
    metadata["finding_count"] = len(rows)
    try:
        catalog = mode_advisor.load_catalog(config.root, None)
        metadata["catalog_advice"] = {key: catalog_advice(key, catalog["modes"]) for key in counts}
        metadata["catalog_status"] = "reused"
    except (SystemExit, ImportError):
        metadata["catalog_status"] = "unavailable_optional"
    lines = ["# Java debug failure ledger", "",
             f"Window: last {config.since_hours:g} hours; collected {report['generated_at']}.",
             f"Findings: {len(rows)}; files: {report['coverage']['files_scanned']}; complete coverage: {report['coverage']['complete']}.",
             "Counts are evidence signals, not unique incidents or proven causes. Tool output may contain historical/logged errors.",
             "Timestamped records are filtered individually; records without timestamps use file mtime and may contain older evidence.",
             "Devin/agent prose is imported as reported evidence. Repeated/copying logs do not prove independent agent confirmation.",
             "", "| Category | Tool output | Reported | Representative evidence |", "|---|---:|---:|---|"]
    for category, count in counts.most_common():
        group = [row for row in rows if row["category"] == category]
        observed = sum(row["evidence_kind"] == "tool_output" for row in group)
        first = group[0]["evidence"]
        lines.append(f"| {category} | {observed} | {count - observed} | {first['path']}:{first['line']} |")
    lines += ["", "## Cause hypotheses and structural proposals", ""]
    for category in counts:
        rule = RULE_BY_ID[category]
        lines.append(f"- **{category}**: Hypothesis (unverified): {rule.hypothesis} Proposal: {rule.proposal}")
    lines += ["", "## Cross-source category check", "", "| Category | Sources | Distinct tool signals | Verdict |",
              "|---|---|---:|---|"]
    for category, check in report["crosscheck"].items():
        lines.append(f"| {category} | {', '.join(check['sources'])} | {check['distinct_signals']} | {check['verdict']} |")
    lines += ["", "## Coverage", "", "```json", json.dumps(report["coverage"], ensure_ascii=False, indent=2), "```", "",
              "## Ownership", "", "SOL-B owns test-server isolation, port/jar/cache/restart structure. SOL-A collects and proposes only.",
              "Small changes outside SOL-B belong in var/codex-loop/followups; no remediation was performed by this collector."]
    artifacts = {"LEDGER.jsonl": "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
                 "SCAN.json": json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
                 "TOP.md": "\n".join(lines) + "\n"}
    for name, content in artifacts.items():
        temp = config.output / (name + ".tmp")
        temp.write_text(content, encoding="utf-8")
        temp.replace(config.output / name)


def main(argv: list[str] | None = None) -> int:
    """Collect one bounded snapshot and print counts without conversation text."""
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    home = Path.home()
    parser.add_argument("--root", type=Path, default=root)
    parser.add_argument("--sessions", type=Path, default=home / ".codex/sessions")
    parser.add_argument("--codex-runs", type=Path, default=root / "var/grokbot-codex-runs")
    parser.add_argument("--devin-runs", type=Path, default=home / "grokbot-tools/devin-dispatch/runs")
    parser.add_argument("--handoffs", type=Path, default=root / "data/agent-handoff")
    parser.add_argument("--output", type=Path, default=root / "var/debug-failures/20261112")
    parser.add_argument("--since-hours", type=float, default=72)
    parser.add_argument("--max-files", type=int, default=10000)
    parser.add_argument("--max-total-mb", type=int, default=2048)
    args = parser.parse_args(argv)
    if args.since_hours <= 0 or args.max_files < 1 or args.max_total_mb < 1:
        parser.error("window and limits must be positive")
    config = ScanConfig(root=args.root, sessions=args.sessions, codex_runs=args.codex_runs,
                        devin_runs=args.devin_runs, handoffs=args.handoffs, output=args.output,
                        since_hours=args.since_hours, max_files=args.max_files,
                        max_total_bytes=args.max_total_mb * 1024**2)
    report = scan(config)
    write_report(report, config)
    print(json.dumps({"schemaVersion": SCHEMA, "findings": len(report["findings"]),
                      "counts": dict(Counter(row["category"] for row in report["findings"])),
                      "coverage": report["coverage"], "output": _safe_path(config.output)}))
    return 0 if report["coverage"]["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
