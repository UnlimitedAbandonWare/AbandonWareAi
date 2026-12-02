#!/usr/bin/env python3
"""codex_codemode_audit.py — Codex Desktop Code-Mode exec JS audit (bounded).

src=vscode rollout *.jsonl 의 Code-Mode `exec` JS payload 안 `tools.*` 참조와
`wait`/`wait_agent` turn·ctx 토큰을 집계한다. cmd 는 family 라벨로만 분류하고
원시 명령·프롬프트·secret 은 남기지 않는다. codex_efficiency_audit.py 호환 모듈.
Usage: python -B scripts/codex_codemode_audit.py [--sessions-dir P] [--days N]
   [--max-files N] [--top N] [--json] [--out P] [--bench-out P] [--pretty]
"""
from __future__ import annotations

import argparse
import json
import ntpath
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_session_friction as friction  # noqa: E402

SCHEMA = "awx.codex-codemode-audit.v1"
BENCH_SCHEMA = "awx.codex-codemode-bench.v1"
DEFAULT_SESSIONS = Path.home() / ".codex" / "sessions"

TOOL_REF_RE = re.compile(r"tools\.([A-Za-z_][A-Za-z0-9_]*)")
CMD_ARG_RE = re.compile(
    r"cmd\s*:\s*(?:\"((?:[^\"\\]|\\.)*)\"|'((?:[^'\\]|\\.)*)'"
    r"|`((?:[^`\\]|\\.)*)`)")
CMD_HEAD_RE = re.compile(
    r"\s*(?:&\s*)?(?:\"([^\"\r\n]+)\"|'([^'\r\n]+)'|([^\s;&|`]+))")

FAMILY_NEEDLES = tuple((f, f) for f in (
    "vibe_chat_refresh", "checkpoint_doctor", "rulecheck", "dot_tool_pick",
    "memsync", "gradlew")) + tuple(("lease_coord", n) for n in (
    "agent_scope_lease", "scope_lease", "chan.py", "grok_dot_channel",
    "grok_inbox"))
HEAD_FAMILY = {"rg": "rg", "rg.exe": "rg", "git": "git", "git.exe": "git",
               "python": "python", "python.exe": "python", "py": "python",
               "findstr": "ps_read_inspect"}
NODE_HEADS = {"node", "node.exe", "npm", "npm.cmd", "npx", "npx.cmd"}
PS_INSPECT_HEADS = set("""powershell powershell.exe pwsh pwsh.exe cat type gc
    dir ls echo write-output get-content get-item get-childitem get-date
    get-location get-process select-string select-object measure-object
    test-path resolve-path out-file set-content add-content copy-item
    move-item remove-item new-item set-location invoke-webrequest
    invoke-restmethod""".split())

AGG_KEYS = ("execCalls", "codemodeExecCalls", "directExecCalls",
            "execCommandCalls", "applyPatchCalls", "mcpDevinSubCalls",
            "waitCalls", "waitAgentCalls", "waitYieldMs", "waitTokensEst",
            "responses", "inputTokensSum", "outputTokensSum",
            "sessionTokensSum", "parseErrors")
_INT_KEYS = tuple(k for k in AGG_KEYS if k != "sessionTokensSum") + (
    "sessionTokens", "maxCtxTokens")


def session_source(path, probe_lines=8):
    """첫 probe_lines 줄 안 session_meta.payload.source 를 읽는다."""
    try:
        with Path(path).open("r", encoding="utf-8", errors="replace") as fh:
            for i, line in enumerate(fh):
                if i >= probe_lines:
                    break
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if obj.get("type") == "session_meta":
                    return (obj.get("payload") or {}).get("source")
    except OSError:
        pass
    return None


def select_files(sessions_dir, days, max_files):
    """날짜 창 *.jsonl 을 mtime 순으로 훑어 src=vscode 만 max-files 개 고른다."""
    stats = {"filesMatched": 0, "probed": 0, "skippedNonVscode": 0,
             "skippedNoMeta": 0}
    root = Path(sessions_dir)
    if not root.is_dir():
        return [], stats
    try:
        files = [p for p in root.rglob("*.jsonl") if p.is_file()]
    except OSError:
        return [], stats
    matched = [p for p in files if friction.file_in_window(p, days)]
    stats["filesMatched"] = len(matched)

    def _mtime(p):
        try:
            return p.stat().st_mtime_ns
        except OSError:
            return 0

    matched.sort(key=_mtime, reverse=True)
    picked = []
    for path in matched:
        if len(picked) >= max_files:
            break
        stats["probed"] += 1
        src = session_source(path)
        if src == "vscode":
            picked.append(path)
            continue
        stats["skippedNoMeta" if src is None else "skippedNonVscode"] += 1
    return picked, stats


