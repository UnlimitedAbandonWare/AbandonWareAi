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
        [--tool-summary]                (bounded, aggregate-only shell tool report)
        [--sol-amplification]           (SOL-vs-Devin amplification section only;
                                         the same block is embedded in every report)
        [--pretty]

Never prints secret VALUES: hold samples keep only file/line/pattern-name
fields; matched text is never echoed back.
"""
import argparse
import hashlib
import heapq
import json
import ntpath
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    from .session_evidence_cache import AnalysisCache, CACHE_DIR, digest, merge_counts, plain_file_stat, tool_outcomes
except ImportError:
    from session_evidence_cache import AnalysisCache, CACHE_DIR, digest, merge_counts, plain_file_stat, tool_outcomes

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    # nmb1110: best-effort — cp949 콘솔에서 깨짐 방지용 재설정; 실패해도 출력은 진행됨
    except (AttributeError, ValueError, OSError):
        pass

_NMB_WARNED = set()  # (func, exc_type, note) — 동일 삼킴의 stderr 홍수 방지


def _nmb_warn(func, exc, note=""):
    """삼켜지던 실패를 위로 보이게 하는 stderr 한 줄: [NMB] <함수>: <예외타입>: <메시지 80자>."""
    key = (func, type(exc).__name__, str(note)[:40])
    if key in _NMB_WARNED:
        return
    _NMB_WARNED.add(key)
    msg = str(exc)
    if len(msg) > 80:
        msg = msg[:77] + "..."
    suffix = (" [%s]" % str(note)[:40]) if note else ""
    print("[NMB] %s: %s: %s%s" % (func, type(exc).__name__, msg, suffix),
          file=sys.stderr)

# --- signatures in observed tool output --------------------------------------
TRUNC_TOKEN_RE = re.compile(rb"Warning: truncated output \(original token count: (\d+)\)")
TRUNC_LEN_RE = re.compile(rb"\[truncated, original length (\d+)\]")
REASON_RE = re.compile(rb'"(?:reason|firstBlockingRule)":\s*"([^"\\]{1,120})"')
REPORT_REASON_CODES = frozenset((
    "uaw_brief_gate", "source-lease-drift", "secret-pattern", "index-lock",
    "target-path-invalid", "lease-conflict", "pc_codex_cap", "permission-denied",
))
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

FILENAME_DATE = re.compile(r"rollout-(\d{4})-(\d{2})-(\d{2})T")

# --- CommandExecution(item_completed) per-script friction --------------------
SCRIPT_NAME_RE = re.compile(
    r"(scripts[\\/][\w.\-]+\.(?:py|ps1|cmd|bat)|__patch_drop__[\\/][\w.\-]+\.(?:py|ps1)"
    r"|run[\\/]g2-runtime[\\/]manage\.py|[\w.\-]+\.(?:bat|cmd))\b", re.IGNORECASE)
SCRIPT_PATH_RE = re.compile(r"(?:[A-Za-z]:)?[\\/]*(?:[\w .()&-]+[\\/])*[\w .()&-]+\.(?:py|ps1|cmd|bat)",
                            re.IGNORECASE)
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
TOOL_FAMILIES = {
    "rg": "rg", "git": "git", "python": "python", "python3": "python", "py": "python",
    "node": "node", "npm": "node", "npx": "node", "gradlew": "gradle", "gradle": "gradle",
    "powershell": "powershell", "pwsh": "powershell", "get-content": "powershell",
    "get-childitem": "powershell", "get-item": "powershell", "test-path": "powershell",
    "get-command": "powershell", "get-ciminstance": "powershell",
}
COMMAND_HEAD = re.compile(r"""^\s*(?:&\s+)?(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s;&|]+))(?=\s|$)""")
SPRING_CYCLE_TOOLS = {
    "gradle": "gradle", "gradlew": "gradle", "gradle.bat": "gradle",
    "gradlew.bat": "gradle", "gradle.cmd": "gradle", "gradlew.cmd": "gradle",
    "gradle_truth_gate.ps1": "gradle", "agent_port_lease.py": "portLease",
    "safe_service_port_ctl.py": "portLease", "build_freshness_probe.py": "buildFreshnessProbe",
    "start-rag.bat": "restartReload", "close-rag.bat": "restartReload",
    "reload-rag.bat": "restartReload", "dev_reload.ps1": "restartReload",
    "smoke_isolated_jar.py": "smokeIsolatedJar",
    "chat_patch_verify_cycle.py": "deployCycle",
    "vibe_chat_refresh.py": "deployCycle",
    "vibe_chat_autorefresh.py": "deployCycle",
    "run/g2-runtime/manage.py": "restartReload",
    "rag_reflect_orchestrator.py": "reflectionOrchestrator",
    "rag_reflection_queue.py": "reflectionQueue",
    "rag_reflection_verifier.py": "reflectionVerify",
    "browser_verify_receipt.py": "browserVerifyReceipt",
}
SPRING_CYCLE_PATH_TOOLS = {
    key.replace("\\", "/").lower(): value
    for key, value in SPRING_CYCLE_TOOLS.items() if "/" in key or "\\" in key
}
SPRING_CYCLE_BASENAME_TOOLS = {
    key.lower(): value for key, value in SPRING_CYCLE_TOOLS.items()
    if "/" not in key and "\\" not in key
}
SPRING_CYCLE_CATEGORIES = tuple(sorted(set(SPRING_CYCLE_TOOLS.values())))
SPRING_CYCLE_STATUS_ACTIONS = frozenset(("status", "peek", "check-window"))
SPRING_CYCLE_DRY_RUN_FLAGS = frozenset(("--dry-run", "-whatif"))

# --- SOL 6.2 token-to-work amplification --------------------------------------
POLL_CALL_NAMES = frozenset(
    ("wait", "wait_agent", "sleep", "devin_sub_wait", "devin_sub_wait_batch"))
DOC_PATH_RE = re.compile(
    r"([\w.\-/\\]*[\w.\-]+\.(?:md|markdown|txt|adoc|rst|log))\b", re.IGNORECASE)
DOC_READ_CMD_RE = re.compile(
    r"\b(?:get-content|gc|cat|type|more|select-string|findstr)\b|\.read_text\s*\(",
    re.IGNORECASE)


def _parse_ts(value):
    """rollout 레코드 상단 timestamp(ISO-8601) -> epoch 초 또는 None."""
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _doc_targets(command_text):
    """문서 읽기 명령의 정규화 대상 집합(/ 구분·소문자·선행 ./ 제거)."""
    if not DOC_READ_CMD_RE.search(command_text or ""):
        return set()
    targets = set()
    for match in DOC_PATH_RE.finditer(command_text):
        target = match.group(1).strip("\"'").replace("\\", "/").lower().lstrip("./")
        if target:
            targets.add(target)
    return targets


def mcp_server_family(server):
    name = (server.casefold().replace("-", "_").removeprefix("mcp__")
            if isinstance(server, str) else "")
    return MCP_TOOL_FAMILIES.get(name, "other-mcp")


def command_family(command):
    if not command:
        return "other"
    first = ntpath.basename(str(command[0])).lower().removesuffix(".exe")
    if first not in ("powershell", "pwsh", "cmd") or len(command) == 1:
        return TOOL_FAMILIES.get(first.removesuffix(".cmd").removesuffix(".bat"), "other")
    if str(command[-2]).lower() not in ("-command", "-c", "/c"):
        return TOOL_FAMILIES.get(first, "other")
    shell_text = str(command[-1])
    match = COMMAND_HEAD.match(shell_text)
    if not match or shell_text.lstrip().startswith(("'", '"')):
        return "other"
    head = ntpath.basename(next(value for value in match.groups() if value)).lower()
    return TOOL_FAMILIES.get(re.sub(r"\.(?:exe|cmd|bat)$", "", head), "other")


RG_READONLY_PIPELINE_HEADS = frozenset((
    "select-object", "select", "where-object", "where",
    "measure-object", "measure", "convertfrom-json"))


def _split_pipeline_segments(text):
    """Split a shell line on unquoted single pipe characters.

    Returns None when a shell '||' operator (or another ambiguous pipe shape)
    is present. Quotes and PowerShell backtick escapes are honored so regex
    literals containing '|' do not look like pipeline boundaries."""
    segments = []
    buf = []
    quote = None
    invalid = False
    saw_pipe = False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                quote = None
            elif ch == "`" and quote == '"' and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
                continue
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "|":
            adjacent = ((i + 1 < n and text[i + 1] == "|")
                        or (i > 0 and text[i - 1] == "|"))
            if adjacent:
                invalid = True
            segments.append("".join(buf))
            buf = []
            saw_pipe = True
            i += 1
            continue
        buf.append(ch)
        i += 1
    segments.append("".join(buf))
    if invalid or not saw_pipe and len(segments) != 1:
        return None
    return segments


def _readonly_pipeline_head(text):
    """Return (rg head segment, saw-read-only-pipeline), or (None, True).

    Only a fixed set of non-writing PowerShell pipeline consumers is treated
    as part of the search. Any other downstream stage keeps the old
    conservative no-match behavior."""
    segments = _split_pipeline_segments(str(text))
    if segments is None:
        return None, True
    if len(segments) == 1:
        return segments[0], False
    for segment in segments[1:]:
        if not segment.strip() or re.search(r"[\r\n;&<>`$()%!]", segment):
            return None, True
        words = _shell_words(segment)
        while words and _unquote_arg(words[0]).lower() in ("&", "."):
            words.pop(0)
        if not words:
            return None, True
        head = ntpath.basename(_unquote_arg(words[0])).lower().removesuffix(".exe")
        if head not in RG_READONLY_PIPELINE_HEADS:
            return None, True
    return segments[0], True


def _rg_search(command):
    """Extract one rg search, including a read-only PowerShell pipeline."""
    if not command:
        return None
    executable = ntpath.basename(str(command[0])).lower().removesuffix(".exe")
    pipeline = False
    if executable == "rg":
        args = command[1:]
        faithful_exit = True
    elif executable in ("powershell", "pwsh", "cmd"):
        if len(command) < 3 or str(command[-2]).lower() not in ("-command", "-c", "/c"):
            return None
        text = str(command[-1])
        # cmd /c propagates rg's real exit code; a bare pwsh -Command line does
        # not (rg exit>=2 collapses to 1), so unforwarded searches only qualify
        # when rg cannot hide its own error output behind --no-messages.
        faithful_exit = executable == "cmd"
        if executable != "cmd":
            forwarding = re.search(r";[ \t]*exit[ \t]+\$LASTEXITCODE[ \t]*$", text, re.IGNORECASE)
            if forwarding is not None:
                faithful_exit = True
                text = text[:forwarding.start()]
            text, pipeline = _readonly_pipeline_head(text)
            if text is None:
                return None
        if re.search(r"[\r\n;&|<>`$()%!]", text.lstrip().removeprefix("&")):
            return None
        head = COMMAND_HEAD.match(text)
        if head is None:
            return None
        program = ntpath.basename(next(value for value in head.groups() if value)).lower()
        if program not in ("rg", "rg.exe"):
            return None
        args = _shell_words(text[head.end():])
    else:
        return None
    return args, faithful_exit, pipeline


def is_plain_rg_search(command):
    """Recognize single rg searches with no quiet assertion or masked shell error."""
    invocation = _rg_search(command)
    if invocation is None:
        return False
    args, faithful_exit, _pipeline = invocation
    for arg in args:
        bare = _unquote_arg(arg).lower()
        if bare == "--quiet" or re.fullmatch(r"-[a-z]*q[a-z]*", bare):
            return False
        if not faithful_exit and bare == "--no-messages":
            return False
    return True


def _verified_native_rg_no_match(command, args, item, payload):
    """Confirm native rg with explicit --no-config, a pattern, and a verifiable local path."""
    if ntpath.basename(str(command[0])).lower() not in ("rg", "rg.exe"):
        return False
    operands = []
    options = True
    has_no_config = False
    for arg in args:
        if options and arg == "--":
            options = False
        elif options and arg.startswith("-"):
            if arg == "--no-config":
                has_no_config = True
            elif arg not in ("-n", "--line-number", "-F", "--fixed-strings",
                             "-i", "--ignore-case", "-S", "--smart-case"):
                return False
        else:
            operands.append(arg)
    if not has_no_config:
        return False
    if len(operands) != 2 or not operands[0] or operands[1] in ("", "-"):
        return False
    target = Path(operands[1])
    if not target.is_absolute():
        cwd = item.get("cwd") or payload.get("cwd")
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            return False
        target = Path(cwd) / target
    if target.drive.startswith("\\"):
        return False
    try:
        return target.exists()
    except OSError:
        return False


def file_date(path, *, warn=True):
    m = FILENAME_DATE.search(path.name)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError as exc:
        if warn:
            _nmb_warn("file_date", exc, path.name)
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
        except ValueError as exc:
            _nmb_warn("parse_since", exc, text[:40])
            return None
    if re.fullmatch(r"\d+", text):
        return date.today() - timedelta(days=max(0, int(text) - 1))
    _nmb_warn("parse_since", ValueError("unrecognized --since value"), text[:40])
    return None


def _redact(text):
    masked = CREDENTIAL_HEADER_RE.sub("***", str(text or ""))
    masked = BEARER_VALUE_RE.sub("***", masked)
    return SECRET_TEXT_RE.sub("***", masked)[:160]


def _norm_script_name(match):
    return match.group(1).replace("/", "\\").lower()


def _valid_script_match(text, match):
    """Filter path-ambiguous regex hits inside one command word.

    The G2 manager has a generic manage.py basename; accept only the canonical
    relative path (optionally ./-prefixed) or an absolute/UNC path ending in
    run/g2-runtime/manage.py, not a nested relative lookalike."""
    if _norm_script_name(match) != "run\\g2-runtime\\manage.py":
        return True
    prefix = str(text)[:match.start()].replace("\\", "/").lstrip("&")
    if prefix in ("", "./"):
        return True
    return bool(re.match(r"^(?:[A-Za-z]:/|//)", prefix))


def _unquote_arg(token):
    text = str(token).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def _shell_words(text):
    """quote-aware 공백 분리 — 따옴표 안의 공백·세퍼레이터를 한 단어로 유지한다."""
    words = []
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i] in " \t":
            i += 1
        if i >= n:
            break
        start = i
        quote = None
        while i < n:
            ch = text[i]
            if quote is not None:
                if ch == quote:
                    if i + 1 < n and text[i + 1] == quote:
                        i += 2
                        continue
                    quote = None
                i += 1
                continue
            if ch in "\"'":
                quote = ch
                i += 1
                continue
            if ch in " \t":
                break
            i += 1
        words.append(text[start:i])
    return words


def _shell_pieces(text):
    """따옴표 밖 셸 세퍼레이터로 (조각, 앞세퍼레이터) 목록을 만든다.

    sep 종류: 'start' | 'stmt' (; | 개행 공백감싼 &) | '&&' | '||' |
    '(' | ')' | '{' | '}'. 'stmt'는 새 statement 경계(파이프·cmd & 포함),
    '&&'/'||'는 같은 statement 안의 and-or 연산자, 괄호·브레이스는 하위
    표현식 조각이다."""
    pieces = []
    buf = []
    i, n = 0, len(text)
    quote = None
    sep = "start"
    while i < n:
        ch = text[i]
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                quote = None
            elif ch == "`" and quote == '"':
                if i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                    continue
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            pieces.append(("".join(buf), sep))
            buf, sep = [], "stmt"
            i += 1
            continue
        if ch in "\r\n":
            if ch == "\r" and i + 1 < n and text[i + 1] == "\n":
                i += 1
            pieces.append(("".join(buf), sep))
            buf, sep = [], "stmt"
            i += 1
            continue
        if ch == "|":
            if i + 1 < n and text[i + 1] == "|":
                pieces.append(("".join(buf), sep))
                buf, sep = [], "||"
                i += 2
            else:
                pieces.append(("".join(buf), sep))
                buf, sep = [], "stmt"
                i += 1
            continue
        if ch == "&":
            if i + 1 < n and text[i + 1] == "&":
                pieces.append(("".join(buf), sep))
                buf, sep = [], "&&"
                i += 2
                continue
            prev = text[i - 1] if i > 0 else " "
            nxt = text[i + 1] if i + 1 < n else " "
            if prev in " \t" and nxt in " \t":
                pieces.append(("".join(buf), sep))
                buf, sep = [], "stmt"
                i += 1
                continue
            buf.append(ch)
            i += 1
            continue
        if ch in "(){}":
            pieces.append(("".join(buf), sep))
            buf, sep = [], ch
            i += 1
            continue
        buf.append(ch)
        i += 1
    pieces.append(("".join(buf), sep))
    return pieces


def _command_kind(head_raw):
    """헤드 토큰이 인터프리터/셸이면 계열을, 아니면 None을 돌려준다."""
    head = _unquote_arg(head_raw)
    base = ntpath.basename(head).lower()
    for suffix in (".exe", ".com", ".cmd", ".bat"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    if re.fullmatch(r"(?:pythonw?|py)[\d.]*", base):
        return "python"
    if base in ("pwsh", "powershell"):
        return "powershell"
    if base == "cmd":
        return "cmd"
    if base in ("sh", "bash", "zsh", "dash"):
        return "sh"
    return None


def _script_refs_in_word(word):
    """Keep the literal invocation path alongside its legacy aggregation label."""
    path = _unquote_arg(word)
    if not SCRIPT_PATH_RE.fullmatch(path):
        return []
    for match in SCRIPT_NAME_RE.finditer(path):
        if match.end() == len(path) and _valid_script_match(path, match):
            return [(_norm_script_name(match), path)]
    return [(None, path)]


# 인터프리터 플래그 표: 값이 따로 오는 스위치(다음 단어를 건너뛴다).
_INTERP_VALUE_FLAGS = {
    "python": frozenset(("-w", "-x")),
    "powershell": frozenset((
        "-executionpolicy", "-ep", "-wd", "-workingdirectory", "-windowstyle",
        "-config", "-configurationname", "-settingsfile", "-inputformat",
        "-outputformat", "-custompipename", "-psconsolefile")),
    "cmd": frozenset(),
    "sh": frozenset(("--rcfile", "--init-file", "-o")),
}


def _script_refs_in_text(text, depth=0):
    """명령 문자열 전체에서 호출된 스크립트명을 뽑는다(세퍼레이터·재귀 인식)."""
    if depth > 3 or not text:
        return []
    names = []
    for piece, sep in _shell_pieces(str(text)):
        # ')' '}' 조각은 부모 인자 연속/키워드이므로 새 호출이 아니다.
        if sep in (")", "}"):
            continue
        names += _simple_command_refs(piece, depth)
    return names


def _simple_command_refs(piece, depth):
    """단순 명령 하나(세퍼레이터 없음)에서 호출 스크립트명을 뽑는다."""
    words = _shell_words(piece)
    while words and _unquote_arg(words[0]).lower() in ("&", ".", "&&", "||"):
        words.pop(0)
    if not words:
        return []
    names = _script_refs_in_word(words[0])
    kind = _command_kind(words[0])
    if kind is None:
        low = _unquote_arg(words[0]).lower()
        if low in ("iex", "invoke-expression"):
            return names + _script_refs_in_text(
                " ".join(_unquote_arg(w) for w in words[1:]), depth + 1)
        if low in ("call", "start"):
            for w in words[1:]:
                wl = _unquote_arg(w).lower()
                if wl.startswith("-") or wl.startswith("/"):
                    continue
                return names + _script_refs_in_word(w)
        return names
    value_flags = _INTERP_VALUE_FLAGS[kind]
    i = 1
    while i < len(words):
        wl = _unquote_arg(words[i]).lower()
        if wl == "--":
            if i + 1 < len(words):
                names += _script_refs_in_word(words[i + 1])
            return names
        if kind == "python" and wl in ("-c", "-m"):
            return names
        if kind == "powershell":
            if wl in ("-command", "-c"):
                return names + _script_refs_in_text(
                    " ".join(_unquote_arg(w) for w in words[i + 1:]), depth + 1)
            if wl in ("-encodedcommand", "-ec"):
                return names
            if wl == "-file":
                if i + 1 < len(words):
                    names += _script_refs_in_word(words[i + 1])
                return names
        if kind == "cmd" and wl in ("/c", "/k"):
            return names + _script_refs_in_text(
                " ".join(_unquote_arg(w) for w in words[i + 1:]), depth + 1)
        if kind == "sh" and wl in ("-c", "-lc", "-ic"):
            return names + _script_refs_in_text(
                " ".join(_unquote_arg(w) for w in words[i + 1:]), depth + 1)
        if wl.startswith("-") or (kind == "cmd" and len(wl) > 1 and wl.startswith("/")):
            i += 2 if wl in value_flags else 1
            continue
        # 첫 번째 위치 인자 = 실행 스크립트; 이후 인자는 그 스크립트의 argv(mention).
        names += _script_refs_in_word(words[i])
        return names
    return names


def script_names(command_text):
    """명령 문자열에서 '호출된' repo 스크립트 상대경로/배치명을 정규화해 뽑는다.

    인터프리터 인자(python -B, pwsh -File)·호출 연산자(.\\, &, .) 위치의
    스크립트만 호출로 인정하고, rg/Get-Content/git diff 등의 인자로 언급된
    경로는 제외한다. 복합 명령(; && || | () {})은 세그먼트별로 해석한다."""
    return list(dict.fromkeys(name for name, _ in _script_refs_in_text(command_text) if name))


def _command_names_text(cmd_list):
    """스크립트 호출 추출용 명령 표면: 셸 -Command/-c//c 페이로드 또는 argv join."""
    if len(cmd_list) <= 1:
        return str(cmd_list[0]) if cmd_list else ""
    first = ntpath.basename(str(cmd_list[0])).lower().removesuffix(".exe")
    if first in ("powershell", "pwsh", "cmd") and len(cmd_list) > 1 \
            and str(cmd_list[-2]).lower() in ("-command", "-c", "/c"):
        return str(cmd_list[-1])
    words = map(str, cmd_list)
    return " ".join(f'"{word}"' if re.search(r"\s", word) and word == _unquote_arg(word)
                    and '"' not in word else word for word in words)


