#!/usr/bin/env python3
"""Codex session pattern miner (read-only).

Scans the newest N rollout-*.jsonl session logs (default: 5 under today's
~/.codex/sessions/YYYY/MM/DD folder) and emits one JSON summary:
latest user request per session, error/delay signatures (exception,
stale barrier, secret false positive, lease/index-lock, timeout,
rate-limit, apply_patch failures, MCP failures, long commands), and
tool call counts. Output goes to data/agent-handoff/codex-session-summary.json.

Usage:
    python -B scripts/codex_session_miner.py
        [--sessions-dir PATH]   (default: ~/.codex/sessions/<today Y/m/d>,
                                 fallback: ~/.codex/sessions recursive)
        [--max-files N]         (default: 5)
        [--out PATH]            (default: data/agent-handoff/codex-session-summary.json)
        [--repo-root PATH]      (default: parent of scripts/)
        [--filter-repo-root]    (only sessions whose cwd is inside repo-root;
                                 cwd-missing legacy fixtures stay eligible)
        [--pretty]
        [--exec-patterns]       Codex Desktop exec/js 패턴 집계 모드
        [--json]                exec-patterns 모드에서 Markdown 대신 JSON 출력

Never prints secret VALUES: samples are clipped and credential-shaped text
is masked. Session contents stay local.
"""
import argparse
import hashlib
import heapq
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    # best-effort: cp949 console safety; failure does not stop output
    except (AttributeError, ValueError, OSError):
        pass

_NMB_WARNED = set()


def _nmb_warn(func, exc, note=""):
    key = (func, type(exc).__name__, str(note)[:40])
    if key in _NMB_WARNED:
        return
    _NMB_WARNED.add(key)
    msg = str(exc)
    if len(msg) > 80:
        msg = msg[:77] + "..."
    print("[NMB] %s: %s: %s%s" % (func, type(exc).__name__, msg,
                                (" [%s]" % str(note)[:40]) if note else ""),
          file=sys.stderr)


# --- signatures -------------------------------------------------------------
_FP_WORD = "오탐|false[-_ ]?positive".encode("utf-8")
_DENY_WORD = "액세스가 거부".encode("utf-8")
ERROR_SIGNATURES = {
    "stale_barrier": re.compile(rb"stale[-_ ]?barrier|staleBarrier", re.I),
    "secret_false_positive": re.compile(
        rb"secret[-_ ]?pattern[^\n]{0,120}(" + _FP_WORD + rb")"
        rb"|(" + _FP_WORD + rb")[^\n]{0,120}secret[-_ ]?pattern", re.I),
    "secret_guard": re.compile(
        rb'secret-pattern|firstBlockingRule\\?"\s*:\s*\\?"secret', re.I),
    "exception": re.compile(
        rb"Traceback \(most recent call last\)|Exception in thread"
        rb"|\b[A-Za-z_][\w.$]{2,60}Exception\b"),
    "applypatch_fail": re.compile(
        rb"Failed to find expected lines|invalid hunk", re.I),
    "lease_conflict": re.compile(
        rb"lease-conflict|source-lease-drift|LeaseConflict|targetConflict", re.I),
    "index_lock": re.compile(rb"index\.lock|index-lock", re.I),
    "rate_limit": re.compile(
        rb"\b429\s*[:=]?\s+Too Many Requests\b"
        rb"|\b(?:status|error)(?:\s+code)?\s*[:=]?\s*429\b"
        rb"|\brate[-_ ]?limited\b"
        rb"|\brate[-_ ]?limit[^\n]{0,60}(?:exceeded|reached|error)"
        rb"|\b(?:exceeded|reached|hit)[^\n]{0,40}rate[-_ ]?limit"
        rb"|\bToo Many Requests\b", re.I),
    "auth_error": re.compile(
        rb"\b40[13]\s*[:=]?\s+(?:Unauthorized|Forbidden)\b"
        rb"|\b(?:status|error)(?:\s+code)?\s*[:=]?\s*40[13]\b"
        rb"|\bauthentication failed\b", re.I),
    "timeout": re.compile(
        rb"\btimed\s+out\b"
        rb"|\btimeout\s+(?:exceeded|expired|error|after|waiting)\b"
        rb"|\b(?:exceeded|hit|reached)\s+(?:the\s+)?timeout\b"
        rb"|\bdeadline exceeded\b|\bTimeoutError\b|\btimeout exception\b", re.I),
    "permission_denied": re.compile(
        rb"Access is denied|permission denied|PermissionDenied|" + _DENY_WORD
        + rb"|os error 5[^\n]{0,100}(?:access is denied|permission denied)"
        + rb"|(?:access is denied|permission denied)[^\n]{0,100}os error 5", re.I),
    "stream_error": re.compile(
        rb"stream error|stream disconnected|error while streaming|econnreset", re.I),
}
TRUNC_TOKEN_RE = re.compile(rb"Warning: truncated output \(original token count: (\d+)\)")
RULE_DOC_LINE_RE = re.compile(
    rb"^\s*(?:\d+[.)]|[-*+]\s).*(?:`|(?:\b(?:add|use|treat)\b)"
    rb"|(?:\brules?\b)|(?:\bnoise\b)|(?:\bnot failure\b)"
    rb"|(?:\bnever retry\b)|(?:\bno\s+[^\n]{0,30}\bretry\b))"
    rb"|\b(?:treat|consider)\b[^\n]{0,100}\b(?:noise|false positive|not failure)\b"
    rb"|^\s*(?:rules?|docs?|instructions?)\s+(?:say|state|note)\b", re.I)
EXIT_CODE_TEXT_RE = re.compile(r"\bexit[_ ]code\s*[:=]\s*(-?\d+)\b", re.I)

SECRET_TEXT_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|rt_[A-Za-z0-9_\-]{8,}|(api[_-]?key|token|secret|password)"
    r"[\"'=:\s]+[A-Za-z0-9_\-\.]{8,})", re.IGNORECASE)
CREDENTIAL_HEADER_RE = re.compile(
    r"\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+",
    re.IGNORECASE)
BEARER_VALUE_RE = re.compile(r"\bbearer\s+[^\s\"'<>]+", re.IGNORECASE)

