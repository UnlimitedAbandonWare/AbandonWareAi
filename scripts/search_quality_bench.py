#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""search_quality_bench -- 한국어 웹검색 품질 벤치 + 채점기 (uaw-06).

30문항(data/eval/search-bench/queries_ko.jsonl)을 /api/chat/sync 에 보내
응답을 저장하고, 저장된 결과를 오프라인으로 채점한다. C2(gemini-search)·
C5(brave-quota-failover) 같은 코드 레인이 바뀐 뒤 같은 벤치를 다시 돌려
compare로 점수 변화를 본다.

사용:
  # 1) 라이브 기준선 (최대 10회, 401/403/429 재시도 없음)
  python -B scripts/search_quality_bench.py live \
      --base http://127.0.0.1:18180 --limit 10 \
      --out data/agent-handoff/<lane>/baseline_live.jsonl

  # 2) 저장된 결과 채점 (네트워크 없음)
  python -B scripts/search_quality_bench.py offline \
      --results baseline_live.jsonl --report-md BASELINE.md

  # 3) 두 실행 비교
  python -B scripts/search_quality_bench.py compare \
      --baseline before.jsonl --candidate after.jsonl

  # 4) 문항 파일 검증
  python -B scripts/search_quality_bench.py validate --queries <path>

채점(행당 0~1): 비어있지 않음 0.30 + 인용(min(3)/3) 0.25 +
기대 도메인 적중 0.25 + 기대 키워드 비율 0.10 + 신선도 0.10.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as _dt
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SCHEMA = "awx.search-quality-bench.v1"
CATEGORIES = ("news", "product", "local", "tech", "game")
BLOCKING_STATUSES = (401, 403, 429)
DEFAULT_QUERIES = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "eval", "search-bench", "queries_ko.jsonl")
REVIEWED_QUERIES = os.path.join(os.path.dirname(DEFAULT_QUERIES), "paired_search_ko_v1.jsonl")
FACT_GRADES = ("SUPPORTED", "MISSING", "UNSUPPORTED", "NOT_OBSERVED")
CITATION_GRADES = ("PASS", "FAIL", "NOT_REQUIRED", "NOT_OBSERVED")

_URL_RE = re.compile(r"https?://[^\s\)\]>'\"}]+", re.IGNORECASE)
_DATE_RES = (
    re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})"),
    re.compile(r"(\d{4})\.(\d{1,2})\.(\d{1,2})"),
    re.compile(r"(\d{4})/(\d{1,2})/(\d{1,2})"),
    re.compile(r"(\d{4})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일"),
)
_YEAR_RE = re.compile(r"(\d{4})\s*년")
_FRESH_HINT_RE = re.compile(r"오늘|어제|그제|이번\s*(주|달)|금일|방금")


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def load_queries(path: str) -> list[dict]:
    """JSONL 문항 로드 + 스키마 검증. 실패 시 ValueError."""
    queries, seen = [], set()
    with open(path, encoding="utf-8-sig") as handle:
        for lineno, line in enumerate(handle, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"line {lineno}: invalid json: {exc}")
            if not isinstance(row, dict):
                raise ValueError(f"line {lineno}: row must be an object")
            qid = row.get("id")
            if not isinstance(qid, str) or not qid or qid in seen:
                raise ValueError(f"line {lineno}: missing/duplicate id")
            seen.add(qid)
            if row.get("category") not in CATEGORIES:
                raise ValueError(f"{qid}: category must be one of {CATEGORIES}")
            if not isinstance(row.get("query"), str) or not row["query"].strip():
                raise ValueError(f"{qid}: nonempty query required")
            for key in ("expect_domains", "expect_keywords"):
                value = row.get(key)
                if not isinstance(value, list) or not all(
                        isinstance(v, str) and v for v in value):
                    raise ValueError(f"{qid}: {key} must be a string list")
            fresh = row.get("freshness_days")
            if fresh is not None and (not isinstance(fresh, int) or fresh < 1):
                raise ValueError(f"{qid}: freshness_days must be int>=1 or null")
            queries.append(row)
    if not queries:
        raise ValueError("no queries loaded")
    return queries


