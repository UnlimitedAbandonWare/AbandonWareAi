#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compaction_audit.py — Codex 세션 rollout jsonl의 압축(compaction) 실측 도구.

읽기 전용: ~/.codex/sessions/<Y>/<M>/*.jsonl 을 파싱해 세션별 압축 지표를 산출한다.
대화 원문·비밀값은 저장하지 않는다 — 크기(bytes)·카운트·sha256-12 해시만 기록한다.

지표 (WP1 계약):
  - 세션별 압축 횟수
  - 압축 직전/직후 input 토큰 (token_usage_record 기준)
  - replacement_history 항목별 크기 (app_context/developer/agents_md/user_*/compaction_blob)
  - 압축 간 간격 (분, 모델 호출 수)
  - 압축 후 첫 5턴(=후속 token_usage_record 5개 창) 동안 같은 파일 재읽기 횟수
  - 압축 직후 HOLD/재질문 신호 카운트

사용:
  python -B tools/codex-context/compaction_audit.py [--sessions-dir PATH] [--days 7]
      [--out-json PATH] [--out-md PATH] [--top 10]
      [--compare BASELINE.json] [--compare-md PATH]
  python -B tools/codex-context/compaction_audit.py --self-test
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tempfile

SCHEMA = "awx.codex-compaction-audit.v1"

# 파일 경로 토큰: 절대(X:\...) 또는 repo 상대(tools/x.py, main/java/..., .agents/...) 확장자 있는 것
PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[\w\-.\\ /]+?\.(?:py|ps1|md|txt|jsonl?|ya?ml|toml|java|kts|js|cjs|ts|tsx|html|css|bat|cmd|gradle|properties|sql|csv|log))"
    r"|(?:\b(?:tools|scripts|main|docs|data|var|src|app|frontend|configs|agent-prompts|__patch_drop__)"
    r"[/\\][\w\-./\\]+?\.(?:py|ps1|md|txt|jsonl?|ya?ml|toml|java|kts|js|cjs|ts|tsx|html|css|bat|cmd|gradle|properties|sql|csv|log))",
    re.IGNORECASE,
)
# HOLD/재질문 신호 (텍스트는 저장하지 않고 클래스 라벨만 기록)
HOLD_SIGNALS = [
    ("hold", re.compile(r"\bHOLD\b", re.IGNORECASE)),
    ("ask_once", re.compile(r"ASK_ONCE", re.IGNORECASE)),
    ("blocked", re.compile(r"\bBLOCKED\b|\bblocked\b")),
    ("reask", re.compile(r"재질문|다시 물|재확인 요청|which (file|option|one)|어느 (파일|쪽)|선택해 ?주")),
]


def _sha12(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:12]


def _norm_path(p: str) -> str:
    return p.replace("/", "\\").strip().lower()


def _loads(line: str):
    try:
        return json.loads(line)
    except Exception:
        return None


def _text_of(item: dict) -> str:
    out = []
    for c in item.get("content") or []:
        if isinstance(c, dict) and isinstance(c.get("text"), str):
            out.append(c["text"])
    return "\n".join(out)


def _classify_replacement(item: dict, text: str) -> str:
    t = item.get("type")
    if t == "compaction":
        return "compaction_blob"
    role = item.get("role")
    head = text[:400]
    if role == "developer":
        if head.startswith("<app-context>"):
            return "app_context"
        if "<multi_agent_" in head:
            return "developer_multi_agent"
        return "developer_other"
    if role == "user":
        if "# AGENTS.md instructions" in head:
            return "agents_md"
        if "Files mentioned by the user" in head:
            return "user_files_mentioned"
        if "<send_user_message" in head:
            return "user_question_reply"
        return "user_other"
    return "other"


def _size_item(item: dict) -> int:
    return len(json.dumps(item, ensure_ascii=False))


def _usage_in(rec: dict):
    u = (rec.get("payload") or {}).get("usage") or {}
    return u.get("input_tokens"), u.get("total_tokens")