CONTEXT_BLOCK_RE = re.compile(
    r"^<\w[\w\-]*(?:_context|_instructions|_info)\b[^>]*>.*?</\w[\w\-]*(?:_context|_instructions|_info)>",
    re.I | re.S)
BOILER_TAG_RE = re.compile(
    r"^<(heartbeat|system-reminder|context_reminder|automated_context|rules|dispatch)\b[^>]*>.*?</\1>",
    re.I | re.S)
BOILER_PREFIXES = (
    "# agents.md instructions", "<instructions>", "you are codex",
    "## memory", "# dispatch header", "## shared memory",
    "<available_skills", "<system_info", "# role:")
MAX_USER_REQUEST = 400
MAX_SAMPLE = 160
LONG_RUN_SECONDS = 600.0


def _redact(text):
    masked = CREDENTIAL_HEADER_RE.sub("***", str(text or ""))
    masked = BEARER_VALUE_RE.sub("***", masked)
    return SECRET_TEXT_RE.sub("***", masked)


def clip(text, n):
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def _try_json(text):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def clean_request(text):
    """Strip instruction/context wrappers; '' when the text is pure boilerplate."""
    t = (text or "").strip()
    if not t:
        return ""
    for _ in range(6):
        m = CONTEXT_BLOCK_RE.match(t) or BOILER_TAG_RE.match(t)
        if m:
            t = t[m.end():].strip()
            continue
        low = t.lower()
        if "</instructions>" in low:
            head = low[: low.rindex("</instructions>")]
            if "<instructions" in head or head.lstrip().startswith("#"):
                t = t[low.rindex("</instructions>") + len("</instructions>"):].strip()
                continue
        break
    low = t.lower()
    if not t or any(low.startswith(p) for p in BOILER_PREFIXES):
        return ""
    if CONTEXT_BLOCK_RE.match(t):
        return ""
    return t


def msg_text(content):
    out = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                t = part.get("text")
                if isinstance(t, str):
                    out.append(t)
            elif isinstance(part, str):
                out.append(part)
    elif isinstance(content, str):
        out.append(content)
    return "\n".join(out)


def new_session(path):
    return {"file": path.name, "size_bytes": 0, "session_id": None,
            "model_provider": None, "originator": None, "cli_version": None,
            "cwd": None, "cohort": None, "exec_wrapper_calls": 0,
            "first_ts": None, "last_ts": None, "user_turns": 0,
            "latest_user_request": None, "_req_ts": None,
            "tool_calls": Counter(), "commands_run": 0, "command_failures": 0,
            "mcp_calls": 0, "mcp_failures": 0,
            "error_counts": Counter(), "compactions": 0,
            "wait_calls": 0, "trunc_warnings": 0, "long_runs": [],
            "tokens": None, "parse_errors": 0,
            "_call_ids": set(), "_failed_call_ids": set(),
            "_failure_blob_hashes": set()}


def note_ts(s, rec):
    ts = parse_iso(rec.get("timestamp"))
    if ts is None:
        return None
    if s["first_ts"] is None or ts < s["first_ts"]:
        s["first_ts"] = ts
    if s["last_ts"] is None or ts > s["last_ts"]:
        s["last_ts"] = ts
    return ts


def note_user(s, content, ts):
    s["user_turns"] += 1
    parts = content if isinstance(content, list) else [content]
    for part in parts:
        text = part.get("text") if isinstance(part, dict) else part
        g = clean_request(text if isinstance(text, str) else "")
        if g:
            key = ts or datetime.min.replace(tzinfo=timezone.utc)
            if s["_req_ts"] is None or key >= s["_req_ts"]:
                s["_req_ts"] = key
                s["latest_user_request"] = clip(_redact(g), MAX_USER_REQUEST)
            return


def _without_rule_doc_lines(blob):
    lines = (blob or b"").splitlines()
    if not lines:
        return blob or b""
    kept = [line for line in lines if not RULE_DOC_LINE_RE.search(line)]
    return b"\n".join(kept)


def scan_error_text(s, out, blob, cap_classes=None):
    """blob: bytes of one failed terminal event/output. Update error counters."""
    blob = _without_rule_doc_lines(blob)
    hits = []
    for klass, pat in ERROR_SIGNATURES.items():
        if cap_classes is not None and klass in cap_classes:
            continue
        if pat.search(blob):
            s["error_counts"][klass] += 1
            out["errors_by_class"][klass] += 1
            hits.append(klass)
            if cap_classes is not None:
                cap_classes.add(klass)
    for _ in TRUNC_TOKEN_RE.finditer(blob):
        s["trunc_warnings"] += 1
        out["errors_by_class"]["truncated_output"] += 1
    return hits


def add_sample(s, out, klass, text):
    if len(out["error_samples"]) < 10:
        out["error_samples"].append(
            {"session": s["file"], "class": klass,
             "text": clip(_redact(text), MAX_SAMPLE)})


def _call_identifier(obj):
    if not isinstance(obj, dict):
        return None
    for key in ("call_id", "callId", "callID", "id"):
        val = obj.get(key)
        if val is not None and str(val):
            return str(val)
    return None


def _remember_call(s, p):
    cid = _call_identifier(p)
    if not cid:
        return
    s["_call_ids"].add(cid)
    if p.get("status") == "failed":
        s["_failed_call_ids"].add(cid)


def _mark_terminal_failure(s, item):
    if not isinstance(item, dict):
        return
    for key in ("call_id", "callId", "callID"):
        val = item.get(key)
        if val is not None and str(val):
            s["_failed_call_ids"].add(str(val))


def _failure_hash(text):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _remember_failure_texts(s, *texts):
    for text in texts:
        digest = _failure_hash(text)
        if digest:
            s["_failure_blob_hashes"].add(digest)


def scan_failure_text(s, out, text, with_samples=False, cap_classes=None):
    blob = _without_rule_doc_lines((text or "").encode("utf-8", "replace"))
    hits = scan_error_text(s, out, blob, cap_classes=cap_classes)
    if with_samples:
        for klass in hits:
            pat = ERROR_SIGNATURES[klass]
            m = pat.search(blob)
            frag = blob[max(0, m.start() - 60):m.end() + 60].decode(
                "utf-8", "replace") if m else ""
            add_sample(s, out, klass, frag)
    return hits