def extract_urls(text: str) -> list[str]:
    return [u.rstrip(".,;:!?") for u in _URL_RE.findall(text or "")]


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def collect_citations(response_json: dict) -> list[str]:
    """ChatResponseDto -> 인용 URL 목록(evidence[].source + 본문 URL, 순서 유지 dedup)."""
    found, content = [], ""
    if isinstance(response_json, dict):
        content = response_json.get("content") or ""
        for ev in response_json.get("evidence") or []:
            if isinstance(ev, dict) and isinstance(ev.get("source"), str) \
                    and ev["source"].lower().startswith("http"):
                found.append(ev["source"])
    found.extend(extract_urls(content))
    seen, out = set(), []
    for url in found:
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


def extract_dates(text: str) -> list[_dt.date]:
    dates = []
    for pattern in _DATE_RES:
        for match in pattern.finditer(text or ""):
            try:
                dates.append(_dt.date(
                    int(match.group(1)), int(match.group(2)), int(match.group(3))))
            except ValueError:
                continue
    for match in _YEAR_RE.finditer(text or ""):
        try:
            dates.append(_dt.date(int(match.group(1)), 7, 1))  # 연도만 있으면 중앙값
        except ValueError:
            continue
    return dates


def freshness_score(text: str, freshness_days, today: _dt.date) -> float:
    """날짜 민감 문항의 신선도. 게이트 없으면 1.0."""
    if freshness_days is None:
        return 1.0
    if _FRESH_HINT_RE.search(text or ""):
        return 1.0
    for date in extract_dates(text):
        if abs((date - today).days) <= freshness_days:
            return 1.0
    return 0.0


def score_row(query: dict, result: dict, today: _dt.date) -> dict:
    """한 문항 채점. result는 live 결과 행(content/citations/httpStatus)."""
    content = result.get("content") or ""
    citations = result.get("citations") or collect_citations(
        {"content": content, "evidence": result.get("evidence") or []})
    urls_text = " ".join(citations)
    non_empty = 1.0 if content.strip() else 0.0
    cite_score = min(1.0, len(citations) / 3.0)
    domain_hit = 1.0 if any(
        d.lower() in urls_text.lower() or d.lower() in content.lower()
        for d in query["expect_domains"]) else 0.0
    lowered = content.lower()
    kw_hits = [k for k in query["expect_keywords"] if k.lower() in lowered]
    keyword_score = len(kw_hits) / len(query["expect_keywords"]) \
        if query["expect_keywords"] else 1.0
    fresh = freshness_score(content, query.get("freshness_days"), today)
    score = round(0.30 * non_empty + 0.25 * cite_score + 0.25 * domain_hit
                  + 0.10 * keyword_score + 0.10 * fresh, 3)
    return {
        "id": query["id"], "category": query["category"],
        "httpStatus": result.get("httpStatus"), "ok": bool(content.strip()),
        "citationCount": len(citations), "domainHit": int(domain_hit),
        "keywordHits": kw_hits, "keywordScore": round(keyword_score, 3),
        "freshnessOk": bool(fresh), "score": score,
        "modelUsed": result.get("modelUsed"),
        "answerChars": len(content),
        "error": result.get("error"),
    }


def score_results(queries: list[dict], results: list[dict],
                  today: _dt.date | None = None) -> dict:
    """결과 행 묶음 채점 -> {rows, perCategory, overall}."""
    today = today or _dt.date.today()
    by_id = {q["id"]: q for q in queries}
    rows = []
    for res in results:
        query = by_id.get(res.get("id"))
        if query is None:
            continue
        rows.append(score_row(query, res, today))
    per_cat = {}
    for cat in CATEGORIES:
        group = [r for r in rows if r["category"] == cat]
        if group:
            per_cat[cat] = {
                "n": len(group),
                "meanScore": round(sum(r["score"] for r in group) / len(group), 3),
                "nonEmpty": sum(1 for r in group if r["ok"]),
                "domainHits": sum(r["domainHit"] for r in group),
                "meanCitations": round(
                    sum(r["citationCount"] for r in group) / len(group), 2),
            }
    overall = {
        "n": len(rows),
        "meanScore": round(sum(r["score"] for r in rows) / len(rows), 3) if rows else 0.0,
        "nonEmpty": sum(1 for r in rows if r["ok"]),
        "domainHits": sum(r["domainHit"] for r in rows),
        "errors": sum(1 for r in rows if r.get("error")),
    }
    return {"schema": SCHEMA, "scoredAt": today.isoformat(),
            "rows": rows, "perCategory": per_cat, "overall": overall}


