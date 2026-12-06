"""Offline context-reset planner for Devin subagent runs (CT06).

Reads one run-status JSON object from a file path argument or stdin and
prints a decision JSON object to stdout. No network.

Decisions:
  {"action": "STOP_NO_RETRY"}  reason is usage_limit or code 401/403/429
                               (never retried; beats every other signal)
  {"action": "FRESH_SPEC", "replaces": <previousRunId>,
   "compressedContext": <<=1200 chars, built only from goal + evidence +
                               verified artifacts, exact hashes, eliminated
                               failed hypotheses (do-not-repeat), remaining
                               acceptance items and a replaces=<id> line>}
                               reason is context_pollution / wrong_assumption
                               or ATIF telemetry pollution (hot_loop_detected,
                               live_stalled / idle_seconds over threshold
                               while live, total_steps bloat, tool-repeat
                               streak, identical-error loop, scope-drift
                               marker, excessive unread token burn); ATIF
                               hits add "signals"
  {"action": "KEEP"}           anything else
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

COMPRESSED_CONTEXT_LIMIT = 1200
MAX_ACCEPTANCE_ITEMS = 8
_TRUNC_MARKER = "\n[truncated]"

STOP_TOKENS = {"usage_limit", "usagelimit"}
POLLUTION_TOKENS = {"context_pollution", "contextpollution",
                    "wrong_assumption", "wrongassumption",
                    "bad_assumption", "incorrect_assumption"}
STOP_CODES = {401, 403, 429}

# ATIF telemetry pollution thresholds (aligned with devin_fleet_rebalancer defaults)
ATIF_STALL_IDLE_SECONDS = 300.0
ATIF_STEP_BLOAT_LIMIT = 95
ATIF_TOOL_REPEAT_STREAK_LIMIT = 4
ATIF_IDENTICAL_ERROR_STREAK_LIMIT = 3
ATIF_UNREAD_TOKEN_BURN_LIMIT = 20000.0

_ATIF_NESTED_KEYS = ("telemetry", "atif", "atif_telemetry", "atifTelemetry")
_HOT_LOOP_KEYS = ("hot_loop_detected", "hotLoopDetected", "hot_loop", "hotLoop", "hotloop")
_LIVE_STALLED_KEYS = ("live_stalled", "liveStalled", "live_stall")
_STALLED_KEYS = ("stalled", "is_stalled", "isStalled")
_IDLE_KEYS = ("idle_seconds", "idleSeconds", "idle_sec", "idleSec")
_STEP_KEYS = ("total_steps", "totalSteps", "step_count", "stepCount", "steps",
              "step_total", "stepTotal")
_LIVE_FLAG_KEYS = ("live", "is_live", "isLive", "is_active", "isActive", "active")
_DEAD_FLAG_KEYS = ("terminal", "is_terminal", "isTerminal", "is_done", "isDone",
                   "exited", "finished")
_STATE_KEYS = ("state", "status", "runState", "run_state", "runStatus",
               "run_status", "phase")
_LIVE_STATE_VALUES = {"pending", "queued", "dispatching", "running", "active",
                      "live", "in_progress", "in-progress", "working"}
_DEAD_STATE_VALUES = {"done", "completed", "complete", "success", "succeeded",
                      "failed", "failure", "error", "exit", "exited",
                      "exited_unverified", "stopped", "cancelled", "canceled",
                      "blocked", "needs_confirm", "timeout", "terminated"}

# Quantitative pollution fields emitted by devin_atif_telemetry.parse_atif_file
_TOOL_STREAK_KEYS = ("tool_repeat_streak", "toolRepeatStreak",
                     "repeat_streak", "repeatStreak", "max_tool_repeat_streak",
                     "maxToolRepeatStreak")
_ERR_STREAK_KEYS = ("identical_error_streak", "identicalErrorStreak",
                    "error_streak", "errorStreak", "same_error_streak")
_ERR_LOOP_KEYS = ("identical_error_loop", "identicalErrorLoop",
                  "identical_error_loop_detected", "error_loop", "errorLoop")
_DRIFT_COUNT_KEYS = ("scope_drift_count", "scopeDriftCount",
                     "out_of_scope_writes", "outOfScopeWrites")
_DRIFT_PATH_KEYS = ("scope_drift_paths", "scopeDriftPaths",
                    "out_of_scope_paths", "outOfScopePaths")
_DRIFT_FLAG_KEYS = ("scope_drift", "scopeDrift", "scope_drift_detected",
                    "scopeDriftDetected")
_BURN_KEYS = ("unread_token_burn", "unreadTokenBurn",
              "token_burn", "tokenBurn", "read_burn", "readBurn")

_REASON_KEYS = (
    "reason",
    "error",
    "stopReason",
    "exitReason",
    "failureKind",
    "errorKind",
    "kind",
    "code",
    "statusCode",
    "httpStatus",
    "exitCode",
    "exit_code",
    "status",
)
_NESTED_KEYS = ("error", "status", "result", "failure")


def _iter_reason_values(obj):
    """Yield values of reason-like fields, top level plus one nested layer."""
    if not isinstance(obj, dict):
        return
    candidates = [obj]
    for key in _NESTED_KEYS:
        nested = obj.get(key)
        if isinstance(nested, dict):
            candidates.append(nested)
    for cand in candidates:
        for key in _REASON_KEYS:
            if key in cand:
                yield cand[key]


def _classify_signals(values):
    """Collect int status codes and normalized lowercase tokens."""
    codes = set()
    tokens = set()
    for v in values:
        if isinstance(v, bool) or v is None:
            continue
        if isinstance(v, int):
            codes.add(v)
            continue
        if not isinstance(v, str):
            continue
        s = v.strip().lower()
        tokens.add(s)
        if s.isdigit():
            codes.add(int(s))
        for num in ("401", "403", "429"):
            if num in s:
                codes.add(int(num))
        for t in STOP_TOKENS | POLLUTION_TOKENS:
            if t in s:
                tokens.add(t)
    return codes, tokens


def _evidence_lines(evidence):
    if isinstance(evidence, str):
        return [evidence]
    if isinstance(evidence, list):
        return [e for e in evidence if isinstance(e, str)]
    return []


def _atif_flag(value):
    """Coerce JSON-ish values to bool for ATIF flag fields."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return False


