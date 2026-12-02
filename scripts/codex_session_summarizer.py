#!/usr/bin/env python3
"""Summarize Codex session rollouts into a machine digest + markdown timeline.

Streams ~/.codex/sessions/**/rollout-*.jsonl line by line (safe on 10MB+ files)
and extracts per-session goal, timeline metadata, tool/script/file-change
footprint, compaction count, and cumulative token usage. Emits a JSON digest
(--out-json) and a Korean markdown timeline (--out-md).

Record shapes handled (both observed in the wild):
  Top-level events : session_meta, userMessage, agentMessage, commandExecution,
                     fileChange, compacted, turn_context, token_usage_record,
                     reasoning, event_msg(token_count/task_started/...)
  Responses items  : response_item -> message(role=user/assistant/developer),
                     function_call, custom_tool_call(+_output), reasoning

Text excerpts are capped and session-local; nothing is sent anywhere.
"""
import argparse
import glob
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

VERSION = "1.0.0"
FILE_TS = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})")
SCRIPT_RE = re.compile(
    r"(?:scripts|tools)[\\/]([A-Za-z0-9_.\-]+\.(?:py|ps1|bat|cmd|cjs|mjs|js))", re.I)
PATCH_FILE_RE = re.compile(r"\*\*\*\s*(?:Add|Update|Delete)\s+File:\s*([^\s]+)")
HINT_RE = re.compile(r"\b(STATUS\s*:\s*)?(DONE|PARTIAL|BLOCKED|FAILED|NOT_RUN|HOLD)\b")
BOILER_PREFIXES = (
    "# agents.md instructions", "<instructions>", "you are codex",
    "## memory", "# dispatch header", "## shared memory")
MAX_GOAL = 800
MAX_FINAL = 600
MAX_TEXT_SEARCH = 20000
MAX_CHANGED_FILES = 300
MAX_LIST = 30


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def epoch(ts):
    try:
        return ts.timestamp()
    except Exception:
        return None


def iso_local(ts_epoch):
    return datetime.fromtimestamp(ts_epoch).astimezone().isoformat(timespec="seconds")


def msg_text(content):
    """Concatenate text parts from a content list (input_text/output_text/text)."""
    out = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                t = part.get("text")
                if isinstance(t, str):
                    out.append(t)
    elif isinstance(content, str):
        out.append(content)
    return "\n".join(out)


CONTEXT_BLOCK_RE = re.compile(
    r"^<\w[\w\-]*(?:_context|_instructions)\b[^>]*>.*?</\w[\w\-]*(?:_context|_instructions)>",
    re.I | re.S)
BOILER_TAG_RE = re.compile(
    r"^<(heartbeat|system-reminder|context_reminder|automated_context)\b[^>]*>.*?</\1>",
    re.I | re.S)


def clean_goal(text):
    """Strip instruction wrappers; return '' when the text is pure boilerplate."""
    t = (text or "").strip()
    if not t:
        return ""
    for _ in range(4):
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


def note_user(s, content):
    """First non-boilerplate text part of a user message becomes the goal."""
    s["user_turns"] += 1
    if s["goal"] is not None:
        return
    parts = content if isinstance(content, list) else [content]
    for part in parts:
        text = part.get("text") if isinstance(part, dict) else part
        g = clean_goal(text if isinstance(text, str) else "")
        if g:
            s["goal"] = clip(g, MAX_GOAL)
            return


def clip(text, n):
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def new_session(path):
    return {
        "file": os.path.basename(path), "path": path, "size_bytes": 0,
        "session_id": None, "cwd": None, "model": None, "effort": None,
        "cli_version": None, "model_provider": None, "originator": None,
        "source": None, "approval_policy": None,
        "started_at_utc": None, "ended_at_utc": None,
        "_first_ts": None, "_last_ts": None,
        "goal": None, "user_turns": 0, "turns": 0,
        "assistant_messages": 0, "final_answer_excerpt": None,
        "completion_hint": None,
        "tool_calls": Counter(), "commands_run": 0, "command_failures": 0,
        "scripts_called": Counter(),
        "files_changed": {}, "files_changed_overflow": 0,
        "compactions": 0, "tokens": None, "context_window": None,
        "event_counts": Counter(), "parse_errors": 0,
    }


