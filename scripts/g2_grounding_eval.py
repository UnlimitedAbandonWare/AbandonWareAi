"""Score G2 scenario JSONL offline without copying private text to results.

Example: python -B scripts/g2_grounding_eval.py --input path/to/scenarios.jsonl
Writes EVAL.json and prints a Korean table. Exit: 0 evaluated, 1 violations or
no data, 2 invalid input. No network, provider calls, or credential access.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import sys
import time
import unicodedata
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
OWN = ROOT / "data/agent-handoff/t369u/c-grounding-eval"
RUNNER = ROOT / "data/agent-handoff/t369u/d-scenario-runner"
MISSING = object()
CONTAINERS = ("", "server.", "result.", "response.", "body.", "diagnostics.", "telemetry.")
URL_RE = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]*://|www\.|\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+"
    r"(?:[a-z]{2,63}|xn--[a-z0-9-]+)\b|\b(?:\d{1,3}\.){3}\d{1,3}\b)"
)
CITATION_RE = re.compile(r"\[\s*\d+(?:\s*[,;\-]\s*\d+)*\s*\]")
SOURCE_RE = re.compile(r"(?im)^\s*(?:출처|참고\s*(?:자료|문헌|링크)?|sources?|references?|\?\?)\s*[:：]")


def _at(record: dict[str, Any], path: str) -> Any:
    value: Any = record
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdecimal() and int(part) < len(value):
            value = value[int(part)]
        else:
            return MISSING
    return value


def _field(record: dict[str, Any], names: tuple[str, ...]) -> Any:
    for prefix in CONTAINERS:
        for name in names:
            value = _at(record, prefix + name)
            if value is not MISSING:
                return value
    return MISSING


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _content(record: dict[str, Any]) -> str | None:
    value = _field(record, ("choices.0.message.content", "content", "answer", "answer_text"))
    if isinstance(value, str):
        return value
    preview = record.get("contentPreview")
    # Only a complete runner preview can stand in for the full answer.
    if isinstance(preview, str) and _number(record.get("contentLen")) == len(preview):
        return preview
    return None


def _rules(content: str | None) -> dict[str, bool | None]:
    if content is None:
        return dict.fromkeys(("nonempty", "no_url", "max_7_lines", "no_citations", "no_sources", "max_320_chars", "compliant"))
    rules = {"nonempty": bool(content.strip()), "no_url": not bool(URL_RE.search(content)),
             "max_7_lines": len(content.splitlines()) <= 7,
             "no_citations": not bool(CITATION_RE.search(content)),
             "no_sources": not bool(SOURCE_RE.search(content)), "max_320_chars": len(content) <= 320}
    rules["compliant"] = all(rules.values())
    return rules


def _observed_rules(record: dict[str, Any], content: str | None) -> dict[str, bool | None]:
    rules = _rules(content)
    if content is not None:
        return rules
    length, lines = _number(record.get("contentLen")), _number(record.get("lineCount"))
    if length is not None:
        rules.update(nonempty=length > 0, max_320_chars=length <= 320)
    # The runner counts nonblank lines; <=7 does not rule out extra blank lines.
    if lines is not None and lines > 7:
        rules["max_7_lines"] = False
    if record.get("urlInText") is True:
        rules["no_url"] = False
    citations = _number(record.get("citationMarkers"))
    if citations is not None and citations > 0:
        rules["no_citations"] = False
    preview = record.get("contentPreview")
    if isinstance(preview, str):
        for key, value in _rules(preview).items():
            if key in ("no_url", "no_citations", "no_sources") and value is False:
                rules[key] = False
    checks = [value for key, value in rules.items() if key != "compliant"]
    rules["compliant"] = False if False in checks else True if all(value is True for value in checks) else None
    return rules


def _reported_compliance(record: dict[str, Any]) -> bool | None:
    length, lines = _number(record.get("contentLen")), _number(record.get("lineCount"))
    urls, citations = record.get("urlInText"), _number(record.get("citationMarkers"))
    if length is None or lines is None or not isinstance(urls, bool) or citations is None:
        return None
    return length > 0 and length <= 320 and lines <= 7 and not urls and citations == 0


def _evidence_count(record: dict[str, Any]) -> tuple[float | None, str | None]:
    direct = _field(record, ("evidence_used_count", "evidenceUsedCount", "usedEvidenceCount"))
    if direct is not MISSING:
        return _number(direct), "explicit_used_count"
    ids = _field(record, ("usedEvidenceIds", "used_evidence_ids"))
    if isinstance(ids, list):
        if all(isinstance(item, str) for item in ids):
            return float(len(set(ids))), "used_ids_count"
        return None, None
    counts = _field(record, ("evidenceCounts", "evidence_counts"))
    if not isinstance(counts, dict) or not counts:
        return None, None
    for key in ("used", "used_count", "usedCount", "total"):
        if key in counts:
            return _number(counts[key]), "server_counts_proxy"
    # Only known source-count keys qualify; fetched/retrieved are not usage counts.
    values = [counts[key] for key in ("brave", "graph-rag", "graph_rag", "graphRag") if key in counts]
    numbers = [_number(value) for value in values]
    if not numbers or any(value is None for value in numbers):
        return None, None
    return sum(numbers), "server_counts_proxy"


def _evidence_text(record: dict[str, Any]) -> str | None:
    value = _field(record, ("evidence", "usedEvidence", "used_evidence"))
    if not isinstance(value, list):
        return None
    snippets = [item["snippet"] for item in value
                if isinstance(item, dict) and isinstance(item.get("snippet"), str) and item["snippet"].strip()]
    return " ".join(snippets) if snippets else None


def _ngrams(text: str) -> set[str]:
    normalized = "".join(character for character in unicodedata.normalize("NFKC", text).casefold()
                         if character.isalnum())
    return {normalized[index:index + 3] for index in range(len(normalized) - 2)}


def _overlap(content: str | None, evidence: str | None) -> float | None:
    if content is None or evidence is None:
        return None
    answer_grams, evidence_grams = _ngrams(content), _ngrams(evidence)
    if not answer_grams or not evidence_grams:
        return None
    return len(answer_grams & evidence_grams) / len(answer_grams)


def _latency(record: dict[str, Any]) -> float | None:
    value = _field(record, ("elapsed_ms", "latency_ms", "elapsedMs", "latencyMs", "total_ms", "totalMs", "timings.totalMs", "ms"))
    if value is not MISSING:
        return _number(value)
    seconds = _number(_field(record, ("elapsed_seconds", "latency_seconds")))
    return None if seconds is None else seconds * 1000


def _fallback(record: dict[str, Any]) -> bool | None:
    flag = _field(record, ("fallback", "is_fallback", "isFallback"))
    if isinstance(flag, bool):
        return flag
    reason = _field(record, ("fallbackReason", "fallback_reason"))
    if reason is None:
        return False
    if isinstance(reason, str):
        return reason.strip().lower() not in ("", "none", "null")
    return None


def _timeout(record: dict[str, Any]) -> bool | None:
    flag = _field(record, ("timed_out", "timedOut", "timeout"))
    if isinstance(flag, bool):
        return flag
    status = _field(record, ("http_status", "status_code", "statusCode", "http"))
    if status in (408, 504):
        return True
    for name in ("fallbackReason", "fallback_reason", "error_class", "errorClass", "error", "errorDetail", "classified"):
        reason = _field(record, (name,))
        if isinstance(reason, str) and re.search(r"timeout|timed.?out|deadline", reason, re.IGNORECASE):
            return True
    if _number(status) is not None:
        return False
    return None


def _rate(values: Iterable[bool | None]) -> dict[str, Any]:
    observed = [value for value in values if value is not None]
    return {"count": sum(observed), "observed": len(observed),
            "rate": sum(observed) / len(observed) if observed else None}


def _percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * quantile
    low, high = math.floor(position), math.ceil(position)
    return round(ordered[low] + (ordered[high] - ordered[low]) * (position - low), 3)


def _score(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for index, record in enumerate(records, 1):
        content = _content(record)
        count, basis = _evidence_count(record)
        latency = _latency(record)
        http = _number(_field(record, ("http", "http_status", "status_code", "statusCode")))
        rows.append({"row": index, "rules": _observed_rules(record, content), "evidence_count": count,
                     "evidence_basis": basis, "groundedness": _overlap(content, _evidence_text(record)),
                     "latency_ms": latency, "fallback": _fallback(record), "timeout": _timeout(record),
                     "http_success": 200 <= http < 300 if http is not None else None,
                     "reported_compliance": _reported_compliance(record),
                     "over_25s": latency > 25000 if latency is not None else None})
    latencies = [row["latency_ms"] for row in rows if row["latency_ms"] is not None]
    overlaps = [row["groundedness"] for row in rows if row["groundedness"] is not None]
    evidence = _rate(row["evidence_count"] > 0 if row["evidence_count"] is not None else None for row in rows)
    evidence["interpretation"] = "server_reported_presence_proxy_not_semantic_use"
    return {"schemaVersion": "awx.g2-grounding-eval.v1", "status": "EVALUATED" if rows else "NO_DATA",
            "record_count": len(rows), "rule_compliance": _rate(row["rules"]["compliant"] for row in rows),
            "rule_details": {name: _rate(row["rules"][name] for row in rows) for name in
                             ("nonempty", "no_url", "max_7_lines", "no_citations", "no_sources", "max_320_chars")},
            "evidence_used": evidence, "http_success": _rate(row["http_success"] for row in rows),
            "reported_rule_compliance": {**_rate(row["reported_compliance"] for row in rows),
                                         "interpretation": "runner_summary_proxy_incomplete_domain_and_blank_line_coverage"},
            "groundedness": {"observed": len(overlaps), "mean": statistics.mean(overlaps) if overlaps else None,
                             "method": "normalized_character_trigram_recall", "is_factual_correctness": False},
            "latency_ms": {"observed": len(latencies), "p50": _percentile(latencies, 0.5),
                           "p95": _percentile(latencies, 0.95), "method": "linear_interpolation"},
            "fallback": _rate(row["fallback"] for row in rows), "timeout": _rate(row["timeout"] for row in rows),
            "over_25s": _rate(row["over_25s"] for row in rows), "rows": rows,
            "limitations": ["Missing fields are not_observed, never zero.",
                            "Count proxy and text overlap do not prove correctness or citation accuracy.",
                            "No live provider, browser, physical-device or Meta regression proof is produced."]}


def evaluate(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Score G2 query calls separately from shape checks, Meta and skipped rows.

    Plain fixture records without a scenario field are treated as query inputs.
    Missing fields remain null; no raw answer, identifier or exception is emitted.
    """
    selected, cohorts = [], {"meta_baseline": [], "g2_shape": [], "other": []}
    excluded = {"summary": 0, "skipped": 0, "auxiliary": 0}
    for record in records:
        if record.get("type") == "summary":
            excluded["summary"] += 1
        elif record.get("skipped"):
            excluded["skipped"] += 1
        elif record.get("scenario") in (None, "query"):
            selected.append(record)
        else:
            name = record.get("scenario")
            cohort = "meta_baseline" if name == "meta_baseline" else "g2_shape" if name in ("authed_shape", "unauth_shape") else "other"
            cohorts[cohort].append(record)
            excluded["auxiliary"] += 1
    result = _score(selected)
    result["excluded"] = excluded
    result["auxiliary_cohorts"] = {}
    for name, rows in cohorts.items():
        if rows:
            score = _score(rows)
            result["auxiliary_cohorts"][name] = {key: value for key, value in score.items()
                                                 if key not in ("rows", "limitations", "schemaVersion")}
    return result