def _text_content(value, depth=0):
    if depth > 4 or value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(part for part in
                         (_text_content(v, depth + 1) for v in value) if part)
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        parts = []
        for key in ("output", "error", "message", "stderr", "stdout",
                    "aggregated_output", "content", "data"):
            if key in value:
                part = _text_content(value.get(key), depth + 1)
                if part:
                    parts.append(part)
        return "\n".join(parts)
    return ""


def _int_or_none(value):
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _failed_status(value):
    return str(value or "").strip().lower() in (
        "failed", "error", "errored", "rejected")


def _segment_from_obj(obj):
    if not isinstance(obj, dict):
        return None
    candidates = []
    value = obj.get("value")
    if isinstance(value, dict):
        candidates.append((value, obj.get("status") or value.get("status")))
    candidates.append((obj, obj.get("status")))
    output_keys = ("output", "error", "stderr", "stdout", "aggregated_output",
                   "content")
    for data, status in candidates:
        if ("exit_code" not in data and "exitCode" not in data
                and not any(k in data for k in output_keys)):
            continue
        return {"text": _text_content(data),
                "exit_code": _int_or_none(
                    data.get("exit_code", data.get("exitCode"))),
                "status_failed": _failed_status(status)}
    return None


def _raw_output_texts(output):
    if isinstance(output, str):
        return [output]
    if isinstance(output, list):
        texts = []
        for part in output:
            if isinstance(part, str):
                texts.append(part)
            elif isinstance(part, dict):
                if isinstance(part.get("text"), str):
                    texts.append(part["text"])
                else:
                    text = _text_content(part)
                    if text:
                        texts.append(text)
        return texts
    if isinstance(output, dict):
        text = _text_content(output)
        if text:
            return [text]
        return [json.dumps(output, ensure_ascii=False)]
    return []


def _output_segments(output, include_raw=False):
    if isinstance(output, dict):
        segment = _segment_from_obj(output)
        if segment is not None:
            return [segment]
    structured = []
    raw = []
    for text in _raw_output_texts(output):
        parsed = _try_json(text)
        segment = _segment_from_obj(parsed) if parsed is not None else None
        if segment is not None:
            structured.append(segment)
            continue
        if not text:
            continue
        m = EXIT_CODE_TEXT_RE.search(text)
        raw.append({"text": text,
                    "exit_code": int(m.group(1)) if m else None,
                    "status_failed": False})
    if structured and include_raw:
        return structured + raw
    return structured or raw


def handle_call_output(s, out, p):
    cid = _call_identifier(p)
    if not cid or cid not in s["_call_ids"]:
        return
    call_failed = cid in s["_failed_call_ids"]
    output_cap_classes = set()
    for segment in _output_segments(p.get("output"), include_raw=call_failed):
        exit_code = segment.get("exit_code")
        nonzero_exit = exit_code is not None and exit_code != 0
        if not (call_failed or nonzero_exit or segment.get("status_failed")):
            continue
        digest = _failure_hash(segment.get("text"))
        if digest and digest in s["_failure_blob_hashes"]:
            continue
        scan_failure_text(s, out, segment.get("text"), with_samples=True,
                          cap_classes=output_cap_classes)


def handle_command_item(s, out, item):
    s["commands_run"] += 1
    out["totals"]["commands"] += 1
    exit_code = _int_or_none(item.get("exit_code", item.get("exitCode")))
    if exit_code is not None and exit_code != 0:
        _mark_terminal_failure(s, item)
    failed = item.get("status") == "failed"
    if failed:
        s["command_failures"] += 1
        out["totals"]["command_failed"] += 1
        _mark_terminal_failure(s, item)
        stderr = str(item.get("stderr") or "")
        stdout = str(item.get("stdout") or item.get("aggregated_output") or "")
        blob = stderr + "\n" + stdout
        _remember_failure_texts(s, stderr, stdout,
                                str(item.get("aggregated_output") or ""), blob)
        first = next((ln.strip() for ln in blob.splitlines() if ln.strip()), "")
        add_sample(s, out, "command_failed", first)
        scan_failure_text(s, out, blob, with_samples=True)
    dur = item.get("duration") or {}
    try:
        secs = float(dur.get("secs") or 0) + float(dur.get("nanos") or 0) / 1e9
    except (TypeError, ValueError):
        secs = 0.0
    if secs >= LONG_RUN_SECONDS:
        s["long_runs"].append(round(secs, 1))
        out["errors_by_class"]["long_command"] += 1


def handle_mcp_item(s, out, item):
    s["mcp_calls"] += 1
    out["totals"]["mcp_calls"] += 1
    failed = (item.get("status") == "failed"
              or item.get("isError") is True
              or (isinstance(item.get("result"), dict)
                  and item["result"].get("isError")))
    if failed:
        s["mcp_failures"] += 1
        out["totals"]["mcp_failed"] += 1
        _mark_terminal_failure(s, item)
        s["error_counts"]["mcp_failure"] += 1
        out["errors_by_class"]["mcp_failure"] += 1
        parts = []
        for key in ("error", "output", "stderr", "stdout", "message"):
            text = _text_content(item.get(key))
            if text:
                parts.append(text)
        result_text = _text_content(item.get("result"))
        if result_text:
            parts.append(result_text)
        key = "%s.%s" % (item.get("server", "?"), item.get("tool", "?"))
        add_sample(s, out, "mcp_failure", key)
        scan_failure_text(s, out, "\n".join(parts), with_samples=True)


def handle_response_item(s, out, p):
    t = p.get("type")
    if t == "message":
        if p.get("role") == "user":
            note_user(s, p.get("content"), s["last_ts"])
    elif t in ("function_call", "custom_tool_call"):
        name = p.get("name") or "?"
        s["tool_calls"][name] += 1
        out["tool_calls"][name] += 1
        _remember_call(s, p)
        if name == "exec":
            s["exec_wrapper_calls"] += 1
            out["totals"]["exec_wrapper_calls"] += 1
        if name == "wait":
            s["wait_calls"] += 1
            out["totals"]["wait_calls"] += 1
    elif t in ("function_call_output", "custom_tool_call_output"):
        handle_call_output(s, out, p)


