#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) 멈춤(stuck) 감지기 — rollout jsonl 에서 3종 멈춤 패턴 탐지.

입력(읽기 전용): ~/.codex/sessions/**/*.jsonl  (sqlite/시크릿 미접근)

패턴 (단계 5/12 계약):
  repeat_command  — 동일 도구 호출(이름+정규화 인자)이 연속 --repeat 회 이상
  silent_gap      — 태스크 진행 중(task_started>task_complete) 연속 레코드
                    간격 > --silent-min 분 (턴 사이 유휴는 stuck이 아님)
  read_and_stop   — 세션 미완결(task_started>task_complete) + 마지막 이벤트가
                    읽기성 도구 출력(읽고 멈춤)

정밀도(과거 데이터 측정용 결정적 라벨):
  repeat_command confirmed = run >= --repeat-confirm (기본 5)
  silent_gap     confirmed = gap >= 2 * --silent-min
  read_and_stop  confirmed = 마지막 출력이 읽기성 도구 + 마지막 3개 response_item
                             중 어시스턴트 message 0건
  precision = confirmed / flagged  (라벨 규칙은 이 파일이 유일 기준)

재현성: 같은 입력 = 같은 출력. wall-clock/mtime 비교 없음(--since는 라인 자체
UTC 날짜 기준, dot_scorer.py와 동일 규약).
"""
import argparse
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys

REPEAT_DEFAULT = 3
REPEAT_CONFIRM_DEFAULT = 5
SILENT_MIN_DEFAULT = 15

# 읽기성 명령(인자 텍스트 기준 보수 분류): 상태조회·읽기·검색만. 쓰기 금지어 포함 시 미분류.
READISH_RE = re.compile(
    r"(Get-Content|Get-ChildItem|Select-String|\bcat\b|\btype\b|\bls\b|\bdir\b"
    r"|\brg\b|\bgrep\b|\bgit\s+(status|diff|log|show)\b|read_file|view|"
    r"Invoke-WebRequest|curl.exe?\s+[^-][^\n]*?(GET)|--version|Test-Path)",
    re.IGNORECASE,
)
WRITE_RE = re.compile(
    r"(Set-Content|Out-File|Add-Content|New-Item|Remove-Item|Copy-Item|Move-Item"
    r"|\bmkdir\b|\becho\b[^\n]*>|\bgit\s+(add|commit|push|apply|checkout)\b"
    r"|apply_patch|\bwrite\b|\bedit\b|Set-Location[^\n]*;)",
    re.IGNORECASE,
)


def _parse_ts(s):
    s = (s or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t


def _since_date(s):
    return dt.datetime.strptime(s, "%Y-%m-%d").date() if s else None


def iter_rollout_files(sessions_dir, since_d, files=None):
    if files:
        for p in files:
            if os.path.isfile(p):
                yield p
        return
    for base, _dirs, names in os.walk(sessions_dir):
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(base, name)
            if since_d is not None:
                try:
                    if dt.datetime.fromtimestamp(
                            os.path.getmtime(path)).date() < since_d:
                        continue
                except OSError:
                    continue
            yield path


def _tool_args_text(payload):
    args = payload.get("arguments")
    if isinstance(args, str):
        return args
    if args is not None:
        return json.dumps(args, ensure_ascii=False)
    for k in ("input", "command", "code"):
        v = payload.get(k)
        if isinstance(v, str):
            return v
    return ""


def _sig(payload):
    """도구 호출 정규화 서명: 이름 + 인자 공백압축 sha1(앞 12자)."""
    name = payload.get("name") or payload.get("tool_name") or "?"
    norm = re.sub(r"\s+", " ", _tool_args_text(payload)).strip()
    return name + ":" + hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()[:12]


def _readish(payload):
    atext = _tool_args_text(payload)
    if WRITE_RE.search(atext):
        return False
    name = (payload.get("name") or "").lower()
    if name in ("read_file", "view_file", "read"):
        return True
    return bool(READISH_RE.search(atext))


def scan_file(path, since_d, repeat, repeat_confirm, silent_s):
    """파일 하나 스캔 → (findings, session_stats)."""
    findings = []
    stats = {
        "file": path, "lines": 0, "task_started": 0, "task_complete": 0,
        "tool_calls": 0, "first_ts": None, "last_ts": None,
    }
    prev_ts = None
    open_tasks = 0
    run_sig = None
    run_len = 0
    run_start = None  # (ordinal, ts)
    last_items = []   # 최근 response_item payload.type 최대 3개
    last_call = None  # (payload, ordinal, ts)
    last_output = None  # (payload, ordinal, ts, call_payload)
    try:
        fh = io.open(path, encoding="utf-8", errors="replace")
    except OSError:
        return findings, stats
    with fh:
        for ordinal, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            stats["lines"] += 1
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            ts = _parse_ts(str(rec.get("timestamp", "")))
            if ts is not None and since_d is not None and ts.date() < since_d:
                continue
            if ts is not None:
                if stats["first_ts"] is None:
                    stats["first_ts"] = ts
                stats["last_ts"] = ts
                if prev_ts is not None:
                    gap = (ts - prev_ts).total_seconds()
                    if gap > silent_s and open_tasks > 0:
                        findings.append({
                            "pattern": "silent_gap", "file": path,
                            "line": ordinal,
                            "ts": rec.get("timestamp"),
                            "gap_s": round(gap, 1),
                            "confirmed": gap >= 2 * silent_s,
                        })
                prev_ts = ts
            p = rec.get("payload") or {}
            ptype = p.get("type")
            if ptype == "task_started":
                stats["task_started"] += 1
                open_tasks += 1
            elif ptype == "task_complete":
                stats["task_complete"] += 1
                open_tasks = max(0, open_tasks - 1)
            if rec.get("type") == "response_item":
                last_items.append(ptype)
                last_items = last_items[-3:]
            if ptype in ("function_call", "custom_tool_call"):
                stats["tool_calls"] += 1
                sig = _sig(p)
                if sig == run_sig:
                    run_len += 1
                else:
                    if run_sig is not None and run_len >= repeat:
                        findings.append({
                            "pattern": "repeat_command", "file": path,
                            "line": run_start[0],
                            "ts": run_start[1],
                            "sig": run_sig, "run_len": run_len,
                            "confirmed": run_len >= repeat_confirm,
                        })
                    run_sig, run_len, run_start = sig, 1, (ordinal, rec.get("timestamp"))
                last_call = (p, ordinal, ts)
            else:
                if run_sig is not None and run_len >= repeat:
                    findings.append({
                        "pattern": "repeat_command", "file": path,
                        "line": run_start[0], "ts": run_start[1],
                        "sig": run_sig, "run_len": run_len,
                        "confirmed": run_len >= repeat_confirm,
                    })
                run_sig, run_len, run_start = None, 0, None
                if ptype in ("function_call_output", "custom_tool_call_output"):
                    last_output = (p, ordinal, ts, last_call[0] if last_call else None)
    if run_sig is not None and run_len >= repeat:
        findings.append({
            "pattern": "repeat_command", "file": path,
            "line": run_start[0], "ts": run_start[1],
            "sig": run_sig, "run_len": run_len,
            "confirmed": run_len >= repeat_confirm,
        })
    for k in ("first_ts", "last_ts"):
        if stats[k] is not None:
            stats[k] = stats[k].isoformat()
    # read_and_stop: 세션 미완결 + 마지막 이벤트가 도구 출력
    incomplete = stats["task_started"] > stats["task_complete"]
    if incomplete and stats["task_started"] and last_output is not None:
        _p, o, _t, callp = last_output
        readish = _readish(callp) if callp else False
        no_msg_tail = "message" not in last_items
        findings.append({
            "pattern": "read_and_stop", "file": path, "line": o,
            "ts": _t.isoformat() if _t else None,
            "readish": readish, "tail_no_message": no_msg_tail,
            "confirmed": bool(readish and no_msg_tail),
        })
    return findings, stats


def detect(sessions_dir, since=None, repeat=REPEAT_DEFAULT,
           repeat_confirm=REPEAT_CONFIRM_DEFAULT,
           silent_min=SILENT_MIN_DEFAULT, files=None):
    since_d = _since_date(since)
    silent_s = silent_min * 60
    all_findings = []
    sessions = []
    for path in sorted(iter_rollout_files(sessions_dir, since_d, files)):
        f, st = scan_file(path, since_d, repeat, repeat_confirm, silent_s)
        st["file"] = os.path.relpath(path, sessions_dir).replace("\\", "/") \
            if os.path.isdir(sessions_dir) else os.path.basename(path)
        all_findings.extend(f)
        sessions.append(st)
    by = {}
    for f in all_findings:
        b = by.setdefault(f["pattern"], {"flagged": 0, "confirmed": 0})
        b["flagged"] += 1
        b["confirmed"] += 1 if f.get("confirmed") else 0
    for b in by.values():
        b["precision"] = round(b["confirmed"] / b["flagged"], 4) \
            if b["flagged"] else None
    return {
        "schema": "dotperf-stuck-v1",
        "inputs": {"sessions_dir": sessions_dir, "since": since,
                   "repeat": repeat, "repeat_confirm": repeat_confirm,
                   "silent_min": silent_min,
                   "files": files or []},
        "files_scanned": len(sessions),
        "sessions_with_findings": len({f["file"] for f in all_findings}),
        "incomplete_sessions": sum(
            1 for s in sessions if s["task_started"] > s["task_complete"]),
        "findings_total": len(all_findings),
        "by_pattern": by,
        "sessions": sessions,
        "findings": all_findings,
    }


def one_line(m):
    by = m["by_pattern"]

    def _p(name):
        b = by.get(name, {})
        return "%d/%d" % (b.get("confirmed", 0), b.get("flagged", 0))
    return ("stuck-scan since=%s files=%d sess_flagged=%d incomplete=%d "
            "repeat=%s gap=%s readstop=%s"
            % (m["inputs"]["since"], m["files_scanned"],
               m["sessions_with_findings"], m["incomplete_sessions"],
               _p("repeat_command"), _p("silent_gap"), _p("read_and_stop")))


def render_text(m):
    lines = [one_line(m)]
    for name, b in sorted(m["by_pattern"].items()):
        lines.append("%s: flagged=%d confirmed=%d precision=%s"
                     % (name, b["flagged"], b["confirmed"], b["precision"]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="DOT/Codex 멈춤 감지기 (읽기 전용)")
    home = os.path.expanduser("~")
    ap.add_argument("--sessions-dir",
                    default=os.path.join(home, ".codex", "sessions"))
    ap.add_argument("--file", action="append", default=None,
                    help="단일 jsonl 경로 (반복 가능; sessions-dir 대신)")
    ap.add_argument("--since", default=None, help="YYYY-MM-DD (라인 UTC 날짜)")
    ap.add_argument("--repeat", type=int, default=REPEAT_DEFAULT)
    ap.add_argument("--repeat-confirm", type=int, default=REPEAT_CONFIRM_DEFAULT)
    ap.add_argument("--silent-min", type=int, default=SILENT_MIN_DEFAULT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--line", action="store_true",
                    help="채널용 1줄만 출력")
    ap.add_argument("--out", default=None, help="JSON 결과 저장 경로")
    args = ap.parse_args(argv)
    m = detect(args.sessions_dir, args.since, args.repeat,
               args.repeat_confirm, args.silent_min, args.file)
    if args.out:
        d = os.path.dirname(os.path.abspath(args.out))
        if d:
            os.makedirs(d, exist_ok=True)
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(m, ensure_ascii=False, sort_keys=True,
                                indent=2) + "\n")
    if args.json:
        print(json.dumps(m, ensure_ascii=False, sort_keys=True, indent=2))
    elif args.line:
        print(one_line(m))
    else:
        print(render_text(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
