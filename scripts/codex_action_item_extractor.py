#!/usr/bin/env python3
"""Codex session unresolved-task extractor (read-only).

Scans recent Codex rollout *.jsonl session logs and the newest
data/agent-handoff/ artifacts, then emits execution-ready action cards for
work left PARTIAL / NOT_RUN / BLOCKED / FAILED or never verified.

Heuristics:
  1) PARTIAL / NOT_RUN / BLOCKED / FAILED verdicts in final agent messages
     and in the newest handoff report files.
  2) CommandExecution items that ended status=failed in a session tail.
  3) Sessions whose last task_started never reached task_complete
     (interrupted; live files younger than LIVE_MINUTES are skipped).
  4) File-mutating tool calls with no later successful verify-like command.
  5) work_journal records still in_progress or closed PARTIAL/BLOCKED
     inside the scan window (fresh journals inside JOURNAL_GRACE_MINUTES
     belong to running work and are skipped).

Outputs:
  open_issues.json      machine-readable issue list + coverage
  ACTIONABLE_BACKLOG.md action cards: Task ID / Priority / Target Files /
                        Objective / Verification Command

Usage:
    python -B scripts/codex_action_item_extractor.py --today \
        --out-json data/agent-handoff/codex-session-intelligence/d3-action-backlog/open_issues.json \
        --out-md   data/agent-handoff/codex-session-intelligence/d3-action-backlog/ACTIONABLE_BACKLOG.md

Options: --today | --date YYYY-MM-DD | --days N (default: today),
         --priority P0|P1|P2|all, --max-session-files, --tail-kib,
         --max-handoff-files, --max-issues, --json (stdout JSON).

Never prints secret VALUES: extracted text is redacted before storage.
Exit codes: 0 for a completed scan (empty backlog included), 2 for CLI/input errors.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError, OSError):
        pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SESSIONS_ROOT = Path.home() / ".codex" / "sessions"
DEFAULT_HANDOFF_DIR = REPO_ROOT / "data" / "agent-handoff"
JOURNAL_SUBDIR = "codex-autonomy"
SELF_OUT_DIR = ("codex-session-intelligence", "d3-action-backlog")

HEAD_KIB = 64
LIVE_MINUTES = 15          # files touched this recently may still be running
JOURNAL_GRACE_MINUTES = 60 # journals opened this recently are running work
MAX_FAILED_PER_SESSION = 3
MAX_VERDICT_PER_SESSION = 2
MAX_TEXT = 160
MAX_CMD = 300
MAX_TARGETS = 8
MAX_EVIDENCE = 4
REPORT_SIZE_CAP = 512 * 1024
REPORT_READ_CAP = 256 * 1024
WALK_MAX_DEPTH = 2

# --- signatures -------------------------------------------------------------
FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")
STRONG_VERDICT_RE = re.compile(
    r"(?:STATUS|RESULT|VERDICT|LOOP_STATE)\s*:\s*"
    r"(DONE|PASS|PARTIAL(?:_LENSVV)?|NOT_RUN|BLOCKED|FAILED)\b", re.IGNORECASE)
REPORT_MARKER_RE = re.compile(
    r"\b(PARTIAL(?:_LENSVV)?|NOT_RUN|BLOCKED|FAILED|TODO|FIXME)\b")
ENUM_LINE_RE = re.compile(
    r"\b(?:DONE|PASS|FAIL(?:ED)?|PARTIAL(?:_LENSVV)?|NOT_RUN|BLOCKED)\s*"
    r"(?:[|/,]\s*(?:DONE|PASS|FAIL(?:ED)?|PARTIAL(?:_LENSVV)?|NOT_RUN|BLOCKED)\b){2,}")
DECLARED_NONRUN_RE = re.compile(
    r"변경 파일 없음|no (?:changed|files?) (?:files?|changed)|read.only|no runtime"
    r"|(?:zero|0)\s+(?:source\s+)?files?(?:\s+(?:changed|edited|modified))?"
    r"|nothing to (?:test|run|verify)|not applicable|\bN/?A\b|NOT_RUN per brief"
    r"|evidence.only",
    re.IGNORECASE)
BUILD_TEST_RE = re.compile(
    r"gradlew|gradle\b|\bpytest\b|\btests?\b|\bcompile|\bbuild\b|verify|rulecheck"
    r"|lens_visual|mrbd|smoke|jest|vitest|\bmvn\b|\bnpm\b|check", re.IGNORECASE)
STRONG_VERIFY_RE = re.compile(
    r"gradlew[^\r\n]*(?:test|build|compile|check)|\bpytest\b|\btests?\s*[./\\:]"
    r"|rulecheck[\\/]run\.py|lens_visual_check|mrbd_visual_gate|test_[\w.\-]+\.py"
    r"|[\\/]test_[\w.\-]+\.py|\bmvn\s+(?:test|verify|package)|\bnpm\s+(?:test|run|ci)"
    r"|\bdotnet\s+test\b|\bcargo\s+test\b|\bgo\s+test\b|scripts[\\/]\w*test\w*\.py",
    re.IGNORECASE)
MUTATION_TOOL_NAMES = frozenset((
    "apply_patch", "apply_diff", "write_file", "edit_file", "create_file",
    "fs_write", "str_replace_editor"))
MUTATION_ITEM_TYPES = frozenset(("FileChange", "Patch", "ApplyPatch", "FileEdit"))
COMMAND_LINE_RE = re.compile(
    r"^\s*(?:[$>]\s*|PS\s+[^>]*>\s*|```\w*\s*)?"
    r"((?:python(?:\.exe)?\s+-B\s+|python(?:\.exe)?\s+|\.?[\\/]*gradlew(?:\.bat)?\s+"
    r"|node\s+|pytest\s+|npm\s+|npx\s+|powershell(?:\.exe)?\s+"
    r"|pwsh(?:\.exe)?\s+|mvn\s+|java\s+)"
    r"[^\r\n]{4,280})$", re.IGNORECASE | re.MULTILINE)
REPO_PATH_RE = re.compile(
    r"(?<![\w/\\.\-])((?:[A-Za-z]:[\\/])?(?:main|app|src|scripts|data|docs|tools"
    r"|__patch_drop__|\.agents|\.windsurf|var|build)[\\/]"
    r"[\w.\-]+(?:[\\/][\w.\-]+)*?\.(?:py|java|js|jsx|ts|tsx|cjs|mjs|md|json|jsonl"
    r"|yml|yaml|xml|gradle|kts|properties|bat|cmd|ps1|html|css|txt|png))")
CODE_TARGET_RE = re.compile(
    r"^(main|app|src|scripts|tools|__patch_drop__)/.*"
    r"\.(py|java|js|jsx|ts|tsx|cjs|mjs|gradle|kts|xml|ps1|bat|cmd|html|css)$")
REPORT_NAMES = frozenset((
    "report.md", "for_grok.md", "status.md", "resume.md", "handoff.md",
    "result.md", "summary.md", "blocked.md", "digest.md"))
PRUNE_DIR_NAMES = frozenset((
    "agent-pool", "scratch", "temp", "tmp", "node_modules", ".git", "_index",
    "backup", "archive"))

SECRET_TEXT_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|rt_[A-Za-z0-9_\-]{8,}"
    r"|(api[_-]?key|token|secret|password)[\"'=:\s]+[A-Za-z0-9_\-\.]{8,})",
    re.IGNORECASE)
CREDENTIAL_HEADER_RE = re.compile(
    r"\b(?:authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+",
    re.IGNORECASE)
BEARER_VALUE_RE = re.compile(r"\bbearer\s+[^\s\"'<>]+", re.IGNORECASE)

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2}
CLASS_PRIORITY = {
    "failed_command": "P0",   # build/test/verify only; other failures -> P1
    "partial_verdict": "P1",
    "interrupted_session": "P1",
    "unverified_change": "P2",
    "report_marker": "P1",
    "journal_open": "P1",
    "journal_partial": "P1",
}

_NMB_WARNED = set()


def _nmb_warn(func, exc, note=""):
    key = (func, type(exc).__name__, str(note)[:40])
    if key in _NMB_WARNED:
        return
    _NMB_WARNED.add(key)
    msg = str(exc)
    print("[NMB] %s: %s: %s%s" % (func, type(exc).__name__,
                                msg[:77] + ("..." if len(msg) > 80 else ""),
                                (" [%s]" % str(note)[:40]) if note else ""),
          file=sys.stderr)


def _redact(text):
    masked = CREDENTIAL_HEADER_RE.sub("***", str(text or ""))
    masked = BEARER_VALUE_RE.sub("***", masked)
    return SECRET_TEXT_RE.sub("***", masked)


def _clip(text, limit=MAX_TEXT):
    text = " ".join(_redact(text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _norm_path(raw):
    """Normalize one extracted path to a repo-relative forward-slash string."""
    p = raw.replace("\\", "/")
    root = str(REPO_ROOT).replace("\\", "/").rstrip("/") + "/"
    if p.lower().startswith(root.lower()):
        p = p[len(root):]
    elif re.match(r"^[A-Za-z]:/", p):
        return None  # absolute outside repo
    while p.startswith("./"):
        p = p[2:]
    if ".." in p:
        return None
    return p or None


def extract_targets(text, cap=MAX_TARGETS):
    out, seen = [], set()
    for match in REPO_PATH_RE.finditer(text or ""):
        p = _norm_path(match.group(1))
        if p and p not in seen:
            seen.add(p)
            out.append(p)
            if len(out) >= cap:
                break
    return out


def clean_command(raw):
    """Return a single runnable command line or None."""
    text = _redact(raw).strip().strip("`").strip()
    text = re.sub(r"^(?:[$>]|PS\s+[^>]*>)\s*", "", text)
    text = " ".join(text.split())
    if len(text) < 6 or len(text) > MAX_CMD * 2:
        return None
    if not re.match(r"(?:python|\.?[\\/]*gradlew|node|pytest|npm|npx|powershell"
                    r"|pwsh|mvn|java|scripts[\\/]|\.\\|cmd\s+/c)", text, re.IGNORECASE):
        return None
    return text[:MAX_CMD]


def pick_verification(candidates, targets, fallback_kind="extractor"):
    verifyish = re.compile(
        r"test|check|verify|status|rulecheck|pytest|gradlew|lens_visual|mrbd"
        r"|run\.py|Get-|Test-Path|Select-", re.IGNORECASE)
    cleaned = [c for c in (clean_command(raw) for raw in candidates) if c]
    for cmd in cleaned:
        if verifyish.search(cmd):
            return cmd
    if cleaned:
        return cleaned[0]
    code_targets = [t for t in targets if CODE_TARGET_RE.match(t)]
    if code_targets:
        return ("python -B scripts/rulecheck/run.py --files "
                + " ".join(code_targets[:MAX_TARGETS]) + " --enforce")
    if fallback_kind == "journal" and targets:
        return "python -B scripts/work_journal.py status --task " + targets[0]
    if targets:
        return "python -B scripts/doc_tier_check.py"
    return "python -B scripts/codex_action_item_extractor.py --today"


def _message_text(payload):
    parts = []
    for item in payload.get("content") or []:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
    return "\n".join(parts)


def _user_request(text):
    t = (text or "").strip()
    if not t or t.startswith("<") or "environment_context" in t[:200]:
        return None
    return t


def _command_text(item):
    cmd = item.get("command")
    if isinstance(cmd, list):
        return " ".join(str(c) for c in cmd)
    return str(cmd or "")


def _iter_windows(path, head_kib, tail_kib):
    """Yield (is_tail, line_bytes): head lines then tail lines; small files all tail."""
    size = path.stat().st_size
    head_b, tail_b = head_kib * 1024, tail_kib * 1024
    with path.open("rb") as fh:
        if size <= head_b + tail_b:
            for line in fh.read().split(b"\n"):
                if line.strip():
                    yield True, line
            return
        for line in fh.read(head_b).split(b"\n")[:-1]:
            if line.strip():
                yield False, line
        fh.seek(size - tail_b)
        for line in fh.read(tail_b).split(b"\n")[1:]:
            if line.strip():
                yield True, line


def _loads(line, stats):
    try:
        rec = json.loads(line)
    except (ValueError, UnicodeDecodeError) as exc:
        stats["invalid_records"] += 1
        _nmb_warn("decode_record", exc)
        return None
    if not isinstance(rec, dict):
        stats["invalid_records"] += 1
        return None
    return rec


def scan_session(path, tail_kib, stats):
    """Return observed signals from one rollout file."""
    sess = {"file": path.name, "session_id": None, "cwd": None,
            "user_msgs": [], "final_msgs": [], "failed_cmds": [],
            "compactions": 0, "last_started": -1, "last_completed": -1,
            "last_user": -1, "last_mutation": -1, "last_verify_ok": -1,
            "mutation_targets": []}
    index = -1
    for is_tail, line in _iter_windows(path, HEAD_KIB, tail_kib):
        rec = _loads(line, stats)
        if rec is None:
            continue
        index += 1
        stats["records_parsed"] += 1
        rtype = rec.get("type")
        payload = rec.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if rtype == "session_meta":
            sess["session_id"] = payload.get("session_id") or payload.get("id")
            sess["cwd"] = payload.get("cwd")
            continue
        if rtype == "compacted":
            sess["compactions"] += 1
            continue
        if rtype == "response_item":
            ptype = payload.get("type")
            if ptype == "message":
                role = payload.get("role")
                text = _message_text(payload)
                if role == "user" and is_tail:
                    req = _user_request(text)
                    if req is not None:
                        sess["user_msgs"].append((index, req))
                        sess["last_user"] = index
                elif (role == "assistant"
                      and payload.get("phase") == "final_answer" and is_tail):
                    sess["final_msgs"].append((index, text))
            elif ptype in ("function_call", "custom_tool_call") and is_tail:
                if payload.get("name") in MUTATION_TOOL_NAMES:
                    sess["last_mutation"] = index
                    args = payload.get("arguments") or payload.get("input") or ""
                    sess["mutation_targets"].extend(extract_targets(str(args)))
            continue
        if rtype != "event_msg" or not is_tail:
            continue
        etype = payload.get("type")
        if etype == "task_started":
            sess["last_started"] = index
        elif etype == "task_complete":
            sess["last_completed"] = index
            last = payload.get("last_agent_message")
            if isinstance(last, str) and last.strip():
                sess["final_msgs"].append((index, last))
        elif etype == "item_completed":
            item = payload.get("item") or {}
            itype = item.get("type")
            if itype == "CommandExecution":
                cmd = _command_text(item)
                ok = (item.get("status") == "completed"
                      and (item.get("exit_code") in (0, None)))
                if item.get("status") == "failed":
                    sess["failed_cmds"].append(
                        (index, cmd, item.get("exit_code")))
                elif ok and BUILD_TEST_RE.search(cmd):
                    sess["last_verify_ok"] = index
            elif itype == "UserMessage":
                req = _user_request(_message_text(item))
                if req is not None:
                    sess["user_msgs"].append((index, req))
                    sess["last_user"] = index
            elif itype in MUTATION_ITEM_TYPES:
                sess["last_mutation"] = index
    return sess


def session_issues(sess, path, stats):
    """Turn one session's signals into issue dicts."""
    issues = []
    mtime = None
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        pass
    sid = (sess["session_id"] or sess["file"])[:24]

    # failed commands near the tail
    seen_cmds = set()
    for index, cmd, exit_code in sess["failed_cmds"][-MAX_FAILED_PER_SESSION:]:
        key = _clip(cmd, 80)
        if key in seen_cmds or not cmd.strip():
            continue
        seen_cmds.add(key)
        targets = extract_targets(cmd)
        prio = "P0" if STRONG_VERIFY_RE.search(cmd) else "P1"
        issues.append({"class": "failed_command", "priority": prio,
                       "objective": _clip("Failed command left open: " + cmd),
                       "target_files": targets,
                       "verification_command": pick_verification([cmd], targets),
                       "confidence": "high",
                       "evidence": [{"source": "session", "ref": sess["file"], "path": str(path),
                                     "detail": "exit=%s session=%s" % (exit_code, sid)}]})
        stats["issues_failed_cmd"] += 1

    # PARTIAL/NOT_RUN/BLOCKED/FAILED verdicts in final messages
    finals, seen_texts = [], set()
    for index, text in sess["final_msgs"]:
        key = text[:120]
        if key not in seen_texts:
            seen_texts.add(key)
            finals.append((index, text))
    for index, text in finals[-MAX_VERDICT_PER_SESSION:]:
        strong = {m.group(1).upper() for m in STRONG_VERDICT_RE.finditer(text)}
        bad = strong - {"DONE", "PASS"}
        if not bad:
            continue
        worst = "P0" if bad & {"BLOCKED", "FAILED"} else "P1"
        line = next((ln for ln in text.splitlines()
                     if (STRONG_VERDICT_RE.search(ln)
                         and STRONG_VERDICT_RE.search(ln).group(1).upper() in bad)
                     or (REPORT_MARKER_RE.search(ln)
                         and REPORT_MARKER_RE.search(ln).group(1).upper() in bad)),
                    "")
        targets = extract_targets(text)
        cmds = COMMAND_LINE_RE.findall(text)
        issues.append({"class": "partial_verdict", "priority": worst,
                       "objective": _clip("Verdict %s: %s"
                                          % (sorted(bad)[0], line.strip())),
                       "target_files": targets,
                       "verification_command": pick_verification(cmds, targets),
                       "confidence": "high" if strong else "medium",
                       "evidence": [{"source": "session", "ref": sess["file"], "path": str(path),
                                     "detail": "final_message session=%s" % sid}]})
        stats["issues_partial_verdict"] += 1

    stale = mtime is not None and (datetime.now() - mtime) > timedelta(minutes=LIVE_MINUTES)
    if (stale and sess["last_started"] > sess["last_completed"]
            and sess["last_started"] >= 0):
        req = sess["user_msgs"][-1][1] if sess["user_msgs"] else ""
        targets = extract_targets(req) or sess["mutation_targets"][:MAX_TARGETS]
        issues.append({"class": "interrupted_session", "priority": "P1",
                       "objective": _clip("Session ended mid-turn; last request: "
                                          + (req or "(no user text in scanned window)")),
                       "target_files": targets,
                       "verification_command": pick_verification([], targets),
                       "confidence": "medium",
                       "evidence": [{"source": "session", "ref": sess["file"], "path": str(path),
                                     "detail": "mtime=%s session=%s"
                                              % (mtime.isoformat(timespec="seconds"), sid)}]})
        stats["issues_interrupted"] += 1
    elif sess["last_started"] > sess["last_completed"] and sess["last_started"] >= 0:
        stats["live_sessions_skipped"] += 1

    if (sess["last_mutation"] > sess["last_verify_ok"]
            and sess["last_mutation"] >= 0 and sess["last_verify_ok"] != sess["last_mutation"]):
        targets = list(dict.fromkeys(sess["mutation_targets"]))[:MAX_TARGETS]
        prio = "P1" if any(CODE_TARGET_RE.match(t) for t in targets) else "P2"
        issues.append({"class": "unverified_change", "priority": prio,
                       "objective": "File edits after last successful "
                                    "verify-like command were never verified",
                       "target_files": targets,
                       "verification_command": pick_verification([], targets),
                       "confidence": "medium",
                       "evidence": [{"source": "session", "ref": sess["file"], "path": str(path),
                                     "detail": "session=%s" % sid}]})
        stats["issues_unverified"] += 1
    return issues