def _atif_number(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _atif_candidates(payload):
    """Payload plus one nested telemetry/atif layer for field lookup."""
    if not isinstance(payload, dict):
        return []
    cands = [payload]
    for key in _ATIF_NESTED_KEYS:
        nested = payload.get(key)
        if isinstance(nested, dict):
            cands.append(nested)
    return cands


def _atif_first_number(cands, keys):
    for cand in cands:
        for key in keys:
            if key in cand:
                num = _atif_number(cand[key])
                if num is not None:
                    return num
    return None


def _atif_any_flag(cands, keys):
    for cand in cands:
        for key in keys:
            if key in cand and _atif_flag(cand[key]):
                return True
    return False


def _atif_max_number(cands, keys):
    best = None
    for cand in cands:
        for key in keys:
            if key in cand:
                num = _atif_number(cand[key])
                if num is not None and (best is None or num > best):
                    best = num
    return best


def _atif_first_list(cands, keys):
    for cand in cands:
        for key in keys:
            value = cand.get(key)
            if isinstance(value, list):
                return value
    return None


def _atif_is_live(cands):
    """Best-effort liveness: dead flags win, then live flags, then state strings."""
    for cand in cands:
        for key in _DEAD_FLAG_KEYS:
            if _atif_flag(cand.get(key)):
                return False
    for cand in cands:
        for key in _LIVE_FLAG_KEYS:
            value = cand.get(key)
            if isinstance(value, bool):
                return value
    for cand in cands:
        for key in _STATE_KEYS:
            value = cand.get(key)
            if isinstance(value, str):
                s = value.strip().lower()
                if s in _LIVE_STATE_VALUES:
                    return True
                if s in _DEAD_STATE_VALUES:
                    return False
    return False


def _atif_pollution_signals(payload):
    """ATIF telemetry pollution signals: hot loop, live stall, step bloat."""
    cands = _atif_candidates(payload)
    if not cands:
        return []
    signals = []
    if _atif_any_flag(cands, _HOT_LOOP_KEYS):
        signals.append("hot_loop_detected")

    live_stalled_seen = False
    live_stalled_val = False
    for cand in cands:
        for key in _LIVE_STALLED_KEYS:
            if key in cand and cand[key] is not None:
                live_stalled_seen = True
                live_stalled_val = live_stalled_val or _atif_flag(cand[key])
    if live_stalled_val:
        signals.append("live_stalled")
    elif not live_stalled_seen and _atif_is_live(cands):
        idle = _atif_first_number(cands, _IDLE_KEYS)
        if (idle is not None and idle > ATIF_STALL_IDLE_SECONDS) or _atif_any_flag(cands, _STALLED_KEYS):
            signals.append("live_stalled")

    steps = _atif_first_number(cands, _STEP_KEYS)
    if steps is not None and steps >= ATIF_STEP_BLOAT_LIMIT:
        signals.append(f"step_bloat_{int(steps)}")

    streak = _atif_max_number(cands, _TOOL_STREAK_KEYS)
    if streak is not None and streak >= ATIF_TOOL_REPEAT_STREAK_LIMIT:
        signals.append(f"tool_repeat_streak_{int(streak)}")

    err_streak = _atif_first_number(cands, _ERR_STREAK_KEYS)
    if (err_streak is not None and err_streak >= ATIF_IDENTICAL_ERROR_STREAK_LIMIT) \
            or _atif_any_flag(cands, _ERR_LOOP_KEYS):
        signals.append(f"identical_error_loop_{int(err_streak or 0)}")

    drift = _atif_first_number(cands, _DRIFT_COUNT_KEYS)
    if drift is None:
        drift_paths = _atif_first_list(cands, _DRIFT_PATH_KEYS)
        if drift_paths is not None:
            drift = float(len(drift_paths))
    if (drift is not None and drift >= 1) or _atif_any_flag(cands, _DRIFT_FLAG_KEYS):
        signals.append(f"scope_drift_{int(drift or 1)}")

    burn = _atif_first_number(cands, _BURN_KEYS)
    if burn is not None and burn >= ATIF_UNREAD_TOKEN_BURN_LIMIT:
        signals.append(f"unread_token_burn_{int(burn)}")
    return signals


_ARTIFACT_KEYS = ("verifiedArtifacts", "verified_artifacts", "artifacts",
                  "verified_artifact_hashes", "preservedPatches", "preserved_patches")
_HASH_KEYS = ("exactHashes", "exact_hashes", "hashes", "file_hashes",
              "fileHashes")
_HYP_KEYS = ("failedHypotheses", "failed_hypotheses", "eliminatedHypotheses",
             "eliminated_hypotheses", "doNotRepeat", "do_not_repeat",
             "failedApproaches", "failed_approaches")
_REMAIN_KEYS = ("remainingAcceptance", "remaining_acceptance",
                "acceptanceRemaining", "acceptance_remaining", "remaining")


_HEX_HASH_RE = re.compile(r"^[a-fA-F0-9]{12,64}$")


def _valid_hex_hash(value) -> str:
    s = str(value or "").strip()
    if s.lower().startswith("sha256:"):
        s = s[7:].strip()
    return s.lower() if _HEX_HASH_RE.fullmatch(s) else ""


def _sha256_from_line(text):
    parts = text.split("sha256=", 1)[-1].split(None, 1)
    return _valid_hex_hash(parts[0]) if parts else ""


def _artifact_line(item):
    """'path sha256=hex' only when verified and hash (if any) is valid hex."""
    if isinstance(item, str):
        s = item.strip()
        if "sha256=" in s and not _sha256_from_line(s):
            return ""
        return s
    if isinstance(item, dict):
        if item.get("verified") is False or str(item.get("status") or "").strip().lower() in (
            "unverified", "false", "failed", "pending", "unknown"
        ):
            return ""
        path = item.get("path") or item.get("file") or item.get("name") or ""
        raw_digest = item.get("sha256") or item.get("hash") or item.get("sha") \
            or item.get("digest") or ""
        if str(raw_digest).strip():
            valid_hex = _valid_hex_hash(raw_digest)
            if not valid_hex:
                return ""
            return f"{str(path).strip()} sha256={valid_hex}".strip()
        return str(path).strip()
    return ""


def _strict_hash_line(item):
    if isinstance(item, str):
        return item.strip() if "sha256=" in item and _sha256_from_line(item) else ""
    if isinstance(item, dict):
        if item.get("verified") is False:
            return ""
        path = str(item.get("path") or item.get("file") or item.get("name") or "").strip()
        valid_hex = _valid_hex_hash(
            item.get("sha256") or item.get("hash") or item.get("sha") or item.get("digest") or ""
        )
        return f"{path} sha256={valid_hex}" if (path and valid_hex) else ""
    return ""


def _hypothesis_line(item):
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        for key in ("hypothesis", "approach", "text", "reason", "item", "check", "command"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _collect_lines(value, item_fn):
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict):
        line = item_fn(value)
        if line or any(key in value for key in ("path", "file", "name", "sha256", "verified",
                                                "check", "result", "passed", "status", "verdict",
                                                "command", "item", "text",
                                                "hypothesis", "approach", "reason")):
            return [line] if line else []
        items = [{"path": k, "sha256": v} for k, v in value.items()]
    elif isinstance(value, list):
        items = value
    else:
        return []
    return [l for l in (item_fn(i) for i in items) if l]


def _collect_fields(payload, keys, item_fn):
    return list(dict.fromkeys(line for key in keys
                              for line in _collect_lines(payload.get(key), item_fn)))


def collect_failed_approaches(*sources):
    return list(dict.fromkeys(line for source in sources if isinstance(source, dict)
                              for line in _collect_fields(source, _HYP_KEYS, _hypothesis_line)))


_COMPLETED_CHECK_KEYS = (
    "completedAcceptance",
    "completed_acceptance",
    "passedAcceptance",
    "passed_acceptance",
)
_ALL_CHECK_KEYS = (
    *_REMAIN_KEYS,
    "acceptance",
    "fullAcceptance",
    "full_acceptance",
    "canonicalAcceptance",
    "canonical_acceptance",
    "omittedAcceptance",
    "omitted_acceptance",
    "nextCheck",
    "next_check",
)


_PS_CLI_RE = re.compile(r"""(?i)^["']?(?:[\w:\\/.-]*[\\/])?(?:powershell|pwsh)(?:\.exe)?\b""")
_PS_TOKEN_RE = re.compile(
    r"""(?ix)
    (?:^|[\s;|&(])(?:powershell|pwsh)(?:\.exe)?\b
    | @["']\r?\n
    | `(?:["'$nrt0abefv`]|(?=\r?\n))
    | \$[A-Za-z_]\w*(?:\s*=|\.|\[|:)
    | \$(?:true|false|null|_|LASTEXITCODE|PSVersionTable|ErrorActionPreference|env:)\b
    | \[(?:char|int|long|double|string|bool|byte|regex|math|datetime|guid|io\.[\w.]+|system\.[\w.]+)\]
    | (?:^|[\s;|&({])(?:Get|Set|Test|New|Remove|Invoke|Select|Where|ForEach|Write|Read|Out|Join|Split|ConvertTo|ConvertFrom|Start|Stop|Measure|Compare|Sort|Group|Format)-[A-Za-z]+\b
    """
)
_SH_CLI_RE = re.compile(r"""(?i)^["']?(?:[\w/.-]*/)?(?:sh|bash|zsh|dash)\b""")
_PS_VERB_PREFIX_RE = re.compile(
    r"^(?:Get|Set|Test|New|Remove|Invoke|Select|Where|ForEach|Write|Read|Out|Join|Split|ConvertTo|ConvertFrom|Start|Stop|Measure|Compare|Sort|Group|Format|Add|Clear|Copy|Move|Rename|Pop|Push|Resolve|Enter|Exit|Import|Export|Register|Unregister|Enable|Disable|Wait|Use|Update|Sync|Trace|Debug)-[A-Za-z]+$",
    re.I,
)
_SHELL_AND_LANG_KEYWORDS = frozenset({
    ":", ".", "[", "alias", "and", "as", "assert", "async", "await", "bg", "bind", "break",
    "builtin", "call", "caller", "case", "cat", "cd", "chdir", "class", "clear", "cls",
    "cmd", "command", "compgen", "complete", "compopt", "continue", "copy", "coproc", "cp",
    "curl", "date", "declare", "def", "del", "diff", "dir", "dirs", "disown", "do", "done",
    "echo", "elif", "else", "enable", "env", "erase", "esac", "eval", "except", "exec",
    "exit", "export", "expr", "false", "fc", "fg", "fi", "finally", "find", "for",
    "foreach", "from", "function", "gc", "gci", "gcm", "getopts", "gi", "git", "gl",
    "global", "gm", "gp", "gps", "grep", "gsv", "gv", "hash", "head", "help", "history",
    "hostname", "icm", "id", "iex", "if", "ii", "import", "in", "irm", "is", "iwr",
    "jobs", "kill", "lambda", "let", "local", "logout", "ls", "man", "mapfile", "md",
    "mkdir", "mklink", "more", "mount", "move", "mv", "ni", "nonlocal", "not", "or",
    "pass", "pause", "popd", "powershell", "print", "printf", "ps", "pushd", "pwd",
    "pwsh", "py", "pytest", "python", "python3", "raise", "rd", "read", "readarray",
    "readonly", "ren", "rename", "return", "ri", "rm", "rmdir", "rv", "sal", "saps",
    "sc", "sed", "select", "set", "sh", "shift", "shopt", "si", "sl", "sleep", "sls",
    "sort", "source", "sp", "start", "stat", "suspend", "sv", "switch", "tail", "tar",
    "tee", "test", "then", "throw", "time", "times", "touch", "tr", "trap", "tree",
    "true", "try", "type", "typeset", "ulimit", "umask", "unalias", "uname", "uniq",
    "unset", "until", "ver", "vol", "wait", "wc", "wget", "where", "which", "while",
    "whoami", "with", "write", "xargs", "yield", "zsh", "bash", "dash",
})
_CODE_SYNTAX_RE = re.compile(
    r"""(?imx)
    [=;{}()\[\]`$|<>&"'\\/~*?%_:]
    | (?:^|\s)--?[A-Za-z0-9]
    | [A-Za-z0-9_]\.[A-Za-z0-9_]
    | (?<!-)>
    | ^\s*\#
    """
)
_CLI_WRAP_NEXT_RE = re.compile(r"^(?:--[A-Za-z0-9]|->\s*exit\b)", re.I)
_CLI_SPEC_RUNNER_RE = re.compile(
    r"""(?ix)^(?:[\w:\\/.-]*[\\/])?(?:python3?|py|pytest|git|mvn|gradle|gradlew|npm|npx|node|java|cargo|go|dotnet|uv)(?:\.exe|\.cmd|\.bat)?\s+\S"""
)
_SIMPLE_CLI_SAFE_CHARS_RE = re.compile(r"^[A-Za-z0-9_./:\\@=,\-+ \t\r\n>]+$")
def _parse_posix_heredoc_word(text: str, pos: int) -> tuple[str, str, int] | None:
    n = len(text)
    if not text.startswith("<<", pos) or text.startswith("<<<", pos):
        return None
    j = pos + 2
    dash = "-" if (j < n and text[j] == "-") else ""
    if dash:
        j += 1
    while j < n and text[j] in (" ", "\t"):
        j += 1
    if j >= n or text[j] in ("\r", "\n", "|", "&", ";", "<", ">", "(", ")", "#"):
        return None
    parts: list[str] = []
    saw_quote = False
    while j < n and text[j] not in (" ", "\t", "\r", "\n", "|", "&", ";", "<", ">", "(", ")"):
        ch = text[j]
        if ch == "'":
            saw_quote = True
            close_sq = text.find("'", j + 1)
            if close_sq == -1 or "\n" in text[j + 1:close_sq] or "\r" in text[j + 1:close_sq]:
                return None
            parts.append(text[j + 1:close_sq])
            j = close_sq + 1
        elif ch == '"':
            saw_quote = True
            m = j + 1
            closed = False
            while m < n:
                if text[m] == "\\":
                    if text.startswith("\r\n", m + 1):
                        m += 3
                        continue
                    if m + 1 < n and text[m + 1] in ("\r", "\n"):
                        m += 2
                        continue
                    if m + 1 < n and text[m + 1] in ('"', "\\", "$", "`"):
                        parts.append(text[m + 1])
                        m += 2
                        continue
                if text[m] in ("\r", "\n"):
                    return None
                if text[m] == '"':
                    j = m + 1
                    closed = True
                    break
                parts.append(text[m])
                m += 1
            if not closed:
                return None
        elif ch == "\\":
            if text.startswith("\r\n", j + 1):
                j += 3
                continue
            if j + 1 < n and text[j + 1] in ("\r", "\n"):
                j += 2
                continue
            if j + 1 < n:
                saw_quote = True
                parts.append(text[j + 1])
                j += 2
                continue
            return None
        else:
            parts.append(ch)
            j += 1
    eof_word = "".join(parts)
    if not eof_word and not saw_quote:
        return None
    return (dash, eof_word, j)


def _scan_heredoc_span(text: str, start: int) -> int:
    first_parsed = _parse_posix_heredoc_word(text, start)
    if first_parsed is None:
        return -1
    first_dash, first_eof, k = first_parsed
    queue: list[tuple[str, str]] = [(first_dash, first_eof)]
    n = len(text)
    cursor = -1
    while k < n:
        ch = text[k]
        if ch == "\\":
            if text.startswith("\r\n", k + 1):
                k += 3
            elif k + 1 < n:
                k += 2
            else:
                k += 1
            continue
        if ch in ("'", '"'):
            q_close = _scan_quoted_span(text, k, ps_mode=False, ps_cli=False, sh_mode=True)
            if q_close == -1:
                return -1
            k = q_close
            continue
        if ch == "#" and (k == start or text[k - 1] in (" ", "\t", ";", "&", "|", "(", ")")):
            m_ceol = re.search(r"\r\n|\r|\n", text[k:])
            if not m_ceol:
                return -1
            cursor = k + m_ceol.end()
            break
        if text.startswith("<<", k) and not text.startswith("<<<", k):
            nxt_parsed = _parse_posix_heredoc_word(text, k)
            if nxt_parsed is not None:
                queue.append((nxt_parsed[0], nxt_parsed[1]))
                k = nxt_parsed[2]
                continue
        if text.startswith("\r\n", k):
            cursor = k + 2
            break
        if ch in ("\r", "\n"):
            cursor = k + 1
            break
        k += 1
    if cursor == -1:
        return -1
    for idx_q, (dash_flag, eof_word) in enumerate(queue):
        tab_prefix = r"\t*" if dash_flag == "-" else ""
        close_re = re.compile(rf"(?:^|\r\n|\r|\n){tab_prefix}{re.escape(eof_word)}(?=\r|\n|$)")
        m_close = close_re.search(text[cursor:])
        if not m_close:
            return -1
        cursor += m_close.end()
        if idx_q + 1 < len(queue):
            if text.startswith("\r\n", cursor):
                cursor += 2
            elif cursor < n and text[cursor] in ("\r", "\n"):
                cursor += 1
            else:
                return -1
    return cursor


@functools.lru_cache(maxsize=1)
def _extended_exec_path() -> str:
    base_path = os.environ.get("PATH", "")
    extras: list[str] = []
    git_exe = shutil.which("git", path=base_path)
    if git_exe:
        try:
            git_root = Path(git_exe).resolve().parent.parent
            for sub in ("usr/bin", "bin"):
                cand = git_root / sub
                if cand.is_dir():
                    extras.append(str(cand))
        except OSError:
            pass
    for fixed in (r"C:\Program Files\Git\usr\bin", r"C:\Program Files\Git\bin"):
        if os.path.isdir(fixed) and fixed not in extras:
            extras.append(fixed)
    return os.pathsep.join([base_path, *extras]) if extras else base_path


@functools.lru_cache(maxsize=4096)
def _is_known_command_word(word: str) -> bool:
    w = word.strip()
    if not w or not re.fullmatch(r"[A-Za-z0-9_.-]+", w):
        return False
    if w.lower() in _SHELL_AND_LANG_KEYWORDS:
        return True
    if "-" in w and _PS_VERB_PREFIX_RE.match(w):
        return True
    return shutil.which(w, path=_extended_exec_path()) is not None


def _is_simple_cli_flag_wrap(s: str) -> bool:
    if ("\n" not in s and "\r" not in s) or not _SIMPLE_CLI_SAFE_CHARS_RE.fullmatch(s):
        return False
    if re.search(r"(?<![A-Za-z0-9_.-])\\|\\(?![A-Za-z0-9_.-])|(?<!-)>|\s=", s):
        return False
    parts = re.split(r"\r\n|\r|\n", s)
    if len(parts) < 2 or any(not p.strip(" \t") for p in parts):
        return False
    head = parts[0]
    if head != head.lstrip(" \t") or not _CLI_SPEC_RUNNER_RE.match(head):
        return False
    return all(bool(_CLI_WRAP_NEXT_RE.match(p.lstrip(" \t"))) for p in parts[1:])


def _find_closing_quote(text: str, start: int, delim: str) -> int:
    j = start + len(delim)
    n = len(text)
    dlen = len(delim)
    while j <= n - dlen:
        if text[j] == "\\":
            j += 2
            continue
        if text.startswith(delim, j):
            return j + dlen
        j += 1
    return -1


def _scan_quoted_span(text: str, start: int, *, ps_mode: bool, ps_cli: bool, sh_mode: bool) -> int:
    n = len(text)
    if ps_mode:
        if text.startswith('@"\r\n', start) or text.startswith('@"\n', start):
            nl_len = 4 if text.startswith('@"\r\n', start) else 3
            m_end = re.search(r'(?:\r\n|\r|\n)"@', text[start + nl_len:])
            return (start + nl_len + m_end.end()) if m_end else -1
        if text.startswith("@'\r\n", start) or text.startswith("@'\n", start):
            nl_len = 4 if text.startswith("@'\r\n", start) else 3
            m_end = re.search(r"(?:\r\n|\r|\n)'@", text[start + nl_len:])
            return (start + nl_len + m_end.end()) if m_end else -1
        if text[start] == "'":
            j = start + 1
            while j < n:
                if text.startswith("''", j):
                    j += 2
                    continue
                if text[j] == "'":
                    return j + 1
                j += 1
            return -1
        if text[start] == '"':
            j = start + 1
            while j < n:
                if text[j] == "`":
                    j += 2
                    continue
                if ps_cli and text[j] == "\\" and j + 1 < n and text[j + 1] in ('"', "\\"):
                    j += 2
                    continue
                if text.startswith('""', j):
                    j += 2
                    continue
                if text[j] == '"':
                    return j + 1
                j += 1
            return -1
        return -1
    if text[start] not in ('"', "'"):
        return -1
    if sh_mode:
        if text[start] == "'":
            close = text.find("'", start + 1)
            return (close + 1) if close != -1 else -1
        return _find_closing_quote(text, start, '"')
    for delim in ('"""', "'''", '"', "'"):
        if text.startswith(delim, start):
            return _find_closing_quote(text, start, delim)
    return -1


class _CommandStr(str):
    """String subclass preserving explicit `command` field identity across extraction and rendering."""

    __slots__ = ()


def _is_code_like_text(s: str) -> bool:
    if isinstance(s, _CommandStr):
        return True
    ps_cli = bool(_PS_CLI_RE.match(s))
    ps_mode = ps_cli or bool(_PS_TOKEN_RE.search(s))
    sh_mode = (not ps_mode) and bool(_SH_CLI_RE.match(s))
    s_syntax = re.sub(r"(?<=[A-Za-z0-9])'(?=[A-Za-z0-9])", "", s) if s.count("'") == 1 else s
    if ps_mode or sh_mode or bool(_CODE_SYNTAX_RE.search(s_syntax)):
        return True
    seen_first: set[str] = set()
    for ln in re.split(r"\r\n|\r|\n", s):
        stripped = ln.strip(" \t")
        if not stripped:
            continue
        first_tok = stripped.split(None, 1)[0]
        if _is_known_command_word(first_tok):
            return True
        low_tok = first_tok.lower()
        if low_tok in seen_first:
            return True
        seen_first.add(low_tok)
    return False


def _fold_unquoted_wraps(text: str) -> str:
    if isinstance(text, _CommandStr):
        raw_c = str(text).strip(" \t\r\n")
        return " ".join(part.strip(" \t") for part in re.split(r"\r\n|\r|\n", raw_c)) if _is_simple_cli_flag_wrap(raw_c) else raw_c
    s = str(text or "").strip(" \t\r\n")
    if not s or ("\n" not in s and "\r" not in s):
        return s
    if _is_simple_cli_flag_wrap(s):
        return " ".join(part.strip(" \t") for part in re.split(r"\r\n|\r|\n", s))
    if _is_code_like_text(s):
        return s
    return " ".join(part.strip(" \t") for part in re.split(r"\r\n|\r|\n", s) if part.strip(" \t"))


_CLIP_TOKEN_RE = re.compile(r" \.\.\.\[[0-9a-f]{6}\]\.\.\. ")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*]\s+)?(?:(?:nextCheck|overflow)=)?")


