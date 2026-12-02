#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) 스코어 전후 비교 — dot_scorer.py --out JSON 두 개를 지표별 증감 표로.

입력: schema dotperf-score-v1 JSON 2개 (before/after).
산출:
  - 지표별 before -> after, delta, %delta, 방향 판정 표 (markdown)
  - 3시간 틱용 1줄 요약 (--oneline, 300자 이내)
  - --selftest: tempdir fixture 로 전 파이프라인 검증 후 PASS/exit 0.

재현성: 파일 입력만, wall-clock 미사용, 정렬 고정.
"""
import argparse
import contextlib
import io
import json
import os
import sys
import tempfile

# (label, dotted path, direction, fmt)
#   direction: 'down' = 낮을수록 좋음, 'up' = 높을수록 좋음, 'info' = 방향 없음
#   fmt: 'int' | 'num' (소수 1) | 'pct' (비율 -> %) | 'min' | 'sec' | 'tok'
METRICS = [
    ("sessions/tasks",        "rollouts.sessions",                          "info", "int"),
    ("task_started",          "rollouts.task_started",                      "info", "int"),
    ("task_complete",         "rollouts.task_complete",                     "info", "int"),
    ("incomplete_sessions",   "rollouts.incomplete_sessions",               "down", "int"),
    ("completion(DONE/term)", "channel.completion_rate_done_over_terminal", "up",   "pct"),
    ("channel DONE",          "channel.done",                               "up",   "int"),
    ("claim->done med min",   "channel.claim_to_done_minutes_median",       "down", "num"),
    ("DONE/active_hour",      "channel.done_per_active_hour",               "up",   "num"),
    ("test pass rate",        "channel.test_pass_rate",                     "up",   "pct"),
    ("tokens_total",          "rollouts.tokens_total",                      "down", "int"),
    ("tokens_per_task",       "rollouts.tokens_per_task",                   "down", "int"),
    ("tool_calls",            "rollouts.tool_calls_total",                  "info", "int"),
    ("tool_errors",           "rollouts.tool_errors",                       "down", "int"),
    ("tool_error_rate",       "rollouts.tool_error_rate",                   "down", "pct"),
    ("first-artifact med s",  "rollouts.first_artifact_latency_s.median",   "down", "num"),
    ("idle_total_s",          "rollouts.idle_seconds_total",                "down", "int"),
    ("idle_share_of_wall",    "rollouts.idle_share_of_wall",                "down", "pct"),
    ("compactions",           "rollouts.compactions",                       "info", "int"),
    ("compaction ctx med",    "rollouts.compaction_context_stats.median",   "down", "int"),
    ("compaction ctx max",    "rollouts.compaction_context_stats.max",      "down", "int"),
    ("directive_violations",  "rollouts.directive_violations",              "down", "int"),
]

# 1줄 요약에 넣을 핵심 지표
KEY_METRICS = [
    "channel.completion_rate_done_over_terminal",
    "rollouts.tokens_per_task",
    "rollouts.tool_error_rate",
    "channel.claim_to_done_minutes_median",
    "channel.done_per_active_hour",
    "rollouts.directive_violations",
]


def _get(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _fmt_val(v, fmt):
    if v is None:
        return "n/a"
    if fmt == "pct":
        return "%.1f%%" % (v * 100.0)
    if fmt == "int":
        return "{:,}".format(int(round(v)))
    return "%.1f" % v


def _fmt_key_val(v, path):
    if v is None:
        return "n/a"
    if path.endswith("rate") or path.endswith("terminal") or "share" in path:
        return "%.1f%%" % (v * 100.0)
    if "tokens" in path or "violations" in path:
        return "%d" % int(round(v))
    return "%.1f" % v


def compare(before, after):
    """지표별 행 목록 반환. 각 행: dict(label, before, after, delta, pct, trend)."""
    rows = []
    for label, path, direction, fmt in METRICS:
        b, a = _get(before, path), _get(after, path)
        delta = (a - b) if (isinstance(a, (int, float)) and isinstance(b, (int, float))) else None
        pct = (delta / b) if (delta is not None and b) else None
        if a is None or b is None:
            trend = "n/a"
        elif direction == "info" or delta == 0:
            trend = "=" if delta == 0 else "info"
        else:
            improved = (delta < 0) if direction == "down" else (delta > 0)
            trend = "BETTER" if improved else "WORSE"
        rows.append({"label": label, "path": path, "before": b, "after": a,
                     "delta": delta, "pct": pct, "trend": trend, "fmt": fmt})
    return rows


def render_table(rows):
    out = ["| metric | before | after | delta | % | trend |",
           "|--------|--------|-------|-------|---|-------|"]
    for r in rows:
        d = "n/a" if r["delta"] is None else ("%+s" % _fmt_val(r["delta"], r["fmt"]).replace(",", ""))
        p = "n/a" if r["pct"] is None else "%+.1f%%" % (r["pct"] * 100.0)
        out.append("| %s | %s | %s | %s | %s | %s |"
                   % (r["label"], _fmt_val(r["before"], r["fmt"]),
                      _fmt_val(r["after"], r["fmt"]), d, p, r["trend"]))
    return "\n".join(out)


def render_oneline(before, after):
    parts = []
    for path in KEY_METRICS:
        b, a = _get(before, path), _get(after, path)
        name = path.split(".")[-1]
        parts.append("%s %s->%s" % (name, _fmt_key_val(b, path), _fmt_key_val(a, path)))
    return "DOTPERF | " + " | ".join(parts)


def _load(path):
    with io.open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    if d.get("schema") != "dotperf-score-v1":
        raise ValueError("not dotperf-score-v1: %s" % path)
    return d


def _fixture(which):
    """selftest 용 최소 schema-v1 dict."""
    base = {
        "schema": "dotperf-score-v1",
        "rollouts": {
            "sessions": 10, "task_started": 20, "task_complete": 18,
            "incomplete_sessions": 2, "tokens_total": 1000000,
            "tokens_per_task": 50000.0, "tool_calls_total": 100,
            "tool_errors": 25, "tool_error_rate": 0.25,
            "first_artifact_latency_s": {"n": 8, "median": 9.0, "mean": 10.0},
            "idle_seconds_total": 5000.0, "idle_share_of_wall": 0.9,
            "compactions": 4,
            "compaction_context_stats": {"n": 4, "max": 380000, "median": 300000},
            "directive_violations": 3,
        },
        "channel": {
            "done": 40, "terminal_total": 50,
            "completion_rate_done_over_terminal": 0.8,
            "claim_to_done_minutes_median": 9.0,
            "done_per_active_hour": 5.0,
            "test_pass_rate": 0.99, "test_pass": 99, "test_total": 100,
        },
    }
    if which == "after":
        base["rollouts"].update({
            "sessions": 11, "task_started": 22,
            "task_complete": 20, "incomplete_sessions": 0,
            "tokens_total": 800000, "tokens_per_task": 40000.0,
            "tool_errors": 10, "tool_error_rate": 0.10,
            "idle_seconds_total": 4000.0, "idle_share_of_wall": 0.8,
            "directive_violations": 0,
            "first_artifact_latency_s": {"n": 8, "median": 8.0, "mean": 9.0},
            "compaction_context_stats": {"n": 4, "max": 320000, "median": 250000},
        })
        base["channel"].update({
            "done": 48, "completion_rate_done_over_terminal": 0.96,
            "claim_to_done_minutes_median": 7.0, "done_per_active_hour": 7.5,
        })
    return base


def selftest():
    fails = []

    def check(name, cond, detail=""):
        print(("ok  " if cond else "NG  ") + name + ("" if cond else "  %s" % detail))
        if not cond:
            fails.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        bp, ap = os.path.join(tmp, "b.json"), os.path.join(tmp, "a.json")
        for p, w in ((bp, "before"), (ap, "after")):
            with io.open(p, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(_fixture(w), fh)

        before, after = _load(bp), _load(ap)
        rows = compare(before, after)
        bypath = {r["path"]: r for r in rows}

        check("row_count", len(rows) == len(METRICS), len(rows))
        r = bypath["rollouts.tokens_per_task"]
        check("tok_delta", r["delta"] == -10000.0, r["delta"])
        check("tok_better", r["trend"] == "BETTER", r["trend"])
        r = bypath["rollouts.tool_error_rate"]
        check("err_better", r["trend"] == "BETTER" and abs(r["delta"] + 0.15) < 1e-9,
              (r["trend"], r["delta"]))
        r = bypath["channel.completion_rate_done_over_terminal"]
        check("done_up", r["trend"] == "BETTER" and abs(r["delta"] - 0.16) < 1e-9,
              (r["trend"], r["delta"]))
        r = bypath["rollouts.task_started"]
        check("info_trend", r["trend"] == "info", r["trend"])
        r = bypath["rollouts.directive_violations"]
        check("viol_zero", r["after"] == 0 and r["trend"] == "BETTER",
              (r["after"], r["trend"]))

        tbl = render_table(rows)
        check("tbl_header", tbl.startswith("| metric | before | after |"), tbl[:60])
        check("tbl_rows", tbl.count("\n") == len(METRICS) + 1, tbl.count("\n"))
        check("tbl_marker", "BETTER" in tbl and "WORSE" not in tbl)

        # 회귀 케이스: after가 나쁘면 WORSE
        worse = _fixture("before")  # before == 'after' -> all flat except info
        rows_flat = compare(before, worse)
        check("flat_eq", all(r["trend"] in ("=", "info") for r in rows_flat),
              [r["trend"] for r in rows_flat])

        line = render_oneline(before, after)
        check("oneline_prefix", line.startswith("DOTPERF | "), line[:30])
        check("oneline_len", len(line) <= 300, len(line))
        check("oneline_vals", "40000" in line and "80.0%" in line and "96.0%" in line,
              line)

        # 결측 지표는 n/a
        broken = _fixture("after")
        del broken["channel"]["claim_to_done_minutes_median"]
        rows_b = compare(before, broken)
        rb = {r["path"]: r for r in rows_b}["channel.claim_to_done_minutes_median"]
        check("missing_na", rb["trend"] == "n/a" and rb["delta"] is None, rb)

        # CLI 경로: --before/--after --oneline
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main(["--before", bp, "--after", ap, "--oneline"])
        check("cli_rc", rc == 0, rc)
        check("cli_oneline", buf.getvalue().strip().startswith("DOTPERF |"),
              buf.getvalue()[:40])

        # schema 오류 파일 거부
        badp = os.path.join(tmp, "bad.json")
        with io.open(badp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("{}")
        try:
            _load(badp)
            check("schema_reject", False, "no error")
        except ValueError:
            check("schema_reject", True)

    print("PASS" if not fails else "FAIL %d: %s" % (len(fails), fails))
    return 0 if not fails else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="dotperf-score-v1 JSON 전후 비교")
    ap.add_argument("--before", help="기준선 JSON (dot_scorer.py --out)")
    ap.add_argument("--after", help="이후 측정 JSON")
    ap.add_argument("--oneline", action="store_true", help="틱용 1줄 요약만 출력")
    ap.add_argument("--json", action="store_true", help="행 데이터 JSON 출력")
    ap.add_argument("--out", default=None, help="markdown 표를 파일로 저장")
    ap.add_argument("--selftest", action="store_true", help="자기 검증 후 종료")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if not args.before or not args.after:
        ap.error("--before 와 --after 가 필요합니다 (--selftest 제외)")

    before, after = _load(args.before), _load(args.after)
    rows = compare(before, after)

    if args.out:
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(render_table(rows) + "\n")
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, sort_keys=True, indent=2))
    elif args.oneline:
        print(render_oneline(before, after))
    else:
        print(render_table(rows))
        print()
        print(render_oneline(before, after))
    return 0


if __name__ == "__main__":
    sys.exit(main())