def _walk_handoff(root, stats):
    """Yield candidate files, bounded by depth/pruning, newest-first later."""
    root = Path(root)
    found = []
    def onerror(exc):
        stats["handoff_walk_errors"] += 1
        _nmb_walk = _nmb_warn
        _nmb_walk("walk_handoff", exc)
    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
        rel = Path(dirpath).relative_to(root)
        depth = len(rel.parts)
        dirnames[:] = [d for d in dirnames
                       if d.lower() not in PRUNE_DIR_NAMES
                       and not d.lower().startswith("cleanup-")
                       and depth < WALK_MAX_DEPTH]
        in_journal = rel.parts and rel.parts[0] == JOURNAL_SUBDIR
        in_self = rel.parts[:2] == SELF_OUT_DIR
        for name in filenames:
            low = name.lower()
            is_report = low in REPORT_NAMES and not in_self
            is_journal = in_journal and low == "journal.json"
            if not (is_report or is_journal):
                continue
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError as exc:
                stats["handoff_walk_errors"] += 1
                _nmb_warn("stat_handoff", exc, p.name)
                continue
            if st.st_size > REPORT_SIZE_CAP or st.st_size == 0:
                stats["handoff_skipped_size"] += 1
                continue
            found.append((st.st_mtime, p, is_journal))
    return found