def _line_has_code_head(item_line: str, *, ps_mode: bool, sh_mode: bool) -> bool:
    if ps_mode or sh_mode:
        return True
    head_str = item_line.lstrip(" \t")
    if not head_str:
        return False
    if head_str[0] in "{(![":
        return True
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", head_str):
        return True
    first_tok = ""
    if head_str[0] in ('"', "'"):
        q_end = _find_closing_quote(head_str, 0, head_str[0])
        if q_end != -1:
            first_tok = head_str[1:q_end - 1]
    if not first_tok:
        first_tok = head_str.split(None, 1)[0]
    if not first_tok:
        return False
    if "/" in first_tok or "\\" in first_tok or "." in first_tok or "-" in first_tok:
        stem = Path(first_tok).stem if ("/" in first_tok or "\\" in first_tok or "." in first_tok) else first_tok
        return _is_known_command_word(first_tok) or _is_known_command_word(stem)
    return first_tok == first_tok.lower() and _is_known_command_word(first_tok)


def _split_unquoted_lines(text: str) -> list[str]:
    s = str(text or "")
    if not s:
        return []
    lines: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        nl_cr = s.find("\r", i)
        nl_lf = s.find("\n", i)
        phys_end = min((x for x in (nl_cr, nl_lf) if x != -1), default=n)
        prev_cr = s.rfind("\r", 0, i)
        prev_lf = s.rfind("\n", 0, i)
        phys_start = max(prev_cr, prev_lf) + 1
        cur_phys_line = s[phys_start:phys_end]
        cur_phys_with_eol = s[phys_start:min(n, phys_end + 2)]
        logical_first_line = ("".join(buf) + s[i:phys_end]).split("\n", 1)[0].rstrip("\r")
        item_line = _BULLET_PREFIX_RE.sub("", logical_first_line, count=1)
        ps_cli = bool(_PS_CLI_RE.match(item_line.lstrip(" \t")))
        ps_mode = (
            ps_cli
            or bool(_PS_TOKEN_RE.search(logical_first_line))
            or bool(_PS_TOKEN_RE.search(cur_phys_with_eol))
            or s.startswith(('@"\r\n', '@"\n', "@'\r\n", "@'\n"), i)
        )
        sh_mode = (not ps_mode) and bool(_SH_CLI_RE.match(item_line.lstrip(" \t")))
        code_head = _line_has_code_head(item_line, ps_mode=ps_mode, sh_mode=sh_mode)
        is_prose_apostrophe = (
            s[i] == "'"
            and not s.startswith("'''", i)
            and i > phys_start
            and s[i - 1].isalnum()
            and s.find("'", i + 1, phys_end) == -1
        )
        matched_end = -1 if is_prose_apostrophe else _scan_quoted_span(
            s, i, ps_mode=ps_mode, ps_cli=ps_cli, sh_mode=sh_mode
        )
        if matched_end > phys_end:
            if _CLIP_TOKEN_RE.search(cur_phys_line):
                matched_end = -1
            elif not code_head and not s.startswith(('"""', "'''", '@"', "@'"), i):
                matched_end = -1
        if matched_end == -1 and not ps_mode and s.startswith("<<", i):
            matched_end = _scan_heredoc_span(s, i)
        if matched_end != -1:
            buf.append(s[i:matched_end])
            i = matched_end
            continue
        if s[i] == "\r":
            lines.append("".join(buf))
            buf = []
            i += 2 if (i + 1 < n and s[i + 1] == "\n") else 1
            continue
        if s[i] == "\n":
            lines.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(s[i])
        i += 1
    lines.append("".join(buf))
    return lines


