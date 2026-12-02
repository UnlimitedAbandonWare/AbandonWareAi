#!/usr/bin/env python3
"""codex_offload_advisor.py — Sol 로컬 명령 KEEP_SOL / OFFLOAD_DEVIN 분류기.

Codex rollout *.jsonl 의 CommandExecution 레코드를 건별로 읽어 UAW.txt
[uaw:strategy-selection](관측→선택→실행→비교, L26-34) 절차대로 Sol(SOL 6.2:
오케스트레이션·검증·판정 유지)과 Devin(swe-2-1-max Free 프로모션/legacy swe-2-max 20기 슬롯) 사이의 오프로드
권고를 산출한다. CFVM JB/CB 9-타일 라벨과 uaw_dynamic_skill_bridge 의 MoE
게이트(health/usage/friction/offload)를 카테고리별로 기록한다.

  KEEP_SOL      : vibe_chat_refresh 등 조정·리스·판정·검증·git·문맥 읽기·
                  이미 위임된 호출(delegation-call)
  OFFLOAD_DEVIN : gradlew, node 테스트·시각 게이트, rg/fd 벌크 검색, 세션
                  텔레메트리 스캔, 브라우저 증거 캡처, 기타 repo 스크립트

절감 추정: estTokensPerCall = sessionTokens/commands (부재 시
DEFAULT_EST_TOKENS_PER_CALL); 명령별 절감 = estTokensPerCall*weight.

build_audit 추가 섹션(W04, 전부 additive — 기존 키·분류 불변):
  contextReadChurn  : context-read 분류 명령(Get-Content/gc/cat/type/
                      read_text)의 대상 경로·basename 반복 집계와 file-slice
                      (-TotalCount/-Tail/-First/-Last/-Skip/-ReadCount,
                      read_text(...)[a:b]) 호출 수.
  mcpToolBreakdown  : McpToolCall 을 server/tool·패밀리·실패·폴링성
                      (wait|status|poll|check|result) 호출로 분해.
  truncatedOutputs  : truncated output 마커 이벤트·원본 토큰 합계
                      (call_id 기준 dedup, friction 정규식 재사용).
  advisorHints      : codex_batch_exec.py(반복 Get-Content/slice 배치),
                      devin_sub_wait_batch(폴링 대기 배치), 출력 절단 트림
                      힌트 — 각 triggered + evidence 카운트 포함.

Usage:
    python -B scripts/codex_offload_advisor.py --classify "<command text>"
    python -B scripts/codex_offload_advisor.py --audit-sessions
        [--sessions-dir PATH] [--days 3] [--max-files 40] [--top 15]
        [--out PATH] [--pretty]
--out 지정 시 같은 폴더에 bench.json 도 함께 기록한다. stdlib only.
"""
from __future__ import annotations

import argparse
import json
import math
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
import codex_session_friction as friction      # noqa: E402
import uaw_dynamic_skill_bridge as uaw         # noqa: E402

SCHEMA = "awx.codex-offload-advisor.v1"
BENCH_SCHEMA = "awx.codex-offload-bench.v1"
DEFAULT_SESSIONS = Path.home() / ".codex" / "sessions"
KEEP_SOL = "KEEP_SOL"
OFFLOAD_DEVIN = "OFFLOAD_DEVIN"
DEFAULT_EST_TOKENS_PER_CALL = 2000
MOE_GATE_TAU = uaw.MOE_GATE_TAU
SHELL_HEADS = ("powershell", "pwsh", "cmd", "bash", "sh")
WANTED_MARKERS = (b"item_completed", b"function_call", b"token_count",
                  b"token_usage", b"truncat")

# --- W04: context-read churn / MCP ROI 임계값 ---------------------------------
CTX_READ_REPEAT_MIN = 3     # 같은 대상/basename 읽기 N회 이상 = churn
CTX_BATCH_MIN_CALLS = 4     # context-read 총량이 N회 이상이면 배치 가치
POLL_BATCH_MIN = 3          # 폴링 호출 N회 이상이면 batch-wait 권고
_MCP_POLL_RX = re.compile(r"wait|status|poll|check|result", re.IGNORECASE)
_READ_PATH_RE = re.compile(
    r"([\w.\-/\\~]*[\w.\-]+\.(?:md|markdown|txt|adoc|rst|log|py|ps1|cmd|bat|"
    r"jsonl?|ya?ml|xml|gradle|java|cjs|mjs|jsx?|tsx?|html?|css|csv|ini|cfg|"
    r"toml|sql|diff|patch|props|properties))\b", re.IGNORECASE)