def note_ts(s, rec):
    ts = parse_iso(rec.get("timestamp"))
    ep = epoch(ts) if ts else None
    if ep is None:
        return
    if s["_first_ts"] is None or ep < s["_first_ts"]:
        s["_first_ts"] = ep
    if s["_last_ts"] is None or ep > s["_last_ts"]:
        s["_last_ts"] = ep


def note_final(s, text):
    t = (text or "").strip()
    if not t:
        return
    s["final_answer_excerpt"] = clip(t, MAX_FINAL)
    hits = HINT_RE.findall(t[:MAX_TEXT_SEARCH])
    if hits:
        s["completion_hint"] = hits[-1][1]


def note_scripts(s, text):
    if not isinstance(text, str):
        return
    for m in SCRIPT_RE.finditer(text[:MAX_TEXT_SEARCH]):
        s["scripts_called"][m.group(1).lower()] += 1
    for m in PATCH_FILE_RE.finditer(text[:MAX_TEXT_SEARCH]):
        cand = m.group(1)
        junk = any(c in cand for c in "$`{}\n\r") or "\\n" in cand
        if (not junk and 0 < len(cand) < 300
                and re.search(r"[\\/]|\.[A-Za-z0-9]{1,8}$", cand)):
            add_change(s, cand, "patch")


def add_change(s, path, kind):
    if not isinstance(path, str) or not path:
        return
    if len(s["files_changed"]) >= MAX_CHANGED_FILES and path not in s["files_changed"]:
        s["files_changed_overflow"] += 1
        return
    kinds = s["files_changed"].setdefault(path, set())
    kinds.add(kind)


def handle_response_item(s, p):
    if not isinstance(p, dict):
        return
    t = p.get("type")
    if t == "message":
        role = p.get("role")
        text = msg_text(p.get("content"))
        if role == "user":
            note_user(s, p.get("content"))
        elif role == "assistant":
            s["assistant_messages"] += 1
            note_final(s, text)
    elif t in ("function_call", "custom_tool_call"):
        name = p.get("name") or "?"
        s["tool_calls"][name] += 1
        note_scripts(s, p.get("input"))
        note_scripts(s, p.get("arguments"))


def handle_event_msg(s, p):
    if not isinstance(p, dict):
        return
    t = p.get("type") or "unknown"
    s["event_counts"][t] += 1
    if t == "token_count":
        info = p.get("info")
        if isinstance(info, dict):
            usage = info.get("total_token_usage")
            if isinstance(usage, dict):
                s["tokens"] = usage
            cw = info.get("model_context_window")
            if isinstance(cw, int):
                s["context_window"] = cw


def handle_record(s, rec):
    if not isinstance(rec, dict):
        s["parse_errors"] += 1
        return
    note_ts(s, rec)
    t = rec.get("type")
    p = rec.get("payload")
    target = p if isinstance(p, dict) else rec  # some events keep fields at top level

    if t == "session_meta":
        s["session_id"] = target.get("session_id") or target.get("id")
        s["cwd"] = target.get("cwd")
        s["cli_version"] = target.get("cli_version")
        s["model_provider"] = target.get("model_provider")
        s["originator"] = target.get("originator")
        s["source"] = target.get("source")
        if s["session_id"] is None:
            s["session_id"] = target.get("thread_id")
    elif t == "userMessage":
        note_user(s, target.get("content"))
    elif t == "agentMessage":
        s["assistant_messages"] += 1
        note_final(s, target.get("text"))
    elif t == "commandExecution":
        s["commands_run"] += 1
        status = str(target.get("status") or "").lower()
        if status and status not in ("completed", "success", "ok", "running"):
            s["command_failures"] += 1
        note_scripts(s, target.get("command"))
    elif t == "fileChange":
        for ch in target.get("changes") or []:
            if isinstance(ch, dict):
                kind = ch.get("kind")
                kt = kind.get("type") if isinstance(kind, dict) else str(kind or "change")
                add_change(s, ch.get("path"), kt or "change")
    elif t == "compacted":
        s["compactions"] += 1
    elif t == "turn_context":
        s["turns"] += 1
        if target.get("model"):
            s["model"] = target["model"]
        if target.get("effort"):
            s["effort"] = target["effort"]
        if target.get("approval_policy"):
            s["approval_policy"] = target["approval_policy"]
        if target.get("cwd") and not s["cwd"]:
            s["cwd"] = target["cwd"]
    elif t == "token_usage_record":
        usage = target.get("thread_token_usage") or target.get("usage")
        if isinstance(usage, dict):
            s["tokens"] = usage
    elif t == "response_item":
        handle_response_item(s, target)
    elif t == "event_msg":
        handle_event_msg(s, target)