def _failure_blame_names(text):
    """실패 시 blame 대상 스크립트명 집합: 마지막 statement의 &&/|| 꼬리.

    exit_code는 마지막 실행 statement의 종료코드만 반영하므로 앞선
    statement 실패는 batch 의미상 가려진다(blend). 마지막 statement 안에서는
    &&/|| left-fold를 모두 시뮬레이션해 '반드시 실패한' segment(주로 || 왼쪽
    피연산자)와 '마지막 segment'를 blame한다. 순수 && 모호 체인에서는
    trailing segment를 선택한다 — 관측된 batch 패턴(마지막 명령이 exit
    code를 만든다)과 일치시키기 위함이다."""
    pieces = _shell_pieces(str(text or ""))
    last_idx = 0
    for idx, (_, sep) in enumerate(pieces):
        if sep == "stmt":
            last_idx = idx
    segs = []
    ops = []
    for piece, sep in pieces[last_idx:]:
        if sep in ("&&", "||"):
            segs.append([])
            ops.append(sep)
        elif not segs:
            segs.append([])
            ops.append("start")
        segs[-1].append((piece, sep))
    seg_names = []
    for seg in segs:
        names = []
        for piece, sep in seg:
            if sep in (")", "}"):
                continue
            names.extend(name for name, _ in _simple_command_refs(piece, 0) if name)
        seg_names.append(names)
    n = len(segs)
    if n == 0:
        return set()
    if n > 12:
        return set(seg_names[-1])
    must_fail = None
    satisfying = 0
    for mask in range(1 << n):
        acc = None
        failed_idx = set()
        for i in range(n):
            if i == 0:
                runs = True
            elif ops[i] == "&&":
                runs = acc == 0
            else:
                runs = acc == 1
            if runs:
                status = 1 if (mask >> i) & 1 else 0
                acc = status
                if status:
                    failed_idx.add(i)
        if acc == 1:
            satisfying += 1
            must_fail = failed_idx if must_fail is None else (must_fail & failed_idx)
    if not satisfying or must_fail is None:
        return set(seg_names[-1])
    blame_idx = set(must_fail)
    blame_idx.add(n - 1)
    out = set()
    for i in blame_idx:
        out.update(seg_names[i])
    return out


