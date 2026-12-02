#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DOT(Codex) 첫 턴 지시 컨텍스트 크기 계량기.

입력(읽기 전용):
  - ~/.codex/AGENTS.md + <root>/AGENTS.md + 하위 AGENTS.md 체인
  - ~/.codex/config.toml  (project_doc_max_bytes, [mcp_servers.*])
  - 스킬 루트: <root>/.agents/skills, ~/.agents/skills, ~/.codex/skills
  - ~/.codex/sessions/**/*.jsonl  rollout 세션 로그

산출: 컴포넌트별 바이트 + 추정 토큰(4B/tok) + 첫 턴 실측 input_tokens
(token_usage_record) 대비 비율. 같은 입력 = 같은 출력(정렬·고정 상수).

--selftest : 임시 픽스처로 자기 검증 후 PASS/FAIL.
"""
import argparse
import io
import json
import os
import re
import sys
import tempfile

SCHEMA = "instr-budget-v1"
CHARS_PER_TOKEN = 4.0  # 영문+코드 혼합 보수 추정(실측 대비 오차는 residual로 분리)

EXCLUDE_DIRS = {".git", "var", "node_modules", "build", "dist", "__pycache__",
                ".gradle", ".idea", "out", "target"}

SKILL_LINE_FMT = "- **{name}**: {desc}"  # 주입 카탈로그 근사 포맷


def _read_text(path):
    try:
        with io.open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except (IOError, OSError):
        return None


def _est_tokens(nbytes):
    return int(round(nbytes / CHARS_PER_TOKEN))


def measure_agents_chain(root, codex_home):
    """AGENTS.md 체인 바이트 측정. var/·빌드 산출물은 비활성 제외."""
    out = []
    user_p = os.path.join(codex_home, "AGENTS.md")
    t = _read_text(user_p)
    if t is not None:
        out.append({"path": user_p, "bytes": len(t.encode("utf-8")), "kind": "user"})
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS
                             and not d.startswith("."))
        if "AGENTS.md" in filenames:
            p = os.path.join(dirpath, "AGENTS.md")
            t = _read_text(p)
            if t is not None:
                rel = os.path.relpath(p, root)
                kind = "project-copy" if any(
                    s in rel for s in ("agent-handoff", "backup", "archive",
                                       "preimage")) else "project"
                out.append({"path": rel, "bytes": len(t.encode("utf-8")),
                            "kind": kind})
    out.sort(key=lambda x: x["path"])
    return out


def measure_config(codex_home):
    """config.toml에서 doc cap과 MCP 서버/도구 수만 추출(값은 출력 안 함)."""
    p = os.path.join(codex_home, "config.toml")
    t = _read_text(p) or ""
    doc_max = None
    m = re.search(r"^\s*project_doc_max_bytes\s*=\s*(\d+)", t, re.M)
    if m:
        doc_max = int(m.group(1))
    servers = re.findall(r"^\s*\[mcp_servers\.([^\].]+)\]\s*$", t, re.M)
    disabled = re.findall(
        r"^\s*\[mcp_servers\.([^\].]+)\][^\[]*?enabled\s*=\s*false",
        t, re.M | re.S)
    tools = re.findall(r"^\s*\[mcp_servers\.[^\]]+\.tools\.([^\]]+)\]", t, re.M)
    return {"path": p, "bytes": len(t.encode("utf-8")),
            "project_doc_max_bytes": doc_max,
            "mcp_servers": sorted(s.strip('"\'') for s in servers),
            "mcp_server_count": len(servers),
            "mcp_disabled": sorted(set(d.strip('"\'') for d in disabled)),
            "mcp_named_tools": len(tools)}


def _skill_desc(text):
    """SKILL.md frontmatter description 또는 첫 비어있지 않은 본문 줄."""
    m = re.search(r"^description:\s*(.+)$", text, re.M)
    if m:
        return m.group(1).strip().strip('"\'')
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith(("---", "#", "name:")):
            return line
    return ""


def measure_skills(roots):
    """스킬 카탈로그 주입 근사치: 스킬당 1줄(name+desc) 렌더 바이트 합."""
    skills = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(dirnames)
            if "SKILL.md" not in filenames:
                continue
            p = os.path.join(dirpath, "SKILL.md")
            t = _read_text(p) or ""
            nm = re.search(r"^name:\s*(.+)$", t, re.M)
            name = (nm.group(1).strip().strip('"\'') if nm
                    else os.path.basename(dirpath))
            desc = _skill_desc(t)
            line = SKILL_LINE_FMT.format(name=name, desc=desc)
            skills.append({"name": name, "root": root,
                           "line_bytes": len(line.encode("utf-8")),
                           "skill_md_bytes": len(t.encode("utf-8"))})
    skills.sort(key=lambda s: s["name"])
    return skills


APPCTX_MARKERS = [
    ("skills_instructions", "<skills_instructions>"),
    ("collaboration_mode", "<collaboration_mode"),
    ("tools", "<tools>"),
    ("recommended_plugins", "<recommended_plugins>"),
]


def _split_app_context(txt):
    """app-context 개발자 메시지를 마커로 구간 분할."""
    marks = []
    for name, pat in APPCTX_MARKERS:
        i = txt.find(pat)
        if i >= 0:
            marks.append((i, name))
    marks.sort()
    segs = []
    prev = 0
    pname = "desktop_preamble"
    for i, name in marks:
        if i > prev:
            segs.append({"section": pname, "bytes": len(
                txt[prev:i].encode("utf-8"))})
        prev = i
        pname = name
    segs.append({"section": pname,
                 "bytes": len(txt[prev:].encode("utf-8"))})
    return segs


def find_rollout(codex_home, explicit=None):
    if explicit:
        return explicit
    base = os.path.join(codex_home, "sessions")
    best = None
    for dirpath, _d, files in os.walk(base):
        for fn in files:
            if fn.endswith(".jsonl"):
                p = os.path.join(dirpath, fn)
                try:
                    sz = os.path.getsize(p)
                except OSError:
                    continue
                if best is None or sz > best[1]:
                    best = (p, sz)
    return best[0] if best else None


def analyze_rollout(path, max_lines=2000):
    """첫 턴 지시 컨텍스트: 개발자/유저 메시지 분할 + 첫 token_usage 실측."""
    res = {"path": path, "lines_scanned": 0, "found": False}
    if not path or not os.path.isfile(path):
        return res
    devs = []
    first_user = 0
    agents_md = None
    base_instr = 0
    first_input_tokens = None
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        for i, line in enumerate(f):
            if i >= max_lines:
                break
            res["lines_scanned"] = i + 1
            try:
                r = json.loads(line)
            except ValueError:
                continue
            pl = r.get("payload") or {}
            t = r.get("type")
            if t == "session_meta":
                bi = pl.get("base_instructions") or ""
                if not isinstance(bi, str):
                    bi = json.dumps(bi, ensure_ascii=False)
                base_instr = len(bi.encode("utf-8"))
            elif t == "response_item" and pl.get("type") == "message":
                content = pl.get("content") or []
                txt = "".join(c.get("text") if isinstance(
                    c.get("text"), str) else json.dumps(c, ensure_ascii=False)
                    for c in content if isinstance(c, dict))
                if pl.get("role") == "developer":
                    devs.append(txt)
                elif pl.get("role") == "user" and not first_user:
                    first_user = len(txt.encode("utf-8"))
            elif t == "world_state" and agents_md is None:
                am = (pl.get("state") or {}).get("agents_md") or {}
                amtxt = am.get("text") or ""
                if not isinstance(amtxt, str):
                    amtxt = json.dumps(amtxt, ensure_ascii=False)
                agents_md = {"bytes": len(amtxt.encode("utf-8")),
                             "directory": am.get("directory")}
            if first_input_tokens is None and "input_tokens" in line:
                try:
                    u = json.loads(line).get("payload") or {}
                    u = u.get("usage") or u.get("token_usage") or {}
                    if u.get("input_tokens"):
                        first_input_tokens = int(u["input_tokens"])
                except (ValueError, TypeError):
                    pass
            if first_input_tokens and devs and first_user and agents_md:
                break
    res.update({
        "found": True,
        "base_instructions_bytes": base_instr,
        "agents_md": agents_md or {},
        "first_user_msg_bytes": first_user,
        "first_turn_input_tokens": first_input_tokens,
        "developer_messages": [],
        "app_context_sections": [],
    })
    for txt in devs:
        if txt.startswith("<app-context>"):
            res["app_context_sections"] = _split_app_context(txt)
            res["developer_messages"].append(
                {"kind": "app-context", "bytes": len(txt.encode("utf-8"))})
        else:
            tag = txt[:40].split(">")[0].strip("<") or "other"
            res["developer_messages"].append(
                {"kind": tag, "bytes": len(txt.encode("utf-8"))})
    return res


def build_report(root, codex_home, rollout=None, skill_roots=None):
    cfg = measure_config(codex_home)
    agents = measure_agents_chain(root, codex_home)
    if skill_roots is None:
        skill_roots = [os.path.join(root, ".agents", "skills"),
                       os.path.join(os.path.expanduser("~"), ".agents",
                                    "skills"),
                       os.path.join(codex_home, "skills")]
    skills = measure_skills(skill_roots)
    roll = analyze_rollout(find_rollout(codex_home, rollout))

    comp = []
    active = [a for a in agents if a["kind"] != "project-copy"]
    ab = sum(a["bytes"] for a in active)
    comp.append({"component": "agents_md_chain_live", "bytes": ab,
                 "note": "%d active files (copies excluded)" % len(active)})
    comp.append({"component": "base_instructions", "bytes": roll.get(
        "base_instructions_bytes", 0), "note": "session_meta (system prompt)"})
    cat = sum(s["line_bytes"] for s in skills)
    comp.append({"component": "skills_catalog_injected_est", "bytes": cat,
                 "note": "%d skills x 1 line" % len(skills)})
    for s in roll.get("app_context_sections", []):
        comp.append({"component": "appctx_" + s["section"],
                     "bytes": s["bytes"], "note": "rollout measured"})
    other_dev = sum(d["bytes"] for d in roll.get("developer_messages", [])
                    if d["kind"] != "app-context")
    comp.append({"component": "developer_msgs_other", "bytes": other_dev,
                 "note": "%d msgs" % len(roll.get("developer_messages", []))})
    comp.append({"component": "first_user_msg", "bytes": roll.get(
        "first_user_msg_bytes", 0), "note": "AGENTS.md+env per rollout"})

    measured_msg_bytes = sum(
        d["bytes"] for d in roll.get("developer_messages", [])) + \
        roll.get("first_user_msg_bytes", 0)
    request_bytes = measured_msg_bytes + roll.get(
        "base_instructions_bytes", 0)
    est_msg_tokens = _est_tokens(request_bytes)
    fit = roll.get("first_turn_input_tokens")
    residual = (fit - est_msg_tokens) if fit else None
    return {
        "schema": SCHEMA, "root": root, "codex_home": codex_home,
        "config": cfg, "agents_chain": agents, "skills": {
            "count": len(skills), "catalog_line_bytes": cat,
            "full_skill_md_bytes": sum(s["skill_md_bytes"] for s in skills)},
        "rollout": roll, "components": comp,
        "est_chars_per_token": CHARS_PER_TOKEN,
        "measured_first_turn": {
            "msg_bytes": measured_msg_bytes,
            "request_bytes": request_bytes,
            "est_msg_tokens": est_msg_tokens,
            "input_tokens_actual": fit,
            "tools_and_tokenizer_residual_est": residual,
        },
    }


def render_text(rep):
    lines = ["instruction_budget %s" % rep["schema"], ""]
    lines.append("== components (bytes / est tok @%.1fB) ==" % CHARS_PER_TOKEN)
    for c in rep["components"]:
        lines.append("%-34s %8d  ~%6d  %s" % (
            c["component"], c["bytes"], _est_tokens(c["bytes"]), c["note"]))
    m = rep["measured_first_turn"]
    lines.append("")
    lines.append("first-turn req bytes=%d (msg %d + base) est=%d tok "
                 "actual_input=%s residual=%s"
                 % (m["request_bytes"], m["msg_bytes"], m["est_msg_tokens"],
                    m["input_tokens_actual"],
                    m["tools_and_tokenizer_residual_est"]))
    cfg = rep["config"]
    lines.append("mcp servers=%d disabled=%s named_tools=%d doc_max=%s" % (
        cfg["mcp_server_count"], cfg["mcp_disabled"],
        cfg["mcp_named_tools"], cfg["project_doc_max_bytes"]))
    return "\n".join(lines)


def _selftest():
    with tempfile.TemporaryDirectory() as td:
        home = os.path.join(td, "codex")
        root = os.path.join(td, "root")
        os.makedirs(os.path.join(home, "sessions", "x"))
        os.makedirs(os.path.join(root, ".agents", "skills", "sk1"))
        os.makedirs(os.path.join(root, "sub"))
        with open(os.path.join(home, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("# user rules\n" * 10)
        with open(os.path.join(root, "AGENTS.md"), "w", encoding="utf-8") as f:
            f.write("# proj rules\n" * 20)
        with open(os.path.join(root, "sub", "AGENTS.md"), "w",
                  encoding="utf-8") as f:
            f.write("# sub rules\n")
        with open(os.path.join(home, "config.toml"), "w",
                  encoding="utf-8") as f:
            f.write('project_doc_max_bytes = 65536\n'
                    '[mcp_servers.alpha]\nenabled = true\n'
                    '[mcp_servers.beta]\nenabled = false\n'
                    '[mcp_servers.alpha.tools.t1]\n')
        with open(os.path.join(root, ".agents", "skills", "sk1",
                               "SKILL.md"), "w", encoding="utf-8") as f:
            f.write('---\nname: sk1\ndescription: test skill\n---\nbody\n')
        roll = os.path.join(home, "sessions", "x", "r.jsonl")
        recs = [
            {"type": "session_meta", "payload": {"base_instructions": "be"}},
            {"type": "response_item", "payload": {"type": "message",
             "role": "developer", "content": [{"type": "input_text",
             "text": "<app-context>\npreamble<skills_instructions>SKILLS"
                     "<collaboration_mode>cm<tools>tt"
                     "<recommended_plugins>pp"}]}},
            {"type": "response_item", "payload": {"type": "message",
             "role": "developer", "content": [{"type": "input_text",
             "text": "<multi_agent_role>x"}]}},
            {"type": "response_item", "payload": {"type": "message",
             "role": "user", "content": [{"type": "input_text",
             "text": "agents text"}]}},
            {"type": "world_state", "payload": {"state": {
             "agents_md": {"directory": root, "text": "agents text"}}}},
            {"type": "response_item", "payload": {
             "usage": {"input_tokens": 12345}}},
        ]
        with open(roll, "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
        rep = build_report(root, home, roll,
                           skill_roots=[os.path.join(root, ".agents",
                                                     "skills")])
        checks = []
        checks.append(("agents_chain_3files",
                       len(rep["agents_chain"]) == 3))
        checks.append(("cfg_doc_max", rep["config"][
            "project_doc_max_bytes"] == 65536))
        checks.append(("cfg_mcp", rep["config"]["mcp_server_count"] == 2))
        checks.append(("cfg_disabled", rep["config"]["mcp_disabled"]
                       == ["beta"]))
        checks.append(("skills_1", rep["skills"]["count"] == 1))
        secs = {s["section"]: s["bytes"]
                for s in rep["rollout"]["app_context_sections"]}
        checks.append(("appctx_sections",
                       set(secs) == {"desktop_preamble",
                                     "skills_instructions",
                                     "collaboration_mode", "tools",
                                     "recommended_plugins"}))
        checks.append(("first_input_tok", rep["measured_first_turn"][
            "input_tokens_actual"] == 12345))
        checks.append(("user_msg", rep["rollout"][
            "first_user_msg_bytes"] == len("agents text")))
        checks.append(("residual_nonneg",
                       rep["measured_first_turn"][
                           "tools_and_tokenizer_residual_est"] > 0))
        bad = [n for n, ok in checks if not ok]
        if bad:
            print("FAIL: " + ",".join(bad))
            return 1
        print("PASS (%d checks)" % len(checks))
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--codex-home",
                    default=os.path.join(os.path.expanduser("~"), ".codex"))
    ap.add_argument("--rollout", default=None,
                    help="rollout jsonl 경로(기본: sessions 하위 최대 파일)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return _selftest()
    rep = build_report(os.path.abspath(a.root), os.path.abspath(a.codex_home),
                       a.rollout)
    txt = json.dumps(rep, ensure_ascii=False, indent=1) if a.json \
        else render_text(rep)
    print(txt)
    if a.out:
        with io.open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(txt + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
