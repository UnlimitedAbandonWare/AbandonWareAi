#!/usr/bin/env python3
"""Codex session friction metrics (read-only).

Scans Codex rollout *.jsonl session logs and emits one JSON report:
truncation counts/token waste, wait-call counts, spawn_agent mix,
code-mode error signatures, checkpoint flow refusals, secret-pattern
holds (masked), apply_patch failures, MCP failure classes, compaction
counts, and per-session cumulative token estimates.

Usage:
    python -B scripts/codex_session_friction.py
        [--sessions-dir PATH]          (default: ~/.codex/sessions)
        [--days N]                     (default: 3; filename-date window)
        [--samples N]                  (max evidence samples per class; default 6)
        [--json-out PATH]              (also write the report JSON here)
        [--pretty]

Never prints secret VALUES: hold samples keep only file/line/pattern-name
fields; matched text is never echoed back.
"""
import argparse
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

# --- byte patterns counted without json parsing ------------------------------
TRUNC_TOKEN_RE = re.compile(rb"Warning: truncated output \(original token count: (\d+)\)")
TRUNC_LEN_RE = re.compile(rb"\[truncated, original length (\d+)\]")
REASON_RE = re.compile(rb'"(?:reason|firstBlockingRule)":\s*"([^"\\]{1,120})"')
REFUSED_WORD_RE = re.compile(rb"refus(?:ed|al)[- ]?as[- ][a-z0-9-]+|refused[- ][a-z0-9-]{2,60}")

SIMPLE_COUNTERS = {
    "goal_conflict": rb"cannot create a new goal because this thread has an unfinished goal",
    "non_serializable": rb"Only plain serializable objects can be stored",
    "json_parse_mention": rb"JSON.parse",
    "unexpected_token": rb"Unexpected token",
    "applypatch_expected_lines": rb"Failed to find expected lines",
    "applypatch_invalid_hunk": rb"invalid hunk",
    "createprocess": rb"CreateProcess",
    "selector_deadline": rb"selector deadline exceeded",
    "dispatch_timeout": rb"Input.dispatchMouseEvent",
    "app_not_connected": rb"app is not connected",
    "secret_pattern_hold": rb'"firstBlockingRule":\s*"secret-pattern"',
    "secret_pattern_hold_escaped": rb'firstBlockingRule\\": \\"secret-pattern',
    "source_lease_drift": rb"source-lease-drift",
    "secret_pattern_any": rb"secret-pattern",
}

STRUCT_MARKERS = (b'"token_usage_record"', b'"type":"compacted"', b'"name":"wait"',
                  b'"name":"spawn_agent"', b'"name":"js"', b'McpToolCall',
                  b'CommandExecution')

FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")

# --- CommandExecution(item_completed) per-script friction --------------------
SCRIPT_NAME_RE = re.compile(
    r"(scripts[\\/][\w.\-]+\.(?:py|ps1|cmd|bat)|__patch_drop__[\\/][\w.\-]+\.(?:py|ps1)"
    r"|[\w.\-]+\.(?:bat|cmd))\b", re.IGNORECASE)
INTERACTIVE_CMD_RE = re.compile(
    r"read-host|press any key|계속하려면|아무 키|\bchoice\b|set /p|cmd\s*/c\s*pause"
    r"|(?:^|[;&|])\s*pause\b|pause\.exe", re.IGNORECASE)
INTERACTIVE_OUT_RE = re.compile(
    r"press any key|계속하려면|아무 키|선택>|0~7 중에서|입력>|read-host", re.IGNORECASE)
ENCODING_RE = re.compile(
    r"unicode(de|en)codeerror|cp949|codec can't (?:de|en)code|illegal multibyte"
    r"|with bom| bom ", re.IGNORECASE)
SECRET_TEXT_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|rt_[A-Za-z0-9_\-]{8,}|(api[_-]?key|token|secret|password)"
    r"[\"'=:\s]+[A-Za-z0-9_\-\.]{8,})", re.IGNORECASE)
CREDENTIAL_HEADER_RE = re.compile(
    r"\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+",
    re.IGNORECASE)
BEARER_VALUE_RE = re.compile(r"\bbearer\s+[^\s\"'<>]+", re.IGNORECASE)
ARGS_ERROR_RE = re.compile(
    r"unrecognized argument|invalid choice|expected one argument", re.IGNORECASE)
LONG_RUN_SECONDS = 600.0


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


