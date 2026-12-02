#!/usr/bin/env python3
"""Count document path mentions and paired tool-output bytes in Codex rollouts."""
import argparse
import glob
import json
import os
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

PATH_RES = [
    re.compile(r"[A-Za-z0-9_.\-\\/]*AGENTS\.md", re.I),
    re.compile(r"[A-Za-z0-9_.\-\\/]*SKILL\.md", re.I),
    re.compile(r"docs[\\/]agents-rules[\\/][A-Za-z0-9_.\-]+\.md", re.I),
    re.compile(r"[A-Za-z0-9_.\-\\/]*INDEX\.md"),
    re.compile(r"[A-Za-z0-9_.\-\\/]*INDEX-LITE\.md"),
]
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def norm(name):
    n = name.replace("\\", "/").strip("`'\"")
    is_home = "users/" in n.lower() or n.lower().startswith(("~/", "/"))
    parts = [p for p in n.split("/") if p not in ("", ".", "..") and not p.endswith(":")]
    if not parts:
        return n
    leaf = parts[-1].upper()
    category = {"AGENTS.MD": "AGENTS.md", "SKILL.MD": "SKILL.md",
                "INDEX.MD": "INDEX.md", "INDEX-LITE.MD": "INDEX-LITE.md"}.get(
                    leaf, "agents-rules.md")
    if is_home:
        return "abs:" + category
    if leaf == "AGENTS.MD":
        return "AGENTS.md"
    # Regex matches can lose an absolute prefix at whitespace. Only emit a
    # descriptive label when the entire matched path exists in this checkout.
    # Unknown/external labels use fixed categories, never arbitrary path text.
    relative = "/".join(parts)
    if os.path.isfile(os.path.join(REPO_ROOT, *parts)):
        if leaf == "SKILL.MD" and len(parts) >= 2:
            return f"{parts[-2]}/SKILL.md"
        return relative
    return "abs:" + category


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
    r"(?i)^\s*(?:&\s+)?(?:Get-Content|Select-String|gc|cat|type|rg|sed|more"
    r"|head|tail|findstr)(?=\s|$)")
SHELL_TOOLS = {"exec", "exec_command", "shell", "shell_command"}


def shell_read_files_in(name, text):
    if name.rsplit(".", 1)[-1] not in SHELL_TOOLS:
        return set()
    try:
        args = json.loads(text)
    except ValueError:
        args = text
    if isinstance(args, dict):
        args = args.get("cmd") or args.get("command") or ""
    if not isinstance(args, str):
        return set()
    out = set()
    for seg in re.split(r"[;\r\n]+", args):
        if SHELL_READ_RE.search(seg):
            out.update(files_in(seg))
    return out


def open_shared(path):
    return open(path, "rb")


def rollout_lines(stream, tail_bytes, coverage):
    if tail_bytes is None:
        yield from stream
        return
    size = stream.seek(0, os.SEEK_END)
    offset = max(0, size - tail_bytes)
    boundary = int(offset > 0)
    stream.seek(offset - boundary)
    data = stream.read(tail_bytes + boundary)
    if boundary:
        coverage["tail_cut_sessions"] += 1
        _, _, data = data.partition(b"\n")
    yield from data.splitlines()


FILE_TS = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T(\d{2})-(\d{2})-(\d{2})")


def session_ts(path, date_source="name"):
    if date_source != "mtime":
        m = FILE_TS.search(os.path.basename(path))
        if m:
            try:
                return datetime(*map(int, m.groups())).timestamp()
            except ValueError:
                pass
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def parse_ts(s):
    return datetime.fromisoformat(s).timestamp()


def window_time(ts):
    if ts is None:
        return None
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (epoch + timedelta(seconds=ts)).isoformat()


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
    unique = {}
    for path in files:
        identity = os.path.normcase(os.path.realpath(path))
        unique.setdefault(identity, path)
    return sorted(unique.values())