_READ_SLICE_RX = re.compile(
    r"-(?:TotalCount|Head|Tail|First|Last|Skip|SkipLast|ReadCount)\b"
    r"|\bread_text\s*\([^)]*\)\s*\[", re.IGNORECASE)

UAW_CROSS_REF = {
    "strategySelection": "UAW.txt [uaw:strategy-selection] L26-34 "
                         "(관측→선택→실행→비교)",
    "sourceMap": "UAW.txt [uaw:current-source-map] L36-54",
    "cfvmJbCb": "UAW.txt Failure Pattern Analys L100-141 (JB/CB 9-타일)",
    "moePlates": "uaw_dynamic_skill_bridge._moe_gate experts "
                 "health/usage/friction/offload + boltzmann gate",
    "bridge": "scripts/uaw_dynamic_skill_bridge.py"}

# (category, regex, decision, savings_weight, reason) — 첫 매치가 결정한다.
_COMMAND_RULES = [
    ("delegation-call", KEEP_SOL, 0.0, "already-offload-orchestration", r"devin_dispatch|devin_sub|devin[-_]offload|dot_devin_session|devin_session_guard|devin_uaw|uaw_devin_harmony|run_uaw_devin"),
    ("orchestration-coord", KEEP_SOL, 0.0, "sol-orchestration-role", r"vibe_(?:chat_refresh|preflight|cockpit|status|plan|lease)|chan\.py|memsync|dot_tool_pick|codex_dispatch|grok_dot_channel|dot_session_hygiene|test_model_policy"),
    ("lease-claim", KEEP_SOL, 0.0, "shared-tree-coordination", r"agent_scope_lease|source_edit_(?:lease|session)|lease_guard|lease_conflict_autoflow|lease[-_ ]?(?:start|claim|who|release|whoami|conflict)"),
    ("verify-judge", KEEP_SOL, 0.0, "judge-verify-role", r"checkpoint_doctor|rulecheck|question_classifier|doc_tier_check|work_journal|agent_git_vibe_commit|agents_md_budget|session_close_gate"),
    ("vcs-guard", KEEP_SOL, 0.0, "git-readonly-local-first", r"(?:^|[;&|\s])git(?:\.exe)?\s"),
    ("gradle-build", OFFLOAD_DEVIN, 0.90, "long-running-build", r"gradlew|\bgradle\b"),
    ("node-evidence-run", OFFLOAD_DEVIN, 0.85, "bounded-evidence-run", r"\bnode\b[^;\n]*(?:test|check|gate|bench|lens|mrbd)|\.cjs\b|\.mjs\b|\bnpm\s+(?:test|run)\b|\bnpx\b"),
    ("bulk-search", OFFLOAD_DEVIN, 0.80, "bulk-search-sweep", r"\brg(?:\.exe)?\b|\bfd\b|findstr\s+/|Select-String|ps_read_inspect|read_inspect"),
    ("telemetry-scan", OFFLOAD_DEVIN, 0.85, "heavy-telemetry-scan", r"codex_session_|codex_efficiency|codex_friction|read_stats|session_(?:inventory|miner|summarizer)|inspect_session|_audit\.py|skill_uaw_score|uaw_dynamic_skill_bridge|codex_offload_advisor"),
    ("browser-evidence-run", OFFLOAD_DEVIN, 0.85, "browser-evidence-capture", r"playwright|browser[-_ ]?(?:check|quality|bench)|cua_|headless"),
    ("context-read", KEEP_SOL, 0.0, "context-read-for-sol", r"Get-Content|\bgc\b|\bcat\b|\btype\b|read_text\s*\("),
    ("delegable-script", OFFLOAD_DEVIN, 0.60, "bounded-script-run", r"scripts?[\\/][\w.\-]+\.(?:py|ps1|cmd|bat)|__patch_drop__[\\/]|[\w.\-]+\.(?:bat|cmd)\b"),
]
COMMAND_RULES = tuple((c, re.compile(p, re.IGNORECASE), d, w, r)
                      for c, d, w, r, p in _COMMAND_RULES)


