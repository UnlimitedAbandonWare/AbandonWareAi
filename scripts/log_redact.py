#!/usr/bin/env python3
"""WP5 log redaction: strip secrets before AWX build_error_mine / glm_worker.

Masks, in order: Authorization/Cookie header values, Bearer/JWT/sk- style
tokens, `key=value` secrets (password/token/secret/apikey), JDBC URL
credentials, URL embedded userinfo, Windows user-home path segments. Keeps
the Gradle failure spine: `FAILURE:`/`What went wrong`/`error:`/`> Task`
/exception lines plus a bounded stack tail, so AWX classification still works.

Usage:
  python -B scripts/log_redact.py --in <raw.log> --out <sanitized.log>
  python -B scripts/log_redact.py --safe-summary --stage provider --status 401 --error-class auth_error --next-check check_reauth_message
  # or as the --sanitized-log-out hook inside gradle_truth_gate.ps1

NOTE: only feed the OUTPUT to downstream miners; if the primary AWX MCP lane
is healthy, do not route through recovery AWX. Originals stay on disk --
this never deletes the raw log.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from http import HTTPStatus
from pathlib import Path

SCHEMA = "awx.log-redact.v1"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

SUMMARY_STAGES = frozenset({
    "arguments", "preflight", "lease", "backup", "build", "test", "runtime",
    "browser", "provider", "verify", "handoff", "worker", "read_log",
    "redact_log", "write_log", "write_report",
})
SUMMARY_STATUSES = frozenset({"pass", "fail", "blocked", "not_run"})
HTTP_STATUS_NUMBERS = {str(item.value): item.value for item in HTTPStatus}
SUMMARY_ERROR_CLASSES = frozenset({
    "none", "auth_error", "access_denied", "rate_limited", "compile_error",
    "build_failure", "test_failure", "timeout", "io_error", "invalid_arguments",
    "runtime_error",
})
SUMMARY_NEXT_CHECKS = frozenset({
    "none", "check_arguments", "check_preflight", "check_input", "check_output",
    "check_report", "inspect_compile_error", "rerun_focused_test", "check_runtime",
    "check_reauth_message", "inspect_source", "review_evidence",
})
SOURCE_EXTENSIONS = {
    "scripts/": {".py", ".ps1", ".cmd", ".bat"},
    "tools/": {".py", ".ps1", ".js", ".cjs", ".mjs", ".ts"},
    "main/java/": {".java"},
    "main/resources/": {".js", ".css", ".html", ".ts"},
    "src/test/java/": {".java"},
}
RELATIVE_SOURCE = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)+[A-Za-z0-9_][A-Za-z0-9_.-]*")
LINE_NUMBER = re.compile(r"[1-9][0-9]{0,8}")

REDACTIONS = [
    ("header_secret", re.compile(
        r"(?im)^\s*(authorization|proxy-authorization|cookie|set-cookie|"
        r"x-api-key|x-auth-token|x-xsrf-token|x-csrf-token)"
        r"(\s*[:=]\s*)\S.*$")),
    ("bearer", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/\-]{8,}={0,3}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}")),
    ("api_key_token", re.compile(
        r"(?<![A-Za-z0-9_])(sk|pk|rt|pat|ghp|gho|ghu|ghs|ghr|xox[baprs])"
        r"[-_][A-Za-z0-9_-]{12,}")),
    ("kv_secret", re.compile(
        r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|apikey|"
        r"client[_-]?secret|access[_-]?token|refresh[_-]?token|"
        r"private[_-]?key|code_verifier|_csrf|xsrf)"
        r"([\"'\s]*[=:][\"'\s]*)(\S+)")),
    ("url_cred", re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")),
    ("jdbc_cred", re.compile(
        r"(?i)(jdbc:[a-z0-9]+:[^\s;\"']*(?:;[^\s;\"']*)*?)"
        r"(;?(?:user|username|password|uid|pwd)=)([^;\"'\s]+)")),
    ("env_key_value", re.compile(
        r"(?im)^\s*([A-Z][A-Z0-9_]{2,}(?:KEY|TOKEN|SECRET|PASSWORD|PASS|PWD))"
        r"(\s*[=:]\s*)\S.*$")),
]

HOME_PATTERN = re.compile(
    r'(?i)\b([A-Z]:[\\/]Users[\\/])([^\\/:*?"<>|\x00-\x1f]+)([\\/])')


def redact_text(text: str) -> tuple[str, dict]:
    counts: dict[str, int] = {}
    out = text
    for name, pat in REDACTIONS:
        def repl(m, _name=name):
            counts[_name] = counts.get(_name, 0) + 1
            if _name in ("header_secret", "kv_secret", "env_key_value"):
                return m.group(1) + m.group(2) + "***REDACTED***"
            if _name == "url_cred":
                return m.group(1) + "***:***@"
            if _name == "jdbc_cred":
                return m.group(1) + m.group(2) + "***REDACTED***"
            return "***REDACTED***"
        out = pat.sub(repl, out)
    out, n = HOME_PATTERN.subn(lambda m: m.group(1) + "***USER***" + m.group(3), out)
    if n:
        counts["user_home"] = n
    return out, counts


def keep_gradle_spine(text: str, context: int = 2, max_stack: int = 40) -> str:
    """Keep failure-relevant lines; elide the rest with markers."""
    keep_re = re.compile(
        r"(FAILURE:|What went wrong|BUILD FAILED|BUILD SUCCESSFUL|error:|"
        r"Execution failed for task|Could not compile|>\s*Task|"
        r"Exception|Caused by:|^\s+at\s+[\w.$]+\(|tests completed|FAILED\b|"
        r"NO-SOURCE|UP-TO-DATE|Deprecated Gradle|VERDICT:|GRADLE_TRUTH)",
        re.I)
    lines = text.splitlines()
    keep: set[int] = set()
    stack_seen = 0
    for i, line in enumerate(lines):
        if keep_re.search(line):
            for j in range(max(0, i - context), min(len(lines), i + context + 1)):
                keep.add(j)
            if re.match(r"^\s+at\s+[\w.$]+\(", line):
                stack_seen += 1
                if stack_seen > max_stack:
                    keep.discard(i)
    out = [lines[i] if i in keep else None for i in range(len(lines))]
    compact, gap = [], False
    for line in out:
        if line is None:
            if not gap:
                compact.append("... [elided non-error lines] ...")
            gap = True
        else:
            compact.append(line)
            gap = False
    return "\n".join(compact)


def _allowed(value: object, choices: frozenset[str], default: str = "unknown") -> str:
    return value if type(value) is str and value in choices else default


def _safe_status(value: object) -> str | int:
    if type(value) is int and value in HTTP_STATUS_NUMBERS.values():
        return value
    if type(value) is str and value in HTTP_STATUS_NUMBERS:
        return HTTP_STATUS_NUMBERS[value]
    return _allowed(value, SUMMARY_STATUSES)


def _has_source_line(path: Path, line: int) -> bool:
    remaining = 1024 * 1024
    with path.open("rb") as source:
        for _ in range(line):
            current = source.readline(remaining)
            if not current:
                return False
            remaining -= len(current)
    return True


def _source_location(path: object, line: object) -> dict[str, str | int] | None:
    if type(line) is str and LINE_NUMBER.fullmatch(line):
        line = int(line)
    if type(line) is not int or not 1 <= line <= 999_999_999:
        return None
    if type(path) is not str or len(path) > 320:
        return None
    relative = path.replace("\\", "/")
    if not RELATIVE_SOURCE.fullmatch(relative):
        return None
    candidate = PROJECT_ROOT / relative
    if not any(relative.startswith(root) and candidate.suffix in exts
               for root, exts in SOURCE_EXTENSIONS.items()):
        return None
    try:
        actual = candidate.resolve(strict=True)
        if (actual.relative_to(PROJECT_ROOT).as_posix() == relative and actual.is_file()
                and _has_source_line(actual, line)):
            return {"path": relative, "line": line}
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def safe_summary(
    *, stage: object, status: object, error_class: object = None,
    next_check: object = None, source_path: object = None, line: object = None,
) -> dict[str, object]:
    """Build a handoff record from independent metadata fields.

    Pass the observed codes directly, even when the associated log is nested,
    incomplete, or unavailable. This function never needs the log or exception text.
    """
    summary: dict[str, object] = {
        "stage": _allowed(stage, SUMMARY_STAGES),
        "status": _safe_status(status),
        "errorClass": _allowed(error_class, SUMMARY_ERROR_CLASSES),
        "nextCheck": _allowed(next_check, SUMMARY_NEXT_CHECKS, "review_evidence"),
    }
    source = _source_location(source_path, line)
    if source is not None:
        summary["source"] = source
    return summary


def _diagnostic(stage: str, error_class: str, next_check: str) -> None:
    print(json.dumps(safe_summary(stage=stage, status="fail", error_class=error_class,
                                  next_check=next_check)), file=sys.stderr)


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        _diagnostic("arguments", "invalid_arguments", "check_arguments")
        self.exit(2)


def _redact_log(args: argparse.Namespace) -> int:
    stage, next_check = "read_log", "check_input"
    try:
        raw = Path(args.src).read_text(encoding="utf-8", errors="replace")
        stage = "redact_log"
        redacted, counts = redact_text(raw)
        if args.spine_only:
            redacted = keep_gradle_spine(redacted)
        stage, next_check = "write_log", "check_output"
        Path(args.dst).parent.mkdir(parents=True, exist_ok=True)
        Path(args.dst).write_text(redacted, encoding="utf-8")
        if args.report is not None:
            stage, next_check = "write_report", "check_report"
            report = {"schemaVersion": SCHEMA, "bytesIn": len(raw), "bytesOut": len(redacted),
                      "redactions": counts, "spineOnly": args.spine_only}
            Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        _diagnostic(stage, "io_error", next_check)
        return 1
    except Exception:
        _diagnostic(stage, "runtime_error", next_check)
        return 1

    print(f"LOG_REDACT: redactions={sum(counts.values())} "
          f"({json.dumps(counts)}) spineOnly={args.spine_only}")
    return 0


def main(argv=None) -> int:
    ap = _SafeArgumentParser(prog="log_redact", allow_abbrev=False)
    ap.add_argument("--in", dest="src")
    ap.add_argument("--out", dest="dst")
    ap.add_argument("--spine-only", action="store_true",
                    help="also elide non-error lines")
    ap.add_argument("--report", help="write counts JSON")
    summary = ap.add_argument_group("structured summary")
    summary.add_argument("--safe-summary", action="store_true", help="emit one allowlisted JSON record")
    summary.add_argument("--stage", help="observed stage identifier")
    summary.add_argument("--status", help="observed outcome identifier or HTTP status code")
    summary.add_argument("--error-class", help="observed error class identifier")
    summary.add_argument("--next-check", help="next check identifier")
    summary.add_argument("--source", dest="source_path", help="project-relative source path")
    summary.add_argument("--line", help="source line number")
    args = ap.parse_args(argv)
    fields = {name: getattr(args, name) for name in
              ("stage", "status", "error_class", "next_check", "source_path", "line")}
    if args.safe_summary:
        if (args.stage is None or args.status is None or args.spine_only
                or any(value is not None for value in (args.src, args.dst, args.report))):
            ap.error("invalid summary arguments")
        print(json.dumps(safe_summary(**fields)))
        return 0
    if args.src is None or args.dst is None or any(value is not None for value in fields.values()):
        ap.error("invalid redaction arguments")
    return _redact_log(args)


if __name__ == "__main__":
    raise SystemExit(main())
