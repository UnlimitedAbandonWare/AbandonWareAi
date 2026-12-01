#!/usr/bin/env python3
"""Codex session review-bridge audit (read-only).

Scans Codex rollout *.jsonl session logs and emits one JSON report focused on
review-bridge usage: tool-call distribution (exec JS bridge vs function_call vs
McpToolCall items), grok CLI vs grokbot-tools path usage, review MCP
registration vs invocation, and per-session non-use reason classification.

Usage:
    python -B scripts/codex_session_review_audit.py
        [--sessions-dir PATH]   (default: ~/.codex/sessions)
        [--days N]              (default: 3; filename-date window)
        [--since DATE]          (YYYY-MM-DD or integer days, overrides --days)
        [--max-files N]         (newest-file cap; default 30, 1..200)
        [--tail-kib N]          (per-file KiB cap; default 0 = read whole file)
        [--json-out PATH]       (also write the report JSON here)
        [--pretty]

Never prints secret VALUES: command samples are redacted and truncated.
"""
import argparse
import heapq
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    # best-effort: cp949 console safety, output continues on failure
    except (AttributeError, ValueError, OSError):
        pass

FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")

# --- tool-name patterns ------------------------------------------------------
REVIEW_TOOL_RE = re.compile(
    r"(grok_review_change|codex_review_change|[a-z0-9_]*__review[a-z0-9_]*"
    r"|review_change|submit_review)", re.IGNORECASE)
MCP_NESTED_RE = re.compile(r"tools\.([A-Za-z_][A-Za-z0-9_]*)\s*\(")
MCP_SERVER_TOOL_RE = re.compile(r"^mcp__([A-Za-z0-9]+)__([A-Za-z0-9_]+)$")
EXEC_CMD_STR_RE = re.compile(r'exec_command\(\s*\{[^{}]*?cmd\s*:\s*"((?:[^"\\]|\\.)*)"')
DEFERRED_NS_RE = re.compile(r"-\s+(mcp__[A-Za-z0-9_]+)")
REVIEW_NS_RE = re.compile(r"^mcp__[a-z0-9_]*(awx|control_tower|review)[a-z0-9_]*$",
                          re.IGNORECASE)
NAMESPACE_OF_TOOL_RE = re.compile(r"^(mcp__[a-z0-9_]+)__[a-z0-9_]+$", re.IGNORECASE)

# --- grok classification -----------------------------------------------------
GROK_PATH_NOISE_RE = re.compile(
    r"grokbot-tools|grokbot-handoff|grok[_-]?dot[_-]?channel|grok[_-]?inbox"
    r"|dot[_-]?outbox|grok[_-]?session[_-]?changed|GROK_SESSION_CHANGED"
    r"|live-state|memory[_-]?for[_-]?dot", re.IGNORECASE)
GROK_CLI_EXPLICIT_RE = re.compile(
    r"(?:^|[;&|>\s'\"`\\/])(?:grok\.(?:cmd|exe|bat|ps1)|grok-cli|grok-code"
    r"|grok4-cli|xai-grok)(?=\s|$|'|\"|`)", re.IGNORECASE)
GROK_BARE_RE = re.compile(r"(?:^|[;&|>\s'\"`\\/])grok\s+([^\s]+)", re.IGNORECASE)
GROK_SUBCMDS = frozenset((
    "mcp", "plugin", "chat", "prompt", "run", "exec", "ask", "review", "api",
    "login", "logout", "auth", "list", "ls", "search", "serve", "version",
    "help", "config", "agent", "code", "diff", "commit", "models", "model",
    "session", "sessions", "resume", "init", "doctor", "status", "token",
    "build", "review-change", "plugins", "completion", "generate", "eval"))
GROK_DOC_RE = re.compile(
    r"GROK_DOT_CHANNEL\.md|GROK_INBOX_FOR_DOT\.md|DOT_OUTBOX\.md"
    r"|BOOTSTRAP\.md|grokbot-handoff", re.IGNORECASE)
GROKBOT_TOOLING_RE = re.compile(
    r"(auto[_-]?route(?:\.cmd)?|jev-tool-router|route\.py|chan\.py"
    r"|devin[_-]?dispatch\.ps1|codex[_-]?dispatch\.ps1"
    r"|dot[_-]?tool[_-]?pick\.py|memsync\.py|nightmare-breaker|nmb\.py)",
    re.IGNORECASE)