def scan(sessions, days, since_ts=None, until_ts=None, mode="calls",
         date_source="name", max_files=None, tail_bytes=None):
    if isinstance(sessions, str):
        sessions = [sessions]
    since = since_ts if since_ts is not None else time.time() - days * 86400
    until = until_ts if until_ts is not None else float("inf")
    per_file = defaultdict(lambda: {"reads": 0, "out_bytes": 0, "max_out": 0})
    tot = {"sessions": 0, "calls": 0, "out_bytes": 0, "input_tokens": 0,
           "output_tokens": 0, "skipped_files": []}
    candidates = sorted(((session_ts(path, date_source), path)
                         for path in expand_sessions(sessions)), reverse=True)
    eligible = [(ts, path) for ts, path in candidates if since <= ts <= until]
    selected = eligible[:max_files]
    coverage = dict.fromkeys(("tail_cut_sessions", "invalid_records",
                              "calls_without_unique_output", "unpaired_outputs",
                              "sessions_with_token_snapshot"), 0)
    coverage.update(eligible_sessions=len(eligible), selected_sessions=len(selected))
    for _, path in selected:
        calls, outs, last_tok = [], defaultdict(list), None
        try:
            with open_shared(path) as fh:
                for line in rollout_lines(fh, tail_bytes, coverage):
                    if not line.strip():
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        coverage["invalid_records"] += 1
                        continue
                    p = r.get("payload", r) if isinstance(r, dict) else None
                    if not isinstance(p, dict):
                        coverage["invalid_records"] += 1
                        continue
                    t = p.get("type")
                    if r.get("type") == "event_msg" and t == "token_count":
                        info = p.get("info")
                        if isinstance(info, dict):
                            usage = info.get("total_token_usage")
                            if isinstance(usage, dict) and all(
                                type(usage.get(key)) is int and usage[key] >= 0
                                for key in ("input_tokens", "output_tokens")
                            ):
                                last_tok = usage
                    elif t in ("custom_tool_call", "function_call"):
                        inp = p.get("input") or p.get("arguments") or ""
                        cid = p.get("call_id") or p.get("id")
                        calls.append((cid if isinstance(cid, str) else None,
                                      str(p.get("name") or ""), str(inp)))
                    elif t in ("custom_tool_call_output", "function_call_output"):
                        cid = p.get("call_id")
                        outs[cid if isinstance(cid, str) and cid else None].append(
                            len(str(p.get("output", "")).encode("utf-8", errors="replace")))
        except OSError as e:
            tot["skipped_files"].append({"error": type(e).__name__})
            continue
        tot["sessions"] += 1
        tot["calls"] += len(calls)
        if last_tok:
            coverage["sessions_with_token_snapshot"] += 1
            tot["input_tokens"] += last_tok["input_tokens"]
            tot["output_tokens"] += last_tok["output_tokens"]
        call_ids = Counter(cid for cid, _, _ in calls if cid)
        paired = {cid for cid, sizes in outs.items()
                  if call_ids[cid] == 1 and len(sizes) == 1}
        coverage["calls_without_unique_output"] += len(calls) - len(paired)
        coverage["unpaired_outputs"] += sum(len(sizes) for cid, sizes in outs.items()
                                            if cid not in paired)
        for cid, name, inp in calls:
            ob = outs[cid][0] if cid in paired else 0
            tot["out_bytes"] += ob
            if mode == "occurrences":
                found = occurrences_in(inp)
            elif mode == "shell-read":
                found = shell_read_files_in(name, inp)
            else:
                found = files_in(inp)
            for f, count in Counter(found).items():
                s = per_file[f]
                s["reads"] += count
                s["out_bytes"] += ob
                s["max_out"] = max(s["max_out"], ob)
    summary = {
        "agents_md_reads": sum(s["reads"] for f, s in per_file.items()
                               if f.endswith("AGENTS.md")),
        "skill_md_reads": sum(s["reads"] for f, s in per_file.items()
                              if f.endswith("/SKILL.md") or f in ("SKILL.md", "abs:SKILL.md")),
        "skill_md_reads_repo": sum(s["reads"] for f, s in per_file.items()
                                   if (f.endswith("/SKILL.md") or f == "SKILL.md")
                                   and not f.startswith("abs:")),
        "agents_md_out_bytes": sum(s["out_bytes"] for f, s in per_file.items()
                                   if f.endswith("AGENTS.md")),
        "skill_md_out_bytes": sum(s["out_bytes"] for f, s in per_file.items()
                                  if f.endswith("/SKILL.md") or f in ("SKILL.md", "abs:SKILL.md")),
    }
    return {"mode": mode, "date_source": date_source,
            "window": {"since_utc": window_time(since), "until_utc": window_time(until_ts),
                       "max_files": max_files, "tail_bytes_per_file": tail_bytes},
            "units": {"reads": "document path mention proxy",
                      "out_bytes": "paired tool-output UTF-8 byte proxy; shared across mentioned paths",
                      "totals.calls": "all observed tool calls, including calls with no matched paths",
                      "totals.out_bytes": "UTF-8 bytes of uniquely paired outputs across all observed tool calls",
                      "tokens": "sum of latest cumulative snapshots observed per session file"},
            "coverage": coverage, "totals": tot, "summary": summary,
            "files": dict(sorted(per_file.items(), key=lambda kv: -kv[1]["reads"]))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", nargs="+", default=None,
                    help="session dir(s), .jsonl file(s), or glob(s)")
    ap.add_argument("--mode", choices=["calls", "occurrences", "shell-read"],
                    default="calls",
                    help="calls=one mention per label per call; occurrences=each match; "
                         "shell-read=mentions in recognized shell read/search syntax")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--date-source", choices=["name", "mtime"], default="name",
                    help="name=window by rollout filename date (default); "
                         "mtime=by file mtime (resumed sessions keep old names)")
    ap.add_argument("--since", default=None, help="ISO local start, e.g. 2026-10-14T17:00")
    ap.add_argument("--until", default=None, help="ISO local end")
    ap.add_argument("--max-files", type=int, help="limit to newest matching rollout files")
    ap.add_argument("--tail-kib", type=int, help="per-file tail limit, for use with --max-files")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()
    if args.max_files is not None and not 1 <= args.max_files <= 100:
        ap.error("--max-files must be 1–100")
    if args.tail_kib is not None and (
        not 1 <= args.tail_kib <= 4096 or not args.max_files
        or args.max_files * (args.tail_kib * 1024 + 1) > 64 * 1024 * 1024
    ):
        ap.error("--tail-kib requires --max-files, 1–4096 KiB per file and at most 64 MiB total")
    res = scan(args.sessions or [os.path.expanduser("~/.codex/sessions")],
               args.days,
               parse_ts(args.since) if args.since else None,
               parse_ts(args.until) if args.until else None,
               mode=args.mode, date_source=args.date_source, max_files=args.max_files,
               tail_bytes=args.tail_kib * 1024 if args.tail_kib else None)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(json.dumps(res["window"]))
        print(json.dumps(res["coverage"]))
        print(f"{args.mode}: per-file counts are document path mentions")
        print(json.dumps(res["units"], ensure_ascii=False))
        print(json.dumps(res["totals"], ensure_ascii=False))
        print(json.dumps(res["summary"], ensure_ascii=False))
        for name, s in list(res["files"].items())[: args.top]:
            print(f"{s['reads']:>4} mentions  {s['out_bytes']:>8} B  max={s['max_out']:>6}  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