def send_sync(base: str, message: str, timeout: float,
              opener=None) -> tuple[int, dict | None, str | None, float]:
    """POST /api/chat/sync 정확히 1회. (status, json|None, error|None, elapsedMs)."""
    body = json.dumps({
        "message": message,
        "useWebSearch": True,
        "useRag": False,
        "webTopK": 8,
    }).encode("utf-8")
    request = urllib.request.Request(
        base.rstrip("/") + "/api/chat/sync", data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "X-Request-Id": f"searchbench-{int(time.time()*1000)}-{os.getpid()}"})
    open_fn = opener.open if opener is not None else urllib.request.urlopen
    started = time.monotonic()
    try:
        with open_fn(request, timeout=timeout) as response:
            payload = json.loads(response.read(4 * 1024 * 1024).decode("utf-8"))
            return response.status, payload, None, \
                (time.monotonic() - started) * 1000.0
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP_{exc.code}", \
            (time.monotonic() - started) * 1000.0
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return 0, None, type(exc).__name__, (time.monotonic() - started) * 1000.0


def run_live(base: str, queries: list[dict], limit: int, timeout: float,
             gap: float, opener=None, out_path: str | None = None) -> dict:
    """문항을 순차 전송. 401/403/429면 재시도 없이 중단. out_path가 있으면 행 단위 즉시 기록."""
    rows, blocked = [], False
    sent = 0
    sink = None
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        sink = open(out_path, "w", encoding="utf-8")
    try:
        for query in queries[:limit]:
            if sent:
                time.sleep(gap)
            status, payload, error, elapsed = send_sync(
                base, query["query"], timeout, opener=opener)
            sent += 1
            row = {
                "id": query["id"], "category": query["category"],
                "query": query["query"], "httpStatus": status,
                "elapsedMs": round(elapsed, 1),
                "content": (payload or {}).get("content") or "",
                "modelUsed": (payload or {}).get("modelUsed"),
                "ragUsed": (payload or {}).get("ragUsed"),
                "evidence": (payload or {}).get("evidence") or [],
                "citations": collect_citations(payload or {}),
                "error": error,
            }
            row["answerSha12"] = sha12(row["content"]) if row["content"] else None
            row["answerChars"] = len(row["content"])
            rows.append(row)
            if sink is not None:
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")
                sink.flush()
            if status in BLOCKING_STATUSES:
                blocked = True
                break
    finally:
        if sink is not None:
            sink.close()
    return {"schema": SCHEMA, "base": base, "sentCount": sent,
            "blocked": blocked, "rows": rows}