def korean_table(result: dict[str, Any]) -> str:
    """Render only aggregated numbers and fixed Korean labels for humans."""
    def rate(name: str) -> str:
        metric = result[name]
        return "미관측" if metric["rate"] is None else f'{metric["rate"]:.1%} ({metric["count"]}/{metric["observed"]})'

    def number(value: float | None) -> str:
        return "미관측" if value is None else f"{value:.3f}"

    entries = [("평가 건수", str(result["record_count"])), ("규칙 준수", rate("rule_compliance")),
               ("실행기 요약 규칙 proxy", rate("reported_rule_compliance")),
               ("서버 증거 사용 proxy", rate("evidence_used")),
               ("근거 문자 겹침 휴리스틱", number(result["groundedness"]["mean"])),
               ("지연 p50 / p95 (ms)", f'{number(result["latency_ms"]["p50"])} / {number(result["latency_ms"]["p95"])}'),
               ("폴백", rate("fallback")), ("타임아웃", rate("timeout")), ("25초 초과", rate("over_25s"))]
    table = "| 지표 | 결과 |\n|---|---|\n" + "\n".join(f"| {label} | {value} |" for label, value in entries)
    cohorts = result.get("auxiliary_cohorts", {})
    if cohorts:
        table += "\n\n보조 관측은 G2 질의 평가에 합산하지 않습니다.\n\n| 구분 | 건수 | p50 ms | p95 ms |\n|---|---:|---:|---:|"
        labels = {"meta_baseline": "Meta 기준", "g2_shape": "G2 요청 형식 확인", "other": "기타"}
        for name, cohort in cohorts.items():
            table += f'\n| {labels[name]} | {cohort["record_count"]} | {number(cohort["latency_ms"]["p50"])} | {number(cohort["latency_ms"]["p95"])} |'
    inputs = result.get("input_evaluations", [])
    if inputs:
        table += "\n\n| 입력 순번 | 구분 | G2 질의 건수 | 규칙 준수 |\n|---|---|---:|---|"
        for index, item in enumerate(inputs, 1):
            score = item["evaluation"]
            label = "합성 selftest" if item["kind"] == "synthetic" else "실행기 기록 (라이브 미검증)"
            compliance = score["rule_compliance"]["rate"]
            value = "미관측" if compliance is None else f"{compliance:.1%}"
            table += f'\n| {index} | {label} | {score["record_count"]} | {value} |'
    return table


