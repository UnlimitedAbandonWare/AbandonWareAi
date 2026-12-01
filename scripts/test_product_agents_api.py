#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""uaw-09 /api/agents 계약 테스트 (C1 대기형 — 엔드포인트 없으면 PENDING_C1).

SSOT: docs/kb/2026-11-12-product-agent-roster-multiselect.md §4
  GET  /api/agents     -> [{id,name,role,kind,surfaces,modelChain,enabled,available,costTier}]
  POST /api/agents/run -> {runId, results:[AgentResult], merged?, timings}
    body {agents[2~3], message, mode:"compare|merge|race", surface, budgetMs<=45000}
    4개 이상·모르는 id -> 400. 1개는 디버그용 허용.

동작:
  - GET /api/agents 가 404  -> "PENDING_C1" 출력 후 exit 0 (C1 미구현, 실패 아님)
  - 서버 연결 불가           -> "BLOCKED_SERVER_UNREACHABLE" exit 3
  - GET 401/403              -> "BLOCKED_AUTH" exit 3 (재시도 금지 — spend guard)
  - 그 외                    -> 케이스별 PASS/FAIL, 하나라도 FAIL이면 exit 1

사용: python -B scripts/test_product_agents_api.py --base http://127.0.0.1:18180 [--cases <json>] [--out <json>] [--timeout 90]
라이브 호출 상한: GET 1 + POST 7 = 8회 (지시서 상한 8). stdlib only.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = REPO_ROOT / "data" / "eval" / "agents-api" / "cases.json"
MAX_LIVE_CALLS = 8


def http_call(base, method, path, body, timeout):
    """한 번의 HTTP 호출. (status, parsed_json_or_None, err) 반환 — 재시도 없음."""
    url = base.rstrip("/") + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw), None
            except json.JSONDecodeError:
                return resp.status, None, "non-json-body"
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace") if e.fp else ""
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        return e.code, parsed, None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return None, None, f"{type(e).__name__}: {e}"


def check_case(case, status, payload):
    """expect 조건 평가 -> (verdict, detail 리스트)."""
    expect = case.get("expect", {})
    want = expect.get("status")
    if status != want:
        return "FAIL", [f"status {status} != {want}"]
    if want != 200:
        return "PASS", [f"status {status}"]
    problems = []
    if expect.get("bodyIsArray") and not isinstance(payload, list):
        problems.append("body-not-array")
    if isinstance(payload, list) and expect.get("itemFields"):
        fields = expect["itemFields"]
        bad = [
            i for i, item in enumerate(payload)
            if not isinstance(item, dict) or any(f not in item for f in fields)
        ]
        if bad:
            problems.append(f"items-missing-fields idx={bad[:5]}")
    results = payload.get("results") if isinstance(payload, dict) else None
    if expect.get("runId") and not (isinstance(payload, dict) and payload.get("runId")):
        problems.append("runId-missing")
    if results is not None:
        if "resultsLen" in expect and len(results) != expect["resultsLen"]:
            problems.append(f"results len {len(results)} != {expect['resultsLen']}")
        if "resultsLenMin" in expect and len(results) < expect["resultsLenMin"]:
            problems.append(f"results len {len(results)} < min {expect['resultsLenMin']}")
        if "resultsLenMax" in expect and len(results) > expect["resultsLenMax"]:
            problems.append(f"results len {len(results)} > max {expect['resultsLenMax']}")
        fields = expect.get("resultFields", [])
        enums = set(expect.get("statusEnum", []))
        bad = [
            i for i, r in enumerate(results)
            if not isinstance(r, dict)
            or any(f not in r for f in fields)
            or (enums and r.get("status") not in enums)
        ]
        if bad:
            problems.append(f"results-bad-items idx={bad[:5]}")
    elif any(k in expect for k in ("resultsLen", "resultsLenMin", "resultsLenMax")):
        problems.append("results-missing")
    detail = [f"status {status}"]
    if isinstance(payload, dict) and expect.get("mergedOptional"):
        detail.append(f"merged={'present' if payload.get('merged') else 'absent'}")
    return ("FAIL" if problems else "PASS"), detail + problems


def main():
    ap = argparse.ArgumentParser(description="/api/agents 계약 테스트 (uaw-09)")
    ap.add_argument("--base", default="http://127.0.0.1:18180")
    ap.add_argument("--cases", default=str(DEFAULT_CASES))
    ap.add_argument("--out", default=None, help="결과 JSON 저장 경로")
    ap.add_argument("--timeout", type=float, default=90.0)
    args = ap.parse_args()

    cases_path = Path(args.cases)
    if not cases_path.is_file():
        print(f"ERROR: cases file missing: {cases_path}")
        return 2
    spec = json.loads(cases_path.read_text(encoding="utf-8"))
    cases = spec.get("cases", [])
    if not cases:
        print("ERROR: no cases")
        return 2

    record = {"base": args.base, "cases": [], "calls": 0, "startedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    calls = 0

    # 전제조건: GET /api/agents — 404면 C1 미구현 => PENDING (실패 아님)
    get_status, get_body, get_err = http_call(args.base, "GET", "/api/agents", None, args.timeout)
    calls += 1
    if get_err is not None:
        print(f"BLOCKED_SERVER_UNREACHABLE: GET /api/agents -> {get_err}")
        record["verdict"] = "BLOCKED_SERVER_UNREACHABLE"
        if args.out:
            Path(args.out).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return 3
    if get_status == 404:
        print("PENDING_C1: GET /api/agents -> 404 (C1 endpoint not implemented yet)")
        record["verdict"] = "PENDING_C1"
        record["calls"] = calls
        if args.out:
            Path(args.out).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    if get_status in (401, 403):
        print(f"BLOCKED_AUTH: GET /api/agents -> {get_status} (no retry per spend guard)")
        record["verdict"] = "BLOCKED_AUTH"
        record["calls"] = calls
        if args.out:
            Path(args.out).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        return 3

    get_resp = (get_status, get_body)
    n_pass = n_fail = 0
    for case in cases:
        if calls >= MAX_LIVE_CALLS:
            print(f"CASE {case['id']}: SKIP (live-call budget {MAX_LIVE_CALLS} reached)")
            record["cases"].append({"id": case["id"], "verdict": "SKIP", "reason": "live-call-budget"})
            continue
        if case.get("method") == "GET" and case.get("path") == "/api/agents":
            status, payload = get_resp
            err = None
        else:
            status, payload, err = http_call(
                args.base, case.get("method", "GET"), case["path"], case.get("body"), args.timeout
            )
            calls += 1
        if err is not None:
            verdict, detail = "FAIL", [f"transport: {err}"]
        else:
            verdict, detail = check_case(case, status, payload)
        n_pass += verdict == "PASS"
        n_fail += verdict == "FAIL"
        print(f"CASE {case['id']}: {verdict} ({'; '.join(detail)})")
        record["cases"].append({"id": case["id"], "verdict": verdict, "status": status, "detail": detail})

    record["calls"] = calls
    record["pass"] = n_pass
    record["fail"] = n_fail
    record["verdict"] = "FAIL" if n_fail else "PASS"
    print(f"SUMMARY pass={n_pass} fail={n_fail} calls={calls}/{MAX_LIVE_CALLS}")
    if args.out:
        Path(args.out).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