def _bucket(value):
    """CfvmJbCbCalculator.bucket 과 동일 임계값 (>=0.66 high, >=0.33 mid)."""
    v = max(0.0, min(1.0, float(value)))
    return "high" if v >= 0.66 else ("mid" if v >= 0.33 else "low")


def command_text(cmd_list):
    """argv 리스트 -> 매칭용 명령 문자열(셸 래퍼면 본문, 아니면 전체 join)."""
    if not isinstance(cmd_list, list) or not cmd_list:
        return str(cmd_list or "")
    first = ntpath.basename(str(cmd_list[0])).lower().removesuffix(".exe")
    return (str(cmd_list[-1]) if first in SHELL_HEADS
            else " ".join(str(c) for c in cmd_list))


def classify_command(cmd_text):
    """명령 문자열 -> {decision, category, reason, savingsWeight}."""
    text = str(cmd_text or "")
    for category, rx, decision, weight, reason in COMMAND_RULES:
        if rx.search(text):
            return {"decision": decision, "category": category,
                    "reason": reason, "savingsWeight": weight}
    return {"decision": KEEP_SOL, "category": "interactive-shell",
            "reason": "no-offload-rule-match", "savingsWeight": 0.0}


def _context_read_targets(text):
    """context-read 명령에서 읽기 대상 경로를 추출·정규화한다(/ 구분·소문자)."""
    targets = set()
    for match in _READ_PATH_RE.finditer(text or ""):
        target = match.group(1).strip("\"'").replace("\\", "/").lower()
        target = target.lstrip("./")
        if target:
            targets.add(target)
    return targets


def _trunc_key(rec, fname, lineno):
    """절단 이벤트 dedup 키 — call_id/item.id 우선, 없으면 파일:행."""
    payload = rec.get("payload") if isinstance(rec, dict) else None
    if isinstance(payload, dict):
        cid = payload.get("call_id")
        item = payload.get("item")
        if isinstance(item, dict):
            cid = cid or item.get("call_id") or item.get("id")
        if cid:
            return "call:%s" % cid
    return "%s:%d" % (fname, lineno)


def _scan_truncation(line, agg, dedup_key):
    """출력 절단 마커를 dedup 키당 1회 집계한다(friction 정규식 재사용)."""
    if dedup_key in agg["_truncSeen"]:
        return
    hit = False
    for match in friction.TRUNC_TOKEN_RE.finditer(line):
        agg["truncatedOutput"]["events"] += 1
        agg["truncatedOutput"]["originalTokens"] += int(match.group(1))
        hit = True
    for match in friction.TRUNC_LEN_RE.finditer(line):
        agg["truncatedLength"]["events"] += 1
        agg["truncatedLength"]["originalBytes"] += int(match.group(1))
        hit = True
    if hit:
        agg["_truncSeen"].add(dedup_key)


def _record_mcp_call(item, agg):
    """McpToolCall 한 건을 server/tool·패밀리·실패·폴링성으로 집계한다."""
    server = str(item.get("server") or "?")
    tool = str(item.get("tool") or "?")
    key = "%s/%s" % (server, tool)
    family = friction.mcp_server_family(server)
    agg["mcpCalls"] += 1
    agg["mcpTools"][key] += 1
    agg["mcpServers"][server] += 1
    agg["mcpFamilies"][family] += 1
    if family == "delegation":
        agg["mcpDelegation"] += 1
    result = item.get("result")
    if (item.get("status") == "failed"
            or (isinstance(result, dict) and result.get("isError"))):
        agg["mcpToolFailures"][key] += 1
    if _MCP_POLL_RX.search(tool):
        agg["mcpPollCalls"] += 1


def _moe_gate(calls, failed, weight):
    """uaw._moe_gate 축소판: health/usage/friction/offload 로짓 소프트맥스."""
    logits = [(calls - failed) / calls if calls else 0.5,
              min(1.0, math.log1p(calls) / math.log1p(50.0)),
              min(1.0, (failed / calls) if calls else 0.0), float(weight)]
    ws = uaw.boltzmann(logits, MOE_GATE_TAU)
    return {k: round(w, 6) for k, w in zip(uaw.MOE_EXPERTS, ws)}