def audit_file(path: str) -> dict:
    """단일 rollout jsonl을 스트리밍 파싱해 세션 지표를 만든다."""
    meta = {}
    window = None
    compacted = []      # (ordinal_index, parsed_payload)
    usage = []          # (ordinal_index, input_tokens, total_tokens, ts)
    tool_path_lines = []  # (ordinal_index, [paths])  — custom_tool_call / function_call
    msg_lines = []      # (ordinal_index, role, text_hash, signal_labels)
    parse_errors = 0
    n_lines = 0

    with open(path, "r", encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            n_lines = i + 1
            if '"type"' not in line:
                continue
            j = _loads(line)
            if j is None:
                parse_errors += 1
                continue
            t = j.get("type")
            p = j.get("payload") or {}
            if t == "session_meta":
                meta = p
            elif t == "compacted":
                compacted.append((i, p, j.get("timestamp")))
            elif t == "token_usage_record":
                itok, ttok = _usage_in(j)
                usage.append((i, itok, ttok, j.get("timestamp")))
            elif t == "event_msg" and p.get("type") == "task_started":
                if window is None:
                    window = p.get("model_context_window")
            elif t == "response_item":
                pt = p.get("type")
                if pt in ("custom_tool_call", "function_call"):
                    blob = str(p.get("input") or p.get("arguments") or "")
                    paths = {_norm_path(m.group(0)) for m in PATH_RE.finditer(blob)}
                    if paths:
                        tool_path_lines.append((i, paths))
                elif pt == "message":
                    txt = _text_of(p)
                    labels = [name for name, rx in HOLD_SIGNALS if rx.search(txt)]
                    if labels or p.get("role") in ("user", "assistant"):
                        msg_lines.append((i, p.get("role"), _sha12(txt[:200]), labels))

    ordinals = [u[0] for u in usage]

    def last_usage_before(ord_i):
        prev = [u for u in usage if u[0] < ord_i]
        return prev[-1] if prev else None

    def first_usage_after(ord_i):
        for u in usage:
            if u[0] > ord_i:
                return u
        return None

    def paths_before(ord_i):
        s = set()
        for o, ps in tool_path_lines:
            if o < ord_i:
                s.update(ps)
        return s

    comps = []
    prev_ord = None
    prev_ts = None
    for idx, (ord_i, p, ts) in enumerate(compacted):
        # 압축 직전/시점/직후 input 토큰
        pre_u = last_usage_before(ord_i)
        post_u = first_usage_after(ord_i)
        at_u = ((p.get("latest_token_usage_record") or {}).get("usage") or {})
        # replacement_history 분류·크기
        items = []
        for it in p.get("replacement_history") or []:
            txt = _text_of(it)
            items.append({
                "class": _classify_replacement(it, txt),
                "bytes_json": _size_item(it),
                "bytes_text": len(txt),
            })
        rc = p.get("retained_context") or {}
        retained = {}
        for key in ("user_messages", "assistant_messages", "sender_deliveries"):
            arr = rc.get(key) or []
            retained[key] = {"n": len(arr), "bytes": sum(_size_item(x) for x in arr)}
        # 압축 간 간격
        calls_between = sum(1 for o in ordinals if (prev_ord is None or o > prev_ord) and o < ord_i)
        gap_min = None
        if prev_ts and ts:
            try:
                gap_min = round((_ts(ts) - _ts(prev_ts)).total_seconds() / 60.0, 1)
            except Exception:
                gap_min = None
        # 직후 5턴 창: 다음 token_usage_record 5개까지
        after = [u for u in usage if u[0] > ord_i]
        end_ord = after[4][0] if len(after) >= 5 else (after[-1][0] if after else ord_i)
        seen = paths_before(ord_i)
        rereads = set()
        for o, ps in tool_path_lines:
            if ord_i < o <= end_ord:
                rereads.update(ps & seen)
        hold_labels = sorted({lab for o, _r, _h, labs in msg_lines if ord_i < o <= end_ord for lab in labs})
        hold_n = sum(1 for o, _r, _h, labs in msg_lines if ord_i < o <= end_ord and labs)
        comps.append({
            "index": idx,
            "ordinal": ord_i,
            "at": ts,
            "pre_input_tokens": pre_u[1] if pre_u else None,
            "at_input_tokens": at_u.get("input_tokens"),
            "post_input_tokens": post_u[1] if post_u else None,
            "post_ratio_window": (round(post_u[1] / window, 3) if (post_u and post_u[1] and window) else None),
            "model_calls_since_prev": calls_between,
            "gap_minutes": gap_min,
            "replacement_items": items,
            "replacement_total_bytes": sum(x["bytes_json"] for x in items),
            "retained_context": retained,
            "post5turn_window_end_ordinal": end_ord,
            "post5turn_reread_files": len(rereads),
            "post5turn_reread_sha12": sorted(_sha12(x) for x in rereads),
            "post5turn_hold_signals": hold_n,
            "post5turn_hold_labels": hold_labels,
        })
        prev_ord, prev_ts = ord_i, ts

    last_u = usage[-1] if usage else None
    return {
        "file": os.path.basename(path),
        "path_sha12": _sha12(_norm_path(path)),
        "file_bytes": os.path.getsize(path),
        "lines": n_lines,
        "parse_errors": parse_errors,
        "session_id": meta.get("session_id") or meta.get("id"),
        "cli_version": meta.get("cli_version"),
        "originator": meta.get("originator"),
        "model_context_window": window,
        "model": ((meta.get("payload") or {}).get("model") if isinstance(meta.get("payload"), dict) else None),
        "compaction_count": len(compacted),
        "compactions": comps,
        "usage_records": len(usage),
        "last_input_tokens": last_u[1] if last_u else None,
        "max_input_tokens": max((u[1] or 0) for u in usage) if usage else 0,
        "mtime_utc": dt.datetime.utcfromtimestamp(os.path.getmtime(path)).isoformat() + "Z",
    }


def _ts(s: str) -> dt.datetime:
    s = s.replace("Z", "+00:00")
    try:
        return dt.datetime.fromisoformat(s)
    except ValueError:
        return dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)