# --- secrets masking ---------------------------------------------------------
SECRET_TEXT_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|(api[_-]?key|token|secret|password)"
    r"[\"'=:\s]+[A-Za-z0-9_\-\.]{8,})", re.IGNORECASE)
CREDENTIAL_HEADER_RE = re.compile(
    r"\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+",
    re.IGNORECASE)
BEARER_VALUE_RE = re.compile(r"\bbearer\s+[^\s\"'<>]+", re.IGNORECASE)

ARGS_ERROR_RE = re.compile(
    r"unrecognized argument|invalid choice|expected one argument", re.IGNORECASE)


def _redact(text):
    masked = CREDENTIAL_HEADER_RE.sub("***", str(text or ""))
    masked = BEARER_VALUE_RE.sub("***", masked)
    return SECRET_TEXT_RE.sub("***", masked)[:160]


def file_date(path):
    m = FILENAME_DATE.search(path.name)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def file_in_window(path, days, today=None):
    d = file_date(path)
    if d is None:
        return False
    today = today or date.today()
    return today - timedelta(days=days - 1) <= d <= today + timedelta(days=1)


def parse_since(value):
    """--since: 'YYYY-MM-DD' 또는 정수 일수(오늘 기준 과거 N일)."""
    if value is None:
        return None
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        try:
            return date(int(text[:4]), int(text[5:7]), int(text[8:10]))
        except ValueError:
            return None
    if re.fullmatch(r"\d+", text):
        return date.today() - timedelta(days=max(0, int(text) - 1))
    return None


def decode_record(line, out):
    try:
        rec = json.loads(line)
    except (ValueError, UnicodeDecodeError):
        out["counters"]["invalid_records"] += 1
        return {}
    if not isinstance(rec, dict):
        out["counters"]["invalid_records"] += 1
        return {}
    return rec


def nested_tool_names(js_input):
    """exec JS 브리지 입력에서 tools.<name>( 호출명을 뽑는다."""
    return MCP_NESTED_RE.findall(js_input or "")


def nested_cmd_strings(js_input):
    """exec JS 입력의 tools.exec_command({cmd:"..."}) 중첩 셸 문자열만 복원."""
    cmds = []
    for m in EXEC_CMD_STR_RE.finditer(js_input or ""):
        try:
            cmds.append(json.loads('"%s"' % m.group(1)))
        except ValueError:
            cmds.append(m.group(1))
    return cmds


def classify_grok_text(cmd):
    """명령 문자열 하나의 grok 관련 범주 집합을 반환한다(중복 집계 방지용 set)."""
    cats = set()
    if not cmd:
        return cats
    if GROK_DOC_RE.search(cmd):
        cats.add("grok_channel_docs")
    tooling = GROKBOT_TOOLING_RE.search(cmd)
    if tooling:
        cats.add("grokbot_tooling:%s" % tooling.group(1).lower())
    if "grokbot-tools" in cmd:
        cats.add("grokbot_tools_path")
    if "grok_review_change" in cmd or "codex_review_change" in cmd:
        cats.add("review_bridge_in_cmd")
    stripped = GROK_PATH_NOISE_RE.sub(" ", cmd)
    stripped = re.sub(r"grok[_-]review[_-]change", " ", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"[A-Za-z0-9_.\\/-]*grok(?:[-_][a-z0-9]+)+\.(?:md|py|ps1|json|cmd|bat|txt)",
                      " ", stripped, flags=re.IGNORECASE)
    cli_hit = bool(GROK_CLI_EXPLICIT_RE.search(stripped))
    if not cli_hit:
        # bare `grok`은 서브커맨드/플래그/인용 프롬프트가 뒤따를 때만 CLI로 인정
        m = GROK_BARE_RE.search(stripped)
        if m:
            nxt = m.group(1).lower()
            cli_hit = (nxt.startswith(("-", "'", '"'))
                       or nxt.rstrip(";").rstrip(",") in GROK_SUBCMDS)
    if cli_hit:
        cats.add("grok_cli_invocation")
    elif re.search(r"\bgrok\b", stripped, re.IGNORECASE):
        cats.add("grok_word_other")
    return cats


def classify_failure(text):
    if ARGS_ERROR_RE.search(text):
        return "usage-error"
    if re.search(r"\bParserError\b|unexpectedtoken", text, re.IGNORECASE):
        return "shell-parse"
    if re.search(r"access (?:is )?denied|permission denied|os error 5\b|액세스가 거부",
                 text, re.IGNORECASE):
        return "permission-denied"
    if re.search(r"timed? ?out|timeout", text, re.IGNORECASE):
        return "timeout"
    if re.search(r"cannot find path|filenotfound|no such file", text, re.IGNORECASE):
        return "io-missing"
    if re.search(r"401|403|429|unauthorized|rate.?limit", text, re.IGNORECASE):
        return "auth-or-ratelimit"
    return "other"