RATE_LIMIT_REASONS = (
    "account_cooldown_wait", "model_cooldown_wait", "free_recovery_wait",
    "recovery_probe_drain_wait", "rate_limit_no_replay",
)
RATE_LIMIT_DIAGNOSTIC_RE = re.compile(
    r"^(?:(?:error|agent error|provider error)\s*:\s*)*(?:"
    r"(?:reached free model rate limit|rate limit exceeded)(?=$|[.,:(])"
    r"|(?:http(?:/\d+(?:\.\d+)?)?(?: error)?"
    r"|(?:unexpected |(?:api )?request failed with )?status(?: code)?"
    r"|provider responded with)(?:\s*[:=]\s*|\s+)429"
    r"(?:\s+too many requests)?(?=$|\s*[:.,(-])"
    r"|retry-after(?: (?:retry )?(?:budget|retries))? exhaust(?:ed|ion)\b"
    r")", re.IGNORECASE)
RATE_LIMIT_REASON_RE = re.compile(
    r"^(?:error\s*:\s*)?(?:(?:reason|holdReason)\s*[:=]\s*)?("
    + "|".join(RATE_LIMIT_REASONS) + r")$", re.IGNORECASE)
MARKDOWN_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")


def _rate_limit_receipt(output):
    if not output.startswith("{"):
        return False
    try:
        receipt = json.loads(output)
    except (ValueError, RecursionError):
        return False
    error = receipt.get("error")
    for record in (receipt, error):
        if not isinstance(record, dict) or record.get("ok") is True:
            continue
        if any(record.get(key) in RATE_LIMIT_REASONS for key in ("reason", "holdReason")):
            return True
        if any(record.get(key) in (429, "429")
               for key in ("status", "statusCode", "status_code", "httpStatus", "code")):
            return True
        fields = ("message",) if record is error else ("error",)
        if any(isinstance(record.get(key), str)
               and RATE_LIMIT_DIAGNOSTIC_RE.match(record[key].lstrip()) for key in fields):
            return True
    return False


def _has_rate_limit_failure(output):
    output = (output or "").strip()
    if _rate_limit_receipt(output):
        return True
    # Ignore diagnostic examples pasted as fenced source or Markdown.
    fence = ""
    for line in output.splitlines():
        line = line.strip()
        marker = MARKDOWN_FENCE_RE.match(line)
        if fence:
            if line.startswith(fence) and not line.rstrip(fence[0]):
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        if (RATE_LIMIT_DIAGNOSTIC_RE.match(line)
                or RATE_LIMIT_REASON_RE.fullmatch(line)
                or _rate_limit_receipt(line)):
            return True
    return False


def classify_failure(stderr, stdout):
    blob = (stderr or "") + "\n" + (stdout or "")
    if ARGS_ERROR_RE.search(blob):
        return "usage-error"
    if ENCODING_RE.search(blob):
        return "encoding"
    if re.search(r"\bParserError\b", blob, re.IGNORECASE):
        return "shell-parse"
    if re.search(r"access (?:is )?denied|permission denied|os error 5\b|액세스가 거부", blob, re.IGNORECASE):
        return "permission-denied"
    if re.search(
        r'\b(?:lease[- ](?:conflict|drift|blocked)|source-target-overlap)\b'
        r'|"(?:targetConflict|leaseConflict)"\s*:\s*\{\s*"allowed"\s*:\s*false\b'
        r'|\[source-edit-session\]\[status\]\s+conflictingCount=[1-9][0-9]*\b',
        blob,
        re.IGNORECASE,
    ):
        return "lease-conflict"
    if _has_rate_limit_failure(stderr) or _has_rate_limit_failure(stdout):
        return "rate-limit"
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


def spring_cycle_rows():
    return {name: {"calls": 0, "failures": 0, "retries": 0}
            for name in SPRING_CYCLE_CATEGORIES}


def _spring_cycle_base_category(name):
    normalized = str(name).replace("\\", "/").lower().lstrip("./")
    if normalized in SPRING_CYCLE_PATH_TOOLS:
        return SPRING_CYCLE_PATH_TOOLS[normalized]
    return SPRING_CYCLE_BASENAME_TOOLS.get(ntpath.basename(normalized))