def _read_text(path, cap, stats):
    try:
        with path.open("rb") as fh:
            return fh.read(cap).decode("utf-8", "replace")
    except OSError as exc:
        stats["handoff_read_errors"] += 1
        _nmb_warn("read_handoff", exc, path.name)
        return ""


def _journal_issue(doc, path, now_ts, window_start_ts, stats):
    status = str(doc.get("status") or "")
    result = str(doc.get("result") or "").upper()
    task_id = str(doc.get("taskId") or path.parent.name)
    scope = [s for s in (doc.get("plannedScope") or doc.get("scope") or [])
             if isinstance(s, str)][:MAX_TARGETS]
    updated = doc.get("updatedAtUtc") or doc.get("startedAtUtc") or ""
    try:
        updated_dt = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
        updated_ts = updated_dt.timestamp()
    except (ValueError, TypeError):
        updated_ts = path.stat().st_mtime
    if updated_ts < window_start_ts:
        stats["journals_outside_window"] += 1
        return None
    cls = prio = None
    if status == "in_progress":
        started = doc.get("startedAtUtc") or ""
        try:
            started_ts = datetime.fromisoformat(
                str(started).replace("Z", "+00:00")).timestamp()
        except (ValueError, TypeError):
            started_ts = updated_ts
        if now_ts - started_ts < JOURNAL_GRACE_MINUTES * 60:
            stats["journals_grace_skipped"] += 1
            return None
        cls, prio = "journal_open", "P1"
        objective = "Open work journal never closed: " + str(doc.get("purpose") or task_id)
    elif result in ("PARTIAL", "BLOCKED", "FAILED"):
        cls, prio = ("journal_partial",
                     "P0" if result in ("BLOCKED", "FAILED") else "P1")
        objective = "Journal closed %s: %s" % (result, str(doc.get("purpose") or task_id))
    if cls is None:
        return None
    verify = "python -B scripts/work_journal.py status --task " + task_id
    if scope and any(CODE_TARGET_RE.match(t) for t in scope):
        verify = ("python -B scripts/rulecheck/run.py --files "
                  + " ".join(t for t in scope if CODE_TARGET_RE.match(t))
                  + " --enforce")
    return {"class": cls, "priority": prio, "objective": _clip(objective),
            "target_files": scope, "verification_command": verify,
            "confidence": "high",
            "evidence": [{"source": "journal", "ref": task_id,
                          "detail": "status=%s result=%s updated=%s"
                                    % (status, result or "-", updated)[:120]}]}