def _redact(text):
    masked = CREDENTIAL_HEADER_RE.sub("***", str(text or ""))
    masked = BEARER_VALUE_RE.sub("***", masked)
    return SECRET_TEXT_RE.sub("***", masked)[:160]


def script_names(command_text):
    """명령 문자열에서 호출된 repo 스크립트 상대경로/배치명을 정규화해 뽑는다."""
    names = []
    seen = set()
    for m in SCRIPT_NAME_RE.finditer(command_text or ""):
        name = m.group(1).replace("/", "\\").lower()
        if name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


def classify_failure(stderr, stdout):
    blob = (stderr or "") + "\n" + (stdout or "")
    if ARGS_ERROR_RE.search(blob):
        return "usage-error"
    if ENCODING_RE.search(blob):
        return "encoding"
    if re.search(r"lease|targetconflict", blob, re.IGNORECASE):
        return "lease-conflict"
    if re.search(r"timed? ?out|timeout", blob, re.IGNORECASE):
        return "timeout"
    if re.search(r"cannot find path|filenotfound|no such file|io error", blob, re.IGNORECASE):
        return "io-missing"
    if re.search(r"secret-pattern|secret", blob, re.IGNORECASE):
        return "secret-guard"
    if re.search(r"verificationexitcode\"?\s*[:=]\s*[1-9]|failed \(|failures=[1-9]", blob):
        return "verification-failed"
    return "other"


def _new_script_row():
    return {"calls": 0, "failed": 0, "sessions": set(), "exit_codes": Counter(),
            "wall_seconds": 0.0, "max_wall_seconds": 0.0,
            "repeat_runs": 0, "repeat_extra_calls": 0,
            "interactive_waits": 0, "encoding_errors": 0,
            "failure_classes": Counter(), "failure_samples": []}


def _close_repeat_run(session, out):
    if session.get("run_len", 0) >= 2 and session.get("last_row") is not None:
        session["last_row"]["repeat_runs"] += 1
        out["script_calls"]["repeat_runs"] += 1
    session["run_len"] = 0


def record_command_exec(payload, item, out, session):
    """item_completed/CommandExecution 한 건을 스크립트별 마찰 지표로 집계."""
    st = out["script_calls"]
    cmd_list = item.get("command") or []
    cmd_text = str(cmd_list[-1]) if cmd_list else ""
    names = script_names(cmd_text)
    failed = item.get("status") == "failed"
    dur = item.get("duration") or {}
    try:
        secs = float(dur.get("secs") or 0) + float(dur.get("nanos") or 0) / 1e9
    except (TypeError, ValueError):
        secs = 0.0
    stdout = str(item.get("stdout") or "")[:4000]
    stderr = str(item.get("stderr") or "")[:4000]
    interactive = bool(INTERACTIVE_CMD_RE.search(cmd_text)
                       or INTERACTIVE_OUT_RE.search(stdout))
    encoding = bool(ENCODING_RE.search(stderr) or ENCODING_RE.search(stdout))
    st["commands"] += 1
    session["exec_calls"] += 1
    if failed:
        st["failed"] += 1
        session["exec_failed"] += 1
    if interactive:
        st["interactive_waits"] += 1
        if len(st["interactive_samples"]) < 6:
            st["interactive_samples"].append(
                {"session": session.get("_file", ""),
                 "script": names[0] if names else "",
                 "cmd": _redact(cmd_text)})
    if encoding:
        st["encoding_errors"] += 1
    if secs >= LONG_RUN_SECONDS and len(st["long_runs"]) < 6:
        st["long_runs"].append({"session": session.get("_file", ""),
                                "seconds": round(secs, 1),
                                "status": item.get("status"),
                                "cmd": _redact(cmd_text)})
    turn = payload.get("turn_id") or ""
    if not names:
        _close_repeat_run(session, out)
        session["last_call"] = None
        return
    for name in names:
        row = st["by_script"][name]
        row["calls"] += 1
        row["sessions"].add(session.get("_file", ""))
        row["wall_seconds"] += secs
        row["max_wall_seconds"] = max(row["max_wall_seconds"], secs)
        if failed:
            row["failed"] += 1
            row["exit_codes"][str(item.get("exit_code"))] += 1
            klass = classify_failure(stderr, stdout)
            row["failure_classes"][klass] += 1
            if len(row["failure_samples"]) < 3:
                lines = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()]
                row["failure_samples"].append(
                    {"class": klass, "text": _redact(lines[0] if lines else "(no output)")})
        if interactive:
            row["interactive_waits"] += 1
        if encoding:
            row["encoding_errors"] += 1
        last = session.get("last_call")
        if last is not None and last[0] == turn and last[1] == name:
            session["run_len"] += 1
            row["repeat_extra_calls"] += 1
            st["repeat_extra_calls"] += 1
        else:
            _close_repeat_run(session, out)
            session["run_len"] = 1
        session["last_call"] = (turn, name)
        session["last_row"] = row