def _spring_cycle_command_mode(command):
    words = []
    for piece, _sep in _shell_pieces(str(command or "")):
        words.extend(_unquote_arg(word).strip().lower()
                     for word in _shell_words(piece))
    if any(word in SPRING_CYCLE_DRY_RUN_FLAGS or word.startswith("--dry-run=")
           for word in words):
        return "DryRun"
    if any(word in SPRING_CYCLE_STATUS_ACTIONS for word in words):
        return "Status"
    return ""


def _record_spring_cycle(rows, session, command, names, blame_names, family, failed,
                         kpi_state=None, observations=None):
    categories = {_spring_cycle_base_category(name) for name in names} - {None}
    failures = {_spring_cycle_base_category(name) for name in blame_names} - {None}
    if family == "gradle":
        categories.add("gradle")
        if failed and "gradle" not in failures and len(_shell_pieces(command)) == 1:
            failures.add("gradle")
    if not categories:
        return
    mode = _spring_cycle_command_mode(command)
    if mode:
        if observations is not None:
            for category in categories:
                row = observations.setdefault(category + mode, {"calls": 0, "failures": 0})
                row["calls"] += 1
                row["failures"] += int(failed and category in failures)
        return
    # Keep one prior failure fingerprint per category and session. Intervening
    # diagnostics preserve it, while a different invocation of that tool clears it.
    fingerprint = hashlib.sha256(command.encode("utf-8", "replace")).digest()
    previous = session.setdefault("spring_cycle_failures", {})
    for category in categories:
        row = rows[category]
        was_retry = previous.get(category) == fingerprint
        category_failed = failed and category in failures
        row["calls"] += 1
        row["retries"] += int(was_retry)
        if kpi_state is not None and was_retry:
            kpi_state[category]["retryCalls"] += 1
            kpi_state[category]["retrySuccesses"] += int(not category_failed)
        if category_failed:
            row["failures"] += 1
            previous[category] = fingerprint
        else:
            previous.pop(category, None)


def _role_task_fit_signals(shell, mcp, spring):
    """Group allowlisted tool patterns by observed outcome, with a two-call floor."""
    signals = {"highFailure": {}, "highSuccess": {}, "mixedOrSparse": {}}
    for surface, rows, failure_key in (("shell", shell, "failed"), ("mcp", mcp, "failed"),
                                       ("spring", spring, "failures")):
        for name, row in sorted(rows.items()):
            calls, failed = row["calls"], row[failure_key]
            if not calls:
                continue
            succeeded = calls - failed
            group = "mixedOrSparse"
            if calls >= 2 and 2 * failed >= calls:
                group = "highFailure"
            elif calls >= 2 and 4 * succeeded >= 3 * calls:
                group = "highSuccess"
            signals[group][f"{surface}:{name}"] = {"calls": calls, "failed": failed, "succeeded": succeeded}
    return signals


def _close_repeat_run(session, out):
    if session.get("run_len", 0) >= 2 and session.get("last_row") is not None:
        session["last_row"]["repeat_runs"] += 1
        out["script_calls"]["repeat_runs"] += 1
    session["run_len"] = 0


def record_command_exec(payload, item, out, session):
    """item_completed/CommandExecution 한 건을 스크립트별 마찰 지표로 집계."""
    st = out["script_calls"]
    summary = out.get("tool_summary")
    cmd_list = item.get("command") or []
    if not isinstance(cmd_list, list):
        cmd_list = [cmd_list] if isinstance(cmd_list, str) else []
    cmd_text = str(cmd_list[-1]) if cmd_list else ""
    names_text = _command_names_text(cmd_list)
    refs = _script_refs_in_text(names_text)
    names = list(dict.fromkeys(name for name, _ in refs if name))
    if refs and summary is None:
        cwd = item.get("cwd") or payload.get("cwd") or session.get("_cwd")
        cwd = cwd if isinstance(cwd, str) else None
        st.setdefault("_script_refs", Counter()).update(
            (name, path, cwd) for name, path in set(refs))
    failed = item.get("status") == "failed"
    dur = item.get("duration") or {}
    try:
        secs = float(dur.get("secs") or 0) + float(dur.get("nanos") or 0) / 1e9
    except (AttributeError, TypeError, ValueError) as exc:
        out.setdefault("counters", Counter())["duration_parse_fail"] += 1
        if summary is None:
            _nmb_warn("record_command_exec", exc)
        secs = 0.0
    stdout = str(item.get("stdout") or "")[:4000]
    stderr = str(item.get("stderr") or "")[:4000]
    observed_stdout = stdout
    if not stdout and not stderr:
        # Classify the current format without expanding the legacy sample payload.
        observed_stdout = str(item.get("aggregated_output") or "")[:4000]
    family_name = command_family(cmd_list)
    if (failed and family_name == "rg" and type(item.get("exit_code")) is int and item["exit_code"] == 1
            and not (observed_stdout.strip() or stderr.strip()) and is_plain_rg_search(cmd_list)):
        invocation = _rg_search(cmd_list)
        if invocation is not None:
            counters = out.setdefault("counters", Counter())
            counters["rg_match_empty"] += 1
            if invocation[2]:
                counters["rg_pipeline_no_match"] += 1
            if _verified_native_rg_no_match(cmd_list, invocation[0], item, payload):
                counters["no_match"] += 1
            else:
                counters["rg_exit1_unverified"] += 1
            failed = False
    if failed and type(item.get("exit_code")) is int:
        _ec = item["exit_code"]
        _combined = f"{stderr}\n{observed_stdout}\n{str(item.get('aggregated_output') or '')[:4000]}".lower()
        _is_hard_err = any(
            tok in _combined
            for tok in (
                "commandnotfoundexception", "not recognized", "인식되지 않습니다",
                "traceback (most recent call last)", "access is denied", "액세스가 거부",
                "permission denied", "permissionerror", "filenotfounderror", "syntaxerror", "errno",
            )
        )
        _is_single_cmd = (not any(op in cmd_text for op in (";", "&", "&&", "||", "|", "\n"))) and len(refs) == 1
        if not _is_hard_err and _is_single_cmd:
            _basenames = {os.path.basename(n.replace("\\", "/")).lower() for n in names}
            if (_basenames & {"auto_route.cmd", "auto_route.py"}) and _ec in (3, 4, 7, 8, 10):
                out.setdefault("counters", Counter())["semantic_non_error_exit"] += 1
                failed = False
            elif "codex_parallel_preflight.py" in _basenames and _ec == 7 and (
                '"ok": true' in observed_stdout or "status=HOLD" in observed_stdout
            ):
                out.setdefault("counters", Counter())["semantic_non_error_exit"] += 1
                failed = False
    klass = classify_failure(stderr, observed_stdout) if failed else None
    if summary is not None:
        family = summary[family_name]
        family["calls"] += 1
        family["wall_seconds"] += secs
        family["max_wall_seconds"] = max(family["max_wall_seconds"], secs)
        if failed:
            family["failed"] += 1
            family["failure_classes"][klass] += 1
    interactive = bool(INTERACTIVE_CMD_RE.search(cmd_text)
                       or INTERACTIVE_OUT_RE.search(observed_stdout))
    encoding = bool(ENCODING_RE.search(stderr) or ENCODING_RE.search(observed_stdout))
    st["commands"] += 1
    session["exec_calls"] += 1
    if failed:
        st["failed"] += 1
        session["exec_failed"] += 1
    if interactive:
        st["interactive_waits"] += 1
        if summary is None and len(st["interactive_samples"]) < 6:
            st["interactive_samples"].append(
                {"session": session.get("_file", ""),
                 "script": names[0] if names else "",
                 "cmd": _redact(cmd_text)})
    if encoding:
        st["encoding_errors"] += 1
    if summary is None and secs >= LONG_RUN_SECONDS and len(st["long_runs"]) < 6:
        st["long_runs"].append({"session": session.get("_file", ""),
                                "seconds": round(secs, 1),
                                "status": item.get("status"),
                                "cmd": _redact(cmd_text)})
    doc_targets = _doc_targets(cmd_text)
    if doc_targets:
        out["doc_read_calls"] = out.get("doc_read_calls", 0) + 1
        session["doc_read_calls"] = session.get("doc_read_calls", 0) + 1
        raw_out = item.get("stdout") or item.get("aggregated_output") or ""
        share = len(str(raw_out).encode("utf-8", "replace")) // len(doc_targets)
        for target in doc_targets:
            row = session.setdefault("_doc_reads", {}).setdefault(
                target, {"reads": 0, "bytes": 0, "first_bytes": None})
            row["reads"] += 1
            row["bytes"] += share
            if row["first_bytes"] is None:
                row["first_bytes"] = share
    turn = payload.get("turn_id") or ""
    # Attribute a failed shell batch to its failing tail, using the existing
    # chain parser for both script friction and the Spring summary.
    blame_names = _failure_blame_names(names_text) if failed and names else frozenset(names)
    spring_cycle = out.get("spring_cycle")
    if spring_cycle is not None:
        _record_spring_cycle(spring_cycle, session, names_text, names, blame_names,
                             family_name, failed,
                             kpi_state=out.get("spring_cycle_kpi_state"),
                             observations=out.get("spring_cycle_observations"))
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
        if failed and name in blame_names:
            row["failed"] += 1
            row["exit_codes"][str(item.get("exit_code"))] += 1
            row["failure_classes"][klass] += 1
            if summary is None and len(row["failure_samples"]) < 3:
                lines = [ln.strip() for ln in (stderr or stdout).splitlines() if ln.strip()]
                row["failure_samples"].append(
                    {"class": klass, "text": _redact(lines[0] if lines else "(no output)")})
        if interactive:
            row["interactive_waits"] += 1
        if encoding:
            row["encoding_errors"] += 1
        last = session.get("last_call")
        if turn and last is not None and last[0] == turn and last[1] == name:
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
        except OSError as exc:
            _nmb_warn("repo_script_index", exc, str(base))
            continue
        for p in files:
            try:
                index[p.name.lower()].append(str(p.relative_to(root)).replace("\\", "/"))
            # nmb1110: best-effort — repo root 밖 경로는 상대화 불가, 색인에서만 제외
            except ValueError:
                continue
    return index