def _tool_names_in(obj, names):
    """additional_tools/turn_context 계열 페이로드에서 등록 도구 name 필드를 재귀 수집."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "name" and isinstance(value, str):
                names.add(value)
            else:
                _tool_names_in(value, names)
    elif isinstance(obj, list):
        for value in obj:
            _tool_names_in(value, names)


def scan_file(path, out, tail_bytes=0):
    """rollout 한 파일을 집계한다. 반환: 세션 요약 dict."""
    sess = {"file": path.name, "exec_calls": 0, "function_calls": Counter(),
            "mcp_calls": Counter(), "nested_tools": Counter(),
            "command_executions": 0, "command_failed": 0, "file_changes": 0,
            "subagent_events": 0, "review_calls": 0, "review_tools": Counter(),
            "review_completion_events": 0, "record_coverage": "unreadable",
            "deferred_namespaces": [], "loaded_namespaces": [], "review_namespaces": [],
            "registered_tool_count": 0, "review_registered_names": [],
            "grok_cli": 0, "grok_categories": Counter(),
            "review_registered": False, "review_guidance": False,
            "auto_route_used": False, "tokens": 0,
            "token_snapshot": False, "errors": 0}
    registered = set()
    deferred_ns = set()
    loaded_ns = set()
    removed_ns = set()
    clipped = False
    try:
        with path.open("rb") as stream:
            if tail_bytes:
                limit = tail_bytes * 1024
                offset = max(0, stream.seek(0, 2) - limit)
                clipped = offset > 0
                stream.seek(offset - int(clipped))
                data = stream.read(limit + int(clipped))
            else:
                data = stream.read()
    except OSError as exc:
        out["errors"].append("%s: %s" % (path.name, exc))
        sess["errors"] += 1
        sess["reason"] = "review-not-observed-incomplete-log"
        out["totals"]["reasons"][sess["reason"]] += 1
        return sess
    out["bytes_scanned"] += len(data)
    if clipped:
        _, _, data = data.partition(b"\n")
    invalid_before = out["counters"]["invalid_records"]
    for raw in data.splitlines():
        if not raw.strip():
            continue
        low = raw.lower()
        rec = decode_record(raw, out)
        if not rec:
            continue
        rtype = rec.get("type")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        ptype = payload.get("type")

        if rtype in ("additional_tools", "turn_context") or ptype == "turn_context":
            _tool_names_in(payload.get("tools") or payload, registered)
        if rtype == "session_meta":
            _tool_names_in(payload.get("tools") or {}, registered)
        # world_state.tools: 현재 로드된 네임스페이스 맵(null=제거됨)
        if rtype == "world_state" or ptype == "world_state":
            tmap = payload.get("tools") if isinstance(payload, dict) else None
            if isinstance(tmap, dict):
                for ns, val in tmap.items():
                    if isinstance(ns, str) and ns.startswith("mcp__"):
                        if val is None:
                            removed_ns.add(ns)
                        else:
                            loaded_ns.add(ns)  # ever-loaded(세션 중 한 번이라도 활성)
        # <tools> 블록의 Deferred tool namespaces 목록
        if b"Deferred tool namespaces" in raw or b"deferred tool" in low:
            try:
                blob = raw.decode("utf-8", "replace")
            except (UnicodeDecodeError, AttributeError):
                blob = ""
            deferred_ns.update(DEFERRED_NS_RE.findall(blob))

        # review-bridge guidance: instructions/messages naming the review tools
        if not sess["review_guidance"] and ptype in ("message", "user_message",
                                                   "instructions", "developer_message"):
            try:
                blob = json.dumps(payload, ensure_ascii=False)
            except (TypeError, ValueError):
                blob = ""
            if REVIEW_TOOL_RE.search(blob) or re.search(
                    r"review[^\n]{0,40}(mcp|grok|codex_review)|리뷰[^\n]{0,20}(mcp|브릿지)",
                    blob, re.IGNORECASE):
                sess["review_guidance"] = True

        # token snapshot
        if rtype == "event_msg" and ptype == "token_count":
            info = payload.get("info")
            usage = info.get("total_token_usage") if isinstance(info, dict) else None
            total = usage.get("total_tokens") if isinstance(usage, dict) else None
            if type(total) is int and total >= 0:
                sess["tokens"] = total
                sess["token_snapshot"] = True
            continue

        # tool call records
        if rtype == "response_item":
            if ptype in ("custom_tool_call", "function_call"):
                name = str(payload.get("name") or "?")
                status = str(payload.get("status") or "")
                if ptype == "custom_tool_call":
                    sess["exec_calls"] += 1
                    out["totals"]["exec_calls"] += 1
                    inp = str(payload.get("input") or "")
                    for nname in nested_tool_names(inp):
                        sess["nested_tools"][nname] += 1
                        out["totals"]["nested_tools"][nname] += 1
                        if REVIEW_TOOL_RE.search(nname):
                            sess["review_calls"] += 1
                            sess["review_tools"][nname] += 1
                            out["totals"]["review_calls"] += 1
                            out["totals"]["review_tools"][nname] += 1
                    for cmd in nested_cmd_strings(inp):
                        for cat in classify_grok_text(cmd):
                            sess["grok_categories"][cat] += 1
                            out["totals"]["grok_categories"][cat] += 1
                            if cat == "grok_cli_invocation":
                                sess["grok_cli"] += 1
                                out["totals"]["grok_cli_invocations"] += 1
                    for cat in classify_grok_text(inp):
                        sess["grok_categories"]["js:" + cat] += 1
                else:
                    sess["function_calls"][name] += 1
                    out["totals"]["function_calls"][name] += 1
                    if REVIEW_TOOL_RE.search(name):
                        sess["review_calls"] += 1
                        sess["review_tools"][name] += 1
                        out["totals"]["review_calls"] += 1
                        out["totals"]["review_tools"][name] += 1
                if status and status != "completed":
                    sess["errors"] += 1
                    out["totals"]["tool_call_errors"] += 1
                if name in ("spawn_agent", "followup_task", "wait_agent",
                            "send_message", "send_input"):
                    sess["subagent_events"] += 1
                    out["totals"]["subagent_events"] += 1
            continue

        # item_completed events
        if rtype == "event_msg" and ptype == "item_completed":
            item = payload.get("item") or {}
            itype = item.get("type")
            if itype == "CommandExecution":
                sess["command_executions"] += 1
                out["totals"]["command_executions"] += 1
                cmd_list = item.get("command") or []
                if not isinstance(cmd_list, list):
                    cmd_list = [cmd_list]
                cmd_text = " ".join(str(c) for c in cmd_list)
                failed = item.get("status") == "failed"
                if failed:
                    sess["command_failed"] += 1
                    out["totals"]["command_failed"] += 1
                    blob = str(item.get("stderr") or item.get("stdout")
                               or item.get("aggregated_output") or "")[:4000]
                    out["totals"]["failure_classes"][classify_failure(blob)] += 1
                for cat in classify_grok_text(cmd_text):
                    sess["grok_categories"][cat] += 1
                    out["totals"]["grok_categories"][cat] += 1
                    if cat == "grok_cli_invocation":
                        sess["grok_cli"] += 1
                        out["totals"]["grok_cli_invocations"] += 1
                if re.search(r"auto[_-]?route(?:\.cmd)?\s+route|auto[_-]?route\\",
                             cmd_text, re.IGNORECASE):
                    sess["auto_route_used"] = True
            elif itype == "McpToolCall":
                server = str(item.get("server") or "?")
                tool = str(item.get("tool") or "?")
                key = "%s.%s" % (server, tool)
                sess["mcp_calls"][key] += 1
                out["totals"]["mcp_calls"][key] += 1
                if REVIEW_TOOL_RE.search(tool) or REVIEW_TOOL_RE.search(key):
                    sess["review_calls"] += 1
                    sess["review_completion_events"] += 1
                    sess["review_tools"][key] += 1
                    out["totals"]["review_calls"] += 1
                    out["totals"]["review_tools"][key] += 1
                failed = (item.get("status") == "failed"
                          or (isinstance(item.get("result"), dict)
                              and item["result"].get("isError")))
                if failed:
                    out["totals"]["mcp_failures"][key] += 1
            elif itype == "FileChange":
                sess["file_changes"] += 1
                out["totals"]["file_changes"] += 1
            elif itype == "SubAgentActivity":
                sess["subagent_events"] += 1
                out["totals"]["subagent_events"] += 1
            continue

        # cheap raw-line fallbacks (only when the marker is present)
        if b"grok" in low:
            if b"auto_route" in low or b"auto-route" in low:
                sess["auto_route_used"] = True

    # 세션 종료 시점의 네임스페이스 상태: 로드됨 > 지연목록 > 미등록
    review_re = re.compile(r"awx|control_tower|review", re.IGNORECASE)
    listed_review_ns = sorted(
        {n for n in deferred_ns | loaded_ns | removed_ns if review_re.search(n)})
    sess["deferred_namespaces"] = sorted(deferred_ns)
    sess["loaded_namespaces"] = sorted(loaded_ns)
    sess["review_namespaces"] = listed_review_ns
    sess["review_registered"] = any(REVIEW_TOOL_RE.search(n) for n in registered)
    sess["registered_tool_count"] = len(registered)
    sess["review_registered_names"] = sorted(
        n for n in registered if REVIEW_TOOL_RE.search(n))[:8]
    partial = clipped or out["counters"]["invalid_records"] > invalid_before
    sess["record_coverage"] = "partial" if partial else "complete"
    if sess["review_completion_events"]:
        sess["reason"] = "review-called"
    elif sess["review_calls"]:
        sess["reason"] = "review-reference-only"
    elif partial:
        sess["reason"] = "review-not-observed-incomplete-log"
    elif any(review_re.search(n) for n in loaded_ns):
        sess["reason"] = ("loaded-unused-despite-guidance" if sess["review_guidance"]
                          else "loaded-unused-no-guidance")
    elif listed_review_ns or sess["review_registered"]:
        sess["reason"] = ("deferred-never-loaded-despite-guidance"
                          if sess["review_guidance"]
                          else "deferred-never-loaded")
    else:
        sess["reason"] = "review-tool-not-listed"
    out["totals"]["reasons"][sess["reason"]] += 1
    if sess["auto_route_used"]:
        out["totals"]["auto_route_sessions"] += 1
    return sess


def select_files(root, since, days, max_files):
    eligible = []
    for path in root.rglob("*.jsonl"):
        d = file_date(path)
        if d is None:
            continue
        if since is not None:
            if not (since <= d <= date.today() + timedelta(days=1)):
                continue
        elif not file_in_window(path, days):
            continue
        try:
            eligible.append((path.stat().st_mtime_ns, path))
        except OSError:
            continue
    return len(eligible), [p for _, p in heapq.nlargest(max_files, eligible)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default=str(Path.home() / ".codex" / "sessions"))
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--since", default=None)
    ap.add_argument("--max-files", type=int, default=30)
    ap.add_argument("--tail-kib", type=int, default=0,
                    help="per-file KiB cap; 0 reads the whole file")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--pretty", action="store_true")
    args = ap.parse_args(argv)

    if not (1 <= args.max_files <= 200 and 0 <= args.tail_kib <= 65536
            and 1 <= args.days <= 3650):
        ap.error("invalid window: 1<=max-files<=200, 0<=tail-kib<=65536, 1<=days<=3650")

    root = Path(args.sessions_dir)
    since = parse_since(args.since)
    out = {"generatedAtUtc": datetime.now(timezone.utc).isoformat(),
           "sessionsDir": str(root), "counters": Counter(), "errors": [],
           "bytes_scanned": 0,
           "totals": {"exec_calls": 0, "command_executions": 0, "command_failed": 0,
                      "file_changes": 0, "subagent_events": 0,
                      "tool_call_errors": 0, "review_calls": 0,
                      "grok_cli_invocations": 0, "auto_route_sessions": 0,
                      "function_calls": Counter(), "nested_tools": Counter(),
                      "mcp_calls": Counter(), "mcp_failures": Counter(),
                      "review_tools": Counter(), "grok_categories": Counter(),
                      "failure_classes": Counter(), "reasons": Counter()}}
    if not root.is_dir():
        print(json.dumps({"status": "error", "reason": "sessions-dir-missing",
                          "path": str(root)}))
        return 2
    if args.since is not None and since is None:
        out["errors"].append("invalid --since ignored: %r" % str(args.since)[:40])

    eligible, selected = select_files(root, since, args.days, args.max_files)
    sessions = []
    for path in selected:
        sess = scan_file(path, out, tail_bytes=args.tail_kib)
        sessions.append(sess)
        if sess["record_coverage"] != "unreadable":
            out["counters"]["files_read"] += 1

    total_cmds = out["totals"]["command_executions"]
    completions = Counter({tool: count for tool, count in out["totals"]["mcp_calls"].items()
                           if REVIEW_TOOL_RE.search(tool)})
    references = out["totals"]["review_tools"] - completions
    grok_cli_sessions = sum(1 for s in sessions if s["grok_cli"])
    registered_sessions = sum(1 for s in sessions if s["review_registered"])
    listed_sessions = sum(1 for s in sessions if s["review_namespaces"])
    loaded_sessions = sum(1 for s in sessions
                          if any("awx" in n or "control_tower" in n or "review" in n
                                 for n in s["loaded_namespaces"]))
    guidance_sessions = sum(1 for s in sessions if s["review_guidance"])

    report = {
        "schemaVersion": "awx.codex-review-audit.v2",
        "generatedAtUtc": out["generatedAtUtc"],
        "window": {"sessionsDir": out["sessionsDir"], "days": args.days,
                   "since": since.isoformat() if since else None,
                   "maxFiles": args.max_files, "tailKib": args.tail_kib,
                   "eligibleFiles": eligible, "selectedFiles": len(selected),
                   "filesRead": out["counters"]["files_read"],
                   "coverageScope": "available-file-bytes",
                   "coverage": dict(Counter(s["record_coverage"] for s in sessions)),
                   "bytesRead": out["bytes_scanned"]},
        "toolMix": {
            "execJsBridgeCalls": out["totals"]["exec_calls"],
            "commandExecutions": total_cmds,
            "commandFailed": out["totals"]["command_failed"],
            "commandFailRate": (round(out["totals"]["command_failed"] / total_cmds, 4)
                                if total_cmds else None),
            "functionCalls": dict(out["totals"]["function_calls"].most_common(40)),
            "nestedToolsTop": dict(out["totals"]["nested_tools"].most_common(40)),
            "mcpToolCalls": dict(out["totals"]["mcp_calls"].most_common(40)),
            "mcpFailures": dict(out["totals"]["mcp_failures"].most_common(20)),
            "fileChanges": out["totals"]["file_changes"],
            "subagentEvents": out["totals"]["subagent_events"],
            "toolCallErrors": out["totals"]["tool_call_errors"],
            "failureClasses": dict(out["totals"]["failure_classes"].most_common(20))},
        "reviewBridge": {
            "calls": sum(completions.values()),
            "byTool": dict(completions.most_common(20)),
            "sessionsWithCall": sum(bool(s["review_completion_events"]) for s in sessions),
            "references": sum(references.values()),
            "referencesByTool": dict(references.most_common(20)),
            "sessionsWithReference": sum(s["review_calls"] > s["review_completion_events"] for s in sessions),
            "sessionsRegistered": registered_sessions,
            "sessionsNsListed": listed_sessions,
            "sessionsNsLoaded": loaded_sessions,
            "sessionsWithGuidance": guidance_sessions,
            "nonUseReasons": dict(out["totals"]["reasons"].most_common())},
        "grok": {
            "cliInvocations": out["totals"]["grok_cli_invocations"],
            "cliSessions": grok_cli_sessions,
            "categories": dict(out["totals"]["grok_categories"].most_common(30))},
        "routing": {"autoRouteSessions": out["totals"]["auto_route_sessions"]},
        "sessions": [{
            "file": s["file"],
            "execCalls": s["exec_calls"],
            "commandExecutions": s["command_executions"],
            "commandFailed": s["command_failed"],
            "functionCalls": dict(s["function_calls"].most_common(12)),
            "mcpCalls": dict(s["mcp_calls"].most_common(12)),
            "reviewCalls": s["review_completion_events"],
            "reviewReferences": s["review_calls"] - s["review_completion_events"],
            "recordCoverage": s["record_coverage"],
            "reviewRegistered": s["review_registered"],
            "reviewRegisteredNames": s["review_registered_names"],
            "reviewNamespaces": s["review_namespaces"],
            "loadedReviewNs": [n for n in s["loaded_namespaces"]
                               if "awx" in n or "control_tower" in n or "review" in n],
            "reviewGuidance": s["review_guidance"],
            "autoRouteUsed": s["auto_route_used"],
            "grokCli": s["grok_cli"],
            "grokCategories": dict(s["grok_categories"].most_common(10)),
            "tokens": s["tokens"], "reason": s["reason"]}
            for s in sessions],
        "diagnostics": dict(out["counters"].most_common(30)),
        "errors": out["errors"][:20],
    }
    text = json.dumps(report, ensure_ascii=False,
                      indent=2 if args.pretty else None, default=str)
    if args.json_out:
        jpath = Path(args.json_out)
        jpath.parent.mkdir(parents=True, exist_ok=True)
        jpath.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