def handoff_issues(root, window_start_ts, max_files, stats):
    found = _walk_handoff(root, stats)
    stats["handoff_files_seen"] = len(found)
    issues = []
    now_ts = datetime.now().timestamp()
    in_window = [f for f in found if f[0] >= window_start_ts]
    stats["handoff_files_in_window"] = len(in_window)
    in_window.sort(key=lambda f: f[0], reverse=True)
    for mtime, path, is_journal in in_window[:max_files]:
        stats["handoff_files_scanned"] += 1
        text = _read_text(path, REPORT_READ_CAP, stats)
        if not text:
            continue
        if is_journal:
            try:
                doc = json.loads(text)
            except (ValueError, RecursionError) as exc:
                stats["invalid_records"] += 1
                _nmb_warn("journal_parse", exc, path.name)
                continue
            stats["journals_scanned"] += 1
            if isinstance(doc, dict):
                issue = _journal_issue(doc, path, now_ts, window_start_ts, stats)
                if issue:
                    issues.append(issue)
            continue
        markers = []
        for line in text.splitlines():
            if ENUM_LINE_RE.search(line) or DECLARED_NONRUN_RE.search(line):
                continue
            m = REPORT_MARKER_RE.search(line)
            if m:
                markers.append((m.group(1).upper(), line.strip()))
            if len(markers) >= 40:
                break
        if not markers:
            continue
        worst_marker = "P2"
        for marker, _line in markers:
            if marker in ("BLOCKED", "FAILED"):
                worst_marker = "P0"
                break
            if marker in ("PARTIAL", "PARTIAL_LENSVV", "NOT_RUN"):
                worst_marker = "P1"
        rel = str(path.relative_to(root)).replace("\\", "/")
        first_line = markers[0][1]
        targets = extract_targets(text)
        cmds = COMMAND_LINE_RE.findall(text)
        issues.append({"class": "report_marker", "priority": worst_marker,
                       "objective": _clip("Report marker %s: %s"
                                          % (markers[0][0], first_line)),
                       "target_files": targets,
                       "verification_command": pick_verification(cmds, targets),
                       "confidence": "medium",
                       "evidence": [{"source": "report", "ref": rel,
                                     "detail": "%d marker line(s)" % len(markers)}]})
        stats["issues_report_marker"] += 1
    return issues


