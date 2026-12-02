#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT 큰 도구 출력 계량기 (dotperf 3/12).

읽기 전용: ~/.codex/sessions/**/rollout-*.jsonl 의 "한 줄" 레코드 중
threshold(기본 20KB) 초과분을 페이로드 종류·명령·파일 기준으로 분류한다.

분류 버킷:
  bootstrap/session_meta        세션 메타(베이스 지시문) — 1회성
  bootstrap/instructions        developer/AGENTS.md 지시문 메시지
  context/world_state           월드 스테이트 재스냅샷(AGENTS.md 전문 포함)
  context/compaction_snapshot   compacted replacement_history 통째 저장
  tool_output/<tool>@<sig>      function/custom_tool_call_output, 호출 인자로 명령 분류
  item_completed/<item.type>    UI 레벨 완료 레코드(CommandExecution은 출력 이중 저장)

명령 시그니처(sig): Get-Content/cat/type->file_dump, rg/Select-String->search,
python->python, gradle->gradle, git->git, Get-ChildItem/dir->listing,
웹호출->web, 그 외->other:<첫토큰>.

절감 추정: bytes/4 ≈ 토큰. 'Warning: truncated output (original token count: N)'
있으면 N을 실제 입력비용으로 사용. 대안별 절감률은 ALT_TABLE 비율.