def _script_path_scope(root, path, cwd):
    """Resolve a literal script path against recorded CWD and the current checkout."""
    if "/" not in path and "\\" not in path and not ntpath.splitdrive(path)[0]:
        return "pathLookup", None
    # A Windows checkout path from an imported log cannot address a POSIX repo.
    if os.name != "nt" and (ntpath.splitdrive(path)[0]
                            or (cwd and ntpath.splitdrive(cwd)[0])):
        return "external", None
    target = Path(path.replace("\\", "/"))
    if not target.is_absolute():
        workdir = Path(cwd.replace("\\", "/")) if cwd else None
        if workdir is not None and workdir.is_absolute():
            target = workdir / target
        elif not cwd and not target.anchor and target.parts[0].lower() in ("scripts", "__patch_drop__"):
            # Older rollouts omit CWD for canonical repo-relative invocations.
            target = root / target
        else:
            return "unresolved", None
    if not target.is_absolute():
        return "unresolved", None
    try:
        # Avoid filesystem probes outside the checkout, including foreign paths.
        rel = Path(os.path.abspath(target)).relative_to(root)
        target.resolve().relative_to(root)
        return ("repoPresent" if target.is_file() else "repoMissing"), rel.as_posix()
    except ValueError:
        return "external", None
    except (OSError, RuntimeError):
        return "unresolved", None


def missing_script_report(out, repo_root):
    """Report missing checkout paths and aggregate invocation scopes without external paths."""
    root = Path(repo_root).resolve()
    scripts = out["script_calls"]
    scopes = dict.fromkeys(("repoMissing", "repoPresent", "external", "pathLookup", "unresolved"), 0)
    missing = Counter()
    by_label = defaultdict(set)
    for (name, path, cwd), calls in scripts.get("_script_refs", {}).items():
        scope, rel = _script_path_scope(root, path, cwd)
        scopes[scope] += calls
        if name:
            by_label[name].add(scope)
        if scope == "repoMissing":
            missing[rel] += calls
    for name, row in scripts["by_script"].items():
        if by_label[name] == {"repoMissing"}:
            row["missing_on_disk"] = True
        else:
            row.pop("missing_on_disk", None)
    scripts["pathScopes"] = scopes
    index = repo_script_index(root) if missing else {}
    return {rel: {"calls": calls, "suggested": index.get(Path(rel).name.lower(), [])[:3]}
            for rel, calls in sorted(missing.items())}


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


def decode_record(line, out, *, warn=True):
    try:
        rec = json.loads(line)
    except (ValueError, UnicodeDecodeError) as exc:
        out.setdefault("counters", Counter())["invalid_records"] += 1
        if warn:
            _nmb_warn("classify_line", exc)
        return {}
    if not isinstance(rec, dict):
        out.setdefault("counters", Counter())["invalid_records"] += 1
        return {}
    return rec


def _usage_total(node):
    """TokenUsage dict -> nonnegative int total_tokens, else None."""
    if isinstance(node, dict):
        total = node.get("total_tokens")
        if type(total) is int and total >= 0:
            return total
    return None


# 누적 키 우선순위: 스레드 전체 > 작업/합계 > 단일 턴(그 턴까지의 누적)
TOKEN_USAGE_CUMULATIVE_KEYS = (
    "thread_token_usage", "total_token_usage", "task_token_usage",
    "turn_token_usage")
TOKEN_USAGE_SCOPE_RANK = {
    "thread_token_usage": 3,
    "total_token_usage": 3,
    "task_token_usage": 2,
    "turn_token_usage": 1,
    "flat_total_tokens": 1,
}
# 직전 응답 한 건의 사용량 — 세션 누적이 아니므로 형태만 기록
TOKEN_USAGE_SNAPSHOT_KEYS = ("usage", "last_token_usage")


def _apply_session_tokens(session, scope_key, total):
    """Preserve higher-scope session totals against later narrower turn/task records."""
    rank = TOKEN_USAGE_SCOPE_RANK.get(scope_key, 1)
    if rank >= session.get("_token_scope_rank", 0):
        session["tokens"] = total
        session["_token_scope_rank"] = rank
        session["token_snapshot_observed"] = True


def record_token_usage(payload, out, session):
    """token_usage_record 레코드를 누적 토큰·형태(shape) 카운터로 분류한다."""
    counters = out.setdefault("counters", Counter())
    if not isinstance(payload, dict):
        counters["token_usage_records_unclassified"] += 1
        return
    shapes = out.setdefault("token_usage_shapes", Counter())
    for key in TOKEN_USAGE_CUMULATIVE_KEYS:
        total = _usage_total(payload.get(key))
        if total is not None:
            _apply_session_tokens(session, key, total)
            shapes[key] += 1
            counters["token_usage_records"] += 1
            return
    flat = payload.get("total_tokens")
    if type(flat) is int and flat >= 0:
        _apply_session_tokens(session, "flat_total_tokens", flat)
        shapes["flat_total_tokens"] += 1
        counters["token_usage_records"] += 1
        return
    for key in TOKEN_USAGE_SNAPSHOT_KEYS:
        if _usage_total(payload.get(key)) is not None:
            shapes[key] += 1
            counters["token_usage_records"] += 1
            return
    counters["token_usage_records_unclassified"] += 1


def record_token_count(payload, out, session):
    """event_msg/token_count 의 info 를 누적 토큰·컨텍스트 창에 반영한다."""
    counters = out.setdefault("counters", Counter())
    info = payload.get("info")
    if not isinstance(info, dict):
        counters["token_count_info_missing"] += 1
        return
    window = info.get("model_context_window")
    if type(window) is int and window > 0:
        session["context_window"] = window
    for key in TOKEN_USAGE_CUMULATIVE_KEYS:
        total = _usage_total(info.get(key))
        if total is not None:
            _apply_session_tokens(session, key, total)
            return
    if _usage_total(info.get("last_token_usage")) is not None:
        counters["token_count_last_only"] += 1
        return
    counters["token_count_unclassified"] += 1