def dedupe(issues):
    """Deterministic task IDs; merge duplicate signatures across sources."""
    merged = {}
    for issue in issues:
        sig = "|".join((issue["class"], ",".join(sorted(issue["target_files"])),
                        re.sub(r"\s+", " ", issue["objective"].lower())[:100]))
        hid = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:8]
        if hid in merged:
            old = merged[hid]
            known = {(e["source"], e["ref"]) for e in old["evidence"]}
            for e in issue["evidence"]:
                if (e["source"], e["ref"]) not in known and len(old["evidence"]) < MAX_EVIDENCE:
                    known.add((e["source"], e["ref"]))
                    old["evidence"].append(e)
            if PRIORITY_ORDER[issue["priority"]] < PRIORITY_ORDER[old["priority"]]:
                old["priority"] = issue["priority"]
            for t in issue["target_files"]:
                if t not in old["target_files"] and len(old["target_files"]) < MAX_TARGETS:
                    old["target_files"].append(t)
            continue
        issue["task_id"] = "D3-" + hid
        merged[hid] = issue
    for issue in merged.values():
        if issue["target_files"]:
            continue
        for e in issue["evidence"]:
            if e["source"] == "session" and e.get("path"):
                issue["target_files"] = [e["path"]]
                break
            if e["source"] == "report":
                issue["target_files"] = ["data/agent-handoff/" + e["ref"].replace("\\", "/")]
                break
            if e["source"] == "journal":
                issue["target_files"] = ["data/agent-handoff/codex-autonomy/"
                                         + e["ref"] + "/journal.json"]
                break
    return sorted(merged.values(),
                  key=lambda i: (PRIORITY_ORDER[i["priority"]], i["task_id"]))


