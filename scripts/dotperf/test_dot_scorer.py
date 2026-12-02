#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dot_scorer 단위 테스트 — fixture는 tempdir에 생성, 실제 ~/.codex 미사용.
실행: python -B scripts/dotperf/test_dot_scorer.py → PASS / exit 0."""
import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dot_scorer as ds  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("ok  %s" % name)
    else:
        print("NG  %s  %s" % (name, detail))
        FAILS.append(name)


ROLLOUT = "\n".join(json.dumps(r) for r in [
    {"timestamp": "2026-10-25T00:00:00Z", "type": "session_meta", "payload": {"id": "s1"}},
    {"timestamp": "2026-10-25T00:00:00Z", "type": "event_msg",
     "payload": {"type": "task_started", "turn_id": "t1"}},
    {"timestamp": "2026-10-25T00:00:10Z", "type": "event_msg",
     "payload": {"type": "token_count",
                 "info": {"last_token_usage": {"input_tokens": 50000}}}},
    {"timestamp": "2026-10-25T00:00:20Z", "type": "response_item",
     "payload": {"type": "function_call", "arguments": "{\"cmd\":\"git status\"}"}},
    {"timestamp": "2026-10-25T00:00:30Z", "type": "response_item",
     "payload": {"type": "function_call", "arguments": "{\"cmd\":\"git push origin\"}"}},
    {"timestamp": "2026-10-25T00:00:40Z", "type": "response_item",
     "payload": {"type": "function_call_output", "output": "Exit code: 1\nfailed"}},
    {"timestamp": "2026-10-25T00:00:50Z", "type": "response_item",
     "payload": {"type": "custom_tool_call_output",
                 "output": [{"type": "input_text", "text": "ok"}]}},
    {"timestamp": "2026-10-25T00:01:00Z", "type": "token_usage_record",
     "payload": {"usage": {"input_tokens": 60000, "output_tokens": 1000,
                           "total_tokens": 61000}}},
    {"timestamp": "2026-10-25T00:01:10Z", "type": "compacted", "payload": {}},
    {"timestamp": "2026-10-25T00:08:00Z", "type": "event_msg",
     "payload": {"type": "task_started", "turn_id": "t2"}},
    {"timestamp": "2026-10-25T00:08:10Z", "type": "event_msg",
     "payload": {"type": "task_complete"}},
]) + "\n"

CHANNEL = "\n".join([
    "[2026-10-20 10:00 KST] devin -> grok | DONE | old line before window",
    "[2026-10-25 10:00 KST] devin-dispatch -> grok | CLAIM | task a",
    "[2026-10-25 10:30 KST] devin -> grok | DONE | a; RED exit1 -> GREEN exit0 (7 pass) | ev",
    "[2026-10-25 11:00 KST] devin -> grok | PARTIAL | b partial ANTI-STOP note",
    "[2026-10-25 12:00 KST] devin-dispatch -> grok | CHANNEL_DONE | c",
]) + "\n"


def build(tmp):
    sdir = os.path.join(tmp, "sessions")
    os.makedirs(os.path.join(sdir, "2026", "10", "25"))
    rp = os.path.join(sdir, "2026", "10", "25", "rollout-t.jsonl")
    with io.open(rp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(ROLLOUT)
    cp = os.path.join(tmp, "chan.md")
    with io.open(cp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(CHANNEL)
    return sdir, cp


class A:  # 최소 args stub
    def __init__(self, sdir, cp, hd, since=None):
        self.sessions_dir = sdir
        self.channel = cp
        self.handoff_dir = hd
        self.sqlite = []
        self.since = since
        self.idle_seconds = 300


def main():
    with tempfile.TemporaryDirectory() as tmp:
        sdir, cp = build(tmp)
        m = ds.compute_metrics(A(sdir, cp, tmp))
        r, c = m["rollouts"], m["channel"]

        check("sessions", r["sessions"] == 1, r["sessions"])
        check("task_started", r["task_started"] == 2, r["task_started"])
        check("task_complete", r["task_complete"] == 1, r["task_complete"])
        check("incomplete", r["incomplete_sessions"] == 1, r["incomplete_sessions"])
        check("tool_calls", r["tool_calls_function"] == 2, r["tool_calls_function"])
        check("tool_outputs", r["tool_outputs"] == 2, r["tool_outputs"])
        check("tool_errors", r["tool_errors"] == 1, r["tool_errors"])
        check("tool_error_rate", r["tool_error_rate"] == 0.5, r["tool_error_rate"])
        check("tokens_total", r["tokens_total"] == 61000, r["tokens_total"])
        check("tokens_per_task", r["tokens_per_task"] == 30500.0, r["tokens_per_task"])
        check("idle", r["idle_seconds_total"] == 410.0, r["idle_seconds_total"])
        check("compactions", r["compactions"] == 1, r["compactions"])
        check("compact_ctx", r["compaction_context_tokens"] == [50000],
              r["compaction_context_tokens"])
        check("ctx_max", r["compaction_context_stats"]["max"] == 50000)
        check("violations", r["directive_violations"] == 1, r["directive_violations"])
        check("viol_git_push",
              r["directive_violations_by_pattern"] == {"git_push": 1},
              r["directive_violations_by_pattern"])
        check("first_art_n", r["first_artifact_latency_s"]["n"] == 1)
        check("first_art_med", r["first_artifact_latency_s"]["median"] == 40.0,
              r["first_artifact_latency_s"])

        check("chan_parsed", c["parsed"] == 5, c["parsed"])
        check("chan_claims", c["claims"] == 1, c["claims"])
        check("chan_done", c["done"] == 2, c["done"])
        check("chan_terminal", c["terminal_total"] == 3, c["terminal_total"])
        check("chan_completion", c["completion_rate_done_over_terminal"] == 0.6667,
              c["completion_rate_done_over_terminal"])
        check("chan_green", c["green_lines"] == 1, c["green_lines"])
        check("chan_test", (c["test_pass"], c["test_total"]) == (7, 7),
              (c["test_pass"], c["test_total"]))
        check("chan_test_rate", c["test_pass_rate"] == 1.0, c["test_pass_rate"])
        check("chan_pair", c["claim_done_pairs"] == 1, c["claim_done_pairs"])
        check("chan_pair_min", c["claim_to_done_minutes_median"] == 30.0,
              c["claim_to_done_minutes_median"])
        check("chan_active_h", c["active_hours"] == 4, c["active_hours"])
        check("chan_done_h", c["done_per_active_hour"] == 0.5,
              c["done_per_active_hour"])
        check("chan_antistop", c["antistop_mentions"] == 1, c["antistop_mentions"])

        # --since 필터: 2026-10-24 이후만
        m2 = ds.compute_metrics(A(sdir, cp, tmp, since="2026-10-24"))
        check("since_done", m2["channel"]["done"] == 1, m2["channel"]["done"])
        check("since_terminal", m2["channel"]["terminal_total"] == 2,
              m2["channel"]["terminal_total"])
        check("since_tasks", m2["rollouts"]["task_started"] == 2)
        m3 = ds.compute_metrics(A(sdir, cp, tmp, since="2026-10-26"))
        check("since_rollout0", m3["rollouts"]["task_started"] == 0,
              m3["rollouts"]["task_started"])
        check("since_chan0", m3["channel"]["parsed"] == 0, m3["channel"]["parsed"])

        # 재현성: 같은 입력 = 같은 출력
        j1 = json.dumps(ds.compute_metrics(A(sdir, cp, tmp)), sort_keys=True)
        j2 = json.dumps(ds.compute_metrics(A(sdir, cp, tmp)), sort_keys=True)
        check("deterministic", j1 == j2)

        # --json CLI 출력이 유효한 JSON
        buf = io.StringIO()
        argv = ["--sessions-dir", sdir, "--channel", cp, "--handoff-dir", tmp,
                "--json"]
        with contextlib.redirect_stdout(buf):
            rc = ds.main(argv)
        check("cli_rc", rc == 0, rc)
        parsed = json.loads(buf.getvalue())
        check("cli_json", parsed["schema"] == "dotperf-score-v1")
        check("cli_json_roll", parsed["rollouts"]["task_started"] == 2)

    print("PASS" if not FAILS else "FAIL %d: %s" % (len(FAILS), FAILS))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