def find_sessions(sessions_dir: str, days: int):
    cutoff = dt.datetime.now() - dt.timedelta(days=days)
    out = []
    for root, _dirs, files in os.walk(sessions_dir):
        for name in files:
            if not name.endswith(".jsonl"):
                continue
            p = os.path.join(root, name)
            try:
                if dt.datetime.fromtimestamp(os.path.getmtime(p)) >= cutoff:
                    out.append(p)
            except OSError:
                continue
    return sorted(out)


def aggregate(sessions: list) -> dict:
    n_comp = sum(s["compaction_count"] for s in sessions)
    post_ratios = [c["post_ratio_window"] for s in sessions for c in s["compactions"] if c["post_ratio_window"] is not None]
    blob_bytes = [i["bytes_json"] for s in sessions for c in s["compactions"] for i in c["replacement_items"] if i["class"] == "compaction_blob"]
    agents_bytes = [i["bytes_json"] for s in sessions for c in s["compactions"] for i in c["replacement_items"] if i["class"] == "agents_md"]
    rereads = [c["post5turn_reread_files"] for s in sessions for c in s["compactions"]]
    holds = [c["post5turn_hold_signals"] for s in sessions for c in s["compactions"]]
    def stats(arr):
        if not arr:
            return None
        return {"n": len(arr), "min": min(arr), "max": max(arr), "mean": round(sum(arr) / len(arr), 2)}
    return {
        "sessions_scanned": len(sessions),
        "sessions_with_compactions": sum(1 for s in sessions if s["compaction_count"]),
        "total_compactions": n_comp,
        "post_ratio_window": stats(post_ratios),
        "compaction_blob_bytes": stats(blob_bytes),
        "agents_md_bytes": stats(agents_bytes),
        "post5turn_reread_files": stats(rereads),
        "post5turn_hold_signals": stats(holds),
    }


def render_md(report: dict, top: int) -> str:
    agg = report["aggregate"]
    L = []
    L.append("# Codex compaction baseline")
    L.append("")
    L.append("- generated_at: %s" % report["generated_at_utc"])
    L.append("- sessions_dir: `%s`" % report["sessions_dir"])
    L.append("- days: %s, sessions scanned: %s, with compactions: %s, total compactions: %s"
             % (report["days"], agg["sessions_scanned"], agg["sessions_with_compactions"], agg["total_compactions"]))
    for k in ("post_ratio_window", "compaction_blob_bytes", "agents_md_bytes", "post5turn_reread_files", "post5turn_hold_signals"):
        v = agg.get(k)
        L.append("- %s: %s" % (k, v))
    L.append("")
    L.append("## top %d sessions (by compactions, then size)" % top)
    L.append("")
    L.append("| session | MB | compactions | last_input | pre→post input (per compact) | post5턴 재읽기 | post5턴 HOLD신호 |")
    L.append("|---|---|---|---|---|---|---|")
    ranked = sorted(report["sessions"], key=lambda s: (s["compaction_count"], s["file_bytes"]), reverse=True)[:top]
    for s in ranked:
        sid = (s["session_id"] or s["file"])[:8]
        mb = round(s["file_bytes"] / 1e6, 1)
        pp = "; ".join("%s->%s" % (c["pre_input_tokens"], c["post_input_tokens"]) for c in s["compactions"]) or "-"
        rr = "; ".join(str(c["post5turn_reread_files"]) for c in s["compactions"]) or "-"
        hh = "; ".join(str(c["post5turn_hold_signals"]) for c in s["compactions"]) or "-"
        L.append("| %s | %s | %d | %s | %s | %s | %s |" % (sid, mb, s["compaction_count"], s["last_input_tokens"], pp, rr, hh))
    L.append("")
    return "\n".join(L)


