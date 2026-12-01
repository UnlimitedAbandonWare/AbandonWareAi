# -*- coding: utf-8 -*-
"""eval_gate.py — evals.json + results.json 완료 게이트 (stdlib).

출처: maplestory-skill-maker 의 evals/evals.json + static-consistency-results.json 구조와
'증거 없는 통과 주장 금지 / 미실행은 완료가 아님' non-negotiable gate 정신.
사용:
  python -B eval_gate.py check --evals evals.json --results results.json
  python -B eval_gate.py lane  --result <lane result.json>
종료코드: 0=PASS, 1=FAIL(증거 없는 통과/실패 항목), 2=INCOMPLETE(NOT_RUN/결과 누락), 3=입력 오류
"""
import argparse
import json
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def load(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def gate_evals(evals, results):
    items = evals.get("evals", evals) if isinstance(evals, dict) else evals
    res = results.get("results", results) if isinstance(results, dict) else results
    by = {r.get("eval_id"): r for r in res if isinstance(r, dict)}
    rows, fail, incomplete = [], 0, 0
    for e in items:
        eid = e.get("id")
        r = by.get(eid)
        if r is None or r.get("status") == "NOT_RUN":
            rows.append((eid, "INCOMPLETE", "결과 없음/NOT_RUN"))
            incomplete += 1
        elif r.get("passed") is True and not r.get("evidence"):
            rows.append((eid, "FAIL", "passed=true 인데 evidence 없음 (증거 없는 통과 금지)"))
            fail += 1
        elif r.get("passed") is True:
            rows.append((eid, "PASS", "%d evidence" % len(r["evidence"])))
        else:
            rows.append((eid, "FAIL", "passed=false"))
            fail += 1
    return rows, fail, incomplete


def gate_lane(r):
    problems = []
    if not isinstance(r, dict):
        return ["result 가 객체가 아님"]
    for k in ("lane", "status", "files_read", "strengths", "dropped"):
        if k not in r:
            problems.append("필수 키 누락: " + k)
    if not r.get("files_read"):
        problems.append("files_read 비어 있음 (읽지 않고 주장 금지)")
    for s in r.get("strengths", []) or []:
        sid = s.get("id", "?")
        if not s.get("evidence"):
            problems.append("%s: evidence(file:line) 없음" % sid)
        if not s.get("port"):
            problems.append("%s: 구체 포팅 제안(port) 없음" % sid)
        for k in ("impact", "effort", "risk"):
            if not isinstance(s.get(k), int) or not 1 <= s[k] <= 5:
                problems.append("%s: %s 는 1..5 정수" % (sid, k))
    return problems


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check")
    a.add_argument("--evals", required=True)
    a.add_argument("--results", required=True)
    b = sub.add_parser("lane")
    b.add_argument("--result", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "check":
            rows, fail, inc = gate_evals(load(args.evals), load(args.results))
            for eid, st, why in rows:
                print("%s\teval#%s\t%s" % (st, eid, why))
            verdict = "FAIL" if fail else ("INCOMPLETE" if inc else "PASS")
            print("GATE %s (fail=%d incomplete=%d total=%d)" % (verdict, fail, inc, len(rows)))
            return 1 if fail else (2 if inc else 0)
        probs = gate_lane(load(args.result))
        for p in probs:
            print("PROBLEM\t" + p)
        print("LANE_GATE %s" % ("FAIL" if probs else "PASS"))
        return 1 if probs else 0
    except Exception as e:
        print("INPUT_ERROR %s" % e)
        return 3


if __name__ == "__main__":
    sys.exit(main())
