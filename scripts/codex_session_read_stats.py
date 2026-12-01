#!/usr/bin/env python3
"""Aggregate file-read stats from Codex session rollouts (~/.codex/sessions/**/*.jsonl).

Per file: read-call count (a call counts once per file), summed output bytes of
those calls, and max single-call output bytes. Totals: sessions, calls, output
bytes, last-cumulative token usage per session summed.

Locked/corrupt files are skipped and recorded. Usage:
  codex_session_read_stats.py [--sessions DIR] [--days N] [--json]
"""
import argparse
import glob
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path

PATH_RES = [
    re.compile(r"[A-Za-z0-9_.\-\\/]*AGENTS\.md", re.I),
    re.compile(r"[A-Za-z0-9_.\-\\/]*SKILL\.md", re.I),
    re.compile(r"docs[\\/]agents-rules[\\/][A-Za-z0-9_.\-]+\.md", re.I),
    re.compile(r"\.agents[\\/]skills[\\/][A-Za-z0-9_.\-]+[\\/]SKILL\.md", re.I),
    re.compile(r"[A-Za-z0-9_.\-\\/]*INDEX\.md"),
    re.compile(r"[A-Za-z0-9_.\-\\/]*INDEX-LITE\.md"),
]


def norm(name):
    n = name.replace("\\", "/").strip("`'\".")
    is_home = "users/" in n.lower() or n.lower().startswith("~/")
    parts = [p for p in n.split("/") if p not in ("", ".", "..") and not p.endswith(":")]
    if not parts:
        return n
    pre = "abs:" if is_home else ""
    if parts[-1].lower() == "agents.md":
        return pre + "AGENTS.md"
    if parts[-1].lower() == "skill.md" and len(parts) >= 2:
        return f"{pre}{parts[-2]}/SKILL.md"
    return pre + "/".join(parts[-3:])


def files_in(text):
    out = set()
    for rx in PATH_RES:
        for m in rx.finditer(text):
            out.add(norm(m.group(0)))
    return out


def occurrences_in(text):
    out = []
    for rx in PATH_RES:
        for m in rx.finditer(text):
            out.append(norm(m.group(0)))
    return out


SHELL_READ_RE = re.compile(
    r"(?i)\b(Get-Content|Select-String|gc|cat|type|rg|sed|more|head|tail"
    r"|findstr|Get-Item|Out-File|python)\b")


def shell_read_files_in(text):
    out = set()
    for seg in re.split(r"[;\r\n]+", text):
        if SHELL_READ_RE.search(seg):
            out.update(files_in(seg))
    return out


def open_shared(path):
    return open(path, encoding="utf-8", errors="replace")


FILE_TS = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})")


def session_ts(path, date_source="name"):
    if date_source != "mtime":
        m = FILE_TS.search(os.path.basename(path))
        if m:
            import datetime
            return datetime.datetime(*map(int, m.groups())).timestamp()
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def parse_ts(s):
    import datetime
    return datetime.datetime.fromisoformat(s).timestamp()


def expand_sessions(specs):
    files = []
    for spec in specs:
        if os.path.isdir(spec):
            files.extend(glob.glob(os.path.join(spec, "**", "*.jsonl"),
                                   recursive=True))
        elif os.path.isfile(spec):
            files.append(spec)
        else:
            files.extend(glob.glob(spec, recursive=True))
    return sorted(set(files))


def scan(sessions, days, since_ts=None, until_ts=None, mode="calls",
         date_source="name"):
    if isinstance(sessions, str):
        sessions = [sessions]
    since = since_ts if since_ts is not None else time.time() - days * 86400
    until = until_ts if until_ts is not None else float("inf")
    per_file = defaultdict(lambda: {"reads": 0, "out_bytes": 0, "max_out": 0})
    tot = {"sessions": 0, "calls": 0, "out_bytes": 0, "input_tokens": 0,
           "output_tokens": 0, "skipped_files": []}
    for path in expand_sessions(sessions):
        ts = session_ts(path, date_source)
        if ts < since or ts > until:
            continue
        calls, outs, last_tok = {}, {}, None
        try:
            with open_shared(path) as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    p = r.get("payload", r)
                    t = p.get("type")
                    if r.get("type") == "event_msg" and t == "token_count":
                        last_tok = p.get("info", {}).get("total_token_usage") or last_tok
                    elif t in ("custom_tool_call", "function_call"):
                        inp = p.get("input") or p.get("arguments") or ""
                        calls[p.get("call_id") or p.get("id")] = str(inp)
                    elif t in ("custom_tool_call_output", "function_call_output"):
                        outs[p.get("call_id")] = str(p.get("output", ""))
        except OSError as e:
            tot["skipped_files"].append({"file": path, "err": str(e)[:80]})
            continue
        tot["sessions"] += 1
        tot["calls"] += len(calls)
        if last_tok:
            tot["input_tokens"] += last_tok.get("input_tokens", 0)
            tot["output_tokens"] += last_tok.get("output_tokens", 0)
        for cid, inp in calls.items():
            ob = len(outs.get(cid, "").encode("utf-8"))
            tot["out_bytes"] += ob
            if mode == "occurrences":
                found = occurrences_in(inp)
            elif mode == "shell-read":
                found = shell_read_files_in(inp)
            else:
                found = files_in(inp)
            for f in found:
                s = per_file[f]
                s["reads"] += 1
                s["out_bytes"] += ob
                s["max_out"] = max(s["max_out"], ob)
    summary = {
        "agents_md_reads": sum(s["reads"] for f, s in per_file.items()
                               if f.endswith("AGENTS.md")),
        "skill_md_reads": sum(s["reads"] for f, s in per_file.items()
                              if f.endswith("/SKILL.md") or f == "SKILL.md"),
        "skill_md_reads_repo": sum(s["reads"] for f, s in per_file.items()
                                   if (f.endswith("/SKILL.md") or f == "SKILL.md")
                                   and not f.startswith("abs:")),
        "agents_md_out_bytes": sum(s["out_bytes"] for f, s in per_file.items()
                                   if f.endswith("AGENTS.md")),
        "skill_md_out_bytes": sum(s["out_bytes"] for f, s in per_file.items()
                                  if f.endswith("/SKILL.md") or f == "SKILL.md"),
    }
    return {"totals": tot, "summary": summary,
            "files": dict(sorted(per_file.items(), key=lambda kv: -kv[1]["reads"]))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", nargs="+", default=None,
                    help="session dir(s), .jsonl file(s), or glob(s)")
    ap.add_argument("--mode", choices=["calls", "occurrences", "shell-read"],
                    default="calls",
                    help="calls=one count per file per call (default); "
                         "occurrences=every path match; "
                         "shell-read=files inside shell read commands")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--date-source", choices=["name", "mtime"], default="name",
                    help="name=window by rollout filename date (default); "
                         "mtime=by file mtime (resumed sessions keep old names)")
    ap.add_argument("--since", default=None, help="ISO local start, e.g. 2026-10-14T17:00")
    ap.add_argument("--until", default=None, help="ISO local end")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()
    res = scan(args.sessions or [os.path.expanduser("~/.codex/sessions")],
               args.days,
               parse_ts(args.since) if args.since else None,
               parse_ts(args.until) if args.until else None,
               mode=args.mode, date_source=args.date_source)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(json.dumps(res["totals"], ensure_ascii=False))
        print(json.dumps(res["summary"], ensure_ascii=False))
        for name, s in list(res["files"].items())[: args.top]:
            print(f"{s['reads']:>4} reads  {s['out_bytes']:>8} B  max={s['max_out']:>6}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