def compare(baseline: dict, current: dict) -> dict:
    """baseline.json과 재측정 결과를 rollout 파일 기준으로 비교한다.

    한 session_id가 파일 회전으로 여러 rollout 파일에 걸칠 수 있으므로
    키는 session_id가 아니라 파일명(감사 단위)이다."""
    base = {os.path.basename(s["file"]): s for s in baseline["sessions"] if s.get("file")}
    cur = {os.path.basename(s["file"]): s for s in current["sessions"] if s.get("file")}
    rows = []
    for sid, cs in sorted(cur.items()):
        bs = base.get(sid)
        rows.append({
            "session_id": cs.get("session_id") or sid, "file": sid,
            "file_id": (re.search(r"-([0-9a-f]{8}-[0-9a-f]{4})", sid) or re.match(r"(.{0,8})", sid)).group(1),
            "status": "new" if bs is None else ("changed" if cs["compaction_count"] != bs["compaction_count"] or cs["file_bytes"] != bs["file_bytes"] else "same"),
            "compactions_before": bs["compaction_count"] if bs else 0,
            "compactions_after": cs["compaction_count"],
            "mean_post_ratio_before": _mean([c["post_ratio_window"] for c in bs["compactions"]]) if bs else None,
            "mean_post_ratio_after": _mean([c["post_ratio_window"] for c in cs["compactions"]]),
            "mean_blob_bytes_before": _mean([i["bytes_json"] for c in bs["compactions"] for i in c["replacement_items"] if i["class"] == "compaction_blob"]) if bs else None,
            "mean_blob_bytes_after": _mean([i["bytes_json"] for c in cs["compactions"] for i in c["replacement_items"] if i["class"] == "compaction_blob"]),
            "mean_rereads_before": _mean([c["post5turn_reread_files"] for c in bs["compactions"]]) if bs else None,
            "mean_rereads_after": _mean([c["post5turn_reread_files"] for c in cs["compactions"]]),
        })
    return {
        "schema": "awx.codex-compaction-compare.v1",
        "generated_at_utc": current["generated_at_utc"],
        "baseline_at_utc": baseline["generated_at_utc"],
        "new_sessions": sum(1 for r in rows if r["status"] == "new"),
        "rows": rows,
        "note": "새 세션이 없으면 개량 효과는 판정 불가(NOT_RUN) — 재개 조건: 새 Codex 세션 1회 이상.",
    }