def _reject_constant(_: str) -> None:
    raise ValueError("non-finite JSON number")


def _safe_input(path: Path) -> None:
    forbidden = {".secrets", ".env", ".env.shared", "auth.json"}
    if path.suffix.lower() != ".jsonl" or any(part.lower() in forbidden for part in path.resolve().parts):
        raise ValueError("input must be a non-secret JSONL file")


def load_jsonl(path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Read UTF-8 JSONL; return hash/count diagnostics without raw line content."""
    _safe_input(path)
    records, invalid, nonblank = [], 0, 0
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for raw in stream:
            digest.update(raw)
            if not raw.strip():
                continue
            nonblank += 1
            try:
                value = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
            except (UnicodeError, ValueError):
                invalid += 1
                continue
            if isinstance(value, dict):
                records.append(value)
            else:
                invalid += 1
    return records, {"sha256": digest.hexdigest(), "nonblank_lines": nonblank, "invalid_lines": invalid}


def _discover() -> list[Path]:
    # Never consume codex-stream JSONL: it is an agent transcript, not scenarios.
    return sorted({path for pattern in ("*scenario*.jsonl", "results*.jsonl", "runs*.jsonl")
                   for path in RUNNER.glob(pattern) if path.is_file() and path.stat().st_size > 0})


def _inputs(args: argparse.Namespace) -> tuple[list[Path], int]:
    if args.input:
        return [Path(path) for path in args.input], 0
    deadline = time.monotonic() + args.wait_seconds
    polls = 0
    while True:
        paths = _discover()
        polls += 1
        if paths or time.monotonic() >= deadline or polls >= args.max_polls:
            return paths, polls
        time.sleep(min(args.poll_seconds, max(0, deadline - time.monotonic())))


def main(argv: list[str] | None = None) -> int:
    """Evaluate explicit files, or discover scenario output with a bounded wait."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", action="append", help="Scenario JSONL; repeat for disjoint runs.")
    parser.add_argument("--output", type=Path, default=OWN / "EVAL.json")
    parser.add_argument("--wait-seconds", type=float, default=0)
    parser.add_argument("--poll-seconds", type=float, default=5)
    parser.add_argument("--max-polls", type=int, default=40)
    args = parser.parse_args(argv)
    if not 0 <= args.wait_seconds <= 180 or not 1 <= args.poll_seconds <= 60 or not 1 <= args.max_polls <= 40:
        parser.error("wait <= 180 seconds, poll in [1,60], max-polls in [1,40]")
    try:
        paths, polls = _inputs(args)
        records, inputs, input_evaluations = [], [], []
        for path in paths:
            rows, diagnostic = load_jsonl(path)
            kind = "synthetic" if "selftest" in path.name.lower() else "scenario_not_authenticated_by_evaluator"
            input_evaluations.append({"input_sha256": diagnostic["sha256"], "kind": kind, "evaluation": evaluate(rows)})
            # Do not pool synthetic selftests into a run containing other inputs.
            if kind != "synthetic" or all("selftest" in item.name.lower() for item in paths):
                records.extend(rows)
            inputs.append(diagnostic)
        result = evaluate(records)
        result["created_at_utc"] = datetime.now(timezone.utc).isoformat()
        result["inputs"] = inputs
        result["input_evaluations"] = input_evaluations
        result["evaluation_kind"] = "synthetic_only" if paths and all("selftest" in item.name.lower() for item in paths) else "scenario_artifacts_not_live_verified"
        result["discovery_polls"] = polls
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        args.output.with_name("EVAL_TABLE.md").write_text(korean_table(result) + "\n", encoding="utf-8")
    except (OSError, ValueError):
        print("입력/출력 오류: 경로·내용은 개인정보 보호를 위해 표시하지 않습니다.")
        return 2
    print(korean_table(result))
    if any(item["invalid_lines"] for item in inputs):
        return 2
    violations = any(row["rules"]["compliant"] is False or row["over_25s"] is True for row in result["rows"])
    return 1 if result["record_count"] == 0 or violations else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
