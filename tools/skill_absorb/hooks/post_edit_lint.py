# -*- coding: utf-8 -*-
"""PostToolUse(apply_patch|Edit|Write|Bash): 편집 직후 즉시 린트/진단.

출처: mlua-diagnose-post-tool-use.cjs (Edit/Write 직후 LSP 진단을 모델에게 즉시 되돌려줌).
demo-1 대응: LSP 대신 stdlib 로 가능한 '즉시 구문 검증' — json/toml/yaml(간이)/py/ps1/js/java(javac 구문 오류만).
- 하드 오류(json/toml/py/ps1/js/yaml 탭): PostToolUse decision:block 피드백으로 결과를 대체 → 모델이 즉시 인지/수정.
- java: javac -proc:none 구문 계열 진단만 추출해 additionalContext (경고 모드; 전체 Gradle 빌드는 공유 build/ 충돌이라 하지 않는다).
- Bash 로 쓴 파일: 명령에 등장하고 최근 90초 내 수정된 구조화 파일만 검사(최대 5개).
끄기: SA_POST_LINT_DISABLE=1, SA_POST_LINT_MODE=warn(블록 대신 컨텍스트만)
"""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C

MAX_FILES = 5
JAVA_SYNTAX_KEYS = ("compiler.err.expected", "compiler.err.illegal.start", "compiler.err.premature.eof", "compiler.err.not.stmt",
                    "compiler.err.unclosed", "compiler.err.else.without.if", "compiler.err.class.public.should.be.in.file",
                    "compiler.err.orphaned", "compiler.err.invalid", "compiler.err.illegal")
TOKEN_RE = re.compile(r"[A-Za-z]:[\\/][^\s'\"`|;&()<>]+\.(?:json|toml|ya?ml|py|ps1|js|java)|[^\s'\"`|;&()<>=,]+\.(?:json|toml|ya?ml|py|ps1|js|java)", re.I)
# 쓰기·수정 여지가 없는 읽기 전용 Bash 명령은 토큰 스캔/린터 스폰 자체를 건너뛴다 (W13 fast path).
# 매칭 = '파일을 고쳤을 수도 있다' — 보수적 방향(오탐 시 기존 검사 경로로 진행할 뿐).
EDIT_HINT_RE = re.compile(
    r"apply_patch|>>?|"
    r"\b(?:Set|Add|Clear|Copy|Move|Rename|Remove|New|Touch)-Item(?:Property)?\b|\b(?:Set|Add)-Content\b|\bOut-File\b|"
    r"\b(?:cp|copy|mv|move|ren|rename|del|erase|rm|rmdir|mkdir|touch|tee|xcopy|robocopy|attrib|icacls)\b|"
    r"\b(?:sed|perl|patch|python\w*|node|npm|npx|deno|bun|java|javac|gradle\w*|mvn|dotnet|go|cargo|rustc|gcc|g\+\+|"
    r"clang|make|cmake|ninja|curl|wget|tar|unzip|zip|7z|schtasks|reg|msiexec|iwr|irm|powershell\w*|pwsh|bash)\b|"
    r"\bInvoke-\w+|\bStart-\w+|"
    r"git\s+(?:apply|checkout|restore|reset|clean|stash|commit|merge|pull|push|mv|rm|config|init|clone|fetch|rebase|cherry-pick|revert|add|worktree|submodule|switch)\b",
    re.I)


def _trace_spawn(ev, kind, path, t0, r):
    """외부 린터 스폰 1회 = 트레이스 1줄 (bounded·redacted, 실패 무시)."""
    try:
        code = r.returncode if r is not None else "-"
        err = None if r is not None else "spawn-timeout-or-error"
        sid = str((ev or {}).get("session_id") or "")[:12]
        C.append_log(C.log_file((ev or {}).get("cwd"), "post_lint.trace.log"), "\t".join(
            [C.now_iso(), "lint-spawn", kind, C.redact(path, 160), "sid=" + sid,
             C.trace_fields(C.monotonic_ms() - t0, code, err)]))
    except Exception:
        pass