def render_markdown(report, issues):
    cov = report["coverage"]
    lines = ["# ACTIONABLE BACKLOG — Codex session residuals", "",
             "Generated: %s" % report["generated_at_utc"],
             "Window: %s | sessions dir: `%s`"
             % (", ".join(report["window"]["dates"]), report["window"]["sessions_dir"]),
             "Coverage: %d/%d session files scanned (tail %d KiB + head %d KiB), "
             "%d/%d handoff files scanned, %d journals checked."
             % (cov["session_files_scanned"], cov["session_files_seen"],
                report["window"]["tail_kib"], HEAD_KIB,
                cov["handoff_files_scanned"], cov["handoff_files_in_window"],
                cov["journals_scanned"]),
             "Counts: P0=%d P1=%d P2=%d (total %d). "
             "Each card carries one verification command; re-run extraction to "
             "confirm a card is cleared." % (
                 report["summary"]["by_priority"].get("P0", 0),
                 report["summary"]["by_priority"].get("P1", 0),
                 report["summary"]["by_priority"].get("P2", 0),
                 len(issues)), ""]
    current = None
    for issue in issues:
        if issue["priority"] != current:
            current = issue["priority"]
            lines.extend(["", "## %s" % current, ""])
        lines.append("### [%s] %s" % (issue["task_id"], issue["objective"]))
        lines.append("- Priority: %s | Class: %s | Confidence: %s"
                     % (issue["priority"], issue["class"], issue["confidence"]))
        targets = ", ".join("`%s`" % t for t in issue["target_files"]) or "(none extracted)"
        lines.append("- Target Files: %s" % targets)
        lines.append("- Verification Command: `%s`" % issue["verification_command"])
        ev = "; ".join("%s:%s" % (e["source"], e["ref"]) for e in issue["evidence"])
        lines.append("- Evidence: %s" % ev)
        lines.append("")
    if not issues:
        lines.extend(["", "No unresolved items detected in the scanned window.", ""])
    return "\n".join(lines)