def repo_script_index(repo_root):
    """basename -> [repo-relative path] 존재하는 스크립트 색인(missing 추천용)."""
    root = Path(repo_root)
    index = defaultdict(list)
    for base, pattern in ((root / "scripts", "*"), (root / ".agents", "*"), (root, "*.bat")):
        if not base.is_dir():
            continue
        try:
            if base == root:
                files = [p for p in base.glob(pattern) if p.is_file()]
            else:
                files = [p for p in base.rglob(pattern)
                         if p.is_file() and p.suffix.lower() in (".py", ".ps1", ".bat", ".cmd")]
        except OSError:
            continue
        for p in files:
            try:
                index[p.name.lower()].append(str(p.relative_to(root)).replace("\\", "/"))
            except ValueError:
                continue
    return index


def missing_script_report(out, repo_root):
    """호출됐는데 디스크에 없는 scripts\\/*, __patch_drop__\\/*, *.bat 목록+추천."""
    root = Path(repo_root)
    index = repo_script_index(repo_root)
    missing = {}
    for name, row in out["script_calls"]["by_script"].items():
        rel = name.replace("\\", "/")
        if rel.startswith(("scripts/", "__patch_drop__/")):
            exists = (root / rel).is_file()
        elif rel.lower().endswith((".bat", ".cmd")):
            exists = (root / rel).is_file() or (root / rel.split("/")[-1]).is_file()
        else:
            continue
        if not exists:
            row["missing_on_disk"] = True
            missing[rel] = {"calls": row["calls"],
                            "suggested": index.get(rel.split("/")[-1].lower(), [])[:3]}
    return missing


def masked_hold_sample(line_bytes):
    """Return small masked dict from a checkpoint-hold JSON fragment.

    Keeps only safe keys (status/rule/scope/path/line). Never includes any
    matched secret text.
    """
    frag = line_bytes.decode("utf-8", "replace")
    out = {}
    for key in ("status", "firstBlockingRule", "holdScope", "blockingEvidence",
                "independentWorkCompleted", "nextAction"):
        m = re.search(r'"%s":\s*"([^"\\]{1,160})"' % re.escape(key), frag)
        if m:
            out[key] = _redact(m.group(1))
    for key in ("path", "file", "target", "line", "lineNumber", "pattern"):
        m = re.search(r'"%s":\s*("([^"\\]{1,200})"|\d{1,7})' % re.escape(key), frag)
        if m:
            out[key] = _redact(m.group(2)) if m.group(2) is not None else int(m.group(1))
    return out or {"note": "hold-json-not-isolated"}


def classify_line(line, out, samples, session):
    """Structured (json) classification for lines carrying markers."""
    try:
        rec = json.loads(line)
    except (ValueError, UnicodeDecodeError):
        return
    rtype = rec.get("type")
    payload = rec.get("payload") or {}
    if rtype == "token_usage_record":
        usage = payload.get("usage") or {}
        total = usage.get("total_tokens")
        if not isinstance(total, (int, float)):
            total = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
        session["tokens"] += int(total or 0)
        return
    if rtype == "compacted":
        out["compactions"] += 1
        session["compactions"] += 1
        return
    if rtype == "response_item":
        ptype = payload.get("type")
        if ptype == "function_call":
            name = payload.get("name")
            if name == "wait":
                out["wait_calls"] += 1
                session["wait_calls"] += 1
            elif name == "spawn_agent":
                out["spawn_agent"]["total"] += 1
                session["spawn_agent"] += 1
                atype = "unknown"
                try:
                    args = json.loads(payload.get("arguments") or "{}")
                    atype = (args.get("agent_type") or args.get("subagent_type")
                             or args.get("role") or args.get("type") or "unknown")
                except ValueError:
                    raw = payload.get("arguments") or ""
                    m = re.search(r'"(?:agent_type|subagent_type|role|type)"\s*:\s*"([a-zA-Z0-9_]+)"', raw)
                    atype = m.group(1) if m else "unparsed"
                out["spawn_agent"]["by_type"][str(atype)] += 1
            elif name == "js":
                out["js_calls"] += 1
        return
    if rtype == "event_msg" and payload.get("type") == "item_completed":
        item = payload.get("item") or {}
        if item.get("type") == "CommandExecution":
            record_command_exec(payload, item, out, session)
            return
        if item.get("type") == "McpToolCall":
            server = item.get("server", "?")
            tool = item.get("tool", "?")
            failed = (item.get("status") == "failed"
                      or (isinstance(item.get("result"), dict)
                          and item["result"].get("isError")))
            if failed:
                key = "%s.%s" % (server, tool)
                out["mcp_failures"]["by_tool"][key] += 1
                err = ""
                try:
                    for part in (item.get("result") or {}).get("content") or []:
                        err += str(part.get("text", "")) + "\n"
                except AttributeError:
                    pass
                first = next((ln.strip() for ln in err.splitlines() if ln.strip()), "")
                if len(out["mcp_failures"]["samples"].get(key, [])) < 3:
                    out["mcp_failures"]["samples"].setdefault(key, []).append(_redact(first))
        return