def session_cohort(meta):
    source = meta.get("source") if isinstance(meta, dict) else None
    thread_source = str(meta.get("thread_source") or "").strip().lower()
    originator = str(meta.get("originator") or "").strip().lower()
    source_text = source.strip().lower() if isinstance(source, str) else ""
    if isinstance(source, dict) and "subagent" in source:
        return "subagent"
    if thread_source == "subagent" or source_text == "subagent":
        return "subagent"
    if source_text == "exec" or originator == "codex_exec":
        return "exec"
    return "desktop"


def handle_record(s, out, rec):
    if not isinstance(rec, dict):
        s["parse_errors"] += 1
        out["diagnostics"]["invalid_records"] += 1
        return
    note_ts(s, rec)
    rtype = rec.get("type")
    p = rec.get("payload")
    target = p if isinstance(p, dict) else {}
    if rtype == "session_meta":
        s["session_id"] = target.get("session_id") or target.get("id")
        s["model_provider"] = target.get("model_provider")
        s["originator"] = target.get("originator")
        s["cli_version"] = target.get("cli_version")
        cwd = target.get("cwd")
        s["cwd"] = str(cwd) if cwd else None
        s["cohort"] = session_cohort(target)
    elif rtype == "compacted":
        s["compactions"] += 1
        out["totals"]["compactions"] += 1
    elif rtype == "response_item":
        handle_response_item(s, out, target)
    elif rtype == "event_msg":
        et = target.get("type")
        if et == "item_completed":
            item = target.get("item") or {}
            it = item.get("type")
            if it == "UserMessage":
                note_user(s, item.get("message") or item.get("content"), s["last_ts"])
            elif it == "CommandExecution":
                handle_command_item(s, out, item)
            elif it == "McpToolCall":
                handle_mcp_item(s, out, item)
        elif et == "token_count":
            info = target.get("info")
            usage = info.get("total_token_usage") if isinstance(info, dict) else None
            total = usage.get("total_tokens") if isinstance(usage, dict) else None
            if type(total) is int and total >= 0:
                s["tokens"] = total
    elif rtype == "userMessage":
        note_user(s, target.get("content"), s["last_ts"])
    elif rtype == "commandExecution":
        handle_command_item(s, out, target)


def scan_file(path, out):
    s = new_session(path)
    try:
        stream = open(path, "rb")
    except OSError as exc:
        out["diagnostics"]["unreadable_files"] += 1
        _nmb_warn("scan_file", exc, path.name)
        return s
    with stream:
        for line in stream:
            if not line.strip():
                continue
            s["size_bytes"] += len(line)
            try:
                rec = json.loads(line)
            except (ValueError, UnicodeDecodeError) as exc:
                s["parse_errors"] += 1
                out["diagnostics"]["invalid_records"] += 1
                _nmb_warn("decode", exc, path.name)
                continue
            handle_record(s, out, rec)
    return s


def default_sessions_dir():
    today = datetime.now()
    base = Path.home() / ".codex" / "sessions"
    dated = base / today.strftime("%Y") / today.strftime("%m") / today.strftime("%d")
    return dated if dated.is_dir() else base


def read_session_cwd(path, max_records=80):
    try:
        stream = open(path, "rb")
    except OSError:
        return None
    with stream:
        for idx, line in enumerate(stream):
            if idx >= max_records:
                break
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(rec, dict) or rec.get("type") != "session_meta":
                continue
            payload = rec.get("payload")
            if isinstance(payload, dict) and payload.get("cwd"):
                return str(payload.get("cwd"))
            return None
    return None


def _norm_path_text(path):
    try:
        return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))
    except (TypeError, ValueError, OSError):
        return ""


def path_within_boundary(path, boundary):
    child = _norm_path_text(path)
    root = _norm_path_text(boundary)
    if not child or not root:
        return False
    try:
        return os.path.commonpath((root, child)) == root
    except ValueError:
        return False


def filter_eligible_repo_root(eligible, repo_root):
    kept = []
    filtered = 0
    for pair in eligible:
        cwd = read_session_cwd(pair[1])
        if cwd is None or path_within_boundary(cwd, repo_root):
            kept.append(pair)
        else:
            filtered += 1
    return kept, filtered


def session_row(s):
    dur = None
    if s["first_ts"] and s["last_ts"]:
        dur = round((s["last_ts"] - s["first_ts"]).total_seconds(), 1)
    return {
        "file": s["file"], "sessionId": s["session_id"],
        "sizeBytes": s["size_bytes"],
        "firstTsUtc": s["first_ts"].isoformat() if s["first_ts"] else None,
        "lastTsUtc": s["last_ts"].isoformat() if s["last_ts"] else None,
        "durationSeconds": dur,
        "modelProvider": s["model_provider"], "originator": s["originator"],
        "cliVersion": s["cli_version"],
        "cwd": s["cwd"], "cohort": s["cohort"],
        "execWrapperCalls": s["exec_wrapper_calls"],
        "userTurns": s["user_turns"],
        "latestUserRequest": s["latest_user_request"],
        "toolCalls": dict(s["tool_calls"].most_common()),
        "commandsRun": s["commands_run"],
        "commandFailures": s["command_failures"],
        "mcpCalls": s["mcp_calls"], "mcpFailures": s["mcp_failures"],
        "errorCounts": dict(s["error_counts"].most_common()),
        "waitCalls": s["wait_calls"], "compactions": s["compactions"],
        "truncWarnings": s["trunc_warnings"],
        "longRuns": sorted(s["long_runs"], reverse=True)[:5],
        "tokens": s["tokens"], "parseErrors": s["parse_errors"]}


# --- exec-patterns profile (W01) ----------------------------------------------
# Aggregate exec/js tool-call patterns across ~/.codex/sessions JSONLs.
# Emits only redacted aggregates: tool names, repo script paths, counts and
# arg hashes. Raw args, command text and prompt prose are never emitted.
try:
    import codex_session_friction as _csf
except ImportError:  # namespace-package import path (scripts.codex_session_miner)
    try:
        from scripts import codex_session_friction as _csf
    except ImportError:
        _csf = None

_EXEC_JS_CUSTOM_TOOLS = frozenset(("exec", "js"))
_EXEC_FUNCTION_TOOLS = frozenset(("exec", "exec_command", "shell", "run_command"))
_CMD_VALUE_KEYS = frozenset(
    ("cmd", "command", "commands", "script", "shell", "shell_command"))
