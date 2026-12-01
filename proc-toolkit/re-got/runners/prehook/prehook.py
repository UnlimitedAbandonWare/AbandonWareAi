"""Stateless, stdlib-only forced preamble; never launch a runner here."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys


MARKER = "## re-got prehook"
END_MARKER = "## end re-got prehook"
DISPATCH_PREAMBLE = (
    Path(__file__).resolve().parents[4]
    / "var/codex-opt-20261024/dispatch-preamble/PREAMBLE.txt"
)
_SECRET_LINE = re.compile(
    r"\bsk-[A-Za-z0-9_-]+|\bAKIA[A-Za-z0-9]+|"
    r"\bBearer[ \t]+\S+|\bpassword[ \t]*=[ \t]*\S+",
    re.IGNORECASE,
)
_LINE_END = re.compile(r"(\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029])\Z")
_BLOCK_END = re.compile(r"(?m)^" + re.escape(END_MARKER) + r"(?:\r?\n|$)")
_RUNNER_LINES = {
    "codex": "Runner: codex; model=gpt-6.1-sol; effort=ultra; headless codex exec only.",
    "devin": (
        "Runner: devin; model=swe-2-max; accept-edits; use --prompt-file, no -p; "
        "cap=20 live devin roots; cap_full exits 2 without killing anything."
    ),
}
_COMMON_LINES = (
    "Stateless: spec.json in -> result.json + result.md and exit code out; no chat or confirmation prompts.",
    "No secrets: never read .env/.env.shared/.secrets/auth.json; never emit credentials or raw sensitive text.",
    "Safety: never kill, suspend, or reprioritize processes; never install dependencies.",
    "401/403/429: classify permission; do not retry.",
    "[AWX][api-spend] Subscription-first; dry-run by default; no paid API calls.",
    "Result: <out_dir>/result.json keys: id, runner, status, exit_code, model, effort, cmd, elapsed_ms, error_class, last_message_path.",
    "Result status: ok|fail|timeout|dry_run|cap_full|blocked; cmd must contain no secrets.",
    "Result error_class: null|crash|zombie|timeout|permission|schema; last_message_path: string|null.",
    "Result: <out_dir>/result.md <=30 lines.",
    "Exit: 0=ok/dry_run; 2=child failed/blocked/cap_full; 3=timeout; 1=internal.",
)


def _checked_path(path: Path) -> Path:
    """Reject sensitive names, including names reached through a symlink."""
    path = Path(path)
    for candidate in (path, path.resolve()):
        for part in candidate.parts:
            name = part.casefold()
            if name.startswith(".env") or name in {".secrets", "auth.json"}:
                raise PermissionError("sensitive path rejected")
    return path


def _read_text(path: Path) -> str:
    with _checked_path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        return stream.read()


def _redact(text: str) -> tuple[str, int]:
    lines, count = [], 0
    for line in text.splitlines(keepends=True):
        if _SECRET_LINE.search(line):
            ending = _LINE_END.search(line)
            lines.append("[REDACTED]" + (ending.group(0) if ending else ""))
            count += 1
        else:
            lines.append(line)
    return "".join(lines), count


def _without_managed_block(text: str) -> str:
    """Replace our complete leading blocks; a bare marker cannot bypass injection."""
    while text.startswith((MARKER + "\n", MARKER + "\r\n")):
        closing = _BLOCK_END.search(text)
        if closing is None:
            break
        text = text[closing.end():]
        # Remove only our separator, preserving any original leading whitespace.
        if text.startswith("\r\n"):
            text = text[2:]
        elif text.startswith("\n"):
            text = text[1:]
    return text


def apply(text: str, runner: str) -> str:
    """Return a sanitized, idempotent brief and report only a redacted line count."""
    if runner not in _RUNNER_LINES:
        raise ValueError("runner must be codex or devin")
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    body, brief_count = _redact(text)
    body = _without_managed_block(body)
    try:
        dispatch = _read_text(DISPATCH_PREAMBLE)
    except FileNotFoundError:
        dispatch = "Dispatch preamble unavailable; built-in safeguards apply."
    dispatch, dispatch_count = _redact(dispatch)
    parts = (
        MARKER,
        "Dispatch preamble (reused read-only when present):",
        dispatch.rstrip("\r\n"),
        "Forced runner contract:",
        _RUNNER_LINES[runner],
        *_COMMON_LINES,
        END_MARKER,
    )
    result = "\n".join(parts) + "\n\n" + body
    sys.stderr.write(f"re-got prehook: redacted_lines={brief_count + dispatch_count}\n")
    return result


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse's default error includes attacker-controlled argument values.
        self.print_usage(sys.stderr)
        self.exit(2, "re-got prehook: invalid arguments\n")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="prehook.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--in", dest="input_path", required=True, type=Path)
    parser.add_argument("--out", dest="output_path", required=True, type=Path)
    parser.add_argument("--runner", required=True, choices=("codex", "devin"))
    args = parser.parse_args(argv)
    try:
        source = _checked_path(args.input_path)
        target = _checked_path(args.output_path)
        final = apply(_read_text(source), args.runner)
        with target.open("w", encoding="utf-8", newline="") as stream:
            stream.write(final)
    except Exception as error:
        # Error messages/paths may embed credentials; publish the class only.
        sys.stderr.write(f"re-got prehook: error={type(error).__name__}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
