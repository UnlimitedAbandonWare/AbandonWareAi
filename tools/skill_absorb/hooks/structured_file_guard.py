# -*- coding: utf-8 -*-
"""PreToolUse(Bash/apply_patch/Edit/Write/Read): 정책 파일(policies.json) 기반 '구조화 파일' 가드.

출처: structured-file-guard.cjs (.model/.ui 는 builder 로만). 하드코딩 대신 정책 데이터화 + 모드(off/warn/deny).
demo-1 기본 정책: 비밀파일 읽기(deny) / GROK_DOT_CHANNEL 직접 편집(warn) / 설정 파일 백업-먼저(warn).
우회: SA_STRUCTURED_GUARD_DISABLE=1, 정책 개별 모드는 policies.json 의 mode.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C

READ_TOOLS = re.compile(r"^(Read|NotebookRead)$")
WRITE_TOOLS = re.compile(r"^(apply_patch|Edit|Write|MultiEdit|NotebookEdit|write|edit)$")
SHELL_TOOLS = ("Bash", "shell", "exec_command", "local_shell")
SHELL_READ_RE = re.compile(
    r"(^|[\s|;&(`])(cat|type|more|less|head|tail|Get-Content|gc|grep|rg|egrep|fgrep|findstr|Select-String|sls|awk|sed|xxd|od|strings|"
    r"cp|copy|Copy-Item|mv|move|Move-Item|Import-Clixml|certutil)([\s|;&)`]|$)", re.I)
SHELL_WRITE_RE = re.compile(
    r"(^|[\s|;&(`])(Set-Content|Add-Content|Out-File|tee|cp|copy|Copy-Item|mv|move|Move-Item|rm|del|erase|Remove-Item|sc|ac|touch|New-Item)([\s|;&)`]|$)"
    r"|>>?\s*[^\s&|]|sed\s+-i", re.I)


def load_policies():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "policies.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            return [x for x in json.load(f).get("policies", []) if x.get("id")]
    except Exception:
        return []


def classify(ev):
    """returns list of (kind, path_or_command) where kind in read|write|shell"""
    tn = C.tool_name(ev)
    ti = C.tool_input(ev)
    out = []
    if READ_TOOLS.match(tn):
        p = ti.get("file_path") or ti.get("path") or ""
        if p:
            out.append(("read", C.norm(p)))
    elif WRITE_TOOLS.match(tn):
        for k in ("file_path", "path", "notebook_path"):
            if ti.get(k):
                out.append(("write", C.norm(ti[k])))
        for p in C.patch_paths(str(ti.get("command") or "")):
            out.append(("write", C.norm(p)))
    elif tn in SHELL_TOOLS:
        cmd = str(ti.get("command") or "")
        if cmd:
            out.append(("shell", C.norm(C.rg_pattern_view(cmd))))
    return out


def evaluate(ev, policies=None):
    """returns list of (policy, reason_text, mode)"""
    policies = load_policies() if policies is None else policies
    hits = []
    for kind, val in classify(ev):
        for pol in policies:
            applies = pol.get("applies", ["read", "write", "shell"])
            rx = re.compile(pol["path_re"], re.I)
            ex = re.compile(pol["exclude_re"], re.I) if pol.get("exclude_re") else None
            matched = False
            al = re.compile(pol["allow_re"], re.I) if pol.get("allow_re") else None
            if al and al.search(val):
                continue
            if kind in ("read", "write"):
                if kind in applies and rx.search(val) and not (ex and ex.search(val)):
                    matched = True
            else:  # shell
                m = rx.search(val)
                if m and not (ex and ex.search(m.group(0))):
                    is_w = bool(SHELL_WRITE_RE.search(val))
                    is_r = bool(SHELL_READ_RE.search(val))
                    if ("shell_write" in applies and is_w) or ("shell_read" in applies and is_r):
                        matched = True
            if matched:
                hits.append((pol, pol.get("message", pol["id"]), pol.get("mode", "warn")))
    return hits


def main():
    if os.environ.get("SA_STRUCTURED_GUARD_DISABLE") == "1":
        return
    gm = C.mode("structured_guard", "")  # 전역 강제 모드가 있으면 정책 mode 를 덮어씀
    ev = C.read_event()
    hits = evaluate(ev)
    if not hits:
        return
    deny_msgs, warn_msgs = [], []
    for pol, msg, pm in hits:
        eff = gm if (os.environ.get("SA_STRUCTURED_GUARD_MODE") or os.environ.get("SA_GUARD_MODE")) else pm
        if eff == "off":
            continue
        line = "[structured-file-guard:%s] %s" % (pol["id"], msg)
        (deny_msgs if eff == "deny" else warn_msgs).append(line)
    if deny_msgs:
        C.emit_deny(" | ".join(deny_msgs) + " (우회: SA_STRUCTURED_GUARD_DISABLE=1)")
    elif warn_msgs:
        C.emit_context("PreToolUse", " | ".join(warn_msgs))


if __name__ == "__main__":
    C.run_main(main)