def _flatten_check_line(text: str) -> str:
    return _fold_unquoted_wraps(text)


def _raw_check_text(item) -> str:
    if isinstance(item, str):
        return item.strip(" \t\r\n")
    if isinstance(item, dict):
        for key in ("check", "command", "item", "text"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip(" \t\r\n")
    return ""


def _is_explicit_command_dict(item) -> bool:
    return (
        isinstance(item, dict)
        and not (isinstance(item.get("check"), str) and item["check"].strip())
        and isinstance(item.get("command"), str)
        and bool(item["command"].strip())
    )


def _check_line(item) -> str:
    raw = _raw_check_text(item)
    if not raw:
        return ""
    if isinstance(item, _CommandStr) or _is_explicit_command_dict(item):
        return _CommandStr(raw)
    return raw


def _item_check_key(item) -> str:
    if isinstance(item, _CommandStr) or _is_explicit_command_dict(item):
        raw = _raw_check_text(item)
        if not raw:
            return ""
        return " ".join(p.strip(" \t") for p in re.split(r"\r\n|\r|\n", raw)) if _is_simple_cli_flag_wrap(raw) else raw
    raw = _raw_check_text(item)
    return _flatten_check_line(raw) if raw else ""


def collect_explicit_commands(*payloads) -> set[str]:
    cmds: set[str] = set()
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        raw_cc = payload.get("commandChecks")
        if isinstance(raw_cc, list):
            for entry in raw_cc:
                if isinstance(entry, str) and entry.strip():
                    cmds.add(entry.strip(" \t\r\n"))
        for key in (*_ALL_CHECK_KEYS, *_COMPLETED_CHECK_KEYS, *_REOPENED_CHECK_KEYS):
            val = payload.get(key)
            items = [val] if isinstance(val, (str, dict)) else (val if isinstance(val, list) else [])
            for item in items:
                if isinstance(item, _CommandStr):
                    cmds.add(str(item).strip(" \t\r\n"))
                elif _is_explicit_command_dict(item):
                    cmds.add(_raw_check_text(item))
    return cmds


def _rehydrate_cmd_str(text: str, cmd_set: set[str]) -> str:
    if isinstance(text, _CommandStr):
        return text
    s = str(text or "").strip(" \t\r\n")
    if cmd_set and s in cmd_set:
        return _CommandStr(s)
    return text


def _rehydrate_item(item, cmd_set: set[str]):
    if not cmd_set or isinstance(item, _CommandStr):
        return item
    if isinstance(item, str):
        s = item.strip(" \t\r\n")
        return _CommandStr(s) if s in cmd_set else item
    if isinstance(item, dict) and not _is_explicit_command_dict(item):
        raw = _raw_check_text(item)
        if raw and raw in cmd_set:
            patched = dict(item)
            patched.pop("check", None)
            patched["command"] = raw
            return patched
    return item


def _dedupe_check_lines(lines, seen_lines: set[str] | None = None) -> list[str]:
    seen_keys = {_flatten_check_line(x) for x in (seen_lines or ()) if _flatten_check_line(x)}
    key_to_idx: dict[str, int] = {}
    out: list[str] = []
    for raw_in in lines or []:
        raw = _check_line(raw_in)
        key = _item_check_key(raw_in)
        if not key or key in seen_keys:
            continue
        if key in key_to_idx:
            idx = key_to_idx[key]
            if ("\n" in out[idx] or "\r" in out[idx]) and ("\n" not in raw and "\r" not in raw):
                out[idx] = raw
            continue
        key_to_idx[key] = len(out)
        out.append(raw)
    return out


_REOPENED_CHECK_KEYS = (
    "reopenedAcceptance",
    "reopened_acceptance",
)


def _is_explicit_non_pass_check(item) -> bool:
    if not isinstance(item, dict):
        return False
    p_val = item.get("passed")
    if p_val is False or (isinstance(p_val, int) and not isinstance(p_val, bool) and p_val == 0) or (
        isinstance(p_val, str) and p_val.strip().lower() in ("false", "0", "no")
    ):
        return True
    for k in ("result", "status", "verdict"):
        if k in item and item.get(k) is not None:
            val = str(item.get(k)).strip().upper()
            if val and val != "PASS":
                return True
    return False


def _is_passed_check(item) -> bool:
    if not isinstance(item, dict) or _is_explicit_non_pass_check(item):
        return False
    p_val = item.get("passed")
    if p_val is True or (isinstance(p_val, int) and not isinstance(p_val, bool) and p_val == 1) or (
        isinstance(p_val, str) and p_val.strip().lower() in ("true", "1", "yes")
    ):
        return True
    for k in ("result", "status", "verdict"):
        if str(item.get(k) or "").strip().upper() == "PASS":
            return True
    return False


def _explicit_non_pass_lines(*payloads) -> set[str]:
    cmd_set = collect_explicit_commands(*payloads)
    reopened: set[str] = set()
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        for key in _REOPENED_CHECK_KEYS:
            val_r = payload.get(key)
            r_items = [val_r] if isinstance(val_r, (str, dict)) else (val_r if isinstance(val_r, list) else [])
            for raw_it in r_items:
                it = _rehydrate_item(raw_it, cmd_set)
                if not _is_passed_check(it):
                    ln = _item_check_key(it)
                    if ln:
                        reopened.add(ln)
        for key in (*_ALL_CHECK_KEYS, *_COMPLETED_CHECK_KEYS, *_REOPENED_CHECK_KEYS):
            val = payload.get(key)
            items = val if isinstance(val, list) else ([val] if isinstance(val, dict) else [])
            for raw_it in items:
                item = _rehydrate_item(raw_it, cmd_set)
                if _is_explicit_non_pass_check(item):
                    ln = _item_check_key(item)
                    if ln:
                        reopened.add(ln)
    return reopened


def _passed_check_list(*payloads) -> list[str]:
    cmd_set = collect_explicit_commands(*payloads)
    passed: list[str] = []
    seen_keys: set[str] = set()
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        passed_here: list[tuple[str, str]] = []
        passed_here_keys: set[str] = set()
        for key in _COMPLETED_CHECK_KEYS:
            val_c = payload.get(key)
            c_items = [val_c] if isinstance(val_c, (str, dict)) else (val_c if isinstance(val_c, list) else [])
            for raw_it in c_items:
                it = _rehydrate_item(raw_it, cmd_set)
                if _is_explicit_non_pass_check(it):
                    continue
                raw = _check_line(it)
                ck = _item_check_key(it)
                if ck and ck not in passed_here_keys:
                    passed_here_keys.add(ck)
                    passed_here.append((ck, raw))
        for key in (*_ALL_CHECK_KEYS, *_COMPLETED_CHECK_KEYS, *_REOPENED_CHECK_KEYS):
            val = payload.get(key)
            items = val if isinstance(val, list) else ([val] if isinstance(val, dict) else [])
            for raw_it in items:
                item = _rehydrate_item(raw_it, cmd_set)
                if _is_passed_check(item):
                    raw = _check_line(item)
                    ck = _item_check_key(item)
                    if ck and ck not in passed_here_keys:
                        passed_here_keys.add(ck)
                        passed_here.append((ck, raw))
        explicit_non_pass_here: set[str] = set()
        for key in (*_ALL_CHECK_KEYS, *_COMPLETED_CHECK_KEYS, *_REOPENED_CHECK_KEYS):
            val = payload.get(key)
            items = val if isinstance(val, list) else ([val] if isinstance(val, dict) else [])
            for raw_it in items:
                item = _rehydrate_item(raw_it, cmd_set)
                if _is_explicit_non_pass_check(item):
                    ck = _item_check_key(item)
                    if ck:
                        explicit_non_pass_here.add(ck)
        persisted_reopen_here: set[str] = set()
        for key in _REOPENED_CHECK_KEYS:
            val_r = payload.get(key)
            r_items = [val_r] if isinstance(val_r, (str, dict)) else (val_r if isinstance(val_r, list) else [])
            for raw_it in r_items:
                it = _rehydrate_item(raw_it, cmd_set)
                if not _is_passed_check(it):
                    ck = _item_check_key(it)
                    if ck and ck not in passed_here_keys:
                        persisted_reopen_here.add(ck)
        reopened_here = explicit_non_pass_here | persisted_reopen_here
        for ck, raw in passed_here:
            if ck not in reopened_here and ck not in seen_keys:
                seen_keys.add(ck)
                passed.append(raw)
        if reopened_here:
            passed = [
                x for x in passed
                if _item_check_key(_rehydrate_item(x, cmd_set)) not in reopened_here and x not in reopened_here
            ]
            seen_keys -= reopened_here
    return passed


def _passed_check_lines(payload) -> set[str]:
    out: set[str] = set()
    if not isinstance(payload, dict):
        return out
    for x in _passed_check_list(payload):
        ck = _flatten_check_line(x)
        if ck:
            out.add(ck)
        if x:
            out.add(x)
    return out


def _non_pass_line(item, passed: set[str] | None = None, reopened: set[str] | None = None) -> str:
    raw = _check_line(item)
    key = _item_check_key(item)
    if not key or (passed and key in passed):
        return ""
    if _is_passed_check(item) and not (reopened and (key in reopened or raw in reopened)):
        return ""
    return raw


def _remaining_acceptance(payload, passed: set[str] | None = None, reopened: set[str] | None = None):
    """Explicit remaining lists plus acceptance entries not yet PASS (excluding historical PASS items unless reopened)."""
    passed_set = _passed_check_lines(payload) if passed is None else passed
    reopened_set = (_explicit_non_pass_lines(payload) - passed_set) if reopened is None else reopened
    lines = _dedupe_check_lines(_collect_fields(payload, _REMAIN_KEYS, lambda it: _non_pass_line(it, passed_set, reopened_set)))
    acc = payload.get("acceptance")
    if isinstance(acc, list):
        seen_keys = {_flatten_check_line(x) for x in lines}
        for item in acc:
            ck = _flatten_check_line(_check_line(item))
            if not isinstance(item, dict) or (_is_passed_check(item) and not (reopened_set and ck in reopened_set)):
                continue
            line = _non_pass_line(item, passed_set, reopened_set)
            line_ck = _flatten_check_line(line)
            if line_ck and line_ck not in seen_keys:
                seen_keys.add(line_ck)
                lines.append(line)
    return lines


def _labeled_value(value, label):
    lines = _collect_lines(value, _hypothesis_line)
    if label == "target":
        out = []
        for line in lines:
            flat = " ".join(p.strip() for p in line.splitlines() if p.strip())
            if flat:
                out.append(f"{label}={flat}")
        return out
    return [f"{label}={line}" for line in lines]


def _clip_non_exact(text: str, width: int = 160) -> str:
    if len(text) <= width:
        return text
    digest6 = hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]
    marker = f" ...[{digest6}]... "
    if width <= len(marker) + 8:
        return text[:width]
    avail = width - len(marker)
    head_len = (avail * 2) // 5
    tail_len = avail - head_len
    return f"{text[:head_len]}{marker}{text[-tail_len:]}"