def _new_cat_row():
    return {"calls": 0, "failed": 0, "wall_seconds": 0.0,
            "commands": Counter(), "failureClasses": Counter()}


def _safe_mtime(p):
    try:
        return p.stat().st_mtime_ns
    except OSError:
        return 0


def select_files(sessions_dir, days, max_files):
    """파일명 날짜 창 안 *.jsonl 을 최신 mtime 순 --max-files 개로 자른다."""
    root = Path(sessions_dir)
    if not root.is_dir():
        return [], 0
    try:
        files = [p for p in root.rglob("*.jsonl") if p.is_file()]
    except OSError:
        return [], 0
    matched = [p for p in files if friction.file_in_window(p, days)]
    matched.sort(key=_safe_mtime, reverse=True)
    return matched[:max_files], len(matched)


def record_command(item, agg):
    """item_completed/CommandExecution 한 건을 분류·집계한다."""
    cmd_list = item.get("command") or []
    cmd_list = cmd_list if isinstance(cmd_list, list) else [cmd_list]
    dur = item.get("duration") or {}
    try:
        secs = float(dur.get("secs") or 0) + float(dur.get("nanos") or 0) / 1e9
    except (TypeError, ValueError):
        secs = 0.0
    failed = item.get("status") == "failed"
    out = str(item.get("stdout") or item.get("aggregated_output") or "")
    err = str(item.get("stderr") or "")
    if (failed and friction.command_family(cmd_list) == "rg"
            and item.get("exit_code") == 1 and not (out.strip() or err.strip())
            and friction.is_plain_rg_search(cmd_list)):
        failed = False  # 빈 매치 rg exit1 은 실패 아님 (friction 동일 규칙)
    text = command_text(cmd_list)
    cls = classify_command(text)
    names = friction.script_names(text)
    key = (names[0] if names else cls["category"]).replace("\\", "/")
    row = agg["byCategory"][cls["category"]]
    for r in (agg["total"], row):
        r["calls"] += 1
        r["wall_seconds"] += secs
        if failed:
            r["failed"] += 1
            r["failureClasses"][friction.classify_failure(err, out)] += 1
    row.setdefault("decision", cls["decision"])
    row.setdefault("reason", cls["reason"])
    row.setdefault("weight", cls["savingsWeight"])
    row["commands"][key] += 1
    agg["decisions"][cls["decision"]] += 1
    cmd_row = agg["byCommand"][key]
    cmd_row["calls"] += 1
    cmd_row["failed"] += int(failed)
    cmd_row.update({"category": cls["category"], "decision": cls["decision"],
                    "weight": cls["savingsWeight"]})
    agg["commands"] += 1
    agg["failed"] += int(failed)
    if cls["category"] == "context-read":
        ctx = agg["contextRead"]
        ctx["calls"] += 1
        ctx["sliceCalls"] += int(bool(_READ_SLICE_RX.search(text)))
        for target in _context_read_targets(text):
            ctx["targets"][target] += 1
            ctx["basenames"][ntpath.basename(target) or target] += 1


def scan_command_records(path, agg):
    """rollout 1개 -> 명령·위임·토큰 레코드를 agg 에 직접 집계."""
    session = {"tokens": 0}
    sink = {"counters": Counter(), "token_usage_shapes": Counter()}
    try:
        stream = open(path, "rb")
    except OSError as exc:
        agg["errors"].append("%s: %s" % (path.name, exc))
        return
    with stream:
        for lineno, line in enumerate(stream):
            if not any(m in line for m in WANTED_MARKERS):
                continue
            rec = friction.decode_record(line, sink, warn=False)
            payload = rec.get("payload")
            if b"truncat" in line:
                _scan_truncation(line, agg,
                                 _trunc_key(rec, path.name, lineno))
            if not isinstance(payload, dict):
                continue
            rtype, ptype = rec.get("type"), payload.get("type")
            if rtype == "token_usage_record":
                friction.record_token_usage(payload, sink, session)
            elif rtype == "response_item" and ptype == "function_call":
                name = payload.get("name")
                agg["pollCalls"] += int(name in friction.POLL_CALL_NAMES)
                agg["spawnAgent"] += int(name == "spawn_agent")
            elif rtype == "event_msg" and ptype == "token_count":
                friction.record_token_count(payload, sink, session)
            elif rtype == "event_msg" and ptype == "item_completed":
                item = payload.get("item") or {}
                itype = item.get("type")
                if itype == "CommandExecution":
                    record_command(item, agg)
                elif itype == "CollabAgentToolCall":
                    agg["collabCalls"] += 1
                elif itype == "McpToolCall":
                    _record_mcp_call(item, agg)
    agg["sessionTokens"] += session.get("tokens", 0)
    agg["sessions"] += 1