def _mean(arr):
    vals = [x for x in arr if x is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def render_compare_md(cmp: dict) -> str:
    L = ["# Codex compaction compare", "",
         "- baseline: %s -> now: %s (new_sessions=%d)" % (cmp["baseline_at_utc"], cmp["generated_at_utc"], cmp["new_sessions"]), "",
         "| session | status | compactions | post_ratio | blob_bytes | rereads |", "|---|---|---|---|---|---|"]
    for r in cmp["rows"]:
        L.append("| %s | %s | %s->%s | %s->%s | %s->%s | %s->%s |" % (
            r.get("file_id") or r["session_id"][:8], r["status"],
            r["compactions_before"], r["compactions_after"],
            r["mean_post_ratio_before"], r["mean_post_ratio_after"],
            r["mean_blob_bytes_before"], r["mean_blob_bytes_after"],
            r["mean_rereads_before"], r["mean_rereads_after"]))
    L.append("")
    L.append(cmp["note"])
    return "\n".join(L)


def _self_test() -> int:
    """합성 jsonl로 지표를 검증한다."""
    with tempfile.TemporaryDirectory() as td:
        f = os.path.join(td, "rollout-test.jsonl")
        recs = [
            {"timestamp": "2026-10-12T00:00:00Z", "type": "session_meta", "payload": {"session_id": "s-test", "cli_version": "0.x", "originator": "t"}},
            {"timestamp": "2026-10-12T00:00:01Z", "type": "event_msg", "payload": {"type": "task_started", "model_context_window": 1000}},
            {"timestamp": "2026-10-12T00:01:00Z", "type": "response_item", "payload": {"type": "custom_tool_call", "input": "Get-Content tools/x.py"}},
            {"timestamp": "2026-10-12T00:02:00Z", "type": "token_usage_record", "payload": {"usage": {"input_tokens": 800, "total_tokens": 900}}},
            {"timestamp": "2026-10-12T00:03:00Z", "type": "compacted", "payload": {
                "replacement_history": [
                    {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "<app-context> big"}]},
                    {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "# AGENTS.md instructions for C:\\x"}]},
                    {"type": "compaction", "encrypted_content": "gAAAA" * 100},
                ],
                "retained_context": {"user_messages": [{"text": "a"}], "assistant_messages": [], "sender_deliveries": []},
                "latest_token_usage_record": {"usage": {"input_tokens": 790}},
            }},
            {"timestamp": "2026-10-12T00:04:00Z", "type": "token_usage_record", "payload": {"usage": {"input_tokens": 200, "total_tokens": 210}}},
            {"timestamp": "2026-10-12T00:04:10Z", "type": "response_item", "payload": {"type": "custom_tool_call", "input": "Get-Content tools/x.py"}},
            {"timestamp": "2026-10-12T00:04:20Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "input_text", "text": "HOLD: lease 충돌"}]}},
            {"timestamp": "2026-10-12T00:05:00Z", "type": "token_usage_record", "payload": {"usage": {"input_tokens": 300, "total_tokens": 310}}},
        ]
        with open(f, "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
        s = audit_file(f)
        assert s["compaction_count"] == 1, s
        c = s["compactions"][0]
        assert c["pre_input_tokens"] == 800 and c["at_input_tokens"] == 790 and c["post_input_tokens"] == 200, c
        assert abs(c["post_ratio_window"] - 0.2) < 1e-9, c
        classes = {i["class"] for i in c["replacement_items"]}
        assert {"app_context", "agents_md", "compaction_blob"} <= classes, classes
        assert c["post5turn_reread_files"] == 1, c  # tools/x.py 재읽기
        assert c["post5turn_hold_signals"] >= 1 and "hold" in c["post5turn_hold_labels"], c
        # 세션 원문 미저장 확인: 출력에 텍스트 필드가 없어야 함
        blob = json.dumps(s)
        for ban in ("Get-Content", "HOLD: lease 충돌", "<app-context> big"):
            assert ban not in blob, ban
        print("self-test PASS")
        return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions-dir", default=os.path.join(os.path.expanduser("~"), ".codex", "sessions"))
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--out-json")
    ap.add_argument("--out-md")
    ap.add_argument("--compare", help="기존 baseline.json 경로")
    ap.add_argument("--compare-md")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return _self_test()

    files = find_sessions(args.sessions_dir, args.days)
    sessions = []
    for p in files:
        try:
            sessions.append(audit_file(p))
        except Exception as e:
            sessions.append({"file": os.path.basename(p), "error": type(e).__name__, "compaction_count": 0, "compactions": []})

    report = {
        "schema": SCHEMA,
        "generated_at_utc": dt.datetime.utcnow().isoformat() + "Z",
        "sessions_dir": args.sessions_dir,
        "days": args.days,
        "files": len(files),
        "aggregate": aggregate(sessions),
        "sessions": sessions,
    }

    if args.out_json:
        with open(args.out_json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
    if args.out_md:
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(render_md(report, args.top))
    if not args.out_json and not args.out_md:
        print(json.dumps(report["aggregate"], ensure_ascii=False, indent=1))

    if args.compare:
        with open(args.compare, "r", encoding="utf-8") as fh:
            base = json.load(fh)
        cmp = compare(base, report)
        if args.compare_md:
            with open(args.compare_md, "w", encoding="utf-8") as fh:
                fh.write(render_compare_md(cmp))
        else:
            print(json.dumps(cmp, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