def _head_variants(head: list[str]) -> list[list[str]]:
    if not head:
        return [[]]
    no_alt = [ln for ln in head if not ln.startswith("Alternative:")]
    short_goal = [
        ("GOAL: " + _clip_non_exact(ln[6:], 42)) if ln.startswith("GOAL: ") else ln
        for ln in no_alt
    ]
    only_replaces = [ln for ln in no_alt if ln.startswith("replaces=")]
    variants: list[list[str]] = []
    for cand in (head, no_alt, short_goal, only_replaces, []):
        if cand not in variants:
            variants.append(cand)
    return variants


def render_check_entry(line: str) -> str:
    if isinstance(line, _CommandStr):
        return str(line).strip(" \t\r\n")
    s = str(line or "").strip(" \t\r\n")
    if not s or ("\n" not in s and "\r" not in s):
        return s
    return s if _is_code_like_text(s) else _fold_unquoted_wraps(s)


def next_check_signature(items) -> str:
    keys = [_flatten_check_line(x) for x in items]
    digest8 = hashlib.sha256(json.dumps(keys, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
    return f"{len(keys)}:{digest8}"


def _render_blocks(head, blocks, limit, *, next_items=None, omitted_cnt: int = 0):
    """Reserve space for mandatory exact references before optional prose headers."""
    base_entries = []
    raw_texts = []
    entry_roles: list[str] = []
    for index, (label, groups) in enumerate(blocks):
        for grp in groups:
            lines, exact = grp[0], grp[1]
            cap = grp[2] if len(grp) > 2 else MAX_ACCEPTANCE_ITEMS
            explicit_role = grp[3] if len(grp) > 3 else None
            sliced = lines if cap is None else lines[:cap]
            for position, line in enumerate(sliced):
                if exact:
                    parts = re.split(r"\r\n|\r|\n", line)
                    if len(parts) > 1:
                        continue
                    raw_line = parts[0].strip()
                elif label not in ("REMAINING:", "ACCEPTANCE:"):
                    raw_line = " ".join(part.strip(" \t") for part in re.split(r"\r\n|\r|\n", str(line)) if part.strip(" \t"))
                else:
                    raw_line = render_check_entry(line)
                if not raw_line:
                    continue
                if explicit_role is not None:
                    grp_role = explicit_role
                elif exact and label == "BASE:":
                    grp_role = "base_commit" if raw_line.startswith("baseCommit=") else "core_ref"
                elif exact and label == "REMAINING:":
                    grp_role = "omitted_meta"
                elif not exact and label == "REMAINING:" and raw_line.startswith("nextCheck="):
                    grp_role = "next_chk"
                elif not exact and label in ("REMAINING:", "ACCEPTANCE:") and raw_line.startswith("overflow="):
                    grp_role = "overflow_chk"
                elif not exact and label in ("REMAINING:", "ACCEPTANCE:"):
                    grp_role = "direct_chk"
                else:
                    grp_role = "other"
                line_verbatim = "- " + raw_line
                is_core_ref = grp_role in ("core_ref", "omitted_meta")
                is_base_commit = grp_role == "base_commit"
                is_next_chk = grp_role == "next_chk"
                is_direct_chk = grp_role == "direct_chk"
                is_primary_chk = is_direct_chk and label == "REMAINING:" and position == 0
                base_entries.append((index, position == 0, exact, line_verbatim, is_core_ref, is_base_commit, is_next_chk, is_primary_chk, is_direct_chk))
                raw_texts.append(raw_line)
                entry_roles.append(grp_role)
    block_labels_len = sum(len(label) + 1 for label, _ in blocks)
    h_vars = _head_variants(head)
    entries = list(base_entries)
    head_had_replaces = any(ln.startswith("replaces=") for ln in head)

    def _fmt_entry(idx_e: int, width_opt: int | None) -> str:
        if entries[idx_e][2] or width_opt is None:
            return entries[idx_e][3]
        return "- " + _clip_non_exact(raw_texts[idx_e], width_opt)

    def _score_candidate(loc_chosen: dict[int, str], h_cand: list[str], h_idx: int, marker_str: str) -> tuple:
        is_partial = len(loc_chosen) < len(base_entries)
        cref_cnt = sum(1 for i, e in enumerate(base_entries) if e[4] and i in loc_chosen)
        nchk_cnt = sum(1 for i, e in enumerate(base_entries) if e[6] and i in loc_chosen)
        nchk_full = sum(1 for i, e in enumerate(base_entries) if e[6] and loc_chosen.get(i) == e[3])
        bcom_cnt = sum(1 for i, e in enumerate(base_entries) if e[5] and i in loc_chosen)
        pchk_cnt = sum(1 for i, e in enumerate(base_entries) if e[7] and i in loc_chosen)
        pchk_full = sum(1 for i, e in enumerate(base_entries) if e[7] and loc_chosen.get(i) == e[3])
        dchk_cnt = sum(1 for i, e in enumerate(base_entries) if e[8] and i in loc_chosen)
        dchk_full = sum(1 for i, e in enumerate(base_entries) if e[8] and loc_chosen.get(i) == e[3])
        ovf_cnt = sum(1 for i in range(len(base_entries)) if entry_roles[i] == "overflow_chk" and i in loc_chosen)
        ovf_full = sum(1 for i, e in enumerate(base_entries) if entry_roles[i] == "overflow_chk" and loc_chosen.get(i) == e[3])
        other_cnt = sum(
            1 for i, e in enumerate(base_entries)
            if not (e[4] or e[5] or e[6] or e[8] or entry_roles[i] == "overflow_chk") and i in loc_chosen
        )
        other_full = sum(
            1 for i, e in enumerate(base_entries)
            if not (e[4] or e[5] or e[6] or e[8] or entry_roles[i] == "overflow_chk") and loc_chosen.get(i) == e[3]
        )
        has_rep = 1 if (not head_had_replaces or any(ln.startswith("replaces=") for ln in h_cand)) else 0
        fit_bonus = 2 if not is_partial else (1 if marker_str == _TRUNC_MARKER else 0)
        return (
            cref_cnt, nchk_cnt, nchk_full, bcom_cnt,
            pchk_cnt, dchk_cnt, ovf_cnt,
            pchk_full, dchk_full, ovf_full,
            other_cnt, other_full,
            fit_bonus, has_rep, -h_idx,
        )

    all_cands: list[tuple[tuple, list[str], dict[int, str], str]] = []
    for compact_width in (None, 240, 160, 96, 72, 60, 48):
        if compact_width is None:
            trial_entries = list(base_entries)
        else:
            trial_entries = [
                (index, first, exact, _fmt_entry(i, compact_width), cref, bcom, nchk, pchk, dchk)
                for i, (index, first, exact, _, cref, bcom, nchk, pchk, dchk) in enumerate(base_entries)
            ]
        entries_len = sum(len(line) + 1 for _, _, _, line, _, _, _, _, _ in trial_entries)
        for idx_h, h_cand in enumerate(h_vars):
            cand_fixed = sum(len(line) + 1 for line in h_cand) + block_labels_len
            if cand_fixed + entries_len <= limit + 1:
                fit_chosen = {i: entry[3] for i, entry in enumerate(trial_entries)}
                all_cands.append((_score_candidate(fit_chosen, h_cand, idx_h, ""), h_cand, fit_chosen, ""))
                break

    def _allocate_for_head(h_cand: list[str], h_idx: int, marker_str: str):
        h_cost = sum(len(ln) + 1 for ln in h_cand)
        rem_room = limit + 1 - h_cost - len(marker_str)
        if rem_room < 0:
            return None
        loc_chosen: dict[int, str] = {}
        loc_blocks: set[int] = set()

        def _pick(idx_e: int, txt: str) -> bool:
            nonlocal rem_room
            b_i = entries[idx_e][0]
            lbl_c = 0 if b_i in loc_blocks else (len(blocks[b_i][0]) + 1)
            if idx_e in loc_chosen:
                dl = len(txt) - len(loc_chosen[idx_e])
                if dl > 0 and dl <= rem_room:
                    loc_chosen[idx_e] = txt
                    rem_room -= dl
                    return True
                return False
            nd = lbl_c + len(txt) + 1
            if nd <= rem_room:
                if b_i not in loc_blocks:
                    loc_blocks.add(b_i)
                loc_chosen[idx_e] = txt
                rem_room -= nd
                return True
            return False

        def _reserve_min(idxs: list[int]) -> None:
            ordered_min = sorted(
                idxs,
                key=lambda idx_e: (len(_fmt_entry(idx_e, 48)), len(entries[idx_e][3]), idx_e),
            )
            for idx_e in ordered_min:
                if idx_e not in loc_chosen:
                    _pick(idx_e, entries[idx_e][3] if entries[idx_e][2] else _fmt_entry(idx_e, 48))

        def _upgrade_verbatim(idxs: list[int]) -> None:
            ordered_verb = sorted(
                (idx_e for idx_e in idxs if idx_e in loc_chosen and not entries[idx_e][2] and loc_chosen[idx_e] != entries[idx_e][3]),
                key=lambda idx_e: (len(entries[idx_e][3]) - len(loc_chosen[idx_e]), idx_e),
            )
            for idx_e in ordered_verb:
                _pick(idx_e, entries[idx_e][3])

        def _allocate_tier(idxs: list[int]) -> None:
            if not idxs:
                return
            _reserve_min(idxs)
            _upgrade_verbatim(idxs)

        cref_idxs = [i for i, e in enumerate(entries) if e[4] and e[2]]
        nchk_idxs = [i for i, e in enumerate(entries) if e[6] and not e[2]]
        bcom_idxs = [i for i, e in enumerate(entries) if e[5] and e[2]]
        pchk_idxs = [i for i, e in enumerate(entries) if e[7] and not e[2]]
        dchk_rest = [i for i, e in enumerate(entries) if e[8] and not e[7] and not e[2]]
        ovf_idxs = [i for i in range(len(entries)) if entry_roles[i] == "overflow_chk"]
        _allocate_tier(cref_idxs)
        _allocate_tier(nchk_idxs)
        _allocate_tier(bcom_idxs)
        _reserve_min(pchk_idxs)
        _reserve_min(dchk_rest)
        _reserve_min(ovf_idxs)
        _upgrade_verbatim(pchk_idxs)
        _upgrade_verbatim(dchk_rest)
        _upgrade_verbatim(ovf_idxs)
        # 6. Other exact items (hashes, artifacts) and non-exact context rows (first items, then rest)
        other_exact = [i for i, e in enumerate(entries) if e[2] and not (e[4] or e[5])]
        other_non_exact_first = [
            i for i, e in enumerate(entries)
            if not e[2] and e[1] and not (e[6] or e[8] or entry_roles[i] == "overflow_chk")
        ]
        other_non_exact_rest = [
            i for i, e in enumerate(entries)
            if not e[2] and not e[1] and not (e[6] or e[8] or entry_roles[i] == "overflow_chk")
        ]
        _allocate_tier(other_exact)
        _allocate_tier(other_non_exact_first)
        _allocate_tier(other_non_exact_rest)
        # 7. Polish any leftover room onto still-clipped rows across intermediate widths without affecting verbatim counts
        polish_order = [
            *(i for i, e in enumerate(entries) if i in loc_chosen and e[6]),
            *(i for i, e in enumerate(entries) if i in loc_chosen and e[7]),
            *(i for i, e in enumerate(entries) if i in loc_chosen and e[8] and not e[7]),
            *(i for i in range(len(entries)) if i in loc_chosen and entry_roles[i] == "overflow_chk"),
            *(i for i in range(len(entries)) if i in loc_chosen and not entries[i][2]),
        ]
        seen_p: set[int] = set()
        dedup_polish = [i for i in polish_order if not (i in seen_p or seen_p.add(i))]
        for up_w in (54, 60, 72, 96, 160, 240):
            for i in dedup_polish:
                if loc_chosen[i] != entries[i][3]:
                    _pick(i, _fmt_entry(i, up_w))
        actual_marker = "" if len(loc_chosen) == len(entries) else marker_str
        return (_score_candidate(loc_chosen, h_cand, h_idx, actual_marker), h_cand, loc_chosen, actual_marker)

    for idx_h, hc in enumerate(h_vars):
        for m_str in (_TRUNC_MARKER, ""):
            alloc_res = _allocate_for_head(hc, idx_h, m_str)
            if alloc_res is not None:
                all_cands.append(alloc_res)
    if not all_cands:
        return "\n".join(head)[:limit]
    _, active_head, chosen, marker = max(all_cands, key=lambda item: item[0])
    if next_items and omitted_cnt > 0:
        ovf_meta_idxs = [i for i, role_i in enumerate(entry_roles) if role_i == "omitted_meta" and i in chosen]
        if ovf_meta_idxs:
            nchk_entry_idxs = [i for i, e in enumerate(entries) if e[6]]
            rendered_nc = [
                next_items[pos_nc]
                for pos_nc, idx_e in enumerate(nchk_entry_idxs)
                if idx_e in chosen and pos_nc < len(next_items)
            ]
            chosen = dict(chosen)
            if rendered_nc:
                chosen[ovf_meta_idxs[0]] = (
                    f"- omittedAcceptance={omitted_cnt} (nextCheckSig={next_check_signature(rendered_nc)}; check fullAcceptance/planRef)"
                )
            else:
                chosen[ovf_meta_idxs[0]] = f"- omittedAcceptance={omitted_cnt} (check fullAcceptance/planRef)"
    rendered = [[label] for label, _ in blocks]
    for i, (index, _, _, _, _, _, _, _, _) in enumerate(entries):
        if i in chosen:
            rendered[index].append(chosen[i])
    non_empty = [block for block in rendered if len(block) > 1]
    return "\n".join([*active_head, *(line for block in non_empty for line in block)]) + marker


def build_compressed_context(payload, *, limit=COMPRESSED_CONTEXT_LIMIT):
    """Format supplied handoff fields within the shared 1,200-character cap."""
    if not isinstance(payload, dict):
        return ""
    limit = max(0, min(limit, COMPRESSED_CONTEXT_LIMIT))
    head = []
    prev = payload.get("previousRunId") or payload.get("replaces")
    if prev:
        head.append("replaces=" + " ".join(str(prev).split())[:160])
    goal = payload.get("goal")
    if isinstance(goal, str) and goal.strip():
        head.append("GOAL: " + " ".join(goal.split())[:160])
    alternative = payload.get("alternative")
    if isinstance(alternative, str) and alternative.strip():
        head.append("Alternative: " + " ".join(alternative.split())[:120])

    cause = _collect_lines(payload.get("cause"), _hypothesis_line)
    evidence = [line.strip() for line in _evidence_lines(payload.get("evidence")) if line.strip()]
    cmd_set = collect_explicit_commands(payload)
    passed_set = _passed_check_lines(payload)
    reopened_set = _explicit_non_pass_lines(payload) - passed_set
    reopened_extra = [
        _rehydrate_cmd_str(ln, cmd_set) for ln in _collect_fields(
            payload, (*_COMPLETED_CHECK_KEYS, *_REOPENED_CHECK_KEYS),
            lambda it: _non_pass_line(_rehydrate_cmd_str(it, cmd_set) if isinstance(it, str) else it, passed_set, reopened_set),
        )
        if _flatten_check_line(_rehydrate_cmd_str(ln, cmd_set)) in reopened_set
    ]
    raw_rem = [
        _rehydrate_cmd_str(ln, cmd_set)
        for ln in _collect_fields(
            payload, _REMAIN_KEYS,
            lambda it: _non_pass_line(_rehydrate_cmd_str(it, cmd_set) if isinstance(it, str) else it, passed_set, reopened_set),
        )
    ]
    acc_val = payload.get("acceptance")
    if isinstance(acc_val, list):
        for item in acc_val:
            it_hyd = _rehydrate_cmd_str(item, cmd_set) if isinstance(item, str) else item
            ck = _item_check_key(it_hyd)
            if not isinstance(item, dict) or (_is_passed_check(item) and not (reopened_set and ck in reopened_set)):
                continue
            ln_a = _non_pass_line(it_hyd, passed_set, reopened_set)
            if ln_a:
                raw_rem.append(_rehydrate_cmd_str(ln_a, cmd_set))
    rem_lines = _dedupe_check_lines([*raw_rem, *reopened_extra])
    acc_lines = _dedupe_check_lines([
        _rehydrate_cmd_str(ln, cmd_set)
        for ln in _collect_lines(
            payload.get("acceptance"),
            lambda it: _non_pass_line(_rehydrate_cmd_str(it, cmd_set) if isinstance(it, str) else it, passed_set, reopened_set),
        )
    ])
    full_acc_lines = _dedupe_check_lines([
        _rehydrate_cmd_str(ln, cmd_set)
        for ln in _collect_fields(
            payload, ("canonicalAcceptance", "canonical_acceptance", "fullAcceptance", "full_acceptance", "omittedAcceptance", "omitted_acceptance"),
            lambda it: _non_pass_line(_rehydrate_cmd_str(it, cmd_set) if isinstance(it, str) else it, passed_set, reopened_set),
        )
    ])
    rem_primary = rem_lines[:MAX_ACCEPTANCE_ITEMS]
    acc_primary = _dedupe_check_lines(acc_lines, set(rem_primary))[:MAX_ACCEPTANCE_ITEMS]
    primary_unique = {_flatten_check_line(x) for x in rem_primary} | {_flatten_check_line(x) for x in acc_primary}
    all_unique = _dedupe_check_lines([*full_acc_lines, *acc_lines, *rem_lines])
    overflow_items = [item for item in all_unique if _flatten_check_line(item) not in primary_unique]
    auto_omitted = len(overflow_items)
    omitted_raw = payload.get("omittedAcceptanceCount")
    omitted_cnt = max(auto_omitted, int(omitted_raw) if isinstance(omitted_raw, int) and omitted_raw > 0 else 0)
    next_open_raw = _dedupe_check_lines([
        _rehydrate_cmd_str(ln, cmd_set)
        for ln in _collect_fields(
            payload, ("nextCheck", "next_check"),
            lambda it: _non_pass_line(_rehydrate_cmd_str(it, cmd_set) if isinstance(it, str) else it, passed_set, reopened_set),
        )
    ])
    if omitted_cnt > 0:
        if next_open_raw:
            overflow_meta = [
                f"omittedAcceptance={omitted_cnt} (nextCheckSig={len(next_open_raw)}:00000000; check fullAcceptance/planRef)"
            ]
        else:
            overflow_meta = [f"omittedAcceptance={omitted_cnt} (check fullAcceptance/planRef)"]
    else:
        overflow_meta = []
    next_open_set = {_flatten_check_line(x) for x in next_open_raw}
    rem_shown = [ln for ln in rem_primary if _flatten_check_line(ln) not in next_open_set]
    acc_shown = [ln for ln in acc_primary if _flatten_check_line(ln) not in next_open_set]
    next_check_lines = [f"nextCheck={ln}" for ln in next_open_raw]
    overflow_lines = [f"overflow={ln}" for ln in overflow_items if _flatten_check_line(ln) not in next_open_set]
    candidates = (
        ("BASE:", ((_labeled_value(payload.get("fullAcceptanceRef"), "fullAcceptanceRef"), True, MAX_ACCEPTANCE_ITEMS, "core_ref"),
                    (_labeled_value(payload.get("planRef"), "planRef"), True, MAX_ACCEPTANCE_ITEMS, "core_ref"),
                    (_labeled_value(payload.get("baseCommit"), "baseCommit"), True, MAX_ACCEPTANCE_ITEMS, "base_commit"),
                    (_labeled_value(payload.get("target"), "target"), False, MAX_ACCEPTANCE_ITEMS, "other"))),
        ("CAUSE:" if cause else "EVIDENCE:", ((cause, False, MAX_ACCEPTANCE_ITEMS, "other"), (evidence, False, MAX_ACCEPTANCE_ITEMS, "other"))),
        ("HASHES:", ((_collect_fields(payload, _HASH_KEYS, _strict_hash_line), True, MAX_ACCEPTANCE_ITEMS, "other"),)),
        ("ARTIFACTS:", ((_collect_fields(payload, _ARTIFACT_KEYS, _artifact_line), True, MAX_ACCEPTANCE_ITEMS, "other"),)),
        ("DO-NOT-REPEAT:", ((collect_failed_approaches(payload), False, MAX_ACCEPTANCE_ITEMS, "other"),)),
        ("REMAINING:", ((rem_shown, False, MAX_ACCEPTANCE_ITEMS, "direct_chk"),
                         (next_check_lines, False, None, "next_chk"),
                         (overflow_meta, True, MAX_ACCEPTANCE_ITEMS, "omitted_meta"),
                         (overflow_lines, False, None, "overflow_chk"))),
        ("ACCEPTANCE:", ((acc_shown, False, MAX_ACCEPTANCE_ITEMS, "direct_chk"),)),
    )
    blocks = [(label, groups) for label, groups in candidates if any(grp[0] for grp in groups)]
    return _render_blocks(head, blocks, limit, next_items=next_open_raw, omitted_cnt=omitted_cnt)


def reallocation_recommendation(payload, reason):
    access = str(payload.get("access") or "").strip().lower().replace("_", "-")
    role = str(payload.get("role") or "").strip().lower()
    if access in ("edit", "write", "verify", "verification") or role in ("verify", "sol-verifier", "verifier"):
        target = "SOL62_FALLBACK"
    elif access in ("read-only", "readonly"):
        target = "ANTIGRAVITY_READONLY"
    elif payload.get("allowed_paths"):
        target = "SOL62_FALLBACK"
    else:
        target = "DEFER_COOLDOWN"
    return {"target": target, "retryAllowed": False, "reason": reason}


def decide(payload):
    codes, tokens = _classify_signals(_iter_reason_values(payload))
    blocked_codes = codes & STOP_CODES
    if blocked_codes or tokens & STOP_TOKENS:
        reason = f"http_{min(blocked_codes)}" if blocked_codes else "usage_limit"
        return {"action": "STOP_NO_RETRY",
                "reallocationRecommendation": reallocation_recommendation(payload, reason)}
    atif_signals = _atif_pollution_signals(payload)
    if tokens & POLLUTION_TOKENS or atif_signals:
        out = {
            "action": "FRESH_SPEC",
            "replaces": payload.get("previousRunId") or payload.get("replaces"),
            "compressedContext": build_compressed_context(payload),
        }
        if atif_signals:
            out["signals"] = atif_signals
        return out
    return {"action": "KEEP"}


def main(argv):
    src = argv[1] if len(argv) > 1 else "-"
    if src == "-":
        raw = sys.stdin.read()
    else:
        with open(src, "r", encoding="utf-8") as f:
            raw = f.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"invalid JSON input: {exc}", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print("input JSON must be an object", file=sys.stderr)
        return 2
    print(json.dumps(decide(payload), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
