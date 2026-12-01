"""Summarize Codex run receipts without changing their source files.

Usage: python -B scripts/codex_run_outcomes.py --limit 30 --json
JSON includes provenance and missing evidence; default output is a Markdown table.
Exit codes: 0 for analysis (including damaged runs), 2 for CLI/input errors.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import stat
from typing import Any, TextIO


DEFAULT_ROOT = Path(__file__).resolve().parents[1] / "var/grokbot-codex-runs"
START_KEYS = ("startedAt", "started_at", "startTime", "start_time")
END_KEYS = ("finishedAt", "finished_at", "endedAt", "ended_at",
            "completedAt", "completed_at", "endTime", "end_time")
EVENT_TIME_KEYS = ("timestamp", "time", "ts", "created_at", "createdAt")
SANDBOXES = {"read-only", "workspace-write", "danger-full-access"}
RESULT_PATTERN = re.compile(r"^(?:\*\*)?RESULT:\s*(PASS|PARTIAL|BLOCKED|FAIL)\b")
LOOP_PATTERN = re.compile(r"^(?:\*\*)?LOOP_STATE:\s*(DONE|CONTINUE|BLOCKED)\b")


def _timestamp(value: Any) -> datetime | None:
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # Unix milliseconds are distinguishable from contemporary seconds.
            return datetime.fromtimestamp(value / 1000 if abs(value) > 1e11 else value,
                                          tz=timezone.utc)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat() if value else None


def _plain_path(path: Path, directory: bool = False) -> bool:
    try:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            return False
        return stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    except OSError:
        return False


def _open_text(path: Path) -> TextIO:
    if not _plain_path(path):
        raise OSError("missing, unreadable, or linked input")
    stream = path.open("rb")
    try:
        prefix = stream.read(4)
        stream.seek(0)
        if prefix.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
            encoding = "utf-32"
        elif prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
            encoding = "utf-16"
        else:
            encoding = "utf-8-sig"
        return io.TextIOWrapper(stream, encoding=encoding, errors="replace")
    except (OSError, ValueError):
        stream.close()
        raise


def _load_json(path: Path, issues: list[str]) -> Any:
    try:
        with _open_text(path) as stream:
            return json.load(stream)
    except OSError:
        issues.append(f"{path.name}:missing_or_unreadable")
    except (ValueError, RecursionError):
        issues.append(f"{path.name}:invalid_json")
    return None


def _meta_time(meta: dict[str, Any], keys: tuple[str, ...]) -> tuple[datetime | None, str | None]:
    for key in keys:
        value = _timestamp(meta.get(key))
        if value is not None:
            return value, f"meta.json:{key}"
    return None, None


def _event_times(path: Path, issues: list[str]) -> tuple[datetime | None, datetime | None]:
    first = last = None
    invalid = 0
    try:
        with _open_text(path) as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    invalid += 1
                    continue
                if not isinstance(event, dict):
                    invalid += 1
                    continue
                for key in EVENT_TIME_KEYS:
                    value = _timestamp(event.get(key))
                    if value is not None:
                        if first is None:
                            first = value
                        last = value
                        break
    except OSError:
        issues.append("events.jsonl:missing_or_unreadable")
    if invalid:
        issues.append(f"events.jsonl:invalid_records={invalid}")
    return first, last


def _message_outcome(path: Path, issues: list[str]) -> tuple[str | None, str | None]:
    result = loop_state = None
    first_content = True
    try:
        with _open_text(path) as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                if first_content:
                    match = RESULT_PATTERN.match(line)
                    result = match.group(1) if match else None
                    first_content = False
                match = LOOP_PATTERN.match(line)
                if match:
                    loop_state = match.group(1)
    except OSError:
        issues.append("last_message.md:missing_or_unreadable")
    return result, loop_state


def _sandbox(args: Any, meta: dict[str, Any]) -> tuple[str | None, str | None]:
    if isinstance(args, dict):
        declared = args.get("sandbox")
        if isinstance(declared, str) and declared in SANDBOXES:
            return declared, "codex_args.json:sandbox"
        args = args.get("args")
    if isinstance(args, list):
        sandbox = None
        for index, arg in enumerate(args):
            if not isinstance(arg, str):
                continue
            if arg in ("-s", "--sandbox") and index + 1 < len(args):
                candidate = args[index + 1]
            elif arg.startswith(("--sandbox=", "-s=")):
                candidate = arg.split("=", 1)[1]
            else:
                continue
            if isinstance(candidate, str) and candidate in SANDBOXES:
                sandbox = candidate
        if sandbox:
            return sandbox, "codex_args.json:args"
    declared = meta.get("sandbox")
    if isinstance(declared, str) and declared in SANDBOXES:
        return declared, "meta.json:sandbox"
    # Omitted flags inherit external configuration, which receipts cannot prove.
    return None, None


def _exit_code(path: Path, issues: list[str]) -> int | None:
    try:
        with _open_text(path) as stream:
            return int(stream.read(128).strip())
    except OSError:
        issues.append("exit_code.txt:missing_or_unreadable")
    except ValueError:
        issues.append("exit_code.txt:invalid_integer")
    return None


def analyze_run(run_dir: Path) -> dict[str, Any]:
    """Read one run; preserve unknowns and timestamp sources instead of inferring success."""
    issues: list[str] = []
    meta = _load_json(run_dir / "meta.json", issues)
    if not isinstance(meta, dict):
        if meta is not None:
            issues.append("meta.json:expected_object")
        meta = {}
    args = _load_json(run_dir / "codex_args.json", issues)
    first_event, last_event = _event_times(run_dir / "events.jsonl", issues)
    started, start_source = _meta_time(meta, START_KEYS)
    ended, end_source = _meta_time(meta, END_KEYS)
    exit_code = _exit_code(run_dir / "exit_code.txt", issues)
    if started is None and first_event is not None:
        started, start_source = first_event, "events.jsonl:first_timestamp"
    if ended is None and last_event is not None:
        ended, end_source = last_event, "events.jsonl:last_timestamp"
    if ended is None and exit_code is not None:
        try:
            ended = datetime.fromtimestamp((run_dir / "exit_code.txt").stat().st_mtime,
                                          tz=timezone.utc)
            end_source = "exit_code.txt:mtime"
        except OSError:
            issues.append("exit_code.txt:mtime_unavailable")
    duration = None
    if started is not None and ended is not None:
        seconds = (ended - started).total_seconds()
        if seconds >= 0:
            duration = round(seconds / 60, 6)
        else:
            issues.append("timestamps:negative_duration")
    result, loop_state = _message_outcome(run_dir / "last_message.md", issues)
    sandbox, sandbox_source = _sandbox(args, meta)
    return {"run": run_dir.name, "started_at": _iso(started), "ended_at": _iso(ended),
            "duration_minutes": duration, "start_source": start_source,
            "end_source": end_source, "exit_code": exit_code, "result": result,
            "sandbox": sandbox, "sandbox_source": sandbox_source,
            "loop_state": loop_state, "first_event_at": _iso(first_event),
            "last_event_at": _iso(last_event), "issues": issues}


def collect_runs(root: Path, limit: int = 30) -> list[dict[str, Any]]:
    """Analyze the latest modified run directories, excluding operational/linked folders."""
    candidates = []
    for path in root.iterdir():
        if path.name.startswith(".") or not _plain_path(path, directory=True):
            continue
        try:
            candidates.append((path.stat().st_mtime_ns, path.name, path))
        except OSError:
            continue
    candidates.sort(reverse=True)
    return [analyze_run(path) for _, _, path in candidates[:limit]]


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Use all selected runs for ratios, and only known nonnegative durations for timing."""
    durations = [run["duration_minutes"] for run in runs if run["duration_minutes"] is not None]
    count = len(runs)
    read_only = sum(run["sandbox"] == "read-only" for run in runs)
    partial = sum(run["result"] == "PARTIAL" for run in runs)
    return {"run_count": count, "duration_count": len(durations),
            "average_minutes": round(sum(durations) / len(durations), 6) if durations else None,
            "max_minutes": max(durations) if durations else None,
            "read_only_count": read_only,
            "read_only_percent": round(100 * read_only / count, 6) if count else None,
            "partial_count": partial,
            "partial_percent": round(100 * partial / count, 6) if count else None,
            "missing_exit_code_count": sum(run["exit_code"] is None for run in runs),
            "unknown_result_count": sum(run["result"] is None for run in runs),
            "unknown_sandbox_count": sum(run["sandbox"] is None for run in runs),
            "end_source_counts": dict(Counter(run["end_source"] or "unknown" for run in runs))}