_JS_VALUE_KEYS = frozenset(("code", "input"))
_JSONISH_KEYS = frozenset(("args", "arguments", "parameters"))
_HIDDEN_WINDOW_RE = re.compile(
    r"-windowstyle(?:\s*:\s*|\s+)hidden|create_no_window|\bagent_run\b", re.I)
_EXEC_COMMAND_RE = re.compile(r"\bexec_command\s*\(")
_OBJ_CMD_KEY_RE = re.compile(r"[\"']?(?:cmd|command)[\"']?\s*:\s*")
_TARGET_TOKEN_RE = re.compile(
    r"(?i)(?<![\w.\\/])((?:powershell|pwsh)(?:\.exe)?|cmd(?:\.exe)?"
    r"|(?:[\w.\-]+[\\/])*[\w.\-]+\.(?:bat|cmd))(?![\w])")
_LAUNCHER_HEADS = frozenset(
    ("start-process", "saps", "start", "call", "invoke-item", "ii"))
_WORKER_SIGNAL_RE = re.compile(
    r"agent_run|dispatch|worker|daemon|watch|supervis|resident|server|bridge|poll",
    re.I)
_FALLBACK_SCRIPT_RE = re.compile(
    r"(scripts[\\/][\w.\-]+\.(?:py|ps1|cmd|bat)|__patch_drop__[\\/][\w.\-]+\.(?:py|ps1)"
    r"|[\w.\-]+\.(?:bat|cmd))\b", re.IGNORECASE)
_PIECE_HEAD_RE = re.compile(r"[\"']?([^\s\"';&|()]+)")
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_JS_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f",
               "v": "\v", "0": "\0"}
_MAX_DUP_GROUPS = 100000


def _piece_head(piece):
    """First command word of a shell piece, stripped of call operators."""
    s = (piece or "").lstrip()
    while s[:1] in ("&", "."):
        s = s[1:].lstrip()
    m = _PIECE_HEAD_RE.match(s)
    return m.group(1) if m else ""


def _skip_braced(text, i):
    """text[i] == '{' -> index just past the matching '}' (quote-aware)."""
    depth = 0
    j = i
    n = len(text)
    quote = None
    while j < n:
        ch = text[j]
        if quote is not None:
            if ch == "\\":
                j += 2
                continue
            if ch == quote:
                quote = None
            j += 1
            continue
        if ch in "\"'`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def _js_string_at(text, i):
    """Parse a JS string literal at text[i]; -> (decoded, next_index) or (None, i)."""
    quote = text[i]
    if quote not in "\"'`":
        return None, i
    out = []
    j = i + 1
    n = len(text)
    while j < n:
        ch = text[j]
        if ch == "\\":
            if j + 1 >= n:
                break
            nxt = text[j + 1]
            if nxt in _JS_ESCAPES:
                out.append(_JS_ESCAPES[nxt])
                j += 2
                continue
            if nxt == "x" and j + 3 < n \
                    and all(c in _HEX_DIGITS for c in text[j + 2:j + 4]):
                out.append(chr(int(text[j + 2:j + 4], 16)))
                j += 4
                continue
            if nxt == "u":
                if j + 2 < n and text[j + 2] == "{":
                    end = text.find("}", j + 3)
                    if end != -1 and 0 < end - (j + 3) <= 6:
                        try:
                            out.append(chr(int(text[j + 3:end], 16)))
                            j = end + 1
                            continue
                        except ValueError:
                            pass
                elif j + 5 < n \
                        and all(c in _HEX_DIGITS for c in text[j + 2:j + 6]):
                    out.append(chr(int(text[j + 2:j + 6], 16)))
                    j += 6
                    continue
            if nxt == "\n":
                j += 2
                continue
            if nxt == "\r":
                j += 2
                if j < n and text[j] == "\n":
                    j += 1
                continue
            out.append(nxt)
            j += 2
            continue
        if ch == quote:
            return "".join(out), j + 1
        if quote == "`" and ch == "$" and j + 1 < n and text[j + 1] == "{":
            j = _skip_braced(text, j + 1)
            continue
        out.append(ch)
        j += 1
    return None, i


def _js_exec_commands(text):
    """Extract shell command strings from tools.exec_command(...) JS calls."""
    cmds = []
    if not isinstance(text, str) or "exec_command" not in text:
        return cmds
    n = len(text)
    for m in _EXEC_COMMAND_RE.finditer(text):
        i = m.end()
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            continue
        if text[i] == "{":
            # bounded scan of the object literal for a cmd/command key
            depth = 0
            j = i
            quote = None
            limit = min(n, i + 12000)
            obj_end = limit
            while j < limit:
                ch = text[j]
                if quote is not None:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == quote:
                        quote = None
                    j += 1
                    continue
                if ch in "\"'`":
                    quote = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        obj_end = j
                        break
                j += 1
            km = _OBJ_CMD_KEY_RE.search(text[i:obj_end])
            if km:
                pos = i + km.end()
                while pos < n and text[pos] in " \t\r\n":
                    pos += 1
                if pos < n and text[pos] in "\"'`":
                    val, _ = _js_string_at(text, pos)
                    if val:
                        cmds.append(val)
            continue
        if text[i] in "\"'`":
            val, _ = _js_string_at(text, i)
            if val:
                cmds.append(val)
    return cmds


