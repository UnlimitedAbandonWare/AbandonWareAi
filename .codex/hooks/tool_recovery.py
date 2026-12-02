"""Restore the verification workflow after Codex compact; hint on tool friction.

Stdin carries the hook JSON payload. SessionStart (or a manual run with empty
stdin) prints the static recovery context — the legacy contract. PostToolUse
payloads get one <=3-line additionalContext hint when the failed shell command
matches a known demo-1 friction signature; anything else prints nothing so the
hook stays non-blocking (exit 0).
"""

import json
import re
import sys

SESSION_CONTEXT = (
    "Restore the pending acceptance check. Recover the command with "
    "python -B scripts/dot_tool_pick.py --recipe <id> or inspect the exact tool contract. "
    "Choose an authorized read-only alternative when the primary tool cannot start, "
    "then verify the original requirement. For an active run, inspect its receipt first."
)

PERMISSION_RE = re.compile(
    r"os error 5|access is denied|permission[ -]?denied|unauthorizedaccess", re.I)
MISSING_RE = re.compile(
    r"no such file|cannot find|os error 2|the system cannot find|does not exist", re.I)
TRUNCATION_RE = re.compile(
    r"truncated output|original token count|truncated, original length"
    r"|tokens truncated|chars truncated|output was truncated", re.I)
RG_CMD_RE = re.compile(r"(?:^|\s|/|\\)rg(?:\.exe)?(?:\s|$)", re.I)
RG_ERR_RE = re.compile(r"^rg:", re.I | re.M)
ENCODING_RE = re.compile(
    r"'(?:cp949|cp1252|euc[-_]?kr|mbcs|charmap|ascii)' codec can't"
    r"|unicode(?:decode|encode)error", re.I)
PS_PARSE_RE = re.compile(
    r"parsererror|parseexception|unexpected token|missing expression"
    r"|missing closing|splatting operator|at line:\d+ char:\d+", re.I)
PS_CMD_RE = re.compile(
    r"powershell|pwsh|\$_|foreach-object|get-childitem|select-object"
    r"|-command\b|-encodedcommand\b", re.I)

RG_EXCLUDE_GLOBS = (
    "--glob '!data/**' --glob '!.awx-backups/**' "
    "--glob '!__patch_drop__/**' --glob '!build/**'")
HINT_PERMISSION = (
    "rg hit ACL-denied dirs (os error 5): re-run on repo paths with "
    + RG_EXCLUDE_GLOBS + " to skip protected/generated trees.")
HINT_GRADLE = (
    "build.gradle is absent here - this repo uses the Kotlin DSL: "
    "build.gradle.kts and settings.gradle.kts.")
HINT_MAIN = (
    "rg: main/... path missing - sources live under main/java "
    "(resources under main/resources); re-run with rg -n <pattern> main/java.")
HINT_RULECHECK = (
    "rulecheck modes are mutually exclusive - run "
    "python -B scripts/rulecheck/run.py --files <changed files> "
    "(or --worktree alone for the whole tree).")
HINT_TRUNCATION = (
    "Output was truncated - narrow instead of re-reading: "
    "Select-Object -First/-Last N, rg --max-count N or rg -l, "
    "read with offset/limit, or redirect to a log and tail.")
HINT_ENCODING = (
    "Python codec error on a non-UTF-8 locale (cp949/ascii): re-run "
    "with python -X utf8 <args> or set PYTHONUTF8=1 and "
    "PYTHONIOENCODING=utf-8 so child IO stays UTF-8.")
HINT_PS_QUOTE = (
    "PowerShell parse error: $_ and @ are eaten by the outer -Command "
    "layer - use single-quoted strings, escape with a backtick, or "
    "switch to powershell -File so variables reach the script intact.")
HINT_UNVERIFIED_PREFIX = (
    "Only if the original tool receipt confirms failure, follow this advice: ")