def lint_file(path, ev=None):
    """returns (severity, message) or None. severity: error|warn"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if os.path.getsize(path) > 3 * 1024 * 1024:
            return None
        if ext == ".json":
            with open(path, "r", encoding="utf-8-sig") as f:
                json.load(f)
        elif ext == ".toml":
            import tomllib
            with open(path, "rb") as f:
                tomllib.load(f)
        elif ext in (".yml", ".yaml"):
            return lint_yaml(path)
        elif ext == ".py":
            with open(path, "rb") as f:
                ast.parse(f.read(), filename=path)
        elif ext == ".ps1":
            return lint_ps1(path, ev)
        elif ext == ".js":
            return lint_js(path, ev)
        elif ext == ".java":
            return lint_java(path, ev)
    except Exception as e:
        return ("error", "%s: %s" % (type(e).__name__, str(e)[:240]))
    return None


def lint_yaml(path):
    try:
        import yaml  # 있으면 사용
        with open(path, "r", encoding="utf-8") as f:
            list(yaml.safe_load_all(f))
        return None
    except ImportError:
        pass
    except Exception as e:
        return ("error", "YAML: %s" % str(e)[:240])
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for i, ln in enumerate(f, 1):
            if re.match(r"^\t+", ln):
                return ("error", "YAML 들여쓰기에 TAB (line %d)" % i)
    return None


def lint_ps1(path, ev=None):
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        return None
    script = ("[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false);"
              "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$t,[ref]$e);"
              "if($e -and $e.Count){($e|Select -First 3|%%{'{0}:{1} {2}' -f $_.Extent.StartLineNumber,$_.Extent.StartColumnNumber,$_.Message}) -join ' | '}" % path.replace("'", "''"))
    t0, r = C.monotonic_ms(), None
    try:
        r = subprocess.run([ps, "-NoProfile", "-Command", script], capture_output=True, timeout=20, **C.windows_no_window_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        _trace_spawn(ev, "ps1", path, t0, r)
    out = r.stdout.decode("utf-8", "replace").strip()
    return ("error", "PowerShell 구문 오류 " + out[:300]) if out else None


def lint_js(path, ev=None):
    node = shutil.which("node")
    if not node:
        return None
    t0, r = C.monotonic_ms(), None
    try:
        r = subprocess.run([node, "--check", path], capture_output=True, timeout=20, **C.windows_no_window_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        _trace_spawn(ev, "js", path, t0, r)
    if r.returncode != 0:
        return ("error", "node --check: " + r.stderr.decode("utf-8", "replace").strip().splitlines()[-1][:240] if r.stderr.strip() else "node --check failed")
    return None


def lint_java(path, ev=None):
    javac = shutil.which("javac")
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        src = f.read()
    # 문자열/주석 제거 후 괄호 균형
    t = re.sub(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])'", "", src, flags=re.S)
    for a, b in ("{}", "()", "[]"):
        if t.count(a) != t.count(b):
            return ("warn", "Java 괄호 불균형 %s%s (%d vs %d)" % (a, b, t.count(a), t.count(b)))
    if not javac:
        return None
    d = tempfile.mkdtemp(prefix="sa_javac_")
    t0, r = C.monotonic_ms(), None
    try:
        try:
            r = subprocess.run([javac, "-proc:none", "-implicit:none", "-XDrawDiagnostics", "-Xmaxerrs", "20", "-d", d, path],
                               capture_output=True, timeout=25, **C.windows_no_window_kwargs())
        except (OSError, subprocess.TimeoutExpired):
            return None
        finally:
            _trace_spawn(ev, "java", path, t0, r)
        out = (r.stdout + r.stderr).decode("utf-8", "replace")
        errs = [ln for ln in out.splitlines() if any(k in ln for k in JAVA_SYNTAX_KEYS)]
        if errs:
            return ("warn", "javac 구문 진단: " + " | ".join(e.strip()[:160] for e in errs[:3]))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return None


def candidate_paths(ev):
    tn = C.tool_name(ev)
    ti = C.tool_input(ev)
    cwd = ev.get("cwd") or os.getcwd()
    paths = []
    if re.match(r"^(apply_patch|Edit|Write|MultiEdit|NotebookEdit|write|edit)$", tn):
        for k in ("file_path", "path"):
            if ti.get(k):
                paths.append(str(ti[k]))
        paths += C.patch_paths(str(ti.get("command") or ""))
    elif tn.lower() in ("bash", "shell", "exec_command", "local_shell"):
        cmd = str(ti.get("command") or "")
        if not EDIT_HINT_RE.search(C.rg_pattern_view(cmd)):
            return []  # 읽기 전용 명령 — 파일을 고치지 않으므로 린터 스폰 없이 즉시 종료
        now = time.time()
        for m in TOKEN_RE.finditer(cmd):
            p = m.group(0)
            ap = p if os.path.isabs(p) else os.path.join(cwd, p)
            try:
                if os.path.isfile(ap) and now - os.path.getmtime(ap) < 90:
                    paths.append(p)
            except Exception:
                pass
    out, seen = [], set()
    for p in paths:
        ap = os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd, p))
        if ap not in seen and os.path.isfile(ap):
            seen.add(ap)
            out.append(ap)
    return out[:MAX_FILES]


def main():
    if os.environ.get("SA_POST_LINT_DISABLE") == "1":
        return
    ev = C.read_event()
    errs, warns = [], []
    for p in candidate_paths(ev):
        r = lint_file(p, ev)
        if r:
            (errs if r[0] == "error" else warns).append("%s -> %s" % (C.norm(p), r[1]))
    if errs or warns:
        try:
            C.append_log(C.log_file(ev.get("cwd"), "lint.log"),
                         "\t".join([C.now_iso(), "post-lint", "errors=%d" % len(errs), "warns=%d" % len(warns), C.redact(" ; ".join(errs + warns), 400)]))
        except Exception:
            pass
    if errs:
        C.emit_post_feedback("[post-edit-lint] 편집 직후 검증 실패 — 즉시 고쳐라(백업/롤백 포함): " + " ; ".join(errs + warns),
                             block=(C.tool_name(ev) not in ("Bash", "shell", "exec_command", "local_shell")
                                    and C.mode("post_lint", "deny") == "deny"))
    elif warns:
        C.emit_post_feedback("[post-edit-lint] 경고: " + " ; ".join(warns), block=False)


if __name__ == "__main__":
    C.run_main(main)