def summarize_file(path):
    s = new_session(path)
    try:
        s["size_bytes"] = os.path.getsize(path)
    except OSError:
        pass
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    s["parse_errors"] += 1
                    continue
                handle_record(s, rec)
    except OSError as e:
        s["error"] = f"{type(e).__name__}: {e}"
        return s
    return finalize(s)


def finalize(s):
    first, last = s.pop("_first_ts"), s.pop("_last_ts")
    s["time_source"] = "records"
    if first is None:  # older rollouts carry no timestamps; approximate from file
        m = FILE_TS.search(s["file"])
        try:
            first = datetime(*map(int, m.groups())).timestamp() if m else None
        except (ValueError, TypeError):
            first = None
        try:
            last = os.path.getmtime(s["path"])
        except OSError:
            last = None
        s["time_source"] = "filename+mtime" if first else "none"
    s["started_at_utc"] = (
        datetime.fromtimestamp(first, tz=timezone.utc).isoformat(timespec="seconds")
        if first else None)
    s["ended_at_utc"] = (
        datetime.fromtimestamp(last, tz=timezone.utc).isoformat(timespec="seconds")
        if last else None)
    s["started_at_local"] = iso_local(first) if first else None
    if s["time_source"] == "records" and first and last:
        s["duration_s"] = round(last - first, 1)
    else:
        s["duration_s"] = None  # mtime is a sync touch, not session end
    if not s["session_id"]:
        m = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
                      s["file"])
        s["session_id"] = m.group(1) if m else s["file"]
    s["tool_calls"] = dict(s["tool_calls"].most_common(MAX_LIST))
    s["scripts_called"] = [k for k, _ in s["scripts_called"].most_common(MAX_LIST)]
    s["files_changed"] = [
        {"path": p, "kinds": sorted(k)}
        for p, k in list(s["files_changed"].items())[:MAX_CHANGED_FILES]]
    s["event_counts"] = dict(s["event_counts"].most_common(15))
    if s["tokens"]:
        u = s["tokens"]
        s["tokens"] = {k: u.get(k) for k in
                       ("input_tokens", "cached_input_tokens", "output_tokens",
                        "reasoning_output_tokens", "total_tokens") if u.get(k) is not None}
    if s["completion_hint"]:
        s["end_state"] = s["completion_hint"]
    elif s["final_answer_excerpt"]:
        s["end_state"] = "answered"
    else:
        s["end_state"] = "no_final_message"
    return s


def expand_sessions(specs):
    files = []
    for spec in specs:
        if os.path.isdir(spec):
            files.extend(glob.glob(os.path.join(spec, "**", "*.jsonl"), recursive=True))
        elif os.path.isfile(spec):
            files.append(spec)
        else:
            files.extend(glob.glob(spec, recursive=True))
    unique = {}
    for path in files:
        unique.setdefault(os.path.normcase(os.path.realpath(path)), path)
    return sorted(unique.values())


def file_date(path):
    m = FILE_TS.search(os.path.basename(path))
    if m:
        try:
            return datetime(*map(int, m.groups()[:3])).date()
        except ValueError:
            pass
    return None