def render_markdown(report: dict[str, Any]) -> str:
    """Render only allowlisted outcomes and aggregate numbers, without message bodies."""
    lines = ["# Codex run outcomes", "",
             "Selection: directory modification time descending; hidden/linked folders excluded.",
             "Times are UTC; timezone-free timestamps are interpreted as UTC.",
             "Event end times mean last recorded activity; exit receipt mtimes are estimates.",
             "Missing evidence stays unknown. Exit 0 alone does not mean RESULT PASS.", "",
             "| Run | Start (UTC) | End / last activity (UTC) | Minutes | Exit | RESULT | Sandbox | LOOP_STATE | End source |",
             "|---|---|---|---:|---:|---|---|---|---|"]
    keys = ("run", "started_at", "ended_at", "duration_minutes", "exit_code", "result",
            "sandbox", "loop_state", "end_source")
    for run in report["runs"]:
        cells = [str(run[key]) if run[key] is not None else "unknown" for key in keys]
        lines.append("| " + " | ".join(cell.replace("|", "\\|").replace("\n", " ").replace("\r", " ")
                                         for cell in cells) + " |")
    lines.extend(["", "## Summary", "",
                  "Ratios use every selected run; timing excludes unknown/negative durations.", ""])
    lines.extend(f"- {key}: {json.dumps(value, ensure_ascii=True)}"
                 for key, value in report["summary"].items())
    return "\n".join(lines) + "\n"


def _positive_limit(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("limit must be at least 1")
    return number


def main(argv: list[str] | None = None) -> int:
    """Analyze receipts; write only an explicitly requested Markdown output outside root."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="directory containing run folders")
    parser.add_argument("--limit", type=_positive_limit, default=30, help="latest N runs (default: 30)")
    parser.add_argument("--json", action="store_true", help="print structured JSON instead of Markdown")
    parser.add_argument("--md", type=Path, metavar="OUT", help="also write a Markdown report outside root")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        parser.error("root must be an existing directory")
    output = args.md.resolve() if args.md else None
    if output and output.is_relative_to(root):
        parser.error("Markdown output must be outside the read-only run root")
    try:
        runs = collect_runs(root, args.limit)
        report = {"schemaVersion": 1, "root": str(root), "limit": args.limit,
                  "selection": "directory_mtime_descending", "runs": runs, "summary": summarize(runs)}
        markdown = render_markdown(report)
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(markdown, encoding="utf-8")
    except OSError:
        parser.error("cannot list root or write requested Markdown output")
    print(json.dumps(report, ensure_ascii=True, indent=2) if args.json else markdown, end="\n" if args.json else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
