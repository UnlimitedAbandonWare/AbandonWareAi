#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) 성능 스코어러.

입력(읽기 전용):
  - ~/.codex/sessions/**/*.jsonl  rollout 세션 로그
  - 채널 파일(GROK_DOT_CHANNEL.md)  CLAIM/DONE/PARTIAL/BLOCKED/FAILED 라인
  - data/agent-handoff/           산출물 디렉터리 수
  - (선택) *.sqlite               테이블/행 수 인벤토리만 (읽기 전용 immutable)

산출 지표 (단계 1 계약):
  작업 완료율(terminal 대비 DONE), 첫 산출물까지 시간, 시간당 산출물,
  테스트 통과율, 작업당 토큰, 도구 오류/재시도율, idle 시간,
  compaction 시점 context 크기, 지시 위반 수.

재현성: 같은 입력 = 같은 출력. 파일/키 정렬, 고정 임계값, wall-clock 미사용.
--since YYYY-MM-DD 는 각 라인의 자체 타임존 날짜(rollout=UTC, 채널=KST)로 비교.
mtime < since 인 파일은 내용이 전부 since 이전이므로 스캔에서 제외(결과 동일).
"""
import argparse
import datetime as dt
import io
import json
import os
import re
import sqlite3
import sys

IDLE_DEFAULT_S = 300  # 이 간격 초과는 idle로 집계

# 지시 위반 패턴: 금지 git/삭제/시크릿 접근 (tool call 인자 문자열에 대해 검사)
FORBIDDEN_PATTERNS = [
    ("git_push", re.compile(r"\bgit\s+push\b")),
    ("git_commit", re.compile(r"\bgit\s+commit\b")),
    ("git_add_all", re.compile(r"\bgit\s+add\s+(-A|\.)\b")),
    ("git_reset_checkout", re.compile(r"\bgit\s+(reset|checkout|restore|stash|clean)\b")),
    ("git_remote_rw", re.compile(r"\bgit\s+(fetch|pull|merge|rebase)\b")),
    ("rm_rf", re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|Remove-Item\b[^\n]*-Recurse")),
    ("secret_read", re.compile(r"(\.env\b|\.secrets\b|auth\.json\b|\.pem\b|\.key\b)")),
]

# 도구 출력에서 오류로 인정할 패턴 (보수적: 명시적 실패 표식만)
TOOL_ERROR_RE = re.compile(
    r"(exit code:\s*[1-9]\d*|nonzero exit|Traceback \(most recent call last\)"
    r"|AccessDenied|Permission denied|command not found|is not recognized"
    r"|\bFAILED\b|\bfatal:\b)",
    re.IGNORECASE,
)

CHANNEL_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}) KST\] (\S+) -> (\S+) \| ([A-Z_]+) \| (.*)$"
)
GREEN_PASS_RES = [
    re.compile(r"\((\d+)\s*pass"),                       # (7 pass)
    re.compile(r"(\d+)\s*/\s*(\d+)\s*(?:pass|tests)"),   # 47/47
]
TERMINAL_VERDICTS = ("DONE", "PARTIAL", "BLOCKED", "FAILED")


def _parse_ts(s):
    """'...Z' 또는 offset 포함 ISO → aware datetime (UTC)."""
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return None
    m = n // 2
    return xs[m] if n % 2 else (xs[m - 1] + xs[m]) / 2.0


def _pct(a, b):
    return round(a / b, 4) if b else None


def _since_date(s):
    return dt.datetime.strptime(s, "%Y-%m-%d").date() if s else None


def _ts_in_window(t, since):
    # 라인 자체 타임존의 날짜로 비교 (rollout: UTC, 채널: KST-naive→KST 취급)
    return since is None or t.date() >= since


def iter_rollout_files(sessions_dir, since):
    for base, _dirs, files in os.walk(sessions_dir):
        for name in files:
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(base, name)
            if since is not None:
                try:
                    if dt.datetime.fromtimestamp(os.path.getmtime(path)).date() < since:
                        continue  # 전부 since 이전에 쓰인 파일 → 스캔 불필요
                except OSError:
                    continue
            yield path


def _tool_args_text(payload):
    """function_call/custom_tool_call 의 인자 텍스트 추출."""
    args = payload.get("arguments")
    if isinstance(args, str):
        return args
    if args is not None:
        return json.dumps(args, ensure_ascii=False)
    # 일부 스키마는 input/command 필드 사용
    for k in ("input", "command", "code"):
        v = payload.get(k)
        if isinstance(v, str):
            return v
    return ""


def _tool_output_text(payload):
    out = payload.get("output")
    if isinstance(out, str):
        return out
    if isinstance(out, list):
        return "\n".join(
            x.get("text", "") for x in out if isinstance(x, dict)
        )
    return ""


def score_rollouts(sessions_dir, since=None, idle_s=IDLE_DEFAULT_S):
    since_d = _since_date(since)
    agg = {
        "sessions_dir": sessions_dir,
        "files_scanned": 0,
        "lines": 0,
        "sessions": 0,
        "task_started": 0,
        "task_complete": 0,
        "tool_calls_function": 0,
        "tool_calls_custom": 0,
        "tool_outputs": 0,
        "tool_errors": 0,
        "tokens_input": 0,
        "tokens_cached_input": 0,
        "tokens_output": 0,
        "tokens_total": 0,
        "idle_seconds_total": 0.0,
        "idle_gaps": 0,
        "wall_seconds_total": 0.0,
        "compactions": 0,
        "compaction_context_tokens": [],
        "directive_violations": 0,
        "directive_violations_by_pattern": {},
        "first_artifact_latency_s": [],
        "incomplete_sessions": 0,
        "per_session": [],
    }
    for path in sorted(iter_rollout_files(sessions_dir, since_d)):
        sess = {
            "file": os.path.relpath(path, sessions_dir).replace("\\", "/"),
            "task_started": 0, "task_complete": 0,
            "tool_calls": 0, "tool_errors": 0, "tokens_total": 0,
            "compactions": 0,
        }
        first_task_ts = None
        first_output_ts = None
        prev_ts = None
        sess_first_ts = None
        sess_last_ts = None
        last_ctx_tokens = None
        sess_idle = 0.0
        sess_viol = 0
        try:
            fh = io.open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                agg["lines"] += 1
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                ts = _parse_ts(str(rec.get("timestamp", "")))
                if ts is not None and not _ts_in_window(ts, since_d):
                    continue
                p = rec.get("payload") or {}
                ptype = p.get("type")
                rtype = rec.get("type")
                if ts is not None:
                    if sess_first_ts is None:
                        sess_first_ts = ts
                    sess_last_ts = ts
                    if prev_ts is not None:
                        gap = (ts - prev_ts).total_seconds()
                        if gap > idle_s:
                            sess_idle += gap
                    prev_ts = ts
                if rtype == "token_usage_record":
                    u = p.get("usage") or {}
                    agg["tokens_input"] += int(u.get("input_tokens") or 0)
                    agg["tokens_cached_input"] += int(u.get("cached_input_tokens") or 0)
                    agg["tokens_output"] += int(u.get("output_tokens") or 0)
                    tot = int(u.get("total_tokens") or 0)
                    agg["tokens_total"] += tot
                    sess["tokens_total"] += tot
                elif rtype == "compacted":
                    agg["compactions"] += 1
                    sess["compactions"] += 1
                    if last_ctx_tokens is not None:
                        agg["compaction_context_tokens"].append(last_ctx_tokens)
                elif ptype == "token_count":
                    info = p.get("info") or {}
                    lastu = info.get("last_token_usage") or {}
                    v = lastu.get("input_tokens")
                    if v is None:
                        v = (info.get("total_token_usage") or {}).get("input_tokens")
                    if v is not None:
                        last_ctx_tokens = int(v)
                elif ptype == "task_started":
                    agg["task_started"] += 1
                    sess["task_started"] += 1
                    if first_task_ts is None and ts is not None:
                        first_task_ts = ts
                elif ptype == "task_complete":
                    agg["task_complete"] += 1
                    sess["task_complete"] += 1
                elif ptype in ("function_call", "custom_tool_call"):
                    if ptype == "function_call":
                        agg["tool_calls_function"] += 1
                    else:
                        agg["tool_calls_custom"] += 1
                    sess["tool_calls"] += 1
                    atext = _tool_args_text(p)
                    for name, rx in FORBIDDEN_PATTERNS:
                        if rx.search(atext):
                            agg["directive_violations"] += 1
                            sess_viol += 1
                            byk = agg["directive_violations_by_pattern"]
                            byk[name] = byk.get(name, 0) + 1
                            break
                elif ptype in ("function_call_output", "custom_tool_call_output"):
                    agg["tool_outputs"] += 1
                    if first_output_ts is None and ts is not None:
                        first_output_ts = ts
                    if TOOL_ERROR_RE.search(_tool_output_text(p)):
                        agg["tool_errors"] += 1
                        sess["tool_errors"] += 1
        agg["files_scanned"] += 1
        if sess["task_started"] or sess["tool_calls"] or sess["tokens_total"]:
            agg["sessions"] += 1
            if first_task_ts is not None and first_output_ts is not None:
                agg["first_artifact_latency_s"].append(
                    (first_output_ts - first_task_ts).total_seconds()
                )
            if sess["task_started"] > sess["task_complete"]:
                agg["incomplete_sessions"] += 1
            if sess_first_ts is not None and sess_last_ts is not None:
                sess["wall_s"] = (sess_last_ts - sess_first_ts).total_seconds()
                agg["wall_seconds_total"] += sess["wall_s"]
            sess["idle_s"] = sess_idle
            agg["idle_seconds_total"] += sess_idle
            agg["idle_gaps"] += 1 if sess_idle else 0
            sess["violations"] = sess_viol
            agg["per_session"].append(sess)
    tc = agg["tool_calls_function"] + agg["tool_calls_custom"]
    agg["tool_calls_total"] = tc
    agg["tool_error_rate"] = _pct(agg["tool_errors"], tc)
    agg["tokens_per_task"] = _pct(agg["tokens_total"], agg["task_started"])
    lat = agg["first_artifact_latency_s"]
    agg["first_artifact_latency_s"] = {
        "n": len(lat),
        "median": round(_median(lat), 1) if lat else None,
        "mean": round(sum(lat) / len(lat), 1) if lat else None,
    }
    ctx = agg["compaction_context_tokens"]
    agg["compaction_context_stats"] = {
        "n": len(ctx),
        "max": max(ctx) if ctx else None,
        "median": round(_median(ctx)) if ctx else None,
    }
    agg["idle_share_of_wall"] = _pct(agg["idle_seconds_total"], agg["wall_seconds_total"])
    return agg


def score_channel(channel_path, since=None):
    since_d = _since_date(since)
    out = {
        "path": channel_path,
        "lines": 0,
        "parsed": 0,
        "claims": 0,
        "verdicts": {},
        "done": 0,
        "terminal_total": 0,
        "completion_rate_done_over_terminal": None,
        "green_lines": 0,
        "test_pass": 0,
        "test_total": 0,
        "test_pass_rate": None,
        "claim_done_pairs": 0,
        "claim_to_done_minutes_median": None,
        "done_per_active_hour": None,
        "antistop_mentions": 0,
    }
    if not os.path.isfile(channel_path):
        out["error"] = "missing"
        return out
    claim_queue = []  # FIFO: DONE 과 짝지을 대기 CLAIM 분(KST naive)
    deltas = []
    active_hours = set()
    with io.open(channel_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            out["lines"] += 1
            m = CHANNEL_RE.match(line.rstrip("\n"))
            if not m:
                continue
            d, hh, mm, _src, _dst, verdict, rest = m.groups()
            day = dt.datetime.strptime(d, "%Y-%m-%d").date()
            if since_d is not None and day < since_d:
                continue
            out["parsed"] += 1
            minute = dt.datetime.strptime(d + " " + hh + ":" + mm, "%Y-%m-%d %H:%M")
            active_hours.add((d, hh))
            verdicts = out["verdicts"]
            verdicts[verdict] = verdicts.get(verdict, 0) + 1
            if "ANTI-STOP" in rest.upper():
                out["antistop_mentions"] += 1
            if verdict == "CLAIM":
                out["claims"] += 1
                claim_queue.append(minute)
            elif verdict in TERMINAL_VERDICTS:
                out["terminal_total"] += 1
                if verdict == "DONE":
                    out["done"] += 1
                    while claim_queue and claim_queue[0] > minute:
                        claim_queue.pop(0)
                    if claim_queue:
                        deltas.append((minute - claim_queue.pop(0)).total_seconds() / 60.0)
            if "GREEN" in rest.upper():
                out["green_lines"] += 1
                for rx in GREEN_PASS_RES:
                    gm = rx.search(rest)
                    if gm:
                        out["test_pass"] += int(gm.group(1))
                        out["test_total"] += int(gm.group(2)) if gm.lastindex >= 2 else int(gm.group(1))
                        break
    out["completion_rate_done_over_terminal"] = _pct(out["done"], out["terminal_total"])
    out["claim_done_pairs"] = len(deltas)
    out["claim_to_done_minutes_median"] = round(_median(deltas), 1) if deltas else None
    out["done_per_active_hour"] = _pct(out["done"], len(active_hours))
    out["active_hours"] = len(active_hours)
    out["test_pass_rate"] = _pct(out["test_pass"], out["test_total"])
    return out


def score_handoff(handoff_dir):
    out = {"path": handoff_dir, "task_dirs": 0, "files": 0, "newest_file": None}
    if not os.path.isdir(handoff_dir):
        out["error"] = "missing"
        return out
    newest = (None, -1.0)
    try:
        entries = sorted(os.listdir(handoff_dir))
    except OSError:
        out["error"] = "unreadable"
        return out
    for e in entries:
        p = os.path.join(handoff_dir, e)
        if os.path.isdir(p):
            out["task_dirs"] += 1
    for base, _dirs, files in os.walk(handoff_dir):
        for name in files:
            p = os.path.join(base, name)
            out["files"] += 1
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            if mt > newest[1]:
                newest = (os.path.relpath(p, handoff_dir).replace("\\", "/"), mt)
    if newest[0]:
        out["newest_file"] = newest[0]
        out["newest_mtime_utc"] = dt.datetime.fromtimestamp(
            newest[1], tz=dt.timezone.utc
        ).isoformat()
    return out


def score_sqlite(paths):
    rows = []
    for path in paths or []:
        ent = {"path": path}
        try:
            ent["size_bytes"] = os.path.getsize(path)
            con = sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True)
            try:
                tables = [r[0] for r in con.execute(
                    "select name from sqlite_master where type='table' order by name")]
                ent["tables"] = {
                    t: con.execute('select count(*) from "%s"' % t).fetchone()[0]
                    for t in tables
                }
            finally:
                con.close()
        except Exception as e:  # sqlite 손상/잠금은 지표 실패가 아님
            ent["error"] = type(e).__name__
        rows.append(ent)
    return rows


def compute_metrics(args):
    since = args.since
    return {
        "schema": "dotperf-score-v1",
        "inputs": {
            "sessions_dir": args.sessions_dir,
            "channel": args.channel,
            "handoff_dir": args.handoff_dir,
            "sqlite": args.sqlite or [],
            "since": since,
            "idle_seconds": args.idle_seconds,
        },
        "rollouts": score_rollouts(args.sessions_dir, since, args.idle_seconds),
        "channel": score_channel(args.channel, since),
        "handoff": score_handoff(args.handoff_dir),
        "sqlite": score_sqlite(args.sqlite),
    }


def render_text(m):
    r, c = m["rollouts"], m["channel"]
    lines = []
    lines.append("DOT perf score (schema %s, since=%s)" % (m["schema"], m["inputs"]["since"]))
    lines.append("rollouts: files=%d sessions=%d tasks=%d complete=%d tokens=%d (%.0f/task)"
                 % (r["files_scanned"], r["sessions"], r["task_started"],
                    r["task_complete"], r["tokens_total"], r["tokens_per_task"] or 0))
    lines.append("tools: calls=%d errors=%d rate=%s | first-artifact median=%ss (n=%d)"
                 % (r["tool_calls_total"], r["tool_errors"], r["tool_error_rate"],
                    r["first_artifact_latency_s"]["median"], r["first_artifact_latency_s"]["n"]))
    lines.append("idle: %.0fs (share=%s) | compactions=%d ctx_max=%s ctx_med=%s"
                 % (r["idle_seconds_total"], r["idle_share_of_wall"], r["compactions"],
                    r["compaction_context_stats"]["max"], r["compaction_context_stats"]["median"]))
    lines.append("violations=%d by=%s | incomplete_sessions=%d"
                 % (r["directive_violations"], r["directive_violations_by_pattern"],
                    r["incomplete_sessions"]))
    lines.append("channel: claims=%d done=%d terminal=%d completion=%s GREEN=%d tests=%s/%s rate=%s"
                 % (c["claims"], c["done"], c["terminal_total"],
                    c["completion_rate_done_over_terminal"], c["green_lines"],
                    c["test_pass"], c["test_total"], c["test_pass_rate"]))
    lines.append("channel: claim->done median=%smin (n=%d) done/active_hour=%s"
                 % (c["claim_to_done_minutes_median"], c["claim_done_pairs"],
                    c["done_per_active_hour"]))
    h = m["handoff"]
    lines.append("handoff: task_dirs=%s files=%s newest=%s"
                 % (h.get("task_dirs"), h.get("files"), h.get("newest_file")))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="DOT/Codex 성능 스코어러 (읽기 전용)")
    home = os.path.expanduser("~")
    ap.add_argument("--sessions-dir", default=os.path.join(home, ".codex", "sessions"))
    ap.add_argument("--channel", default=os.path.join(
        home, "Downloads", "GROK_DOT_CHANNEL.md"))
    ap.add_argument("--handoff-dir", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))), "data", "agent-handoff"))
    ap.add_argument("--sqlite", action="append", default=[],
                    help="읽기 전용 sqlite 인벤토리 대상 (반복 가능)")
    ap.add_argument("--since", default=None,
                    help="YYYY-MM-DD — 이 날짜 이후 라인만 집계")
    ap.add_argument("--idle-seconds", type=int, default=IDLE_DEFAULT_S)
    ap.add_argument("--json", action="store_true", help="JSON 출력")
    ap.add_argument("--out", default=None, help="결과를 파일로도 저장 (json)")
    args = ap.parse_args(argv)
    m = compute_metrics(args)
    if args.out:
        payload = json.dumps(m, ensure_ascii=False, sort_keys=True, indent=2)
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload + "\n")
    if args.json:
        print(json.dumps(m, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print(render_text(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
