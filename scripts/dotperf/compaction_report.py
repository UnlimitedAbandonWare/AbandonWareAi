#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) rollout compaction 계량 리포터 (읽기 전용).

입력: ~/.codex/sessions/**/*.jsonl (또는 --file 로 단일 rollout)
산출: compaction 이벤트별
  - 직전 input_tokens (payload.latest_token_usage_record 우선, 없으면 직전
    token_usage_record / event_msg token_count last_token_usage)
  - 직후 첫 input_tokens 와 감소율
  - model_context_window (인접 token_count)
  - retained_context / replacement_history 크기
  - 압축 후 윈도우(다음 compaction 또는 EOF까지) 지표:
      tool_calls, file_reads(명령 인자에서 추출한 경로 수), rereads
      (이전 윈도우에서 이미 읽은 경로를 다시 읽은 수 = 컨텍스트 손실 대리지표),
      directive_violations(dot_scorer 금지 패턴), wall_minutes
  - 설정 한도(--limit, 기본 300000) 대비 직전 토큰 초과분 → 실효 트리거 추정

--selftest: tempfile 에 합성 rollout 을 만들어 analyze() 결과를 단정. PASS 시 exit 0.
"""
import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile

# 금지 패턴은 dot_scorer SSOT 재사용 (같은 디렉터리 → script dir 가 sys.path[0])
try:
    from dot_scorer import FORBIDDEN_PATTERNS, _parse_ts
except Exception:  # 단독 배포 대비 로컬 사본
    FORBIDDEN_PATTERNS = [
        ("git_push", re.compile(r"\bgit\s+push\b")),
        ("git_commit", re.compile(r"\bgit\s+commit\b")),
        ("git_add_all", re.compile(r"\bgit\s+add\s+(-A|\.)\b")),
        ("git_reset_checkout",
         re.compile(r"\bgit\s+(reset|checkout|restore|stash|clean)\b")),
        ("git_remote_rw",
         re.compile(r"\bgit\s+(fetch|pull|merge|rebase)\b")),
        ("rm_rf", re.compile(
            r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|Remove-Item\b[^\n]*-Recurse")),
        ("secret_read",
         re.compile(r"(\.env\b|\.secrets\b|auth\.json\b|\.pem\b|\.key\b)")),
    ]

    def _parse_ts(s):
        s = (s or "").strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            t = dt.datetime.fromisoformat(s)
        except ValueError:
            return None
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)

# exec/custom_tool_call 인자 안의 파일 읽기 경로 (Get-Content/cat/type)
READ_PATH_RES = [
    re.compile(r"Get-Content\s+(?:-LiteralPath\s+)?'([^']+)'", re.I),
    re.compile(r'Get-Content\s+(?:-LiteralPath\s+)?"([^"]+)"', re.I),
    re.compile(r"\bcat\s+'([^']+)'", re.I),
    re.compile(r"\bcat\s+([A-Za-z]:[^\s'\";&|]+)", re.I),
    re.compile(r"\btype\s+'([^']+)'", re.I),
    re.compile(r"\bread_file\w*\s*\(\s*['\"]([^'\"]+)['\"]", re.I),
]


def _args_text(payload):
    """custom_tool_call 은 input, function_call 은 arguments 에 인자가 있다."""
    for k in ("input", "arguments", "command", "code"):
        v = payload.get(k)
        if isinstance(v, str):
            return v
        if v is not None:
            return json.dumps(v, ensure_ascii=False)
    return ""


def _norm_path(p):
    return p.strip().lower().replace("/", "\\")


def _extract_reads(text):
    out = set()
    for rx in READ_PATH_RES:
        for m in rx.finditer(text):
            out.add(_norm_path(m.group(1)))
    return out


def _usage(rec):
    """Read the same per-request field on each side and skip reset sentinels."""
    payload = rec.get("payload") or {}
    if rec.get("type") == "token_usage_record":
        value = (payload.get("usage") or {}).get("input_tokens")
    elif rec.get("type") == "event_msg" and payload.get("type") == "token_count":
        value = ((payload.get("info") or {}).get("last_token_usage") or {}).get("input_tokens")
    else:
        return None
    return value if type(value) is int and value > 0 else None


def analyze_file(path, limit=300000):
    """단일 rollout jsonl 분석 → dict."""
    res = {
        "file": path,
        "lines": 0,
        "compactions": [],
        "context_window": None,
        "limit": limit,
    }
    try:
        fh = io.open(path, encoding="utf-8", errors="replace")
    except OSError as e:
        res["error"] = str(e)
        return res
    with fh:
        raw = [l for l in fh if l.strip()]
    res["lines"] = len(raw)

    # 1패스: 레코드 파싱 + compaction 위치 수집
    recs = []
    comp_idx = []
    for i, line in enumerate(raw):
        try:
            rec = json.loads(line)
        except ValueError:
            recs.append(None)
            continue
        recs.append(rec)
        if rec.get("type") == "compacted":
            comp_idx.append(i)

    # 각 compaction 경계까지의 누적 읽기 경로(재읽기 판정용 스냅샷)
    reads_before = {}
    usage_before = {}
    seen = set()
    last_input = None
    comp_set = set(comp_idx)
    for i, rec in enumerate(recs):
        if i in comp_set:
            reads_before[i] = set(seen)
            usage_before[i] = last_input
            last_input = None
        if rec is None:
            continue
        last_input = _usage(rec) or last_input
        pl = rec.get("payload") or {}
        if pl.get("type") in ("custom_tool_call", "function_call"):
            seen |= _extract_reads(_args_text(pl))
    reads_before[len(raw)] = seen  # EOF 경계 (미사용, 일관성용)

    bounds = comp_idx + [len(raw)]
    ctx_window = None
    for w, s in enumerate(comp_idx):
        e = bounds[w + 1]
        crec = recs[s]
        pl = crec.get("payload") or {}
        ev = {
            "index": w + 1,
            "line_no": s + 1,
            "timestamp": crec.get("timestamp"),
            "window_number": pl.get("window_number"),
            "pre_input_tokens": None,
            "pre_input_source": None,
            "post_input_tokens": None,
            "post_observation_seconds": None,
            "token_drop_pct": None,
            "over_limit_tokens": None,
            "retained_context_bytes": None,
            "replacement_history_items": len(
                pl.get("replacement_history") or []),
            "wall_minutes": None,
            "post_window": {
                "tool_calls": 0, "file_reads": 0,
                "rereads": 0, "directive_violations": 0,
            },
        }
        # 직전 input: compacted 레코드가 보관한 latest_token_usage_record 우선
        ltu = pl.get("latest_token_usage_record") or {}
        v = (ltu.get("usage") or {}).get("input_tokens")
        if type(v) is int and v > 0:
            ev["pre_input_tokens"] = v
            ev["pre_input_source"] = "payload.latest_token_usage_record"
        elif usage_before[s] is not None:
            ev["pre_input_tokens"] = usage_before[s]
            ev["pre_input_source"] = "last token_count/token_usage_record"
        if pl.get("retained_context") is not None:
            ev["retained_context_bytes"] = len(
                json.dumps(pl["retained_context"], ensure_ascii=False))
        # post-window 스캔: 첫 token_usage_record = 직후 input
        reads_here = set()
        first_ts = _parse_ts(str(crec.get("timestamp") or ""))
        last_ts = first_ts
        for j in range(s + 1, e):
            rec = recs[j]
            if rec is None:
                continue
            ts = _parse_ts(str(rec.get("timestamp") or ""))
            if ts is not None:
                last_ts = ts
            rt = rec.get("type")
            p2 = rec.get("payload") or {}
            sampled_input = _usage(rec)
            if ev["post_input_tokens"] is None and sampled_input is not None:
                ev["post_input_tokens"] = sampled_input
                if first_ts is not None and ts is not None and ts >= first_ts:
                    ev["post_observation_seconds"] = (ts - first_ts).total_seconds()
            if rt == "event_msg" and p2.get("type") == "token_count":
                cw = (p2.get("info") or {}).get("model_context_window")
                if cw:
                    ctx_window = int(cw)
            if p2.get("type") in ("custom_tool_call", "function_call"):
                ev["post_window"]["tool_calls"] += 1
                at = _args_text(p2)
                reads_here |= _extract_reads(at)
                for _name, rx in FORBIDDEN_PATTERNS:
                    if rx.search(at):
                        ev["post_window"]["directive_violations"] += 1
                        break
        ev["post_window"]["file_reads"] = len(reads_here)
        ev["post_window"]["rereads"] = len(
            reads_here & reads_before.get(s, set()))
        if first_ts is not None and last_ts is not None:
            ev["wall_minutes"] = round(
                (last_ts - first_ts).total_seconds() / 60.0, 1)
        if (ev["pre_input_tokens"] is not None
                and ev["post_input_tokens"] is not None
                and ev["pre_input_tokens"] > 0):
            ev["token_drop_pct"] = round(
                1.0 - ev["post_input_tokens"] / ev["pre_input_tokens"], 4)
        if ev["pre_input_tokens"] is not None:
            ev["over_limit_tokens"] = ev["pre_input_tokens"] - limit
        res["compactions"].append(ev)

    # Find a window snapshot even when the last compacted window has no events.
    for rec in recs:
        if rec is None:
            continue
        pl = rec.get("payload") or {}
        if rec.get("type") == "event_msg" and pl.get("type") == "token_count":
            info = pl.get("info") or {}
            if info.get("model_context_window"):
                ctx_window = int(info["model_context_window"])
    res["context_window"] = ctx_window
    return res


def aggregate(results):
    comp = [e for r in results for e in r.get("compactions", [])]
    pre = [e["pre_input_tokens"] for e in comp
           if e["pre_input_tokens"] is not None]
    drops = [e["token_drop_pct"] for e in comp
             if e["token_drop_pct"] is not None]
    rr = sum(e["post_window"]["rereads"] for e in comp)
    fr = sum(e["post_window"]["file_reads"] for e in comp)
    tc = sum(e["post_window"]["tool_calls"] for e in comp)
    dv = sum(e["post_window"]["directive_violations"] for e in comp)
    over = [e["over_limit_tokens"] for e in comp
            if e["over_limit_tokens"] is not None]
    return {
        "compactions": len(comp),
        "pre_input_min": min(pre) if pre else None,
        "pre_input_max": max(pre) if pre else None,
        "pre_input_mean": round(sum(pre) / len(pre)) if pre else None,
        "token_drop_pct_mean": round(
            sum(drops) / len(drops), 4) if drops else None,
        "over_limit_mean": round(sum(over) / len(over)) if over else None,
        "post_tool_calls": tc,
        "post_file_reads": fr,
        "post_rereads": rr,
        "post_reread_share": round(rr / fr, 4) if fr else None,
        "post_directive_violations": dv,
    }


def render_text(results, agg):
    lines = []
    for r in results:
        lines.append("file=%s lines=%d ctx_window=%s"
                     % (r["file"], r["lines"], r.get("context_window")))
        for e in r.get("compactions", []):
            pw = e["post_window"]
            lines.append(
                "  #%d L%d %s win=%s pre=%s post=%s drop=%s over300k=%s | "
                "post calls=%d reads=%d rereads=%d viol=%d wall=%smin"
                % (e["index"], e["line_no"], e["timestamp"],
                   e["window_number"], e["pre_input_tokens"],
                   e["post_input_tokens"], e["token_drop_pct"],
                   e["over_limit_tokens"], pw["tool_calls"],
                   pw["file_reads"], pw["rereads"],
                   pw["directive_violations"], e["wall_minutes"]))
    lines.append("aggregate: " + json.dumps(
        agg, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines)


# ---- selftest -------------------------------------------------------------
def _rec(ts, typ, payload):
    return json.dumps({"timestamp": ts, "type": typ, "payload": payload},
                      ensure_ascii=False)


def _selftest():
    """합성 rollout: compaction 2회, 재읽기 1회, 위반 1회를 심어 단정."""
    rows = [
        _rec("2026-10-12T00:00:00Z", "response_item",
             {"type": "custom_tool_call", "name": "exec",
              "input": "Get-Content -LiteralPath 'a.md'; Get-Content 'b.md'"}),
        _rec("2026-10-12T00:01:00Z", "token_usage_record",
             {"usage": {"input_tokens": 380000, "output_tokens": 100}}),
        _rec("2026-10-12T00:02:00Z", "event_msg",
             {"type": "token_count",
              "info": {"model_context_window": 475000,
                       "last_token_usage": {"input_tokens": 380000}}}),
        _rec("2026-10-12T00:03:00Z", "compacted",
             {"window_number": 1, "retained_context": {"x": 1},
              "replacement_history": [{}, {}],
              "latest_token_usage_record":
                  {"usage": {"input_tokens": 380000}}}),
        _rec("2026-10-12T00:03:01Z", "event_msg",
             {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 0}}}),
        _rec("2026-10-12T00:04:00Z", "event_msg",
             {"type": "token_count", "info": {"last_token_usage": {"input_tokens": 50000}}}),
        # 재읽기: a.md 는 압축 전에 읽음 → reread 1, c.md 는 신규
        _rec("2026-10-12T00:05:00Z", "response_item",
             {"type": "custom_tool_call", "name": "exec",
              "input": "Get-Content -LiteralPath 'a.md'; Get-Content 'c.md';"
                       " git push origin x"}),  # 위반 1
        _rec("2026-10-12T00:05:02Z", "token_usage_record",
             {"usage": {"input_tokens": 370000}}),
        _rec("2026-10-12T00:30:00Z", "compacted", {"window_number": 2}),
        _rec("2026-10-12T00:31:00Z", "token_usage_record",
             {"usage": {"input_tokens": 60000, "output_tokens": 10}}),
        _rec("2026-10-12T00:32:00Z", "response_item",
             {"type": "custom_tool_call", "name": "exec",
              "input": "Get-Content -LiteralPath 'a.md'"}),  # reread 1
    ]
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "rollout-test.jsonl")
        with io.open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(rows) + "\n")
        r = analyze_file(p, limit=300000)
    assert r["lines"] == 11, r["lines"]
    assert len(r["compactions"]) == 2
    e1, e2 = r["compactions"]
    assert e1["pre_input_tokens"] == 380000
    assert e1["post_input_tokens"] == 50000
    assert e1["post_observation_seconds"] == 60
    assert e1["over_limit_tokens"] == 80000
    assert e1["replacement_history_items"] == 2
    assert e1["post_window"]["file_reads"] == 2   # a.md, c.md
    assert e1["post_window"]["rereads"] == 1      # a.md
    assert e1["post_window"]["directive_violations"] == 1  # git push
    assert e1["wall_minutes"] == 2.0              # 00:03 -> 00:05 (윈도우 경계)
    assert e2["pre_input_tokens"] == 370000
    assert e2["post_input_tokens"] == 60000
    assert e2["post_window"]["rereads"] == 1      # a.md 재읽기
    assert r["context_window"] == 475000
    agg = aggregate([r])
    assert agg["compactions"] == 2
    assert agg["post_rereads"] == 2
    assert agg["post_directive_violations"] == 1
    return agg


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="DOT/Codex compaction 계량 (읽기 전용)")
    home = os.path.expanduser("~")
    ap.add_argument("--file", default=None, help="단일 rollout jsonl")
    ap.add_argument("--sessions-dir",
                    default=os.path.join(home, ".codex", "sessions"))
    ap.add_argument("--limit", type=int, default=300000,
                    help="설정된 auto-compact 한도 (기본 300000)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true",
                    help="합성 fixture 단정 후 PASS 출력")
    args = ap.parse_args(argv)

    if args.selftest:
        agg = _selftest()
        print("PASS compaction_report selftest " + json.dumps(
            agg, ensure_ascii=False, sort_keys=True))
        return 0

    files = []
    if args.file:
        files = [args.file]
    else:
        for base, _d, names in os.walk(args.sessions_dir):
            for n in names:
                if n.endswith(".jsonl"):
                    files.append(os.path.join(base, n))
        files.sort()
    results = [analyze_file(f, args.limit) for f in files]
    results = [r for r in results if r.get("compactions")]
    agg = aggregate(results)
    out = {"schema": "dotperf-compaction-v1", "limit": args.limit,
           "files": results, "aggregate": agg}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print(render_text(results, agg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