재현성: 같은 입력 = 같은 출력(정렬 고정, wall-clock 미사용).
"""
import argparse
import collections
import io
import json
import os
import re
import sys

THRESHOLD_DEFAULT = 20480
BYTES_PER_TOKEN = 4.0  # 경험칙 추정치

TRUNC_RE = re.compile(r"original token count:\s*(\d+)")
CMD_RULES = [
    ("file_dump", re.compile(
        r"Get-Content\b|\bcat\b|\btype\b|out_peek|Select-Object[^\n]*-Skip",
        re.IGNORECASE)),
    ("search", re.compile(
        r"\brg\b|Select-String\b|findstr\b|\bgrep\b", re.IGNORECASE)),
    ("python", re.compile(r"\bpython(?:\.exe)?\b", re.IGNORECASE)),
    ("gradle", re.compile(r"gradlew|gradle\b", re.IGNORECASE)),
    ("git", re.compile(r"\bgit\b", re.IGNORECASE)),
    ("listing", re.compile(
        r"Get-ChildItem\b|\bdir\b|\bls\b|tree\b", re.IGNORECASE)),
    ("web", re.compile(
        r"Invoke-(?:WebRequest|RestMethod)\b|\bcurl\b|Invoke-",
        re.IGNORECASE)),
    ("db", re.compile(r"sqlite|db_agent|jdbc", re.IGNORECASE)),
    ("test", re.compile(r"\btest\b|junit|pytest", re.IGNORECASE)),
]

# 대안 제안표: 버킷/시그니처 -> (대안 명령, 남는 비율)
ALT_TABLE = {
    "file_dump": ("out_peek.py --head/--tail 또는 rg -n '<pat>' 또는 "
                  "Get-Content | Select -Skip N -First M", 0.10),
    "search": ("rg -m N / --count / -l 로 매치 제한", 0.10),
    "python": ("stdout를 파일로 리다이렉트 후 out_peek.py", 0.10),
    "gradle": ("--console=plain + tail 또는 JUnit XML 파싱", 0.05),
    "git": ("git log --oneline -n / --stat 제한", 0.15),
    "listing": ("-Name + -Depth/-First 제한", 0.20),
    "web": ("응답을 파일로 저장 후 out_peek.py", 0.10),
    "db": ("SELECT 절 한정 + LIMIT", 0.15),
    "test": ("실패만 필터(--failed) 또는 XML 요약", 0.10),
    "other": ("출력을 파일로 리다이렉트 후 out_peek.py", 0.15),
}


def _norm_cmd(v):
    if isinstance(v, list):
        return " ".join(str(x) for x in v)
    return str(v or "")


def _args_text(payload):
    for k in ("arguments", "input", "command", "code"):
        v = payload.get(k)
        if isinstance(v, str):
            return v
        if v is not None:
            return json.dumps(v, ensure_ascii=False)
    return ""


def _output_text(payload):
    out = payload.get("output")
    if isinstance(out, str):
        return out
    if isinstance(out, list):
        return "\n".join(x.get("text", "") for x in out if isinstance(x, dict))
    return ""


def cmd_sig(cmd_text):
    for name, rx in CMD_RULES:
        if rx.search(cmd_text):
            return name
    tok = cmd_text.strip().split()
    if tok:
        head = os.path.basename(tok[0]).lower()[:16] or "other"
        return "other:" + head
    return "other:empty"


def classify_record(rec, calls):
    """(bucket, sig, extra) 반환. calls = call_id -> call payload."""
    pl = rec.get("payload") or {}
    ptype = pl.get("type") or rec.get("type")
    if ptype == "session_meta":
        return "bootstrap/session_meta", "-", {}
    if ptype == "message":
        role = pl.get("role", "?")
        return "bootstrap/instructions", role, {}
    if ptype == "world_state":
        return "context/world_state", "agents_md_resnapshot", {}
    if ptype == "compacted":
        return "context/compaction_snapshot", "-", {}
    if ptype in ("function_call_output", "custom_tool_call_output"):
        call = calls.get(pl.get("call_id")) or {}
        name = call.get("name") or call.get("tool_name") or "unknown_tool"
        cmd = _args_text(call)
        sig = cmd_sig(cmd)
        extra = {"tool": name}
        m = TRUNC_RE.search(_output_text(pl))
        if m:
            extra["original_tokens"] = int(m.group(1))
        return "tool_output/" + name, sig, extra
    if ptype == "item_completed":
        item = pl.get("item") or {}
        itype = item.get("type", "?")
        if itype == "CommandExecution":
            sig = cmd_sig(_norm_cmd(item.get("command")))
        else:
            sig = "-"
        return "item_completed/" + str(itype), sig, {}
    if ptype == "reasoning":
        return "reasoning", "-", {}
    if ptype == "token_count" or ptype == "token_usage_record":
        return "token_usage", "-", {}
    return "other/" + str(ptype), "-", {}


def scan_file(path, threshold):
    """한 파일 스캔: big 레코드 목록 반환."""
    calls = {}
    rows = []
    total_lines = 0
    with io.open(path, encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh):
            total_lines += 1
            nbytes = len(line.encode("utf-8", "replace"))
            # 호출 인덱스는 큰 줄이어도 먼저 등록(출력보다 call이 먼저 옴)
            try:
                rec = json.loads(line)
            except ValueError:
                if nbytes > threshold:
                    rows.append({"line": i, "bytes": nbytes,
                                 "bucket": "other/parse_err", "sig": "-"})
                continue
            pl = rec.get("payload") or {}
            ptype = pl.get("type") or rec.get("type")
            if ptype in ("function_call", "custom_tool_call"):
                cid = pl.get("call_id") or pl.get("id")
                if cid:
                    calls[cid] = pl
            if nbytes <= threshold:
                continue
            bucket, sig, extra = classify_record(rec, calls)
            row = {"line": i, "bytes": nbytes, "bucket": bucket, "sig": sig,
                   "type": ptype}
            row.update(extra)
            rows.append(row)
    return rows, total_lines


def iter_rollout_files(sessions_dir):
    for base, _dirs, files in os.walk(sessions_dir):
        for name in files:
            if name.endswith(".jsonl"):
                yield os.path.join(base, name)


def report(paths, threshold=THRESHOLD_DEFAULT):
    agg = {
        "threshold_bytes": threshold,
        "files_scanned": 0,
        "total_lines": 0,
        "big_lines": 0,
        "big_bytes": 0,
        "est_tokens": 0,
        "truncated_original_tokens": 0,
        "buckets": {},
        "top_lines": [],
        "per_file": [],
    }
    for path in sorted(paths):
        try:
            rows, nlines = scan_file(path, threshold)
        except OSError:
            continue
        agg["files_scanned"] += 1
        agg["total_lines"] += nlines
        fbytes = 0
        for r in rows:
            agg["big_lines"] += 1
            agg["big_bytes"] += r["bytes"]
            fbytes += r["bytes"]
            tok = r.get("original_tokens") or int(r["bytes"] / BYTES_PER_TOKEN)
            agg["est_tokens"] += tok
            if r.get("original_tokens"):
                agg["truncated_original_tokens"] += r["original_tokens"]
            b = agg["buckets"].setdefault(
                r["bucket"], {"count": 0, "bytes": 0, "est_tokens": 0,
                              "sigs": collections.Counter()})
            b["count"] += 1
            b["bytes"] += r["bytes"]
            b["est_tokens"] += tok
            b["sigs"][r["sig"]] += 1
            agg["top_lines"].append(
                {"file": os.path.basename(path), "line": r["line"],
                 "bytes": r["bytes"], "bucket": r["bucket"], "sig": r["sig"]})
        agg["per_file"].append({"file": path, "lines": nlines,
                                "big_lines": len(rows), "big_bytes": fbytes})
    for name, b in agg["buckets"].items():
        b["sigs"] = dict(b["sigs"].most_common(5))
        # 절감 추정: 대표 sig의 ALT 비율을 버킷 토큰에 적용
        top_sig = max(b["sigs"], key=b["sigs"].get) if b["sigs"] else "other"
        key = top_sig.split(":", 1)[0]
        _alt, ratio = ALT_TABLE.get(key, ALT_TABLE["other"])
        if name.startswith(("bootstrap/", "context/")):
            ratio = 1.0  # 시스템 컨텍스트 — 명령 대안 절감 없음(정책 항목)
            b["alt"] = ("정책 레버: AGENTS.md 축소/캐시·컴팩션 주기 — "
                        "명령 대안 아님")
        b["est_savings_tokens"] = int(b["est_tokens"] * (1 - ratio))
        if not name.startswith(("bootstrap/", "context/")):
            b["alt"] = ALT_TABLE.get(key, ALT_TABLE["other"])[0]
    agg["top_lines"].sort(key=lambda x: -x["bytes"])
    agg["top_lines"] = agg["top_lines"][:10]
    agg["bucket_rank"] = sorted(
        ({"bucket": k, **{kk: vv for kk, vv in v.items()}}
         for k, v in agg["buckets"].items()),
        key=lambda x: -x["bytes"])
    return agg


def render_text(agg):
    out = []
    out.append("DOT big-output report (threshold=%dB)" % agg["threshold_bytes"])
    out.append("files=%d lines=%d big_lines=%d big_bytes=%d (~%d tok est, "
               "truncated-original=%d)"
               % (agg["files_scanned"], agg["total_lines"], agg["big_lines"],
                  agg["big_bytes"], agg["est_tokens"],
                  agg["truncated_original_tokens"]))
    out.append("top causes:")
    for i, b in enumerate(agg["bucket_rank"][:10], 1):
        out.append(" %2d. %-42s n=%-3d %8dB ~%7d tok save~%7d  sigs=%s"
                   % (i, b["bucket"], b["count"], b["bytes"], b["est_tokens"],
                      b["est_savings_tokens"], b["sigs"]))
    out.append("alternatives:")
    for b in agg["bucket_rank"][:10]:
        out.append(" - %-42s -> %s" % (b["bucket"], b["alt"]))
    return "\n".join(out)


def selftest():
    """허메틱: 합성 jsonl로 분류·집계 검증. ~/.codex 접근 없음."""
    import tempfile
    pad = "x" * 25000
    call = {"payload": {"type": "custom_tool_call", "call_id": "call_1",
                        "name": "shell",
                        "arguments": json.dumps({"command": [
                            "powershell", "Get-Content big.java"]})}}
    rows = [
        {"payload": {"type": "session_meta", "base_instructions": {"text": pad}}},
        {"payload": {"type": "message", "role": "user",
                     "content": [{"type": "input_text", "text": pad}]},
         "type": "x"},
        {"payload": {"type": "world_state", "full": True,
                     "state": {"agents_md": {"text": pad}}}},
        {"payload": {"type": "compacted", "replacement_history": [pad]}},
        call,
        {"payload": {"type": "custom_tool_call_output", "call_id": "call_1",
                     "output": [{"type": "input_text",
                                 "text": "Warning: truncated output "
                                         "(original token count: 30000)\n"
                                 + pad}]}},
        {"payload": {"type": "item_completed",
                     "item": {"type": "CommandExecution",
                              "command": ["pwsh", "Get-Content big.java"],
                              "aggregated_output": pad}}},
        {"payload": {"type": "message", "role": "assistant",
                     "content": [{"type": "output_text", "text": "small"}]}},
    ]
    tmp = tempfile.mkdtemp()
    f = os.path.join(tmp, "rollout-test.jsonl")
    with io.open(f, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    agg = report([f], threshold=THRESHOLD_DEFAULT)
    assert agg["big_lines"] == 6, agg["big_lines"]
    b = agg["buckets"]
    assert b["bootstrap/session_meta"]["count"] == 1
    assert b["bootstrap/instructions"]["count"] == 1
    assert b["context/world_state"]["count"] == 1
    assert b["context/compaction_snapshot"]["count"] == 1
    to = b["tool_output/shell"]
    assert to["count"] == 1 and to["sigs"].get("file_dump") == 1, to
    ic = b["item_completed/CommandExecution"]
    assert ic["count"] == 1 and ic["sigs"].get("file_dump") == 1, ic
    assert agg["truncated_original_tokens"] == 30000
    assert agg["total_lines"] == len(rows)
    txt = render_text(agg)
    assert "top causes" in txt and "tool_output/shell" in txt
    print("PASS selftest: 6 big lines classified, truncation tokens captured")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="DOT rollout 큰 도구 출력 계량 (읽기 전용)")
    home = os.path.expanduser("~")
    ap.add_argument("--sessions-dir",
                    default=os.path.join(home, ".codex", "sessions"))
    ap.add_argument("--file", action="append", default=[],
                    help="특정 rollout jsonl만 스캔 (반복 가능)")
    ap.add_argument("--threshold", type=int, default=THRESHOLD_DEFAULT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None, help="결과 JSON 저장 경로")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if args.selftest:
        return selftest()
    paths = list(args.file) or sorted(iter_rollout_files(args.sessions_dir))
    agg = report(paths, args.threshold)
    if args.out:
        payload = json.dumps(agg, ensure_ascii=False, sort_keys=True, indent=2,
                             default=str)
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload + "\n")
    if args.json:
        print(json.dumps(agg, ensure_ascii=False, sort_keys=True, indent=2,
                         default=str))
    else:
        print(render_text(agg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