def select_files(args):
    if args.sessions:
        files = expand_sessions(args.sessions)
    else:
        files = expand_sessions([args.sessions_dir])
    now = time.time()
    today = datetime.now().date()
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    since_ts = epoch(parse_iso(args.since)) if args.since else None
    until_ts = epoch(parse_iso(args.until)) if args.until else None

    mode = "explicit" if args.sessions else "24h"
    if args.today:
        mode = "today"
    if since_ts is not None or until_ts is not None:
        mode = "range"

    eligible = []
    for path in files:
        try:
            mt = os.path.getmtime(path)
        except OSError:
            continue
        if args.sessions:
            ok = True
        elif args.today:
            ok = file_date(path) == today or mt >= now - 86400
        elif since_ts is not None or until_ts is not None:
            ok = (since_ts is None or mt >= since_ts) and (until_ts is None or mt <= until_ts)
        else:
            ok = mt >= now - 86400
        if ok:
            eligible.append((mt, path))
    eligible.sort(key=lambda x: (x[0], x[1]))
    if args.latest is not None:
        eligible = eligible[-args.latest:]
        mode += "+latest"
    if args.max_files is not None:
        eligible = eligible[-args.max_files:]
    return mode, [p for _, p in eligible], len(files)


def build_digest(mode, sessions, eligible_count, total_count, started, args):
    tok_in = tok_out = 0
    compactions = changes = commands = tool_calls = invalid = 0
    scripts, tools, changed = Counter(), Counter(), Counter()
    parsed = [s for s in sessions if not s.get("error")]
    for s in parsed:
        u = s.get("tokens") or {}
        if isinstance(u.get("input_tokens"), int):
            tok_in += u["input_tokens"]
        if isinstance(u.get("output_tokens"), int):
            tok_out += u["output_tokens"]
        compactions += s["compactions"]
        changes += len(s["files_changed"]) + s["files_changed_overflow"]
        commands += s["commands_run"]
        tool_calls += sum(s["tool_calls"].values())
        invalid += s["parse_errors"]
        scripts.update({k: 1 for k in s["scripts_called"]})
        tools.update(s["tool_calls"])
        for fc in s["files_changed"]:
            changed[fc["path"]] += 1
    return {
        "generated_at_local": iso_local(time.time()),
        "generator": f"codex_session_summarizer.py v{VERSION}",
        "sessions_dir": os.path.abspath(args.sessions_dir),
        "window": {"mode": mode, "since": args.since, "until": args.until,
                   "latest": args.latest, "max_files": args.max_files},
        "coverage": {"files_seen": total_count, "eligible_files": eligible_count,
                     "parsed_files": len(parsed), "error_files": len(sessions) - len(parsed),
                     "invalid_records": invalid,
                     "total_bytes": sum(s["size_bytes"] for s in sessions),
                     "parse_seconds": round(time.time() - started, 2)},
        "totals": {"sessions": len(parsed), "input_tokens": tok_in,
                   "output_tokens": tok_out, "compactions": compactions,
                   "file_changes": changes, "commands": commands,
                   "tool_calls": tool_calls},
        "top": {"scripts": scripts.most_common(20),
                "tools": tools.most_common(20),
                "changed_files": changed.most_common(30)},
        "sessions": sessions,
    }