def _task_identity(payload):
    for key in ("turn_id", "root_turn_id"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return key + ":" + value
        if type(value) is int:
            return key + ":" + str(value)
    started_at = payload.get("started_at")
    if type(started_at) in (int, float):
        return "started_at:" + str(started_at)
    return None


def _task_success_state(session):
    return session.setdefault("_task_success", {
        "by_id": {}, "anonymous_started": 0, "anonymous_open": 0,
        "anonymous_matched": 0, "anonymous_unpaired": 0})


def record_task_started(payload, session):
    state = _task_success_state(session)
    ident = _task_identity(payload)
    if ident is None:
        state["anonymous_started"] += 1
        state["anonymous_open"] += 1
        return
    row = state["by_id"].setdefault(ident, {"started": 0, "completed": 0})
    row["started"] += 1


def record_task_complete(payload, session):
    state = _task_success_state(session)
    ident = _task_identity(payload)
    if ident is None:
        if state["anonymous_open"]:
            state["anonymous_open"] -= 1
            state["anonymous_matched"] += 1
        else:
            state["anonymous_unpaired"] += 1
        return
    row = state["by_id"].setdefault(ident, {"started": 0, "completed": 0})
    row["completed"] += 1


def task_success_metrics(sessions):
    unique_started = unique_completed = 0
    duplicate_starts = duplicate_completes = unpaired_completions = 0
    for session in sessions:
        state = session.get("_task_success") or {}
        for row in (state.get("by_id") or {}).values():
            started = row.get("started", 0)
            completed = row.get("completed", 0)
            if started:
                unique_started += 1
                unique_completed += int(bool(completed))
            elif completed:
                unpaired_completions += completed
            duplicate_starts += max(0, started - 1)
            duplicate_completes += max(0, completed - 1)
        unique_started += state.get("anonymous_started", 0)
        unique_completed += state.get("anonymous_matched", 0)
        unpaired_completions += state.get("anonymous_unpaired", 0)
    rate = None
    if unique_started:
        rate = round(min(1.0, max(0.0, unique_completed / unique_started)), 4)
    return {"rate": rate, "uniqueTasksStarted": unique_started,
            "uniqueTasksCompleted": unique_completed,
            "duplicateTaskStarts": duplicate_starts,
            "duplicateTaskCompletes": duplicate_completes,
            "unpairedTaskCompletions": unpaired_completions}


def classify_line(line, out, samples, session):
    rec = decode_record(line, out)
    if not rec:
        out["counters"]["marker_line_json_parse_fail"] += 1
    classify_record(rec, out, session)


def classify_record(rec, out, session):
    rtype = rec.get("type")
    payload = rec.get("payload")
    if not isinstance(payload, dict):
        payload = {}
    if rtype in ("session_meta", "turn_context") and isinstance(payload.get("cwd"), str):
        session["_cwd"] = payload["cwd"]
    ts = _parse_ts(rec.get("timestamp"))
    if ts is not None:
        first = session.get("_first_ts")
        if first is None or ts < first:
            session["_first_ts"] = ts
        if ((rtype == "response_item"
             and payload.get("type") in ("function_call", "custom_tool_call"))
                or (rtype == "event_msg" and payload.get("type") == "item_completed")):
            work = session.get("_work_ts")
            if work is None or ts < work:
                session["_work_ts"] = ts
    if rtype == "token_usage_record":
        record_token_usage(payload, out, session)
        return
    if rtype == "event_msg" and payload.get("type") == "token_count":
        record_token_count(payload, out, session)
        return
    if rtype == "event_msg" and payload.get("type") == "task_started":
        out["task_started"] = out.get("task_started", 0) + 1
        session["task_started"] = session.get("task_started", 0) + 1
        record_task_started(payload, session)
        return
    if rtype == "event_msg" and payload.get("type") == "task_complete":
        out["task_complete"] = out.get("task_complete", 0) + 1
        session["task_complete"] = session.get("task_complete", 0) + 1
        record_task_complete(payload, session)
        return
    if rtype == "compacted":
        out["compactions"] += 1
        session["compactions"] += 1
        return
    if rtype == "response_item":
        ptype = payload.get("type")
        if ptype == "function_call":
            name = payload.get("name")
            if name in POLL_CALL_NAMES:
                out["poll_calls"] = out.get("poll_calls", 0) + 1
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
                # nmb1110: best-effort — arguments 깨짐은 정규식 폴백 + 'unparsed' 버킷으로 보고서에 이미 보임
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
        if item.get("type") == "CollabAgentToolCall":
            counters = out.setdefault("counters", Counter())
            counters["collab_tool_calls"] += 1
            if str(item.get("tool") or "").casefold() == "wait":
                counters["collab_wait_calls"] += 1
            else:
                counters["collab_delegation_calls"] += 1
            return
        if item.get("type") == "McpToolCall":
            server = item.get("server", "?")
            tool = item.get("tool", "?")
            family = mcp_server_family(server)
            out.setdefault("mcp_calls_by_family", Counter())[family] += 1
            out.setdefault("mcp_tool_calls", Counter())["%s.%s" % (server, tool)] += 1
            if family == "delegation":
                key = ("delegation_action_calls" if "delegate" in str(tool).casefold()
                       else "delegation_coordination_calls")
                out.setdefault("counters", Counter())[key] += 1
            session["mcp_calls"] = session.get("mcp_calls", 0) + 1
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
                # nmb1110: best-effort — content 항목이 dict 아니면 샘플 텍스트만 비움; 실패 자체는 by_tool 에 집계됨
                except AttributeError:
                    pass
                first = next((ln.strip() for ln in err.splitlines() if ln.strip()), "")
                if len(out["mcp_failures"]["samples"].get(key, [])) < 3:
                    out["mcp_failures"]["samples"].setdefault(key, []).append(_redact(first))
        return


def scan_file(path, out, samples_max):
    session = {"tokens": 0, "compactions": 0, "wait_calls": 0, "spawn_agent": 0,
               "exec_calls": 0, "exec_failed": 0, "run_len": 0,
               "doc_read_calls": 0, "mcp_calls": 0,
               "task_started": 0, "task_complete": 0,
               "last_call": None, "last_row": None, "_file": path.name}
    try:
        stream = open(path, "rb")
    except OSError as exc:
        out["errors"].append("%s: %s" % (path.name, exc))
        return session
    projection = _desktop_projection_counts() if "desktopProjection" in out else None
    out["opened_files"] = out.get("opened_files", 0) + 1
    with stream:
        for line in stream:
            if not line.strip():
                continue
            out["bytes_scanned"] += len(line)
            rec = decode_record(line, out)
            if projection is not None:
                _observe_desktop_projection(rec, projection)
            classify_record(rec, out, session)
            payload = rec.get("payload")
            if not (rec.get("type") == "response_item" and isinstance(payload, dict)
                    and payload.get("type") in ("function_call_output", "custom_tool_call_output")):
                continue
            # Count the output envelope once; CommandExecution can carry the same output.
            output = payload.get("output", "")
            line = (output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)).encode(
                "utf-8", errors="replace")
            if b'"reason"' in line or b'firstBlockingRule' in line:
                for m in REASON_RE.finditer(line):
                    reason = m.group(1).decode("utf-8", "replace")
                    out["reasons"][reason if reason in REPORT_REASON_CODES else "other_reason"] += 1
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
    if projection is not None:
        merge_counts(out["desktopProjection"], projection)
    _close_repeat_run(session, out)
    return session


MCP_TOOL_FAMILIES = {
    "browser": "browser",
    "browser_use": "browser",
    "cua_repl": "browser",
    "web": "web-search",
    "exa": "web-search",
    "search_service": "web-search",
    "devin_sub": "delegation",
    "glm_agent": "delegation",
    "codex_app": "desktop",
}