def extract_cmd_literals(js):
    """Code-Mode JS 안 exec_command 의 cmd 문자열 리터럴 body 목록."""
    return [next((g for g in m.groups() if g is not None), "")
            for m in CMD_ARG_RE.finditer(js or "")]


def command_family(cmd):
    """cmd 문자열을 고정 family 라벨로 분류한다(원문은 남기지 않는다)."""
    text = (cmd or "").replace("\\n", "\n").replace("\\r", "")
    low = text.lower()
    for fam, needle in FAMILY_NEEDLES:
        if needle in low:
            return fam
    first = next((ln for ln in low.splitlines() if ln.strip()), "")
    m = CMD_HEAD_RE.match(first)
    head = ntpath.basename(next((g for g in m.groups() if g), "")) if m else ""
    if head in HEAD_FAMILY:
        return HEAD_FAMILY[head]
    if head in NODE_HEADS:
        return "node_test" if "test" in low else "node"
    if head in PS_INSPECT_HEADS or head.startswith("get-"):
        return "ps_read_inspect"
    return head if re.fullmatch(r"[a-z0-9_.-]{2,24}", head or "") else "other"


def _yield_ms(arguments):
    """wait function_call arguments JSON 에서 yield_time_ms 를 뽑는다."""
    try:
        args = json.loads(arguments) if isinstance(arguments, str) \
            else (arguments or {})
        return max(0, int(args.get("yield_time_ms") or 0))
    except (AttributeError, TypeError, ValueError):
        return 0


def _acc_tokens(sess, payload):
    usage = payload.get("usage") or {}
    itok = int(usage.get("input_tokens") or 0)
    sess["responses"] += 1
    sess["inputTokensSum"] += itok
    sess["outputTokensSum"] += int(usage.get("output_tokens") or 0)
    sess["maxCtxTokens"] = max(sess["maxCtxTokens"], itok)
    turn = (payload.get("turn_token_usage") or {}).get("total_tokens")
    if isinstance(turn, (int, float)) and turn > sess["sessionTokens"]:
        sess["sessionTokens"] = int(turn)


def _acc_exec_js(sess, payload):
    js = payload.get("input") or payload.get("arguments") or ""
    if not isinstance(js, str):
        js = json.dumps(js, ensure_ascii=False)
    refs = TOOL_REF_RE.findall(js)
    sess["codemodeExecCalls" if refs else "directExecCalls"] += 1
    for ref in refs:
        sess["toolsRefs"][ref] += 1
        if ref == "exec_command":
            sess["execCommandCalls"] += 1
        elif ref == "apply_patch":
            sess["applyPatchCalls"] += 1
        elif ref.startswith("mcp__devin_sub__"):
            sess["mcpDevinSubCalls"] += 1
            sess["mcpDevinSub"][ref] += 1
    for cmd in extract_cmd_literals(js):
        sess["commandFamilies"][command_family(cmd)] += 1


def _acc_tool_call(sess, payload):
    name = payload.get("name")
    if name == "wait":
        sess["waitCalls"] += 1
        sess["waitYieldMs"] += _yield_ms(payload.get("arguments"))
    elif name == "wait_agent":
        sess["waitAgentCalls"] += 1
    elif name == "exec":
        sess["execCalls"] += 1
        _acc_exec_js(sess, payload)
    elif name:
        sess["otherCalls"][name] += 1


def _new_session(path):
    sess = {k: 0 for k in _INT_KEYS}
    sess.update({"file": Path(path).name, "toolsRefs": Counter(),
                 "mcpDevinSub": Counter(), "commandFamilies": Counter(),
                 "otherCalls": Counter()})
    return sess


def scan_session(path):
    """rollout 1개를 스캔해 Code-Mode/대기/토큰 집계 dict 를 만든다."""
    sess = _new_session(path)
    try:
        fh = Path(path).open("r", encoding="utf-8", errors="replace")
    except OSError as exc:
        friction._nmb_warn("scan_session", exc, Path(path).name)
        sess["parseErrors"] += 1
        return sess
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                sess["parseErrors"] += 1
                continue
            payload = obj.get("payload") or {}
            if obj.get("type") == "token_usage_record":
                _acc_tokens(sess, payload)
            elif payload.get("type") in ("custom_tool_call", "function_call"):
                _acc_tool_call(sess, payload)
    return sess


