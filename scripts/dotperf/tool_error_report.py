#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) rollout 도구 오류·재시도 낭비 계량 리포터 (읽기 전용).

입력: ~/.codex/sessions/**/*.jsonl (또는 --file 로 단일 rollout)
산출: 도구 호출(custom_tool_call / function_call)별
  - 오류 유형 분류(우선순위 정규식, 출력 텍스트 기준)
  - 재시도 판정: 직전 --retry-window 호출 안에 동일 정규화 명령의 실패 이력
  - 낭비 토큰 추정: 인자 바이트/4 + 출력 토큰(임베디드
    original_token_count 최댓값, 없으면 출력 바이트/4)
  - 출력 절단(truncated output) 신호: original_token_count 합 = 예산 초과분
  - 호출-출력 미페어(pending/orphan) 카운트

오류 유형은 방지 포인터와 1:1 대응되는 클래스명을 쓴다:
  ps_statement_separator, unicode_cp949, path_not_found, access_denied,
  command_not_found, parser_error, timeout, rejected_promise,
  nonzero_exit, error_marker, unknown_error

--selftest: tempfile 에 합성 rollout 을 만들어 분류·재시도·낭비 단정.
PASS 시 exit 0.
"""
import argparse
import io
import json
import os
import re
import sys

# 출력 텍스트 기준 오류 유형 (앞이 우선). 방지 포인터는 kb 문서에 매핑.
ERROR_CLASSES = [
    ("ps_statement_separator",
     re.compile(r"token\s*'(&&|\|\|)'\s*is not a valid statement separator",
                re.I)),
    ("unicode_cp949",
     re.compile(r"cp949|UnicodeEncodeError|UnicodeDecodeError"
                r"|codec can't (en|de)code", re.I)),
    ("path_not_found",
     re.compile(r"Cannot find path|PathNotFound|No such file or directory"
                r"|지정된 경로를 찾을 수 없|경로를 찾을 수 없", re.I)),
    ("access_denied",
     re.compile(r"Access is denied|AccessDenied|Permission denied"
                r"|UnauthorizedAccess|액세스가 거부", re.I)),
    ("command_not_found",
     re.compile(r"CommandNotFound|is not recognized as|command not found"
                r"|인식할 수 없습니다|찾을 수 없습니다", re.I)),
    ("parser_error",
     re.compile(r"ParserError|Unexpected token|Missing expression"
                r"|구문 오류", re.I)),
    ("timeout",
     re.compile(r"timed\s+out|timeout expired|시간 초과", re.I)),
    ("rejected_promise",
     re.compile(r'"status"\s*:\s*"rejected"')),
]

EXIT_CODE_RE = re.compile(r'"exit_code"\s*:\s*(-?\d+)')
ORIG_TOK_RE = re.compile(r'"original_token_count"\s*:\s*(\d+)'
                         r"|original token count:\s*(\d+)")
TRUNCATED_RE = re.compile(r"Warning: truncated output", re.I)
SCRIPT_FAIL_RE = re.compile(r"Script (failed|error)\b", re.I)
CMD_ARG_RE = re.compile(r'cmd\s*:\s*"(.*?)"\s*[,}]', re.S)


def _args_text(payload):
    """custom_tool_call 은 input, function_call 은 arguments 에 인자가 있다."""
    for k in ("input", "arguments", "command", "code"):
        v = payload.get(k)
        if isinstance(v, str):
            return v
        if v is not None:
            return json.dumps(v, ensure_ascii=False)
    return ""


def _output_text(payload):
    """output 필드를 하나의 텍스트로 합친다."""
    out = payload.get("output")
    if isinstance(out, str):
        return out
    if isinstance(out, list):
        parts = []
        for x in out:
            if isinstance(x, dict) and isinstance(x.get("text"), str):
                parts.append(x["text"])
            elif isinstance(x, str):
                parts.append(x)
        return "\n".join(parts)
    if out is not None:
        return json.dumps(out, ensure_ascii=False)
    return ""


def _call_key(payload):
    """재시도 판정용 정규화 키: 도구명 + 정규화 명령.

    exec 래퍼(JS input 안의 cmd:"...")는 cmd 들을 뽑아 합친다. 그 외는
    arguments/input 전체를 공백 정규화한다.
    """
    name = payload.get("name") or "?"
    text = _args_text(payload)
    cmds = CMD_ARG_RE.findall(text)
    if cmds:
        norm = ";".join(re.sub(r"\s+", " ", c).strip() for c in cmds)
    else:
        norm = re.sub(r"\s+", " ", text).strip()
    return name + "|" + norm


def _est_output_tokens(text):
    vals = [int(a or b) for a, b in ORIG_TOK_RE.findall(text)]
    return max(vals) if vals else (len(text) + 3) // 4


def classify(text):
    """출력 텍스트 → (error_class|None, exit_codes, truncated, orig_toks)."""
    exits = [int(m) for m in EXIT_CODE_RE.findall(text)]
    truncated = bool(TRUNCATED_RE.search(text))
    for name, rx in ERROR_CLASSES:
        if rx.search(text):
            return name, exits, truncated
    if any(c != 0 for c in exits):
        return "nonzero_exit", exits, truncated
    if SCRIPT_FAIL_RE.search(text):
        return "error_marker", exits, truncated
    return None, exits, truncated


def analyze_file(path, retry_window=10):
    """단일 rollout jsonl 분석 → dict (읽기 전용)."""
    res = {"file": path, "lines": 0, "calls": 0, "errored": 0,
           "pending": 0, "orphan_outputs": 0, "retries": 0,
           "retry_waste_tokens": 0, "error_waste_tokens": 0,
           "truncated_outputs": 0, "truncated_orig_tokens": 0,
           "classes": {}, "exit_code_hist": {},
           "top_error_keys": []}
    try:
        fh = io.open(path, encoding="utf-8", errors="replace")
    except OSError as e:
        res["error"] = str(e)
        return res
    with fh:
        raw = [l for l in fh if l.strip()]
    res["lines"] = len(raw)

    calls = []          # {seq, line_no, ts, name, key, args}
    outputs = {}        # call_id -> text
    for i, line in enumerate(raw):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        pl = rec.get("payload") or {}
        pt = pl.get("type")
        if pt in ("custom_tool_call", "function_call"):
            calls.append({
                "seq": len(calls), "line_no": i + 1,
                "ts": rec.get("timestamp"),
                "call_id": pl.get("call_id") or pl.get("id") or "",
                "name": pl.get("name") or "?",
                "key": _call_key(pl),
                "args": _args_text(pl),
            })
        elif pt in ("custom_tool_call_output", "function_call_output"):
            cid = pl.get("call_id") or ""
            txt = _output_text(pl)
            if cid in outputs:
                outputs[cid] += "\n" + txt
            else:
                outputs[cid] = txt

    known = {c["call_id"] for c in calls if c["call_id"]}
    res["orphan_outputs"] = sum(1 for cid in outputs if cid and cid not in known)
    res["calls"] = len(calls)

    # key -> 최근 실패 호출 seq (재시도 판정)
    last_fail = {}
    key_fail_count = {}
    per_call = []
    for c in calls:
        txt = outputs.get(c["call_id"], "")
        if not txt:
            res["pending"] += 1
            per_call.append(None)
            continue
        cls, exits, truncated = classify(txt)
        out_tok = _est_output_tokens(txt)
        waste = (len(c["args"]) + 3) // 4 + out_tok
        for e in exits:
            res["exit_code_hist"][e] = res["exit_code_hist"].get(e, 0) + 1
        if truncated:
            res["truncated_outputs"] += 1
            res["truncated_orig_tokens"] += out_tok
        is_retry = (c["key"] in last_fail
                    and c["seq"] - last_fail[c["key"]] <= retry_window)
        if cls:
            res["errored"] += 1
            res["classes"][cls] = res["classes"].get(cls, 0) + 1
            res["error_waste_tokens"] += waste
            last_fail[c["key"]] = c["seq"]
            key_fail_count[c["key"]] = key_fail_count.get(c["key"], 0) + 1
        if is_retry:
            res["retries"] += 1
            res["retry_waste_tokens"] += waste
        per_call.append({"cls": cls, "retry": is_retry, "waste": waste})

    top = sorted(key_fail_count.items(), key=lambda kv: -kv[1])[:10]
    res["top_error_keys"] = [{"failures": n, "key": k[:120]}
                             for k, n in top]
    return res


def aggregate(results):
    agg = {"files": len(results), "calls": 0, "errored": 0, "pending": 0,
           "orphan_outputs": 0, "retries": 0, "retry_waste_tokens": 0,
           "error_waste_tokens": 0, "truncated_outputs": 0,
           "truncated_orig_tokens": 0, "classes": {}}
    for r in results:
        for k in ("calls", "errored", "pending", "orphan_outputs", "retries",
                  "retry_waste_tokens", "error_waste_tokens",
                  "truncated_outputs", "truncated_orig_tokens"):
            agg[k] += r.get(k, 0)
        for cls, n in r.get("classes", {}).items():
            agg["classes"][cls] = agg["classes"].get(cls, 0) + n
    agg["error_rate"] = (round(agg["errored"] / agg["calls"], 4)
                         if agg["calls"] else None)
    return agg


def render_text(results, agg):
    lines = []
    for r in results:
        lines.append(
            "file=%s lines=%d calls=%d err=%d retries=%d "
            "waste=%d retryWaste=%d trunc=%d" % (
                r["file"], r["lines"], r.get("calls", 0),
                r.get("errored", 0), r.get("retries", 0),
                r.get("error_waste_tokens", 0),
                r.get("retry_waste_tokens", 0),
                r.get("truncated_outputs", 0)))
        for k, n in sorted(r.get("classes", {}).items(),
                           key=lambda kv: -kv[1]):
            lines.append("    %-24s %d" % (k, n))
    lines.append("aggregate: " + json.dumps(
        agg, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines)


# ---- selftest -------------------------------------------------------------
def _rec(ts, typ, payload):
    return json.dumps({"timestamp": ts, "type": typ, "payload": payload},
                      ensure_ascii=False)


def _ctc(call_id, cmd):
    return _rec("2026-10-12T00:00:00Z", "response_item",
                {"type": "custom_tool_call", "call_id": call_id,
                 "name": "exec", "status": "completed",
                 "input": 'text(await tools.exec_command({cmd:"%s"}));'
                          % cmd})


def _out(call_id, text):
    return _rec("2026-10-12T00:00:01Z", "response_item",
                {"type": "custom_tool_call_output", "call_id": call_id,
                 "output": [{"type": "input_text", "text": text}]})


def _selftest():
    """합성 rollout: 오류 5종 + 재시도 1 + 절단 1 + 미페어 1 을 심어 단정."""
    rows = [
        # 1) PS5.1 '&&' 실패 + 동일 명령 재시도(같은 실패) -> retry 1
        _ctc("c1", "Get-Content a && echo hi"),
        _out("c1", "Script failed\nOutput:\nThe token '&&' is not a "
                   "valid statement separator in this version."),
        _ctc("c2", "Get-Content a && echo hi"),
        _out("c2", "Script failed\nOutput:\nThe token '&&' is not a "
                   "valid statement separator in this version."),
        # 2) cp949 유니코드 오류
        _ctc("c3", "python -c \"print('x')\""),
        _out("c3", "Script failed\nUnicodeEncodeError: 'cp949' codec "
                   "can't encode character"),
        # 3) 경로 없음
        _ctc("c4", "Get-Content missing.md"),
        _out("c4", "Script failed\nGet-Content : Cannot find path "
                   "'C:\\x\\missing.md'"),
        # 4) 0이 아닌 exit_code
        _ctc("c5", "gradle build"),
        _out("c5", "Script completed\nOutput:\n{\"chunk_id\":\"a\","
                   "\"exit_code\":1,\"output\":\"FAILURE\"}"),
        # 5) promise rejected
        _ctc("c6", "Get-Content b.md"),
        _out("c6", "Output:\n{\"i\":0,\"status\":\"rejected\","
                   "\"reason\":\"boom\"}"),
        # 6) 정상 + 절단 출력 (오류 아님)
        _ctc("c7", "Get-Content big.md"),
        _out("c7", "Script completed\nOutput:\n Warning: truncated "
                   "output (original token count: 24728)\n"
                   "{\"chunk_id\":\"z\",\"exit_code\":0}"),
        # 7) 미페어 호출 (출력 없음)
        _ctc("c8", "Get-Content later.md"),
    ]
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "rollout-test.jsonl")
        with io.open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(rows) + "\n")
        r = analyze_file(p)
    assert r["calls"] == 8, r["calls"]
    assert r["errored"] == 6, r["errored"]          # c1..c6
    assert r["pending"] == 1                        # c8
    assert r["retries"] == 1, r["retries"]          # c2
    assert r["retry_waste_tokens"] > 0
    assert r["classes"]["ps_statement_separator"] == 2
    assert r["classes"]["unicode_cp949"] == 1
    assert r["classes"]["path_not_found"] == 1
    assert r["classes"]["nonzero_exit"] == 1
    assert r["classes"]["rejected_promise"] == 1
    assert r["truncated_outputs"] == 1              # c7
    assert r["truncated_orig_tokens"] == 24728
    assert r["error_waste_tokens"] > r["retry_waste_tokens"]
    agg = aggregate([r])
    assert agg["errored"] == 6 and agg["retries"] == 1
    assert agg["error_rate"] == 0.75
    return agg


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="DOT/Codex 도구 오류·재시도 낭비 계량 (읽기 전용)")
    home = os.path.expanduser("~")
    ap.add_argument("--file", default=None, help="단일 rollout jsonl")
    ap.add_argument("--sessions-dir",
                    default=os.path.join(home, ".codex", "sessions"))
    ap.add_argument("--retry-window", type=int, default=10,
                    help="재시도로 볼 직전 호출 수 (기본 10)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None,
                    help="JSON 결과를 UTF-8 파일로 저장 (stdout 도 출력)")
    ap.add_argument("--selftest", action="store_true",
                    help="합성 fixture 단정 후 PASS 출력")
    args = ap.parse_args(argv)

    try:
        sys.stdout.reconfigure(errors="replace")   # cp949 콘솔 크래시 방지
    except Exception:
        pass

    if args.selftest:
        agg = _selftest()
        print("PASS tool_error_report selftest " + json.dumps(
            agg, ensure_ascii=True, sort_keys=True))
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
    results = [analyze_file(f, args.retry_window) for f in files]
    results = [r for r in results if r.get("calls")]
    agg = aggregate(results)
    out = {"schema": "dotperf-toolerr-v1", "retry_window": args.retry_window,
           "files": results, "aggregate": agg}
    if args.out:
        with io.open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(out, fh, ensure_ascii=False, sort_keys=True, indent=2)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        print(render_text(results, agg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
