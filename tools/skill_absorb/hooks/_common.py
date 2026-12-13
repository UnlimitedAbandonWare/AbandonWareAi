# -*- coding: utf-8 -*-
"""skill_absorb 훅 공통 모듈 (stdlib only, fail-open).

출처 패턴: msw-ai-coding-plugins-official 의 scripts/_lib/log-root.cjs (로그 루트 단일화),
각 훅의 readInput()/deny() 보일러플레이트. Codex 훅 규격(공식 문서 hooks)에 맞춰 Python 으로 이식.
"""
import datetime
import json
import os
import re
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

ROOT_MARKERS = (".git", "AGENTS.md", "settings.gradle.kts")
SECRET_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{16,}"), "sk-***"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{12,}"), "Bearer ***"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password)\s*[=:]\s*\S+"), r"\1=***"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "AIza***"),
]


def read_event():
    """stdin JSON 한 개. 깨지면 {} (fail-open)."""
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", "replace").strip()
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def find_root(cwd=None):
    env = os.environ.get("SA_ROOT") or os.environ.get("AWX_PROJECT_ROOT")
    if env and os.path.isdir(env):
        return os.path.abspath(env)
    cur = os.path.abspath(cwd or os.getcwd())
    for _ in range(40):
        for m in ROOT_MARKERS:
            if os.path.exists(os.path.join(cur, m)):
                return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return os.path.abspath(cwd or os.getcwd())


def log_file(cwd, name):
    d = os.path.join(find_root(cwd), "var", "skill_absorb", "logs")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, name)


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def redact(s, limit=300):
    s = str(s or "")
    for rx, rep in SECRET_PATTERNS:
        s = rx.sub(rep, s)
    s = s.replace("\r", " ").replace("\n", " ")
    return s[:limit]


def mode(name, default="warn"):
    """off|warn|deny.  SA_<NAME>_MODE 우선, 없으면 SA_GUARD_MODE, 없으면 default."""
    v = os.environ.get("SA_%s_MODE" % name.upper()) or os.environ.get("SA_GUARD_MODE") or default
    v = v.strip().lower()
    return v if v in ("off", "warn", "deny") else default


def emit_context(event, text):
    sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, ensure_ascii=False))


def emit_deny(reason):
    """exit 2 + stderr = 차단 (Claude/Codex 공통 규약. Codex 문서: PreToolUse exit 2 + stderr)."""
    sys.stderr.write(str(reason) + "\n")
    sys.stderr.flush()
    sys.exit(2)


def emit_post_feedback(text, block=False):
    """PostToolUse: additionalContext (+ block=True 면 decision:block 으로 결과를 피드백으로 대체)."""
    obj = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}
    if block:
        obj["decision"] = "block"
        obj["reason"] = text
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))


RG_LITERAL_RE = re.compile(
    r"(?i)^([ \t]*rg(?:\.exe)?[ \t]+(?:(?:-n|-F|--line-number|--fixed-strings)[ \t]+)*"
    r"(?:--[ \t]+)?)'(?=[^-'\r\n])(?:[^'\r\n]|'')+'(?=[ \t]+\S)"
)


def rg_pattern_view(command):
    """Mask the first native single-quoted `rg` literal so search terms never spoof read/edit verbs."""
    return RG_LITERAL_RE.sub(r"\g<1>''", command, count=1)


def norm(p):
    return str(p or "").replace("\\", "/")


def tool_name(ev):
    return str(ev.get("tool_name") or ev.get("toolName") or ev.get("name") or "")


def tool_input(ev):
    ti = ev.get("tool_input")
    return ti if isinstance(ti, dict) else ({"command": ti} if isinstance(ti, str) else {})


PATCH_FILE_RE = re.compile(r"^\*\*\*\s+(?:Add|Update|Delete)\s+File:\s*(.+?)\s*$|^\*\*\*\s+Move to:\s*(.+?)\s*$", re.M)


def patch_paths(text):
    out = []
    for m in PATCH_FILE_RE.finditer(text or ""):
        out.append((m.group(1) or m.group(2)).strip())
    return out


CREATE_NO_WINDOW = 0x08000000
LOG_MAX_BYTES = 5 * 1024 * 1024


def monotonic_ms():
    return int(time.monotonic() * 1000)


def windows_no_window_kwargs():
    """subprocess.run kwargs — Windows 콘솔창 플래시 억제(CREATE_NO_WINDOW). 다른 OS 는 빈 dict."""
    if os.name == "nt":
        return {"creationflags": CREATE_NO_WINDOW}
    return {}


def trace_fields(duration_ms=None, exit_code=0, error=None):
    """공통 트레이스 필드 durationMs/exitCode/errorSummary (탭 구분, error 는 redact+상한)."""
    d = "-" if duration_ms is None else str(int(duration_ms))
    e = redact(error, 160) if error else "-"
    return "durationMs=%s\texitCode=%s\terrorSummary=%s" % (d, str(exit_code), e)


def append_log(path, line):
    """5MB 회전 + 한 줄 append. open/write 실패는 호출자에게 전파(훅 상위가 fail-open)."""
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
            os.replace(path, path + ".1")
    except Exception:
        pass
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_main(fn):
    """어떤 예외도 도구 호출을 막지 않는다 (fail-open)."""
    try:
        fn()
    except SystemExit:
        raise
    except Exception as e:  # pragma: no cover
        try:
            sys.stderr.write("[skill_absorb] hook error ignored: %s\n" % e)
        except Exception:
            pass
    sys.exit(0)