def wait_tokens_est(sess):
    """wait 폴링 turn 당 ctx 재전송 근사 = waitCalls * 평균 response input."""
    if not sess["responses"]:
        return 0
    return int(round(sess["waitCalls"] * sess["inputTokensSum"]
                     / sess["responses"]))


def _sess_row(sess):
    row = {k: sess[k] for k in _INT_KEYS}
    row.update({"file": sess["file"], "commandFamilies":
                dict(sess["commandFamilies"].most_common())})
    return row


def build_report(sessions_dir, days, max_files, top=15):
    """vscode 세션들의 Code-Mode 집계 리포트(dict)를 만든다."""
    started = time.perf_counter()
    report = {"schemaVersion": SCHEMA,
              "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
              "sessionsDir": str(sessions_dir),
              "window": {"days": days, "maxFiles": max_files}, "errors": []}
    files, stats = select_files(sessions_dir, days, max_files)
    report["window"].update(stats)
    report["window"]["filesSelected"] = len(files)
    if not Path(sessions_dir).is_dir():
        report["errors"].append("sessions-dir-missing")
    totals, tools, fams, mcp, other = (Counter() for _ in range(5))
    per_day = defaultdict(Counter)
    rows = []
    for path in files:
        sess = scan_session(path)
        sess["waitTokensEst"] = wait_tokens_est(sess)
        rows.append(_sess_row(sess))
        day = per_day[friction.file_date(path) or "unknown"]
        for key in AGG_KEYS:
            val = sess["sessionTokens" if key == "sessionTokensSum" else key]
            totals[key] += val
            day[key] += val
        totals["maxCtxTokens"] = max(totals["maxCtxTokens"],
                                     sess["maxCtxTokens"])
        for bucket, acc in ((tools, sess["toolsRefs"]), (mcp, sess["mcpDevinSub"]),
                            (fams, sess["commandFamilies"]),
                            (other, sess["otherCalls"])):
            bucket.update(acc)
    totals["avgCtxTokensPerResponse"] = round(
        totals["inputTokensSum"] / totals["responses"], 1) \
        if totals["responses"] else 0
    totals["execCallsPerSession"] = round(
        totals["codemodeExecCalls"] / len(rows), 2) if rows else 0
    report["totals"] = dict(totals)
    report["toolsRefs"] = dict(tools.most_common(top))
    report["toolsRefsDistinct"] = len(tools)
    report["mcpDevinSub"] = dict(mcp.most_common())
    report["commandFamilies"] = dict(fams.most_common())
    report["collabAndOtherCalls"] = dict(other.most_common())
    report["perDay"] = {str(d): dict(c) for d, c in sorted(per_day.items())}
    report["sessions"] = rows
    report["elapsedMs"] = round((time.perf_counter() - started) * 1000, 1)
    return report


def build_bench(report):
    """audit report 에서 측정 요약(bench) 평면 dict 를 만든다."""
    t = report.get("totals") or {}
    bench = {"schemaVersion": BENCH_SCHEMA,
             "generatedAtUtc": report.get("generatedAtUtc"),
             "window": report.get("window"),
             "sessions": len(report.get("sessions") or []),
             "elapsedMs": report.get("elapsedMs")}
    for key in ("codemodeExecCalls", "execCalls", "directExecCalls",
                "execCommandCalls", "applyPatchCalls", "mcpDevinSubCalls",
                "waitCalls", "waitAgentCalls", "waitYieldMs", "waitTokensEst",
                "responses", "maxCtxTokens", "avgCtxTokensPerResponse",
                "sessionTokensSum", "execCallsPerSession"):
        bench[key] = t.get(key, 0)
    stoks = t.get("sessionTokensSum") or 0
    bench["waitShareOfSessionTokensPct"] = (
        round(100.0 * t.get("waitTokensEst", 0) / stoks, 3) if stoks else None)
    return bench


def _write(path, text):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text if text.endswith("\n") else text + "\n",
                   encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default=str(DEFAULT_SESSIONS))
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--max-files", type=int, default=40)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--bench-out", default=None)
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)
    if not (1 <= args.days <= 3650 and 1 <= args.max_files <= 200
            and 1 <= args.top <= 50):
        ap.error("range: --days 1-3650, --max-files 1-200, --top 1-50")
    report = build_report(args.sessions_dir, args.days, args.max_files, args.top)
    text = json.dumps(report, ensure_ascii=False, default=str,
                      indent=2 if args.pretty else None)
    if args.out:
        _write(args.out, text)
    if args.bench_out:
        _write(args.bench_out, json.dumps(build_bench(report),
                                          ensure_ascii=False, indent=2,
                                          default=str))
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