def scan_file(path, out, samples_max):
    session = {"tokens": 0, "compactions": 0, "wait_calls": 0, "spawn_agent": 0,
               "exec_calls": 0, "exec_failed": 0, "run_len": 0,
               "last_call": None, "last_row": None, "_file": path.name}
    try:
        stream = open(path, "rb")
    except OSError as exc:
        out["errors"].append("%s: %s" % (path.name, exc))
        return session
    with stream:
        for line in stream:
            if b'"reason"' in line or b'firstBlockingRule' in line:
                for m in REASON_RE.finditer(line):
                    out["reasons"][m.group(1).decode("utf-8", "replace")] += 1
            if b'refus' in line:
                for m in REFUSED_WORD_RE.finditer(line):
                    out["refused_tokens"][m.group(0).decode("utf-8", "replace")[:80]] += 1
            for key, pat in SIMPLE_COUNTERS.items():
                if pat in line:
                    cnt = line.count(pat)
                    out["counters"][key] += cnt
                    session.setdefault(key, 0)
                    session[key] += cnt
                    if key.startswith("secret_pattern") and len(out["secret_samples"]) < samples_max:
                        out["secret_samples"].append(
                            {"session": path.name} | masked_hold_sample(line))
            for m in TRUNC_TOKEN_RE.finditer(line):
                out["truncated_output"]["count"] += 1
                n = int(m.group(1))
                out["truncated_output"]["token_counts"].append(n)
                session.setdefault("trunc_warn", 0)
                session["trunc_warn"] += 1
            for m in TRUNC_LEN_RE.finditer(line):
                out["truncated_length"]["count"] += 1
                out["truncated_length"]["bytes_sum"] += int(m.group(1))
            if any(mk in line for mk in STRUCT_MARKERS):
                classify_line(line, out, samples_max, session)
    _close_repeat_run(session, out)
    out["bytes_scanned"] += path.stat().st_size if path.exists() else 0
    return session


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default=str(Path.home() / ".codex" / "sessions"))
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--since", default=None,
                    help="YYYY-MM-DD 또는 정수 일수; 지정 시 --days 창 대신 이 날짜 이후만")
    ap.add_argument("--samples", type=int, default=6)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--pretty", action="store_true")
    ap.add_argument("--json", action="store_true",
                    help="명시적 한 줄 JSON 출력(--pretty 없을 때와 동일, 문서용 별칭)")
    ap.add_argument("--repo-root", default=".",
                    help="missing-script 존재 확인에 쓰는 체크아웃 루트")
    args = ap.parse_args(argv)

    root = Path(args.sessions_dir)
    since = parse_since(args.since)
    out = {
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sessionsDir": str(root), "days": args.days,
        "files_scanned": 0, "files_matched": 0, "bytes_scanned": 0,
        "compactions": 0, "wait_calls": 0, "js_calls": 0,
        "spawn_agent": {"total": 0, "by_type": Counter()},
        "truncated_output": {"count": 0, "token_counts": []},
        "truncated_length": {"count": 0, "bytes_sum": 0},
        "counters": Counter(), "reasons": Counter(), "refused_tokens": Counter(),
        "mcp_failures": {"by_tool": Counter(), "samples": defaultdict(list)},
        "secret_samples": [], "sessions": {}, "errors": [],
        "script_calls": {"commands": 0, "failed": 0, "repeat_runs": 0,
                         "repeat_extra_calls": 0, "interactive_waits": 0,
                         "encoding_errors": 0, "interactive_samples": [],
                         "long_runs": [], "by_script": defaultdict(_new_script_row)},
    }
    if not root.is_dir():
        print(json.dumps({"status": "error", "reason": "sessions-dir-missing",
                          "path": str(root)}))
        return 2
    files = [p for p in root.rglob("*.jsonl") if p.is_file()]
    out["files_scanned"] = len(files)
    horizon = date.today() + timedelta(days=1)
    for path in files:
        if since is not None:
            d = file_date(path)
            if d is None or not (since <= d <= horizon):
                continue
        elif not file_in_window(path, args.days):
            continue
        out["files_matched"] += 1
        session = scan_file(path, out, args.samples)
        out["sessions"][path.name] = session

    counts = sorted(out["truncated_output"]["token_counts"])
    tok = out["truncated_output"]
    tok_report = {"count": tok["count"], "token_sum": sum(counts),
                  "median": (statistics.median(counts) if counts else 0),
                  "p90": (counts[int(len(counts) * 0.9)] if counts else 0),
                  "max": (max(counts) if counts else 0)}
    sessions_sorted = sorted(out["sessions"].items(),
                             key=lambda kv: kv[1].get("tokens", 0), reverse=True)
    sc = out["script_calls"]
    missing = missing_script_report(out, args.repo_root)
    by_script = {}
    for name, row in sorted(sc["by_script"].items(), key=lambda kv: -kv[1]["calls"]):
        by_script[name] = {
            "calls": row["calls"], "failed": row["failed"],
            "sessions": len(row["sessions"]),
            "exitCodes": dict(row["exit_codes"]),
            "wallSeconds": round(row["wall_seconds"], 1),
            "maxWallSeconds": round(row["max_wall_seconds"], 1),
            "repeatRuns": row["repeat_runs"],
            "repeatExtraCalls": row["repeat_extra_calls"],
            "interactiveWaits": row["interactive_waits"],
            "encodingErrors": row["encoding_errors"],
            "failureClasses": dict(row["failure_classes"]),
            "failureSamples": row["failure_samples"]}
        if row.get("missing_on_disk"):
            by_script[name]["missingOnDisk"] = True
    report = {
        "generatedAtUtc": out["generatedAtUtc"],
        "sessionsDir": out["sessionsDir"], "days": out["days"],
        "files_scanned": out["files_scanned"],
        "files_matched": out["files_matched"],
        "bytes_scanned": out["bytes_scanned"],
        "compactions": out["compactions"],
        "wait_calls": out["wait_calls"],
        "js_calls": out["js_calls"],
        "spawn_agent": {"total": out["spawn_agent"]["total"],
                        "by_type": dict(out["spawn_agent"]["by_type"])},
        "truncated_output": tok_report,
        "truncated_length": out["truncated_length"],
        "counters": dict(out["counters"]),
        "reasons_top": out["reasons"].most_common(40),
        "refused_tokens": out["refused_tokens"].most_common(40),
        "mcp_failures": {"by_tool": dict(out["mcp_failures"]["by_tool"]),
                         "samples": dict(out["mcp_failures"]["samples"])},
        "secret_samples": out["secret_samples"],
        "session_tokens_top": [{"session": k, "tokens": v["tokens"],
                                "compactions": v["compactions"],
                                "wait_calls": v["wait_calls"],
                                "trunc_warn": v.get("trunc_warn", 0)}
                               for k, v in sessions_sorted[:10]],
        "scriptCalls": {
            "since": since.isoformat() if since else None,
            "totals": {"commands": sc["commands"], "failed": sc["failed"],
                       "uniqueScripts": len(by_script),
                       "repeatRuns": sc["repeat_runs"],
                       "repeatExtraCalls": sc["repeat_extra_calls"],
                       "interactiveWaits": sc["interactive_waits"],
                       "encodingErrors": sc["encoding_errors"]},
            "byScript": by_script,
            "missingScripts": missing,
            "interactiveSamples": sc["interactive_samples"],
            "longRuns": sc["long_runs"]},
        "errors": out["errors"][:20],
    }
    text = json.dumps(report, ensure_ascii=False,
                      indent=2 if args.pretty else None, default=str)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    print(text if args.pretty else json.dumps(report, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
