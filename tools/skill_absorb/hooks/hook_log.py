# -*- coding: utf-8 -*-
"""PostToolUse(async): 스킬 로드 / MCP 호출 관측 로그.

출처: skill-log.cjs, mcp-log.cjs, lsp-log.cjs, _lib/log-root.cjs (로그 루트 단일화).
개선: 인자 '값'은 기록하지 않고 키 이름만(비밀 유출 방지), 크기 상한 5MB 회전, 실패해도 도구 흐름 무영향.
산출: <root>/var/skill_absorb/logs/skill.log, mcp.log (한 줄 = 한 이벤트, 탭 구분).
끄기: SA_LOG_DISABLE=1
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C

SKILL_RE = re.compile(r"[\\/]([^\\/\s'\"`|;&()<>]+)[\\/]SKILL\.md\b|[\\/]skills[\\/]([^\\/\s'\"`|;&()<>]+)[\\/]references[\\/]([^\s'\"`|;&()<>]+\.md)", re.I)
PARTIAL_RE = re.compile(r"\b(head|tail|sed|awk)\b|-TotalCount|Select-Object\s+-First|\|\s*select\s+-first", re.I)


def append(path, line):
    C.append_log(path, line)


def build_lines(ev):
    out = []
    tn = C.tool_name(ev)
    ti = C.tool_input(ev)
    sid = str(ev.get("session_id") or "")[:12]
    if tn in ("Bash", "shell", "exec_command", "local_shell"):
        cmd = str(ti.get("command") or "")
        m = SKILL_RE.search(C.norm(cmd))
        if m:
            name = m.group(1) or m.group(2)
            kind = "skill" if m.group(1) else "reference"
            partial = "Y" if PARTIAL_RE.search(cmd) else "N"
            out.append(("skill.log", "\t".join([C.now_iso(), "skill-load", kind, name, "partial=" + partial, "sid=" + sid, C.redact(cmd, 160)])))
    if tn.startswith("mcp__"):
        parts = tn.split("__", 2)
        server = parts[1] if len(parts) > 1 else "?"
        tool = parts[2] if len(parts) > 2 else "?"
        resp = ev.get("tool_response")
        rs = json.dumps(resp, ensure_ascii=False) if not isinstance(resp, str) else resp
        err = "Y" if re.search(r'"isError"\s*:\s*true|\berror\b', rs[:2000], re.I) else "N"
        keys = ",".join(sorted(ti.keys()))[:120]
        out.append(("mcp.log", "\t".join([C.now_iso(), "mcp", server, tool, "err=" + err, "resp_bytes=%d" % len(rs.encode("utf-8")), "arg_keys=" + keys, "sid=" + sid])))
    return out


def main():
    if os.environ.get("SA_LOG_DISABLE") == "1":
        return
    t0 = C.monotonic_ms()
    ev = C.read_event()
    for fname, line in build_lines(ev):
        try:
            append(C.log_file(ev.get("cwd"), fname),
                   line + "\t" + C.trace_fields(C.monotonic_ms() - t0, 0))
        except Exception as e:
            try:
                C.append_log(C.log_file(ev.get("cwd"), "hook_log.trace.log"), "\t".join(
                    [C.now_iso(), "hook-log", fname, C.trace_fields(C.monotonic_ms() - t0, 1, e)]))
            except Exception:
                pass


if __name__ == "__main__":
    C.run_main(main)