def _fresh_agg():
    return {"commands": 0, "failed": 0, "sessions": 0, "sessionTokens": 0,
            "pollCalls": 0, "spawnAgent": 0, "collabCalls": 0, "errors": [],
            "mcpDelegation": 0, "decisions": Counter(),
            "mcpCalls": 0, "mcpPollCalls": 0,
            "mcpTools": Counter(), "mcpServers": Counter(),
            "mcpFamilies": Counter(), "mcpToolFailures": Counter(),
            "contextRead": {"calls": 0, "sliceCalls": 0,
                            "targets": Counter(), "basenames": Counter()},
            "truncatedOutput": {"events": 0, "originalTokens": 0},
            "truncatedLength": {"events": 0, "originalBytes": 0},
            "_truncSeen": set(),
            "total": _new_cat_row(),
            "byCategory": defaultdict(_new_cat_row),
            "byCommand": defaultdict(lambda: {"calls": 0, "failed": 0})}


def _category_rows(agg, est_per_call):
    rows = []
    for name, row in agg["byCategory"].items():
        rows.append({"category": name, "decision": row.get("decision"),
                     "reason": row.get("reason"), "calls": row["calls"],
                     "failed": row["failed"],
                     "wallSeconds": round(row["wall_seconds"], 1),
                     "estSolTokensSaved": int(row["calls"] * est_per_call
                                              * row.get("weight", 0.0)),
                     "moe": _moe_gate(row["calls"], row["failed"],
                                      row.get("weight", 0.0)),
                     "failureClasses": dict(row["failureClasses"]),
                     "topCommands": [k for k, _v in
                                     row["commands"].most_common(3)]})
    return sorted(rows, key=lambda c: (-c["estSolTokensSaved"], c["category"]))


def _pct(part, whole):
    return round(100.0 * part / whole, 2) if whole else None


def _churn_rows(counter, key_name, cap):
    return [{key_name: k, "calls": v} for k, v in counter.most_common(cap)]


def _advisor_hints(agg):
    """관측 패턴 -> 배치/오프로드 도구 힌트 (항상 같은 3종, triggered+evidence)."""
    ctx = agg["contextRead"]
    rep_t = sum(1 for v in ctx["targets"].values() if v >= CTX_READ_REPEAT_MIN)
    rep_b = sum(1 for v in ctx["basenames"].values()
                if v >= CTX_READ_REPEAT_MIN)
    churn_on = bool(rep_t or rep_b) or ctx["sliceCalls"] >= 2 \
        or ctx["calls"] >= CTX_BATCH_MIN_CALLS
    poll_total = agg["pollCalls"] + agg["mcpPollCalls"]
    trunc_events = (agg["truncatedOutput"]["events"]
                    + agg["truncatedLength"]["events"])
    return [
        {"id": "batch-context-reads", "tool": "scripts/codex_batch_exec.py",
         "usage": "python -B scripts/codex_batch_exec.py --slice "
                  "path:start[:end] [--slices-json spec] --max-bytes 14000",
         "reason": "repeated Get-Content/file-slice churn batches N reads "
                   "into 1 bounded call",
         "triggered": bool(churn_on),
         "evidence": {"contextReadCalls": ctx["calls"],
                      "sliceCalls": ctx["sliceCalls"],
                      "repeatedTargets": rep_t,
                      "repeatedBasenames": rep_b}},
        {"id": "batch-poll-waits", "tool": "devin_sub_wait_batch",
         "usage": "devin_sub_wait_batch / devin_sub_results_batch "
                  "(compact=True)",
         "reason": "polling waits fan out tokens; batch N status polls "
                   "into one wait",
         "triggered": bool(poll_total >= POLL_BATCH_MIN),
         "evidence": {"pollCalls": agg["pollCalls"],
                      "mcpPollLikeCalls": agg["mcpPollCalls"],
                      "pollTotal": poll_total}},
        {"id": "trim-truncated-outputs",
         "tool": "--max-bytes/--compact/--summary",
         "usage": "add --max-bytes / --compact / --summary to avoid "
                  "output truncation",
         "reason": "truncated outputs re-spend original tokens on re-reads",
         "triggered": bool(trunc_events),
         "evidence": {"truncatedEvents": trunc_events,
                      "originalTokenSum":
                          agg["truncatedOutput"]["originalTokens"]}}]