def _rate_part(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def spring_dev_cycle_kpis(rows, state):
    by_stage = {}
    totals = {"calls": 0, "failures": 0, "retries": 0, "retrySuccesses": 0}
    for name, row in sorted(rows.items()):
        calls = row["calls"]
        failures = row["failures"]
        retries = row["retries"]
        successes = calls - failures
        retry_successes = (state.get(name) or {}).get("retrySuccesses", 0)
        first_pass_calls = calls - retries
        first_pass_successes = successes - retry_successes
        entry = {
            "calls": calls,
            "failures": failures,
            "retries": retries,
            "successRate": _rate_part(successes, calls),
            "failureRate": _rate_part(failures, calls),
            "retryRate": _rate_part(retries, calls),
            "retrySuccesses": retry_successes,
            "retryRecoveryRate": _rate_part(retry_successes, retries),
            "firstPassSuccessRate": _rate_part(first_pass_successes, first_pass_calls),
        }
        by_stage[name] = entry
        for key in totals:
            totals[key] += entry[key]
    total_successes = totals["calls"] - totals["failures"]
    first_pass_calls = totals["calls"] - totals["retries"]
    first_pass_successes = total_successes - totals["retrySuccesses"]
    totals.update({
        "successRate": _rate_part(total_successes, totals["calls"]),
        "failureRate": _rate_part(totals["failures"], totals["calls"]),
        "retryRate": _rate_part(totals["retries"], totals["calls"]),
        "retryRecoveryRate": _rate_part(totals["retrySuccesses"], totals["retries"]),
        "firstPassSuccessRate": _rate_part(first_pass_successes, first_pass_calls),
    })
    return {"schemaVersion": "awx.spring-dev-cycle-kpis.v1",
            "totals": totals, "byStage": by_stage}


def _projection_record_counts():
    return {"files": 0, "compactionRecords": 0,
            "commandRecords": {"recorded": 0, "completed": 0, "failed": 0},
            "mcpToolRecords": {"recorded": 0, "completed": 0, "failed": 0}}


DESKTOP_COMPLETED_TYPES = {
    "CommandExecution": "commandExecution", "McpToolCall": "mcpToolCall",
    "ContextCompaction": "contextCompaction", "AgentMessage": "agentMessage",
    "UserMessage": "userMessage", "FileChange": "fileChange",
}


def _desktop_projection_counts():
    return {**_projection_record_counts(), "sources": {
        source: _projection_record_counts() for source in ("topLevel", "event_msg.item_completed")}}


def _observe_desktop_projection(record, counts):
    """Count observed projection records in either envelope, without copying payloads."""
    kind = record.get("type")
    source = "topLevel"
    if kind == "event_msg":
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "item_completed":
            return
        record = payload.get("item")
        if not isinstance(record, dict) or not isinstance(record.get("type"), str):
            return
        kind = DESKTOP_COMPLETED_TYPES.get(record["type"])
        source = "event_msg.item_completed"
    if kind not in DESKTOP_COMPLETED_TYPES.values():
        return
    status = record.get("status")
    result = record.get("result")
    if kind == "mcpToolCall" and isinstance(result, dict) and result.get("isError") is True:
        status = "failed"
    for group in (counts, counts["sources"][source]):
        group["files"] = 1
        if kind == "contextCompaction":
            group["compactionRecords"] += 1
        elif kind in ("commandExecution", "mcpToolCall"):
            tools = group["commandRecords" if kind == "commandExecution" else "mcpToolRecords"]
            tools["recorded"] += 1
            if status in ("completed", "failed"):
                tools[status] += 1


def _observe_bounded_records(data, out, mcp_families):
    session = {"exec_calls": 0, "exec_failed": 0}
    completed = set()
    for line in data.splitlines():
        if not line.strip():
            continue
        record = decode_record(line, out, warn=False)
        _observe_desktop_projection(record, out["desktopProjection"])
        payload = record.get("payload")
        if record.get("type") == "compacted":
            out["counters"]["compaction_records"] += 1
        if record.get("type") != "event_msg" or not isinstance(payload, dict):
            continue
        if payload.get("type") in ("task_started", "task_complete", "turn_aborted"):
            out["counters"][payload["type"]] += 1
        item = payload.get("item")
        if payload.get("type") != "item_completed" or not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind not in ("CommandExecution", "McpToolCall"):
            continue
        item_id = item.get("id")
        turn = payload.get("turn_id")
        if isinstance(item_id, str) and item_id:
            signature = (turn if isinstance(turn, str) else None, kind, item_id)
            if signature in completed:
                out["counters"]["duplicate_completed_items"] += 1
                continue
            completed.add(signature)
        else:
            out["counters"]["completed_items_without_id"] += 1
        outcome = out["outcomes"]
        outcome["total"] += 1
        if kind == "CommandExecution":
            previous_failed = session["exec_failed"]
            previous_no_match = out["counters"]["rg_match_empty"]
            record_command_exec(payload, item, out, session)
            if session["exec_failed"] != previous_failed:
                outcome["failed"] += 1
            elif out["counters"]["rg_match_empty"] != previous_no_match:
                outcome["neutral"] += 1
            elif item.get("status") == "completed":
                outcome["succeeded"] += 1
        else:
            row = mcp_families[mcp_server_family(item.get("server"))]
            result = item.get("result")
            row["calls"] += 1
            failed = item.get("status") == "failed" or (isinstance(result, dict) and result.get("isError") is True)
            row["failed"] += int(failed)
            outcome["failed"] += int(failed)
            outcome["succeeded"] += int(not failed and item.get("status") == "completed")
    _close_repeat_run(session, out)


def _summary_metrics(row):
    return {"calls": row["calls"], "failed": row["failed"],
            "wall_seconds": row["wall_seconds"], "max_wall_seconds": row["max_wall_seconds"],
            "failure_classes": dict(row["failure_classes"])}


def _bounded_summary_tail(path, tail_bytes, known):
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            offset = max(0, size - tail_bytes)
            boundary = int(offset > 0)
            stream.seek(offset - boundary)
            data = stream.read(tail_bytes + boundary)
    except OSError:
        return None
    amount = len(data)
    counters = Counter()
    if boundary:
        counters["tail_cut_files"] += 1
        _, _, data = data.partition(b"\n")
    script_calls = {"by_script": defaultdict(_new_script_row), "commands": 0, "failed": 0,
                    "repeat_runs": 0, "repeat_extra_calls": 0, "interactive_waits": 0, "encoding_errors": 0}
    partial = {"script_calls": script_calls, "counters": counters, "tool_summary": defaultdict(_new_script_row),
               "desktopProjection": _desktop_projection_counts(),
               "outcomes": Counter(),
               "spring_cycle": spring_cycle_rows(),
               "spring_cycle_kpi_state": {name: {"retryCalls": 0, "retrySuccesses": 0}
                                          for name in SPRING_CYCLE_CATEGORIES},
               "spring_cycle_observations": {}}
    mcp = defaultdict(lambda: {"calls": 0, "failed": 0})
    _observe_bounded_records(data, partial, mcp)
    scripts = script_calls.pop("by_script")
    known_rows = {name.replace("\\", "/"): _summary_metrics(row) for name, row in scripts.items()
                  if name.replace("\\", "/") in known}
    return {"bytes": amount, "counters": {key: value for key, value in counters.items() if value},
            "desktopProjection": partial["desktopProjection"],
            "script_calls": script_calls, "outcomes": dict(partial["outcomes"]),
            "spring_cycle": partial["spring_cycle"], "spring_cycle_kpi_state": partial["spring_cycle_kpi_state"],
            "spring_cycle_observations": partial["spring_cycle_observations"],
            "tools": {name: _summary_metrics(row) for name, row in partial["tool_summary"].items()},
            "scripts": known_rows,
            "mcp": dict(mcp)}


def _known_summary_scripts(repo):
    names = set()
    for directory in (repo, repo / "scripts", repo / "__patch_drop__"):
        for path in directory.glob("*"):
            rel = path.relative_to(repo).as_posix().lower()
            if SCRIPT_NAME_RE.fullmatch(rel) and path.is_file():
                names.add(rel)
    manager = repo / "run" / "g2-runtime" / "manage.py"
    if manager.is_file():
        rel = manager.relative_to(repo).as_posix().lower()
        if SCRIPT_NAME_RE.fullmatch(rel):
            names.add(rel)
    return names


def bounded_tool_report(root, repo, start, end, max_files, tail_bytes, out, cache_dir=None):
    eligible = 0
    known = _known_summary_scripts(repo)
    revision = digest([hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), sorted(known)])
    cache = AnalysisCache(cache_dir, "codex", revision, tail_bytes)

    def candidates():
        nonlocal eligible
        for path in root.rglob("rollout-*.jsonl"):
            day = file_date(path, warn=False)
            if day is not None and start <= day <= end:
                try:
                    info = plain_file_stat(path)
                    eligible += 1
                    yield info.st_mtime_ns, path, info
                except OSError:
                    out["counters"]["unreadable_files"] += 1

    collected = {"script_calls": dict.fromkeys(("commands", "failed", "repeat_extra_calls"), 0),
                 "desktopProjection": _desktop_projection_counts(),
                 "outcomes": dict.fromkeys(("total", "succeeded", "failed", "neutral"), 0),
                 "spring_cycle": spring_cycle_rows(),
                 "spring_cycle_observations": {},
                 "tools": {}, "scripts": {}, "mcp": {}, "counters": {}}
    selected = heapq.nlargest(max_files, candidates())
    opened = 0
    for _, path, info in selected:
        row = cache.collect(path, info, lambda file: _bounded_summary_tail(file, tail_bytes, known))
        if row is None:
            out["counters"]["unreadable_files"] += 1
            continue
        opened += 1
        merge_counts(collected, row)

    def stats(row):
        return {"calls": row["calls"], "failed": row["failed"],
                "wallSeconds": round(row["wall_seconds"], 2),
                "maxWallSeconds": round(row["max_wall_seconds"], 2),
                "failureClasses": dict(row["failure_classes"])}

    scripts = collected["script_calls"]
    spring_cycle = collected["spring_cycle"]
    spring_cycle_kpi_state = collected.get("spring_cycle_kpi_state", {})
    mcp_families = collected["mcp"]
    out["counters"].update(collected["counters"])
    rg_counters = collected.get("counters", {})
    rg_no_match = {"emptyExit1": rg_counters.get("rg_match_empty", 0),
                   "verifiedNative": rg_counters.get("no_match", 0),
                   "unverifiedExit1": rg_counters.get("rg_exit1_unverified", 0),
                   "readOnlyPipeline": rg_counters.get("rg_pipeline_no_match", 0)}
    return {
        "schemaVersion": "awx.codex-tool-summary.v1", "generatedAtUtc": out["generatedAtUtc"],
        "window": {"since": start.isoformat(), "through": end.isoformat(),
                   "dateSource": "rollout-filename-date", "selection": "newest-mtime",
                   "maxFiles": max_files, "tailBytesPerFile": tail_bytes,
                   "eligibleFiles": eligible,
                   "selectedFiles": len(selected), "openedFiles": opened,
                   "bytesRead": collected.get("bytes", 0)},
        "source": {"format": "codex-rollout-jsonl", "readMode": "bounded-tail"},
        "analysisExecution": cache.report(),
        "toolOutcomes": tool_outcomes(**collected["outcomes"]),
        "desktopProjection": collected["desktopProjection"],
        "rgNoMatch": rg_no_match,
        "commands": scripts["commands"], "failed": scripts["failed"],
        "repeatExtraCalls": scripts["repeat_extra_calls"],
        "springDevCycle": spring_cycle,
        "springDevCycleKpis": spring_dev_cycle_kpis(spring_cycle, spring_cycle_kpi_state),
        "springDevCycleObservations": collected.get("spring_cycle_observations", {}),
        "roleTaskFitSignals": _role_task_fit_signals(collected["tools"], mcp_families, spring_cycle),
        "mcpToolFamilies": dict(sorted(mcp_families.items())),
        "toolFamilies": {name: stats(row) for name, row in sorted(
            collected["tools"].items(), key=lambda pair: (-pair[1]["calls"], pair[0]))},
        "knownScriptMentions": {name: stats(row) for name, row in heapq.nlargest(
            25, collected["scripts"].items(), key=lambda pair: (pair[1]["calls"], pair[0]))},
        "diagnostics": dict(out["counters"]),
    }


def delegation_metrics(out):
    """Separate delegated-work creation from coordination/status waiting.

    Legacy aggregate keys remain available, but the action numerator no longer
    treats status/result/wait calls or CollabAgentToolCall(tool='wait') as new
    delegated work."""
    counters = out.get("counters") or Counter()
    mcp_total = (out.get("mcp_calls_by_family") or Counter()).get("delegation", 0)
    mcp_action = counters.get("delegation_action_calls", 0)
    mcp_coordination = counters.get("delegation_coordination_calls", 0)
    if not mcp_action and not mcp_coordination:
        # Hand-built legacy accumulators only have the family total. Preserve
        # the historical interpretation for those callers; freshly scanned
        # records always carry at least one granular bucket.
        mcp_action = mcp_total
    spawn = (out.get("spawn_agent") or {}).get("total", 0)
    collab_total = counters.get("collab_tool_calls", 0)
    collab_wait = counters.get("collab_wait_calls", 0)
    collab_delegate = counters.get("collab_delegation_calls", 0)
    if not collab_wait and not collab_delegate:
        collab_delegate = collab_total
    action = mcp_action + spawn + collab_delegate
    coordination = mcp_coordination + collab_wait
    return {"actionCalls": action, "coordinationCalls": coordination,
            "mcpDelegationCalls": mcp_total,
            "mcpDelegationActionCalls": mcp_action,
            "mcpDelegationCoordinationCalls": mcp_coordination,
            "spawnAgentCalls": spawn,
            "collabToolCalls": collab_total,
            "collabDelegationCalls": collab_delegate,
            "collabWaitCalls": collab_wait}