def _read_stdin_text() -> str:
    """Never block: a terminal stdin means a manual run, treat as empty."""
    try:
        if sys.stdin.isatty():
            return ""
        raw = sys.stdin.buffer.read()
    except (AttributeError, OSError, ValueError):
        try:
            raw = sys.stdin.read()
        except (OSError, ValueError):
            return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return raw or ""


def _command_of(event: dict) -> str:
    tool_input = event.get("tool_input") or event.get("toolInput") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except ValueError:
            return tool_input
    if not isinstance(tool_input, dict):
        return ""
    for key in ("command", "cmd", "script"):
        val = tool_input.get(key)
        if isinstance(val, str):
            return val
    return ""


def _response_of(event: dict):
    for key in ("tool_response", "toolResponse", "tool_result", "toolResult"):
        val = event.get(key)
        if val not in (None, ""):
            return val
    return None


def _output_text(response) -> str:
    if isinstance(response, str):
        return response[:8000]
    if isinstance(response, dict):
        parts = [response[key] for key in
                 ("stderr", "error", "output", "stdout", "output_for_prompt")
                 if isinstance(response.get(key), str)]
        return "\n".join(parts)[:8000]
    return ""


def _receipt_failed(response) -> bool | None:
    """True/False when the envelope states a status; None when it does not."""
    if not isinstance(response, dict):
        return None
    for key in ("exit_code", "exitCode"):
        code = response.get(key)
        if isinstance(code, (int, float)) and not isinstance(code, bool):
            return code != 0
        if isinstance(code, str) and code.lstrip("-").isdigit():
            return int(code) != 0
    if response.get("success") is False:
        return True
    if response.get("success") is True:
        return False
    return None


def _failure_hint(command: str, output: str) -> str | None:
    if "rulecheck" in command and (
            ("--worktree" in command and "--files" in command)
            or re.search(r"not allowed with argument|unrecognized arguments?|"
                         r"invalid choice", output, re.I)):
        return HINT_RULECHECK
    if ENCODING_RE.search(output):
        return HINT_ENCODING
    if PS_PARSE_RE.search(output) and PS_CMD_RE.search(command):
        return HINT_PS_QUOTE
    rg_call = bool(RG_CMD_RE.search(command)) or bool(RG_ERR_RE.search(output))
    if rg_call and PERMISSION_RE.search(output):
        return HINT_PERMISSION
    if rg_call and re.search(r"rg:\s*main[/\\\s:]", output, re.I) \
            and MISSING_RE.search(output):
        return HINT_MAIN
    if re.search(r"build\.gradle(?!\.\w)", command) \
            or re.search(r"rg:\s*\S*build\.gradle(?!\.\w)", output):
        if MISSING_RE.search(output) or "build.gradle" in command:
            return HINT_GRADLE
    return None


def post_tool_use_hint(event: dict) -> str | None:
    command = _command_of(event)
    response = _response_of(event)
    output = _output_text(response)
    if not output:
        return None
    failed = _receipt_failed(response)
    hint = _failure_hint(command, output) if failed is not False else None
    if hint and failed is None:
        return HINT_UNVERIFIED_PREFIX + hint
    if hint:
        return hint
    if TRUNCATION_RE.search(output):
        return HINT_TRUNCATION
    return None


def _emit(event_name: str, context: str) -> None:
    context = "\n".join(context.splitlines()[:3])[:480]
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": event_name, "additionalContext": context}}))


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass
    text = _read_stdin_text()
    if not text.strip():
        _emit("SessionStart", SESSION_CONTEXT)
        return 0
    try:
        event = json.loads(text)
    except ValueError:
        return 0
    if not isinstance(event, dict):
        return 0
    name = str(event.get("hook_event_name") or event.get("hookEventName")
                 or event.get("event") or "")
    if name == "PostToolUse":
        hint = post_tool_use_hint(event)
        if hint:
            _emit("PostToolUse", hint)
    elif name == "SessionStart":
        _emit("SessionStart", SESSION_CONTEXT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