def _date_paths(root, dates):
    out = []
    for d in dates:
        folder = (Path(root) / ("%04d" % d.year) / ("%02d" % d.month)
                  / ("%02d" % d.day))
        if folder.is_dir():
            out.extend(folder.glob("rollout-*.jsonl"))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    win = parser.add_mutually_exclusive_group()
    win.add_argument("--today", action="store_true",
                     help="scan only today's local-date session folder (default)")
    win.add_argument("--date", help="single local date YYYY-MM-DD to scan")
    win.add_argument("--days", type=int, help="last N local dates inclusive of today")
    parser.add_argument("--priority", choices=("P0", "P1", "P2", "all"),
                        default="all")
    parser.add_argument("--out-json", type=Path, help="write open_issues JSON here")
    parser.add_argument("--out-md", type=Path, help="write ACTIONABLE_BACKLOG.md here")
    parser.add_argument("--sessions-root", type=Path, default=DEFAULT_SESSIONS_ROOT,
                        help="root holding YYYY/MM/DD rollout folders")
    parser.add_argument("--sessions-dir", type=Path,
                        help="explicit folder of rollout-*.jsonl (overrides dates)")
    parser.add_argument("--handoff-dir", type=Path, default=DEFAULT_HANDOFF_DIR)
    parser.add_argument("--max-session-files", type=int, default=40)
    parser.add_argument("--tail-kib", type=int, default=768)
    parser.add_argument("--max-handoff-files", type=int, default=120)
    parser.add_argument("--max-issues", type=int, default=60)
    parser.add_argument("--json", action="store_true", help="print report JSON to stdout")
    args = parser.parse_args(argv)

    today = date.today()
    if args.date:
        try:
            dates = [datetime.strptime(args.date, "%Y-%m-%d").date()]
        except ValueError:
            parser.error("--date must be YYYY-MM-DD")
    elif args.days and args.days > 0:
        dates = [today - timedelta(days=n) for n in range(args.days)]
    else:
        dates = [today]
    window_start_ts = datetime.combine(dates[-1], datetime.min.time()).timestamp()
    if args.max_session_files < 1 or args.tail_kib < 16 or args.max_issues < 1:
        parser.error("max-session-files/max-issues >= 1 and tail-kib >= 16 required")

    stats = Counter()
    issues = []

    # --- session rollouts ---
    sessions_dir = args.sessions_dir
    if sessions_dir:
        if not sessions_dir.is_dir():
            parser.error("--sessions-dir must be an existing directory")
        session_files = sorted(sessions_dir.glob("rollout-*.jsonl"))
        sessions_label = str(sessions_dir.resolve())
    else:
        session_files = _date_paths(args.sessions_root, dates)
        sessions_label = str(Path(args.sessions_root).resolve())
    session_files = [p for p in session_files if p.is_file()]
    stats["session_files_seen"] = len(session_files)
    timed = []
    for p in session_files:
        try:
            timed.append((p.stat().st_mtime, p))
        except OSError:
            stats["session_read_errors"] += 1
    timed.sort(reverse=True)
    session_files = [p for _, p in timed]
    for path in session_files[: args.max_session_files]:
        try:
            if path.stat().st_size == 0:
                stats["session_files_empty"] += 1
                continue
            sess = scan_session(path, args.tail_kib, stats)
            stats["session_files_scanned"] += 1
            issues.extend(session_issues(sess, path, stats))
        except OSError as exc:
            stats["session_read_errors"] += 1
            _nmb_warn("scan_session", exc, path.name)

    # --- handoff artifacts ---
    if args.handoff_dir.is_dir():
        issues.extend(handoff_issues(args.handoff_dir, window_start_ts,
                                     args.max_handoff_files, stats))
    else:
        stats["handoff_missing"] += 1

    total_before = len(issues)
    merged = dedupe(issues)
    if args.priority != "all":
        merged = [i for i in merged if i["priority"] == args.priority]
    merged = merged[: args.max_issues]

    report = {
        "schemaVersion": "awx.d3-action-backlog.v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window": {"dates": [d.isoformat() for d in dates],
                   "sessions_dir": sessions_label,
                   "handoff_dir": str(args.handoff_dir.resolve()),
                   "tail_kib": args.tail_kib,
                   "priority_filter": args.priority},
        "coverage": {
            "session_files_seen": stats["session_files_seen"],
            "session_files_scanned": stats["session_files_scanned"],
            "records_parsed": stats["records_parsed"],
            "invalid_records": stats["invalid_records"],
            "session_read_errors": stats["session_read_errors"],
            "live_sessions_skipped": stats["live_sessions_skipped"],
            "handoff_files_seen": stats["handoff_files_seen"],
            "handoff_files_in_window": stats["handoff_files_in_window"],
            "handoff_files_scanned": stats["handoff_files_scanned"],
            "handoff_walk_errors": stats["handoff_walk_errors"],
            "handoff_read_errors": stats["handoff_read_errors"],
            "journals_scanned": stats["journals_scanned"],
            "journals_outside_window": stats["journals_outside_window"],
            "journals_grace_skipped": stats["journals_grace_skipped"],
        },
        "summary": {
            "issues_detected": total_before,
            "issues_after_dedupe_filter": len(merged),
            "by_priority": dict(Counter(i["priority"] for i in merged)),
            "by_class": dict(Counter(i["class"] for i in merged)),
        },
        "issues": merged,
    }

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                 encoding="utf-8")
    markdown = render_markdown(report, merged)
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(markdown, encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("scanned %d/%d session files, %d handoff files -> %d issues "
              "(P0=%d P1=%d P2=%d)" % (
                  stats["session_files_scanned"], stats["session_files_seen"],
                  stats["handoff_files_scanned"], len(merged),
                  report["summary"]["by_priority"].get("P0", 0),
                  report["summary"]["by_priority"].get("P1", 0),
                  report["summary"]["by_priority"].get("P2", 0)))
        if args.out_json:
            print("wrote %s" % args.out_json)
        if args.out_md:
            print("wrote %s" % args.out_md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