def build_audit(sessions_dir, days, max_files, top=15):
    started = time.perf_counter()
    sessions_dir = Path(sessions_dir)
    files, matched = select_files(sessions_dir, days, max_files)
    agg = _fresh_agg()
    if not sessions_dir.is_dir():
        agg["errors"].append("sessions-dir-missing")
    for path in files:
        scan_command_records(path, agg)
    commands, failed, tokens = agg["commands"], agg["failed"], agg["sessionTokens"]
    est_per_call = ((tokens / commands) if commands
                    else 0.0) or DEFAULT_EST_TOKENS_PER_CALL
    cmd_rows = sorted(
        ({"command": k, "category": r.get("category"),
          "decision": r.get("decision"), "calls": r["calls"],
          "failed": r.get("failed", 0),
          "estSolTokensSaved": int(r["calls"] * est_per_call
                                   * r.get("weight", 0.0))}
         for k, r in agg["byCommand"].items()),
        key=lambda r: (-r["estSolTokensSaved"], -r["calls"], r["command"]))
    delegated = agg["mcpDelegation"] + agg["spawnAgent"] + agg["collabCalls"]
    offload_calls = agg["decisions"].get(OFFLOAD_DEVIN, 0)
    jb, cb = ((round((commands - failed) / commands, 4),
               round(failed / commands, 4)) if commands else (0.0, 0.0))
    denom = delegated + commands
    categories = _category_rows(agg, est_per_call)
    saved_total = sum(c["estSolTokensSaved"] for c in categories)
    return {"schemaVersion": SCHEMA,
            "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
            "sessionsDir": str(sessions_dir),
            "window": {"days": days, "maxFiles": max_files,
                       "filesMatched": matched, "filesSelected": len(files)},
            "totals": {"commands": commands, "failed": failed,
                       "keepSol": agg["decisions"].get(KEEP_SOL, 0),
                       "offloadDevin": offload_calls,
                       "sessionsScanned": agg["sessions"],
                       "sessionTokens": tokens,
                       "estTokensPerCall": round(est_per_call, 1),
                       "estSolTokensSavedTotal": saved_total,
                       "estSolTokensSavedPct": _pct(saved_total, tokens),
                       "offloadShareOfLocalPct": _pct(offload_calls, commands),
                       "delegationCallsObserved": delegated,
                       "delegationSharePctObserved": _pct(delegated, denom),
                       "recommendedDelegationSharePct": _pct(
                           delegated + offload_calls, denom),
                       "pollCallsObserved": agg["pollCalls"],
                       "contextReadCalls": agg["contextRead"]["calls"],
                       "contextReadSliceCalls":
                           agg["contextRead"]["sliceCalls"],
                       "mcpToolCalls": agg["mcpCalls"],
                       "mcpPollLikeCalls": agg["mcpPollCalls"],
                       "truncatedOutputEvents":
                           agg["truncatedOutput"]["events"]},
            "decisions": dict(agg["decisions"]),
            "byCategory": categories, "byCommand": cmd_rows[:top],
            "contextReadChurn": {
                "calls": agg["contextRead"]["calls"],
                "sliceCalls": agg["contextRead"]["sliceCalls"],
                "targetsTracked": len(agg["contextRead"]["targets"]),
                "repeatedTargets": [k for k, v in agg["contextRead"]
                                    ["targets"].most_common()
                                    if v >= CTX_READ_REPEAT_MIN],
                "repeatedBasenames": [k for k, v in agg["contextRead"]
                                      ["basenames"].most_common()
                                      if v >= CTX_READ_REPEAT_MIN],
                "topTargets": _churn_rows(agg["contextRead"]["targets"],
                                          "target", min(top, 10)),
                "topBasenames": _churn_rows(agg["contextRead"]["basenames"],
                                            "file", 10)},
            "mcpToolBreakdown": {
                "calls": agg["mcpCalls"],
                "pollLikeCalls": agg["mcpPollCalls"],
                "failures": sum(agg["mcpToolFailures"].values()),
                "byFamily": dict(agg["mcpFamilies"]),
                "topTools": [{"tool": k, "calls": v,
                              "failed": agg["mcpToolFailures"].get(k, 0)}
                             for k, v in agg["mcpTools"].most_common(10)]},
            "truncatedOutputs": {
                "events": agg["truncatedOutput"]["events"],
                "originalTokenSum": agg["truncatedOutput"]["originalTokens"],
                "lengthTruncEvents": agg["truncatedLength"]["events"],
                "lengthTruncByteSum":
                    agg["truncatedLength"]["originalBytes"]},
            "advisorHints": _advisor_hints(agg),
            "jbCb": {"jb": jb, "cb": cb, "planned": commands,
                     "executed": commands - failed, "failed": failed,
                     "pattern": "jb_%s_cb_%s" % (_bucket(jb), _bucket(cb)),
                     "tileBasis": "CfvmJbCbCalculator "
                                  "jb=executed/planned cb=failed/planned"},
            "uawCrossRef": UAW_CROSS_REF, "errors": agg["errors"][:10],
            "elapsedMs": round((time.perf_counter() - started) * 1000, 1)}