def md_escape(t):
    return (t or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def render_md(digest):
    s = digest["sessions"]
    lines = []
    add = lines.append
    add("# Codex 세션 타임라인 리포트")
    add("")
    cov, tot, win = digest["coverage"], digest["totals"], digest["window"]
    add(f"- 생성: `{digest['generated_at_local']}` · 대상: `{digest['sessions_dir']}`")
    add(f"- 창: `{win['mode']}` · 후보 {cov['files_seen']}개 중 선택 {cov['eligible_files']}개"
        f" · 파싱 성공 {cov['parsed_files']}개(실패 {cov['error_files']})"
        f" · {cov['total_bytes'] / 1048576:.1f} MiB / {cov['parse_seconds']}s")
    add(f"- 합계: 입력토큰 {tot['input_tokens']:,} · 출력토큰 {tot['output_tokens']:,}"
        f" · 명령 {tot['commands']} · 도구호출 {tot['tool_calls']}"
        f" · 파일변경 {tot['file_changes']} · 컴팩션 {tot['compactions']}")
    add("")
    add("## 세션 타임라인 (시간순)")
    add("")
    add("| 시작 | 세션 | 모델 | 소요 | 토큰(total) | 턴 | 명령 | 변경 | 컴팩션 | 종료 | 목표 |")
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for x in s:
        st = x.get("started_at_local") or ""
        hm = st[11:16] if len(st) >= 16 else st
        dur = x.get("duration_s")
        if not dur:
            dur_s = "-"
        elif dur < 3600:
            dur_s = f"{int(dur // 60)}m{int(dur % 60)}s"
        else:
            dur_s = f"{int(dur // 3600)}h{int((dur % 3600) // 60)}m"
        tok = (x.get("tokens") or {}).get("total_tokens")
        tok_s = f"{tok:,}" if isinstance(tok, int) else "-"
        goal = clip(md_escape(x.get("goal") or "(no user goal captured)"), 90)
        add(f"| {hm} | `{str(x['session_id'])[:8]}` | {x.get('model') or '-'} | {dur_s}"
            f" | {tok_s} | {x.get('turns', 0)} | {x.get('commands_run', 0)}"
            f" | {len(x.get('files_changed', []))} | {x.get('compactions', 0)}"
            f" | {x.get('end_state', '-')} | {goal} |")
    add("")
    if digest["top"]["scripts"]:
        add("## 호출된 주요 스크립트 (세션 수)")
        add("")
        for name, cnt in digest["top"]["scripts"][:15]:
            add(f"- `{name}` — {cnt}개 세션")
        add("")
    if digest["top"]["changed_files"]:
        add("## 자주 변경된 파일")
        add("")
        for path, cnt in digest["top"]["changed_files"][:15]:
            add(f"- `{md_escape(path)}` — {cnt}개 세션")
        add("")
    bad = [x for x in s if x.get("error") or x.get("parse_errors")]
    if bad:
        add("## 파싱 주의")
        add("")
        for x in bad[:10]:
            note = x.get("error") or f"invalid records: {x['parse_errors']}"
            add(f"- `{x['file']}` — {note}")
        add("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sessions-dir", default="~/.codex/sessions",
                    help="rollout root (default ~/.codex/sessions)")
    ap.add_argument("--sessions", nargs="+", default=None,
                    help="explicit files/dirs/globs; overrides --sessions-dir window")
    ap.add_argument("--today", action="store_true",
                    help="today's rollout dir plus any file touched in the last 24h")
    ap.add_argument("--latest", type=int, default=None,
                    help="newest N eligible sessions only")
    ap.add_argument("--since", default=None, help="ISO local start for --sessions-dir mtime")
    ap.add_argument("--until", default=None, help="ISO local end")
    ap.add_argument("--max-files", type=int, default=None)
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--out-md", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    if args.latest is not None and args.latest < 1:
        ap.error("--latest must be >= 1")
    args.sessions_dir = os.path.expanduser(args.sessions_dir)

    started = time.time()
    mode, selected, total_count = select_files(args)
    sessions = []
    for i, path in enumerate(selected, 1):
        sessions.append(summarize_file(path))
        if not args.quiet and i % 50 == 0:
            print(f"[{i}/{len(selected)}] {os.path.basename(path)}", file=sys.stderr)
    sessions.sort(key=lambda x: (x.get("started_at_utc") or "", x["file"]))
    digest = build_digest(mode, sessions, len(selected), total_count, started, args)

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        with open(args.out_json, "w", encoding="utf-8") as fh:
            json.dump(digest, fh, ensure_ascii=False, indent=1)
    if args.out_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_md)), exist_ok=True)
        with open(args.out_md, "w", encoding="utf-8") as fh:
            fh.write(render_md(digest) + "\n")

    cov, tot = digest["coverage"], digest["totals"]
    print(f"selected={cov['eligible_files']} parsed={cov['parsed_files']} "
          f"errors={cov['error_files']} invalid_records={cov['invalid_records']} "
          f"bytes={cov['total_bytes']} in={tot['input_tokens']} "
          f"out={tot['output_tokens']} sec={cov['parse_seconds']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