def load_results(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8-sig") as handle:
        text = handle.read()
    try:
        doc = json.loads(text)
        if isinstance(doc, dict) and isinstance(doc.get("rows"), list):
            return doc["rows"]
        if isinstance(doc, list):
            return doc
    except json.JSONDecodeError:
        pass
    for line in text.splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def write_jsonl(path: str, rows: list[dict]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def render_markdown(scored: dict, title: str) -> str:
    lines = [f"# {title}", "",
             f"- overall: n={scored['overall']['n']} "
             f"meanScore={scored['overall']['meanScore']} "
             f"nonEmpty={scored['overall']['nonEmpty']} "
             f"domainHits={scored['overall']['domainHits']} "
             f"errors={scored['overall']['errors']}", "",
             "| id | cat | http | cite | domain | kw | fresh | score |",
             "|---|---|---|---|---|---|---|---|"]
    for row in scored["rows"]:
        lines.append(
            f"| {row['id']} | {row['category']} | {row['httpStatus']} "
            f"| {row['citationCount']} | {row['domainHit']} "
            f"| {row['keywordScore']} | {int(row['freshnessOk'])} "
            f"| {row['score']} |")
    for cat, agg in scored["perCategory"].items():
        lines.append(f"\n- {cat}: n={agg['n']} mean={agg['meanScore']} "
                     f"nonEmpty={agg['nonEmpty']} domainHits={agg['domainHits']} "
                     f"meanCites={agg['meanCitations']}")
    return "\n".join(lines) + "\n"


def _latency_problem(row: dict) -> str | None:
    """Only successful citation-bearing answers have comparable latency.

    Citation presence is a measurement filter, not proof of grounded correctness.
    """
    status, elapsed = row.get("httpStatus"), row.get("elapsedMs")
    if type(status) is not int or not 200 <= status < 300 or row.get("error"):
        return "request_failed"
    if not isinstance(row.get("content"), str) or not row["content"].strip():
        return "empty_answer"
    citations = row.get("citations") or collect_citations(row)
    if not any(isinstance(url, str) and url.lower().startswith(("https://", "http://"))
               and host_of(url) for url in citations):
        return "citation_missing"
    if type(elapsed) not in (int, float):
        return "invalid_timing"
    try:
        if not math.isfinite(elapsed) or elapsed < 0:
            return "invalid_timing"
    except OverflowError:
        return "invalid_timing"
    return None


def _latency_stats(values: list[float]) -> dict:
    """Median p50; nearest-rank p95 (ceil(.95*n)), including n=1."""
    if not values:
        return {"p50Ms": None, "p95Ms": None}
    ordered = sorted(values)
    lower, upper = ordered[(len(ordered) - 1) // 2], ordered[len(ordered) // 2]
    # Inputs are nonnegative, so the difference cannot overflow like lower+upper.
    median = lower + (upper - lower) / 2
    return {"p50Ms": round(median, 3),
            "p95Ms": round(ordered[math.ceil(.95 * len(ordered)) - 1], 3)}


def load_reviewed_questions(path: str) -> list[dict]:
    questions = load_results(path)
    seen = set()
    for row in questions:
        if not isinstance(row, dict):
            raise ValueError("reviewed corpus row must be an object")
        if any(not isinstance(row.get(key), str) or not row[key].strip()
               for key in ("id", "query", "category")) or row["id"] in seen:
            raise ValueError("reviewed corpus needs unique IDs, categories and queries")
        for field in ("must", "reference"):
            values = row.get(field)
            if not isinstance(values, list) or not values or any(
                    not isinstance(value, str) or not value.strip() for value in values):
                raise ValueError("reviewed corpus needs criteria and references")
        seen.add(row["id"])
    if not seen:
        raise ValueError("reviewed corpus is empty")
    return questions


def _is_hex(value: object, width: int) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(rf"[0-9a-f]{{{width}}}", value))


def _reviewed_pair_issue(question: dict, pair: tuple[dict, dict], model: str) -> str | None:
    if any(r.get("queryHash") != sha12(question["query"]) for r in pair):
        return "query_changed"
    if not model or any(r.get("modelUsed") != model for r in pair):
        return "model_mismatch"
    if (any(not _is_hex(r.get("controlsSha256"), 64) for r in pair)
            or pair[0]["controlsSha256"] != pair[1]["controlsSha256"]):
        return "controls_mismatch"
    if (any(not _is_hex(r.get("requestHash"), 12) for r in pair)
            or pair[0]["requestHash"] == pair[1]["requestHash"]):
        return "missing_request_receipt"
    for row in pair:
        grades, status = row.get("factGrades"), row.get("httpStatus")
        if (not isinstance(grades, list) or len(grades) != len(question["must"])
                or any(g not in FACT_GRADES for g in grades)
                or row.get("citationGrade") not in CITATION_GRADES
                or type(row.get("unsupportedClaimCount")) is not int
                or row["unsupportedClaimCount"] < 0
                or type(row.get("seriousRegression")) is not bool):
            return "missing_quality_grade"
        if type(status) is not int or not 200 <= status < 300:
            return "request_failed"
        first, elapsed = row.get("firstValidMs"), row.get("elapsedMs")
        try:
            if (type(elapsed) not in (int, float) or not math.isfinite(elapsed)
                    or elapsed < 0):
                return "invalid_timing"
            if first is None:
                if "firstValidMs" not in row or "SUPPORTED" in grades:
                    return "invalid_timing"
            elif (type(first) not in (int, float) or not 0 <= first <= elapsed
                  or "SUPPORTED" not in grades):
                return "invalid_timing"
        except OverflowError:
            return "invalid_timing"
    return None


def _reviewed_regression(base: dict, cand: dict) -> bool:
    return (cand["seriousRegression"]
            or cand["unsupportedClaimCount"] > base["unsupportedClaimCount"]
            or (base["citationGrade"] in ("PASS", "NOT_REQUIRED")
                and cand["citationGrade"] != base["citationGrade"])
            or "NOT_OBSERVED" in (base["citationGrade"], cand["citationGrade"])
            or any("NOT_OBSERVED" in row["factGrades"] for row in (base, cand))
            or any(previous == "SUPPORTED" and current != "SUPPORTED"
                   for previous, current in zip(base["factGrades"], cand["factGrades"])))


def _reviewed_quality_failure(row: dict) -> bool:
    return (any(grade != "SUPPORTED" for grade in row["factGrades"])
            or row["citationGrade"] not in ("PASS", "NOT_REQUIRED")
            or row["unsupportedClaimCount"] != 0
            or row["seriousRegression"])


def compare_reviewed(baseline: list[dict], candidate: list[dict], questions: list[dict],
                     model: str) -> dict:
    """Compare fixed, claim-graded pairs without omitting held replies or missing IDs."""
    expected = {question["id"]: question for question in questions}
    observed = [{}, {}]
    receipts = Counter()
    duplicates, unknown = set(), 0
    for index, rows in enumerate((baseline, candidate)):
        for row in rows:
            qid = row.get("id") if isinstance(row, dict) else None
            if not isinstance(qid, str) or qid not in expected:
                unknown += 1
                continue
            if qid in observed[index]:
                duplicates.add(qid)
            observed[index][qid] = row
            if _is_hex(row.get("requestHash"), 12):
                receipts[row["requestHash"]] += 1
    adjudicated = []
    issues = []
    regressions = []
    quality_failures = []
    for qid, question in expected.items():
        if qid in duplicates:
            reason = "duplicate_id"
        elif not all(qid in arm for arm in observed):
            reason = "missing_pair"
        else:
            pair = (observed[0][qid], observed[1][qid])
            reason = _reviewed_pair_issue(question, pair, model)
            if not reason and any(receipts[row["requestHash"]] > 1 for row in pair):
                reason = "receipt_reused"
            if not reason:
                adjudicated.append(pair)
                if _reviewed_regression(*pair):
                    regressions.append(qid)
                if _reviewed_quality_failure(pair[1]):
                    quality_failures.append(qid)
        if reason:
            issues.append({"id": qid, "reason": reason})
    eligible = bool(expected) and not issues and not unknown
    result = {"expectedCount": len(questions), "pairedCount": len(adjudicated),
              "comparisonEligible": eligible, "unknownRowCount": unknown, "issues": issues,
              "qualityGatePassed": eligible and not regressions and not quality_failures,
              "qualityRegressions": regressions, "candidateQualityFailures": quality_failures}
    for index, arm in enumerate(("baseline", "candidate")):
        rows = [pair[index] for pair in adjudicated] if eligible else []
        first_times = [row["firstValidMs"] for row in rows if row["firstValidMs"] is not None]
        result[arm] = {
            "elapsed": _latency_stats([row["elapsedMs"] for row in rows]),
            "firstValid": _latency_stats(first_times if len(first_times) == len(rows) else []),
            "firstValidObservedCount": len(first_times),
            "requiredFacts": {"supported": sum(row["factGrades"].count("SUPPORTED") for row in rows)
                              if eligible else None,
                              "total": sum(len(question["must"]) for question in questions)},
        }
    return result


def compare_latency(baseline: list[dict], candidate: list[dict],
                    queries: list[dict], today: _dt.date) -> dict:
    """Pair by corpus ID; expose incomplete coverage rather than claim speedup."""
    expected = {q["id"]: q for q in queries}
    base = {r.get("id"): r for r in baseline}
    cand = {r.get("id"): r for r in candidate}
    base_counts = Counter(r.get("id") for r in baseline)
    cand_counts = Counter(r.get("id") for r in candidate)
    ids = (base.keys() | cand.keys()) & expected.keys()
    paired = base.keys() & cand.keys() & expected.keys()
    times, excluded = [], []
    for qid in sorted(ids):
        reason = None
        if qid not in paired:
            reason = "missing_pair"
        elif base_counts[qid] != 1 or cand_counts[qid] != 1:
            reason = "duplicate_id"
        elif any(r.get("query") is not None and r["query"] != expected[qid]["query"]
                 for r in (base[qid], cand[qid])):
            reason = "query_changed"
        else:
            reason = _latency_problem(base[qid]) or _latency_problem(cand[qid])
            if reason is None and score_row(expected[qid], cand[qid], today)["score"] \
                    < score_row(expected[qid], base[qid], today)["score"]:
                reason = "quality_regressed"
        if reason:
            excluded.append({"id": qid, "reason": reason})
        else:
            times.append((base[qid]["elapsedMs"], cand[qid]["elapsedMs"]))
    base_stats = _latency_stats([b for b, _ in times])
    cand_stats = _latency_stats([c for _, c in times])
    unknown = sum(1 for r in baseline + candidate if r.get("id") not in expected)
    return {"pairedCount": len(paired), "eligibleCount": len(times),
            "excludedCount": len(excluded), "excluded": excluded,
            "unknownRowCount": unknown,
            "comparisonEligible": bool(times) and not excluded and unknown == 0,
            "baseline": base_stats, "candidate": cand_stats,
            **{f"{p}DeltaMs": round(cand_stats[f"{p}Ms"] - base_stats[f"{p}Ms"], 3)
               if times else None for p in ("p50", "p95")}}


def compare(baseline: list[dict], candidate: list[dict],
            queries: list[dict], today: _dt.date | None = None) -> dict:
    """두 결과 묶음을 같은 채점기로 채점해 id별 delta를 낸다."""
    today = today or _dt.date.today()
    base_scored = score_results(queries, baseline, today)
    cand_scored = score_results(queries, candidate, today)
    cand_by_id = {r["id"]: r for r in cand_scored["rows"]}
    deltas = []
    for brow in base_scored["rows"]:
        crow = cand_by_id.get(brow["id"])
        if crow is None:
            continue
        deltas.append({"id": brow["id"], "category": brow["category"],
                       "base": brow["score"], "cand": crow["score"],
                       "delta": round(crow["score"] - brow["score"], 3),
                       "citationDelta": crow["citationCount"] - brow["citationCount"],
                       "domainHitDelta": crow["domainHit"] - brow["domainHit"]})
    improved = sum(1 for d in deltas if d["delta"] > 0)
    regressed = sum(1 for d in deltas if d["delta"] < 0)
    return {"schema": SCHEMA, "comparedAt": today.isoformat(),
            "baseMean": base_scored["overall"]["meanScore"],
            "candMean": cand_scored["overall"]["meanScore"],
            "meanDelta": round(cand_scored["overall"]["meanScore"]
                               - base_scored["overall"]["meanScore"], 3),
            "improved": improved, "regressed": regressed,
            "unchanged": len(deltas) - improved - regressed,
            "deltas": deltas,
            "latency": compare_latency(baseline, candidate, queries, today)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Korean web-search quality bench")
    sub = parser.add_subparsers(dest="cmd", required=True)

    live = sub.add_parser("live", help="라이브 서버에 문항 전송 + 결과 저장")
    live.add_argument("--base", default="http://127.0.0.1:18180")
    live.add_argument("--queries", default=DEFAULT_QUERIES)
    live.add_argument("--limit", type=int, default=10)
    live.add_argument("--timeout", type=float, default=180.0)
    live.add_argument("--gap", type=float, default=1.5)
    live.add_argument("--out", required=True, help="결과 JSONL 저장 경로")
    live.add_argument("--report-json", default="")
    live.add_argument("--report-md", default="")

    off = sub.add_parser("offline", help="저장된 결과 채점 (네트워크 없음)")
    off.add_argument("--results", required=True)
    off.add_argument("--queries", default=DEFAULT_QUERIES)
    off.add_argument("--report-json", default="")
    off.add_argument("--report-md", default="")

    cmp_p = sub.add_parser("compare", help="두 실행 결과 비교")
    cmp_p.add_argument("--baseline", required=True)
    cmp_p.add_argument("--candidate", required=True)
    cmp_p.add_argument("--queries", default=DEFAULT_QUERIES)
    cmp_p.add_argument("--report-json", default="")

    paired = sub.add_parser("paired", help="요청 영수증과 필수 사실 판정으로 두 실행 비교")
    paired.add_argument("--baseline", required=True)
    paired.add_argument("--candidate", required=True)
    paired.add_argument("--queries", default=REVIEWED_QUERIES)
    paired.add_argument("--model", required=True)
    paired.add_argument("--report-json", default="")

    val = sub.add_parser("validate", help="문항 파일 스키마 검증")
    val.add_argument("--queries")
    val.add_argument("--reviewed", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "validate":
        if args.reviewed:
            queries = load_reviewed_questions(args.queries or REVIEWED_QUERIES)
            counts = dict(Counter(q["category"] for q in queries))
        else:
            queries = load_queries(args.queries or DEFAULT_QUERIES)
            counts = {c: sum(1 for q in queries if q["category"] == c) for c in CATEGORIES}
        print(json.dumps({"queries": len(queries), "perCategory": counts},
                         ensure_ascii=False))
        return 0

    if args.cmd == "paired":
        out = compare_reviewed(load_results(args.baseline), load_results(args.candidate),
                               load_reviewed_questions(args.queries), args.model)
        report = json.dumps(out, ensure_ascii=False, indent=2)
        if args.report_json:
            with open(args.report_json, "w", encoding="utf-8") as handle:
                handle.write(report + "\n")
        print(report)
        return 0 if out["qualityGatePassed"] else 3

    queries = load_queries(args.queries)

    if args.cmd == "live":
        run = run_live(args.base, queries, args.limit, args.timeout, args.gap,
                       out_path=args.out)
        write_jsonl(args.out, run["rows"])
        scored = score_results(queries, run["rows"])
        scored["live"] = {"base": args.base, "sentCount": run["sentCount"],
                          "blocked": run["blocked"]}
        if args.report_json:
            with open(args.report_json, "w", encoding="utf-8") as handle:
                json.dump(scored, handle, ensure_ascii=False, indent=2)
        if args.report_md:
            with open(args.report_md, "w", encoding="utf-8") as handle:
                handle.write(render_markdown(scored, "search-quality-bench live"))
        print(json.dumps({"sent": run["sentCount"], "blocked": run["blocked"],
                          "meanScore": scored["overall"]["meanScore"],
                          "out": args.out}, ensure_ascii=False))
        return 0

    if args.cmd == "offline":
        scored = score_results(queries, load_results(args.results))
        if args.report_json:
            with open(args.report_json, "w", encoding="utf-8") as handle:
                json.dump(scored, handle, ensure_ascii=False, indent=2)
        if args.report_md:
            with open(args.report_md, "w", encoding="utf-8") as handle:
                handle.write(render_markdown(scored, "search-quality-bench offline"))
        print(json.dumps(scored["overall"], ensure_ascii=False))
        return 0

    if args.cmd == "compare":
        out = compare(load_results(args.baseline),
                      load_results(args.candidate), queries)
        if args.report_json:
            with open(args.report_json, "w", encoding="utf-8") as handle:
                json.dump(out, handle, ensure_ascii=False, indent=2)
        print(json.dumps({k: out[k] for k in
                          ("baseMean", "candMean", "meanDelta",
                           "improved", "regressed", "unchanged", "latency")},
                         ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