def _collect_exec_texts(obj, depth=0):
    """Yield ('shell'|'js', text) command candidates from parsed tool args."""
    if depth > 4 or obj is None:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in _CMD_VALUE_KEYS:
                if isinstance(v, str):
                    yield "shell", v
                elif isinstance(v, list):
                    for it in v:
                        if isinstance(it, str):
                            yield "shell", it
                elif isinstance(v, (dict, list)):
                    yield from _collect_exec_texts(v, depth + 1)
            elif kl in _JS_VALUE_KEYS:
                if isinstance(v, str):
                    sub = _try_json(v)
                    if sub is not None and isinstance(sub, (dict, list)):
                        yield from _collect_exec_texts(sub, depth + 1)
                    else:
                        yield "js", v
                else:
                    yield from _collect_exec_texts(v, depth + 1)
            elif kl in _JSONISH_KEYS and isinstance(v, str):
                sub = _try_json(v)
                if sub is not None and isinstance(sub, (dict, list)):
                    yield from _collect_exec_texts(sub, depth + 1)
            elif isinstance(v, (dict, list)):
                yield from _collect_exec_texts(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                yield from _collect_exec_texts(v, depth + 1)


def _call_commands(kind, name, args_text, payload):
    """Shell command strings carried by one tool call (best effort)."""
    cmds = []
    if kind == "custom_tool_call":
        inp = payload.get("input")
        if name in _EXEC_JS_CUSTOM_TOOLS and isinstance(inp, str):
            cmds.extend(_js_exec_commands(inp))
        return cmds
    parsed = _try_json(args_text)
    if parsed is None:
        if str(name).lower() in _EXEC_FUNCTION_TOOLS \
                and isinstance(args_text, str) and args_text.strip():
            cmds.append(args_text)
        return cmds
    for tag, text in _collect_exec_texts(parsed):
        if tag == "shell":
            cmds.append(text)
        else:
            cmds.extend(_js_exec_commands(text))
    return cmds


def _script_names(cmd):
    if _csf is not None:
        try:
            return _csf.script_names(cmd)
        except Exception as exc:
            _nmb_warn("exec_script_names", exc)
    return [m.group(1).replace("/", "\\").lower()
            for m in _FALLBACK_SCRIPT_RE.finditer(cmd or "")]


def _shell_pieces(cmd):
    if _csf is not None:
        try:
            return _csf._shell_pieces(cmd)
        except Exception as exc:
            _nmb_warn("exec_shell_pieces", exc)
    return [(p, "") for p in re.split(r";|&&|\|\||\||\r?\n", cmd or "")]


def _piece_popup_kinds(piece):
    """Popup-relevant invocation kinds contributed by one shell piece."""
    kinds = set()
    head = _piece_head(piece)
    if not head:
        return kinds
    hl = head.lower()
    if hl.endswith((".bat", ".cmd")):
        kinds.add("batch")
        return kinds
    base = hl
    for suf in (".exe", ".com"):
        if base.endswith(suf):
            base = base[: -len(suf)]
            break
    base = base.replace("\\", "/").rsplit("/", 1)[-1]
    if base in ("powershell", "pwsh"):
        kinds.add("powershell")
        return kinds
    if base == "cmd":
        kinds.add("cmd")
        return kinds
    if base in _LAUNCHER_HEADS:
        for tm in _TARGET_TOKEN_RE.finditer(piece):
            tok = tm.group(1).lower()
            tb = tok.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            for suf in (".exe", ".com"):
                if tb.endswith(suf):
                    tb = tb[: -len(suf)]
                    break
            if tb in ("powershell", "pwsh"):
                kinds.add("powershell")
            elif tb == "cmd":
                kinds.add("cmd")
            elif tb.endswith((".bat", ".cmd")):
                kinds.add("batch")
    return kinds


def _ps_cmd_kinds(cmd):
    """PowerShell/CMD/batch invocation kinds present, ignoring hidden flags."""
    kinds = set()
    for piece, _sep in _shell_pieces(cmd):
        kinds |= _piece_popup_kinds(piece)
    return kinds


def _popup_target(cmd):
    for piece, _sep in _shell_pieces(cmd):
        if not _piece_popup_kinds(piece):
            continue
        names = _script_names(piece)
        if names:
            return names[0]
        head = _piece_head(piece)
        if head and not head.startswith(("$", "-")) and "=" not in head:
            return clip(_redact(head), 40)
        return "inline"
    return "inline"


def _new_exec_state():
    return {"files_read": 0, "invalid_records": 0, "unreadable_files": 0,
            "tool_calls": 0, "calls_without_turn": 0,
            "shell_commands": 0, "ps_cmd_commands": 0, "popup_commands": 0,
            "dup_groups_capped": 0,
            "tool_names": Counter(), "tool_kinds": Counter(),
            "scripts": Counter(), "script_files": defaultdict(set),
            "popup_kinds": Counter(), "popup_targets": Counter(),
            "dup_groups": {}}


def _handle_exec_call(p, kind, fname, st):
    name = str(p.get("name") or "?")
    ns = p.get("namespace")
    kind_key = "%s:%s%s" % (kind, (str(ns) + ".") if ns else "", name)
    st["tool_calls"] += 1
    st["tool_names"][name] += 1
    st["tool_kinds"][kind_key] += 1

    meta = p.get("internal_chat_message_metadata_passthrough")
    turn = meta.get("turn_id") if isinstance(meta, dict) else None
    if turn is None:
        turn = p.get("turn_id")
    args_text = p.get("input") if kind == "custom_tool_call" \
        else p.get("arguments")
    if not isinstance(args_text, str):
        args_text = (json.dumps(args_text, ensure_ascii=False)
                     if args_text is not None else "")

    norm = " ".join(args_text.split())
    arg_hash = hashlib.sha256(norm.encode("utf-8", "replace")).hexdigest()[:16]
    turn_key = str(turn) if turn else "~file:" + fname
    if turn is None:
        st["calls_without_turn"] += 1
    gkey = (turn_key, kind_key, arg_hash)
    if gkey in st["dup_groups"] or len(st["dup_groups"]) < _MAX_DUP_GROUPS:
        st["dup_groups"][gkey] = st["dup_groups"].get(gkey, 0) + 1
    else:
        st["dup_groups_capped"] += 1

    for cmd in _call_commands(kind, name, args_text, p):
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        st["shell_commands"] += 1
        for sname in _script_names(cmd):
            st["scripts"][sname] += 1
            st["script_files"][sname].add(fname)
        kinds = _ps_cmd_kinds(cmd)
        if kinds:
            st["ps_cmd_commands"] += 1
            if not _HIDDEN_WINDOW_RE.search(cmd):
                st["popup_commands"] += 1
                target = _popup_target(cmd)
                for k in kinds:
                    st["popup_kinds"][k] += 1
                    st["popup_targets"]["%s|%s" % (k, target)] += 1


def _scan_exec_file(path, st):
    st["files_read"] += 1
    fname = path.name
    try:
        stream = open(path, "rb")
    except OSError as exc:
        st["unreadable_files"] += 1
        _nmb_warn("exec_scan_file", exc, fname)
        return
    with stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except (ValueError, UnicodeDecodeError) as exc:
                st["invalid_records"] += 1
                _nmb_warn("exec_decode", exc, fname)
                continue
            if not isinstance(rec, dict) or rec.get("type") != "response_item":
                continue
            p = rec.get("payload")
            if not isinstance(p, dict):
                continue
            pt = p.get("type")
            if pt in ("function_call", "custom_tool_call"):
                _handle_exec_call(p, pt, fname, st)


def profile_desktop_exec_patterns(sessions_dir, max_files=150):
    """Stream ~/.codex/sessions/**/*.jsonl -> redacted exec-patterns profile."""
    root = Path(sessions_dir)
    st = _new_exec_state()
    report_dir_missing = not root.is_dir()
    eligible = []
    if not report_dir_missing:
        for path in root.rglob("*.jsonl"):
            try:
                if path.is_file() and not path.is_symlink():
                    eligible.append((path.stat().st_mtime_ns, path))
            except OSError:
                st["unreadable_files"] += 1
    limit = max(1, int(max_files))
    selected = heapq.nlargest(limit, eligible, key=lambda pair: pair[0])
    for _, path in sorted(selected, key=lambda pair: pair[0]):
        _scan_exec_file(path, st)

    repeat = [(k, v) for k, v in st["dup_groups"].items() if v > 1]
    repeat.sort(key=lambda kv: (-kv[1], kv[0][1], kv[0][2]))
    dup_top = [{"tool": k[1], "argsHash": k[2], "calls": v,
                "extraCalls": v - 1} for k, v in repeat[:20]]
    popup_top = []
    for key, c in st["popup_targets"].most_common(15):
        kind, _, target = key.partition("|")
        popup_top.append({"kind": kind, "target": _redact(target), "calls": c})
    candidates = []
    for name, calls in st["scripts"].most_common(10):
        signals = sorted({m.group(0).lower()
                          for m in _WORKER_SIGNAL_RE.finditer(name)})
        candidates.append({"target": name, "invocations": calls,
                           "files": len(st["script_files"][name]),
                           "workerSignals": signals})
    return {
        "schemaVersion": "awx.codex-exec-patterns.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sessionsDir": str(root),
        "window": {"maxFiles": limit, "eligibleFiles": len(eligible),
                   "selectedFiles": [p.name for _, p in
                                     sorted(selected, key=lambda pair: pair[0])]},
        "totals": {
            "filesRead": st["files_read"],
            "toolCalls": st["tool_calls"],
            "shellCommands": st["shell_commands"],
            "psCmdCommands": st["ps_cmd_commands"],
            "popupRiskCommands": st["popup_commands"],
            "repeatGroups": len(repeat),
            "repeatExtraCalls": sum(v - 1 for _, v in repeat)},
        "toolNames": dict(st["tool_names"].most_common(50)),
        "toolKinds": dict(st["tool_kinds"].most_common(60)),
        "topScripts": [
            {"name": n, "calls": c, "files": len(st["script_files"][n])}
            for n, c in st["scripts"].most_common(20)],
        "popupRisk": {
            "psCmdCommands": st["ps_cmd_commands"],
            "flaggedCommands": st["popup_commands"],
            "byKind": dict(st["popup_kinds"].most_common()),
            "top": popup_top},
        "duplicates": {
            "repeatGroups": len(repeat),
            "extraCalls": sum(v - 1 for _, v in repeat),
            "topRepeats": dup_top},
        "residentWorkerCandidates": candidates,
        "diagnostics": {
            "sessionsDirMissing": report_dir_missing,
            "invalidRecords": st["invalid_records"],
            "unreadableFiles": st["unreadable_files"],
            "callsWithoutTurn": st["calls_without_turn"],
            "dupGroupsCapped": st["dup_groups_capped"]},
    }


def _md_cell(text):
    return str(text).replace("|", "\\|")


def render_exec_patterns_markdown(prof):
    t = prof["totals"]
    w = prof["window"]
    lines = [
        "# Codex Desktop exec patterns",
        "",
        "- generatedAtUtc: %s" % prof["generatedAtUtc"],
        "- sessionsDir: `%s`" % prof["sessionsDir"],
        "- window: maxFiles=%s eligibleFiles=%s selectedFiles=%s"
        % (w["maxFiles"], w["eligibleFiles"], len(w["selectedFiles"])),
        "- totals: filesRead=%s toolCalls=%s shellCommands=%s "
        "psCmdCommands=%s popupRiskCommands=%s repeatGroups=%s repeatExtraCalls=%s"
        % (t["filesRead"], t["toolCalls"], t["shellCommands"],
           t["psCmdCommands"], t["popupRiskCommands"], t["repeatGroups"],
           t["repeatExtraCalls"]),
        "",
        "## Top tool names",
        "",
        "| tool | calls |", "|---|---:|"]
    for name, c in list(prof["toolNames"].items())[:20]:
        lines.append("| %s | %d |" % (_md_cell(name), c))
    lines += ["", "## Top repeated scripts (.py/.ps1/.bat/.cmd)", "",
              "| script | calls | files |", "|---|---:|---:|"]
    for row in prof["topScripts"][:15]:
        lines.append("| %s | %d | %d |"
                     % (_md_cell(row["name"]), row["calls"], row["files"]))
    pr = prof["popupRisk"]
    lines += ["", "## Console-popup risks (PowerShell/CMD without hidden-window flags)",
              "",
              "psCmdCommands=%d flaggedCommands=%d byKind=%s"
              % (pr["psCmdCommands"], pr["flaggedCommands"], pr["byKind"]),
              "",
              "| kind | target | calls |", "|---|---|---:|"]
    for row in pr["top"][:15]:
        lines.append("| %s | %s | %d |"
                     % (_md_cell(row["kind"]), _md_cell(row["target"]), row["calls"]))
    dup = prof["duplicates"]
    lines += ["", "## Duplicate same-turn/same-args repeats", "",
              "repeatGroups=%d extraCalls=%d" % (dup["repeatGroups"], dup["extraCalls"]),
              "",
              "| tool | calls | extra | argsHash |", "|---|---:|---:|---|"]
    for row in dup["topRepeats"][:15]:
        lines.append("| %s | %d | %d | %s |"
                     % (_md_cell(row["tool"]), row["calls"], row["extraCalls"],
                        row["argsHash"]))
    lines += ["", "## Resident-worker reuse candidates", "",
              "| target | invocations | files | workerSignals |",
              "|---|---:|---:|---|"]
    for row in prof["residentWorkerCandidates"][:10]:
        lines.append("| %s | %d | %d | %s |"
                     % (_md_cell(row["target"]), row["invocations"], row["files"],
                        ",".join(row["workerSignals"]) or "-"))
    return "\n".join(lines) + "\n"


def _main_exec_patterns(args, max_files):
    root = Path(args.sessions_dir) if args.sessions_dir \
        else Path.home() / ".codex" / "sessions"
    if not root.is_dir():
        print(json.dumps({"status": "error", "reason": "sessions-dir-missing",
                          "path": str(root)}))
        return 2
    prof = profile_desktop_exec_patterns(root, max_files=max_files)
    text = json.dumps(prof, ensure_ascii=False,
                      indent=2 if args.pretty else None)
    if args.out:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = Path(args.repo_root) / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
        md_path = out_path.with_suffix(".md")
        md_path.write_text(render_exec_patterns_markdown(prof),
                           encoding="utf-8")
        print("WROTE %s" % out_path, file=sys.stderr)
        print("WROTE %s" % md_path, file=sys.stderr)
    if args.json:
        print(text)
    else:
        print(render_exec_patterns_markdown(prof))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default=None,
                    help="rollout 디렉터리; 기본은 오늘 날짜 폴더, 없으면 sessions 전체 재귀")
    ap.add_argument("--max-files", type=int, default=None)
    ap.add_argument("--out", default=None,
                    help="보고서 JSON 출력 경로 (exec-patterns 모드는 --out 지정 시에만 기록)")
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--filter-repo-root", action="store_true",
                    help="session_meta cwd가 repo-root 안에 있는 세션만 집계 (cwd 없음은 legacy로 허용)")
    ap.add_argument("--pretty", action="store_true")
    ap.add_argument("--exec-patterns", action="store_true",
                    help="Codex Desktop exec/js 패턴 집계 프로파일 모드")
    ap.add_argument("--json", action="store_true",
                    help="exec-patterns 모드에서 Markdown 대신 JSON을 stdout에 출력")
    args = ap.parse_args(argv)

    max_files = args.max_files if args.max_files is not None \
        else (150 if args.exec_patterns else 5)
    if args.exec_patterns:
        return _main_exec_patterns(args, max_files)
    out_arg = args.out or "data/agent-handoff/codex-session-summary.json"

    root = Path(args.sessions_dir) if args.sessions_dir else default_sessions_dir()
    out = {"tool_calls": Counter(), "errors_by_class": Counter(),
           "error_samples": [],
           "totals": Counter(), "diagnostics": Counter()}
    out["totals"].update({"commands": 0, "command_failed": 0, "mcp_calls": 0,
                          "mcp_failed": 0, "wait_calls": 0, "compactions": 0,
                          "exec_wrapper_calls": 0})

    if not root.is_dir():
        print(json.dumps({"status": "error", "reason": "sessions-dir-missing",
                          "path": str(root)}))
        return 2

    dated = root.name.isdigit()
    pattern_iter = (p for p in root.glob("rollout-*.jsonl")) if dated \
        else (p for p in root.rglob("rollout-*.jsonl"))
    eligible = []
    for path in pattern_iter:
        try:
            if path.is_file() and not path.is_symlink():
                eligible.append((path.stat().st_mtime_ns, path))
        except OSError:
            out["diagnostics"]["unreadable_files"] += 1
    eligible_before_filter = len(eligible)
    filtered_outside_repo = 0
    if args.filter_repo_root:
        eligible, filtered_outside_repo = filter_eligible_repo_root(
            eligible, args.repo_root)
    selected = heapq.nlargest(max(1, max_files), eligible,
                              key=lambda pair: pair[0])

    sessions = []
    latest = {"ts": None, "session": None, "text": None}
    for _, path in sorted(selected, key=lambda pair: pair[0]):
        s = scan_file(path, out)
        row = session_row(s)
        sessions.append(row)
        if s["_req_ts"] is not None and s["latest_user_request"]:
            if latest["ts"] is None or s["_req_ts"] >= latest["ts"]:
                latest = {"ts": s["_req_ts"], "session": s["file"],
                          "text": s["latest_user_request"]}

    report = {
        "schemaVersion": "awx.codex-session-miner.v1",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sessionsDir": str(root),
        "window": {"maxFiles": max_files,
                   "eligibleFiles": len(eligible),
                   "eligibleFilesBeforeRepoFilter": eligible_before_filter,
                   "filteredOutsideRepoRoot": filtered_outside_repo,
                   "selectedFiles": [p.name for _, p in sorted(selected, key=lambda pair: pair[0])]},
        "latestUserRequest": (
            {"session": latest["session"],
             "timestampUtc": latest["ts"].isoformat(),
             "excerpt": latest["text"]} if latest["ts"] else None),
        "totals": {
            "filesRead": len(sessions),
            "toolCalls": sum(out["tool_calls"].values()),
            "commands": out["totals"]["commands"],
            "commandFailed": out["totals"]["command_failed"],
            "mcpCalls": out["totals"]["mcp_calls"],
            "mcpFailed": out["totals"]["mcp_failed"],
            "waitCalls": out["totals"]["wait_calls"],
            "compactions": out["totals"]["compactions"],
            "execWrapperCalls": out["totals"]["exec_wrapper_calls"],
            "errorEvents": sum(out["errors_by_class"].values())},
        "toolCalls": dict(out["tool_calls"].most_common()),
        "errors": {"byClass": dict(out["errors_by_class"].most_common()),
                   "samples": out["error_samples"]},
        "sessions": sessions,
        "diagnostics": dict(out["diagnostics"]),
    }
    text = json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None)
    out_path = Path(out_arg)
    if not out_path.is_absolute():
        out_path = Path(args.repo_root) / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    print("WROTE %s" % out_path, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