def sol_amplification(out, since=None):
    """스캔 누적치로 SOL-vs-Devin 토큰-대-작업 증폭 지표를 계산한다(None=표본 없음)."""
    sessions = list((out.get("sessions") or {}).values())
    sc = out.get("script_calls") or {}
    commands, failed = sc.get("commands", 0), sc.get("failed", 0)
    delegation = delegation_metrics(out)
    mcp_deleg = delegation["mcpDelegationCalls"]
    spawn = delegation["spawnAgentCalls"]
    collab = delegation["collabToolCalls"]
    delegate_calls = delegation["actionCalls"]
    coordination_calls = delegation["coordinationCalls"]
    trunc = out.get("truncated_output") or {}
    trunc_sum = sum(trunc.get("token_counts") or [])
    total_tokens = sum(s.get("tokens", 0) for s in sessions)
    lags = sorted(max(0.0, s["_work_ts"] - s["_first_ts"]) for s in sessions
                  if s.get("_first_ts") is not None and s.get("_work_ts") is not None)
    reread_events = reread_bytes = unique_targets = 0
    for s in sessions:
        for row in (s.get("_doc_reads") or {}).values():
            unique_targets += 1
            if row["reads"] > 1:
                reread_events += row["reads"] - 1
                reread_bytes += row["bytes"] - (row["first_bytes"] or 0)
    started, completed = out.get("task_started", 0), out.get("task_complete", 0)
    task_metrics = task_success_metrics(sessions)
    polls = out.get("poll_calls", 0)
    lag_total = sum(lags)
    amp = {
        "schema": "awx.sol-amplification.v1",
        "generatedAtUtc": out.get("generatedAtUtc"),
        "sessionsMeasured": len(sessions),
        "delegation_ratio": (round(delegate_calls / commands, 4)
                              if commands else None),
        "truncated_tokens_pct": (round(100.0 * trunc_sum / total_tokens, 2)
                                  if total_tokens else None),
        "delegation_coordination_ratio": (round(coordination_calls / commands, 4)
                                          if commands else None),
        "doc_reread_bytes": reread_bytes,
        "startup_lag_sec": {
            "total": round(lag_total, 2),
            "mean": round(lag_total / len(lags), 2) if lags else None,
            "max": round(lags[-1], 2) if lags else None,
            "measuredSessions": len(lags)},
        "task_success_rate": task_metrics["rate"],
        "detail": {
            "delegation": {
                "delegateCalls": delegate_calls,
                "mcpDelegationCalls": mcp_deleg,
                "spawnAgentCalls": spawn,
                "collabToolCalls": collab,
                "mcpDelegationActionCalls": delegation["mcpDelegationActionCalls"],
                "mcpDelegationCoordinationCalls": delegation["mcpDelegationCoordinationCalls"],
                "collabDelegationCalls": delegation["collabDelegationCalls"],
                "collabWaitCalls": delegation["collabWaitCalls"],
                "delegationActionCalls": delegate_calls,
                "delegationCoordinationCalls": coordination_calls,
                "localCommands": commands,
                "delegationSharePct": (
                    round(100.0 * delegate_calls / (delegate_calls + commands), 2)
                    if (delegate_calls + commands) else None)},
            "truncation": {
                "events": trunc.get("count", 0),
                "tokenSum": trunc_sum,
                "totalSessionTokens": total_tokens},
            "docReread": {
                "docReadCalls": out.get("doc_read_calls", 0),
                "uniqueTargets": unique_targets,
                "rereadEvents": reread_events,
                "docRereadBytes": reread_bytes},
            "startupPoll": {
                "pollCalls": polls,
                "waitCalls": out.get("wait_calls", 0),
                "pollCallsPerSession": (round(polls / len(sessions), 3)
                                        if sessions else None)},
            "success": {
                "commands": commands,
                "failedCommands": failed,
                "commandSuccessRate": (round((commands - failed) / commands, 4)
                                       if commands else None),
                "tasksStarted": started,
                "tasksCompleted": completed,
                "uniqueTasksStarted": task_metrics["uniqueTasksStarted"],
                "uniqueTasksCompleted": task_metrics["uniqueTasksCompleted"],
                "duplicateTaskStarts": task_metrics["duplicateTaskStarts"],
                "duplicateTaskCompletes": task_metrics["duplicateTaskCompletes"],
                "unpairedTaskCompletions": task_metrics["unpairedTaskCompletions"]}}}
    if since is not None:
        amp["since"] = since.isoformat()
    return amp


def write_report(report, args):
    text = json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None, default=str)
    if args.json_out:
        path = Path(args.json_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
    print(text)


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
    ap.add_argument("--tool-summary", action="store_true",
                    help="aggregate shell usage without session identifiers or command/output samples")
    ap.add_argument("--sol-amplification", action="store_true",
                    help="SOL-vs-Devin amplification section only (also embedded in the standard report)")
    ap.add_argument("--max-files", type=int, default=24, help="newest file limit for --tool-summary")
    ap.add_argument("--tail-kib", type=int, default=1024, help="per-file read limit for --tool-summary")
    cache_options = ap.add_mutually_exclusive_group()
    cache_options.add_argument("--incremental", action="store_true", help="reuse bounded local aggregate cache")
    cache_options.add_argument("--cache-dir", type=Path, help="use a separate aggregate cache directory")
    args = ap.parse_args(argv)
    cache_dir = CACHE_DIR if args.incremental else args.cache_dir
    if cache_dir is not None and not args.tool_summary:
        ap.error("aggregate caching requires --tool-summary")

    root = Path(args.sessions_dir)
    since = parse_since(args.since)
    out = {
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sessionsDir": str(root), "days": args.days,
        "files_scanned": 0, "files_matched": 0, "bytes_scanned": 0,
        "desktopProjection": _desktop_projection_counts(),
        "compactions": 0, "wait_calls": 0, "js_calls": 0,
        "poll_calls": 0, "doc_read_calls": 0,
        "task_started": 0, "task_complete": 0,
        "mcp_calls_by_family": Counter(),
        "spawn_agent": {"total": 0, "by_type": Counter()},
        "truncated_output": {"count": 0, "token_counts": []},
        "truncated_length": {"count": 0, "bytes_sum": 0},
        "counters": Counter(), "reasons": Counter(), "refused_tokens": Counter(),
        "token_usage_shapes": Counter(),
        "mcp_failures": {"by_tool": Counter(), "samples": defaultdict(list)},
        "secret_samples": [], "sessions": {}, "errors": [],
        "script_calls": {"commands": 0, "failed": 0, "repeat_runs": 0,
                         "repeat_extra_calls": 0, "interactive_waits": 0,
                         "encoding_errors": 0, "interactive_samples": [],
                         "long_runs": [], "by_script": defaultdict(_new_script_row)},
    }
    if args.since is not None and since is None:
        out["errors"].append("invalid --since ignored: %r" % str(args.since)[:40])
    if not root.is_dir():
        error = {"status": "error", "reason": "sessions-dir-missing"}
        if not args.tool_summary:
            error["path"] = str(root)
        print(json.dumps(error))
        return 2
    today = date.today()
    horizon = today + timedelta(days=1)
    if args.tool_summary:
        if not (1 <= args.max_files <= 100 and 1 <= args.tail_kib <= 4096
                and args.max_files * (args.tail_kib * 1024 + 1) <= 64 * 1024 * 1024):
            ap.error("--tool-summary requires 1–100 files, 1–4096 KiB per file, and at most 64 MiB total")
        if (args.since is not None and since is None) or not 1 <= args.days <= 3650:
            ap.error("invalid date window for --tool-summary")
        start = since or today - timedelta(days=args.days - 1)
        write_report(bounded_tool_report(root, Path(args.repo_root), start, horizon,
                                         args.max_files, args.tail_kib * 1024, out, cache_dir), args)
        return 0
    files = [p for p in root.rglob("*.jsonl") if p.is_file()]
    out["files_scanned"] = len(files)
    start = since or today - timedelta(days=args.days - 1)
    for path in files:
        day = file_date(path)
        if day is None or not (start <= day <= horizon):
            continue
        out["files_matched"] += 1
        session = scan_file(path, out, args.samples)
        out["sessions"][path.name] = session

    window = {"since": start.isoformat(), "through": horizon.isoformat(),
              "dateSource": "rollout-filename-date", "selection": "all-matches",
              "eligibleFiles": out["files_matched"], "selectedFiles": out["files_matched"],
              "openedFiles": out.get("opened_files", 0), "bytesRead": out["bytes_scanned"]}
    source = {"format": "codex-rollout-jsonl", "readMode": "full-file"}
    amp = sol_amplification(out, since)
    if args.sol_amplification:
        write_report({"schemaVersion": "awx.sol-amplification-report.v1",
                      "generatedAtUtc": out["generatedAtUtc"],
                      "window": window, "source": source,
                      "sessionsDir": out["sessionsDir"], "days": out["days"],
                      "since": since.isoformat() if since else None,
                      "files_scanned": out["files_scanned"],
                      "files_matched": out["files_matched"],
                      "bytes_scanned": out["bytes_scanned"],
                      "solAmplification": amp}, args)
        return 0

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
        "window": window, "source": source, "desktopProjection": out["desktopProjection"],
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
        "token_usage_shapes": dict(out["token_usage_shapes"]),
        "reasons_top": out["reasons"].most_common(40),
        "refused_tokens": out["refused_tokens"].most_common(40),
        "mcp_failures": {"by_tool": dict(out["mcp_failures"]["by_tool"]),
                         "samples": dict(out["mcp_failures"]["samples"])},
        "secret_samples": out["secret_samples"],
        "session_tokens_top": [{"session": k, "tokens": v["tokens"],
                                "compactions": v["compactions"],
                                "wait_calls": v["wait_calls"],
                                "trunc_warn": v.get("trunc_warn", 0),
                                "context_window": v.get("context_window", 0)}
                               for k, v in sessions_sorted[:10]],
        "sessions_with_token_snapshot": sum(
            s.get("token_snapshot_observed", False) for s in out["sessions"].values()),
        "sessions_with_context_window": sum(
            1 for s in out["sessions"].values() if s.get("context_window")),
        "solAmplification": amp,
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
            "pathScopes": sc["pathScopes"],
            "interactiveSamples": sc["interactive_samples"],
            "longRuns": sc["long_runs"]},
        "errors": out["errors"][:20],
    }
    write_report(report, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