def build_bench(audit):
    """audit -> bench.json (baseline vs advised 오프로드 절감 요약)."""
    t = audit["totals"]
    top_off = [{"category": c["category"], "calls": c["calls"],
                "estSolTokensSaved": c["estSolTokensSaved"]}
               for c in audit["byCategory"]
               if c["decision"] == OFFLOAD_DEVIN][:8]
    return {"schemaVersion": BENCH_SCHEMA,
            "generatedAtUtc": audit["generatedAtUtc"],
            "window": audit["window"], "sessionsMeasured": t["sessionsScanned"],
            "baseline": {"localCommands": t["commands"], "failed": t["failed"],
                         "delegationCallsObserved": t["delegationCallsObserved"],
                         "delegationSharePctObserved":
                             t["delegationSharePctObserved"],
                         "sessionTokens": t["sessionTokens"],
                         "estTokensPerCall": t["estTokensPerCall"]},
            "advised": {"keepSolCalls": t["keepSol"],
                        "offloadDevinCalls": t["offloadDevin"],
                        "offloadShareOfLocalPct": t["offloadShareOfLocalPct"],
                        "recommendedDelegationSharePct":
                            t["recommendedDelegationSharePct"],
                        "estSolTokensSavedTotal": t["estSolTokensSavedTotal"],
                        "estSolTokensSavedPct": t["estSolTokensSavedPct"]},
            "topOffloadCategories": top_off, "jbCb": audit["jbCb"],
            "model": "devin swe-2-1-max Free promo offload (legacy swe-2-max preserved); "
                     "Sol keeps orchestration/verify/judge"}


def _write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                               default=str) + "\n", encoding="utf-8")
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--classify", default=None,
                    help="단일 명령 문자열 분류 후 JSON 출력")
    ap.add_argument("--audit-sessions", action="store_true")
    ap.add_argument("--sessions-dir", default=str(DEFAULT_SESSIONS))
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--max-files", type=int, default=40)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--out", default=None)
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)
    if args.classify is not None:
        print(json.dumps(classify_command(args.classify), ensure_ascii=False))
        return 0
    if not args.audit_sessions:
        ap.error("specify --audit-sessions or --classify")
    if not 1 <= args.days <= 3650:
        ap.error("--days must be 1-3650")
    if not 1 <= args.max_files <= 200:
        ap.error("--max-files must be 1-200")
    if not 1 <= args.top <= 50:
        ap.error("--top must be 1-50")
    audit = build_audit(args.sessions_dir, args.days, args.max_files, args.top)
    if args.out:
        bench_path = Path(args.out).parent / "bench.json"
        audit["auditFile"] = Path(args.out).as_posix()
        audit["benchFile"] = bench_path.as_posix()
        for path, payload in ((args.out, audit),
                              (bench_path, build_bench(audit))):
            _write_json(path, payload)
    print(json.dumps({"status": "ok", "out": args.out,
                      "totals": audit["totals"]}, ensure_ascii=False,
                     indent=2 if args.pretty else None, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
