# -*- coding: utf-8 -*-
"""absorb.py — 플러그인(Claude 플러그인 등)의 '장점 메커니즘'을 Codex/demo-1 로 흡수하는 키트 (stdlib only).

서브커맨드
  analyze  <plugin_dir> [--out inv.json]        플러그인 스캔 → JSON 인벤토리(훅/스킬/스크립트/evals)
  fanout   --plugin <dir> --run <id> [...]       SOL 6.2 Codex 스펙 N개 + Devin 스펙 M개 생성(파일 분할은 서로소)
  launch   --run <id> [--execute] [--loop]       기존 디스패처(codex_dispatch.ps1 / devin_dispatch.ps1)로 투입. 기본 dry-run
  collect  --run <id>                            결과 병합 → STRENGTHS.md / DROPPED.md / RUN_REPORT.md
  install  [--apply]                             ~/.codex/hooks.json 에 포팅 훅 add-only 설치(백업 먼저). 기본 dry-run
  check-hooks                                    설치 훅 스크립트 실제 실행 체크(훅당 1회) + eval 게이트 결과 기록
  status   --run <id>                            런 상태 요약
기본값은 demo-1 PC 경로. 다른 환경은 --root/--tools 로 덮어쓴다.
"""
import argparse
import collections
import datetime
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

KIT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ROOT = r"C:\AbandonWare\demo-1\demo-1\src"
DEFAULT_TOOLS = r"C:\Users\nninn\grokbot-tools"
KST = datetime.timezone(datetime.timedelta(hours=9))
TEXT_EXT = {".md", ".cjs", ".js", ".mjs", ".ts", ".py", ".ps1", ".sh", ".json", ".yaml", ".yml", ".toml", ".txt"}
CODE_EXT = {".cjs", ".js", ".mjs", ".ts", ".py", ".ps1", ".sh"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".idea", ".vscode"}
MAX_TEXT = 300 * 1024
HOOK_EVENTS = ["SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse", "InstructionsLoaded", "Stop", "PreCompact", "SubagentStop"]
CODEX_EVENTS = {"SessionStart": "SessionStart", "SessionEnd": "SessionEnd", "UserPromptSubmit": "UserPromptSubmit", "PreToolUse": "PreToolUse",
                "PostToolUse": "PostToolUse", "Stop": "Stop", "PreCompact": "PreCompact", "SubagentStop": "SubagentStop",
                "InstructionsLoaded": None}  # Codex 에 대응 이벤트 없음 → SessionStart/PostToolUse(Bash SKILL.md 읽기)로 근사


def now():
    return datetime.datetime.now(KST)


def sha(s):
    return hashlib.sha256(s.encode("utf-8") if isinstance(s, str) else s).hexdigest()


def jdump(o, p):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(o, f, ensure_ascii=False, indent=2)


def jload(p, default=None):
    try:
        with open(p, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def write_text(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


# ───────────────────────────── analyze ─────────────────────────────

def classify(rel):
    r = rel.replace("\\", "/")
    base = r.rsplit("/", 1)[-1]
    ext = os.path.splitext(base)[1].lower()
    if base == "hooks.json":
        return "hook_manifest"
    if base == "SKILL.md":
        return "skill_md"
    if "/references/" in r and ext == ".md":
        return "reference"
    if "/evals/" in r:
        return "eval"
    if base in ("plugin.json", "marketplace.json") or "/.claude-plugin/" in "/" + r or "/.codex-plugin/" in "/" + r:
        return "manifest"
    if ext in CODE_EXT:
        return "skill_script" if "/skills/" in "/" + r else "hook_script"
    if base.upper().startswith(("README", "AGENTS", "CLAUDE")) or ext == ".md":
        return "doc"
    return "data"


def frontmatter(text):
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    out = {}
    if m:
        for ln in m.group(1).splitlines():
            k = re.match(r"^([A-Za-z_\-]+):\s*(.*)$", ln)
            if k:
                out[k.group(1)] = k.group(2).strip().strip(">-| ")
    return out


def script_tags(text):
    tags = []
    for ev in HOOK_EVENTS:
        if ev in text:
            tags.append("event:" + ev)
    pats = {"blocks(exit2)": r"exit\(2\)|sys\.exit\(2\)|exit 2", "permissionDecision": r"permissionDecision", "additionalContext": r"additionalContext|stdout\.write",
            "logging": r"appendFile|appendLog|\.log\b", "spawns": r"spawnSync|child_process|subprocess", "env-bypass": r"_DISABLE|process\.env\.[A-Z_]*DISABLE",
            "reads-stdin": r"readFileSync\(0|sys\.stdin"}
    for k, rx in pats.items():
        if re.search(rx, text):
            tags.append(k)
    return tags


def analyze(plugin_dir):
    plugin_dir = os.path.abspath(plugin_dir)
    files, hooks = [], []
    for dp, dn, fn in os.walk(plugin_dir):
        dn[:] = sorted(d for d in dn if d not in SKIP_DIRS)
        for f in sorted(fn):
            ap = os.path.join(dp, f)
            rel = os.path.relpath(ap, plugin_dir).replace("\\", "/")
            try:
                size = os.path.getsize(ap)
            except OSError:
                continue
            cat = classify(rel)
            ext = os.path.splitext(f)[1].lower()
            rec = {"path": rel, "bytes": size, "category": cat, "ext": ext}
            if ext in TEXT_EXT and size <= MAX_TEXT:
                try:
                    with open(ap, "r", encoding="utf-8", errors="replace") as fh:
                        t = fh.read()
                    rec["lines"] = t.count("\n") + 1
                    if cat in ("hook_script", "skill_script"):
                        rec["tags"] = script_tags(t)
                        m = re.search(r"/\*\*?([\s\S]{0,400}?)\*/|^(?://[^\n]*\n){1,6}", t, re.M)
                        rec["header"] = (m.group(0) if m else "")[:300].strip()
                    if cat == "skill_md":
                        rec["frontmatter"] = frontmatter(t)
                    if cat == "hook_manifest":
                        hooks += parse_hooks(rel, t)
                except Exception:
                    pass
            files.append(rec)
    skills = collections.OrderedDict()
    for r in files:
        m = re.search(r"(?:^|/)skills/([^/]+)/", r["path"])
        if m:
            s = skills.setdefault(m.group(1), {"files": 0, "bytes": 0, "references": 0, "scripts": 0, "evals": 0, "skill_md_bytes": 0})
            s["files"] += 1
            s["bytes"] += r["bytes"]
            s["references"] += r["category"] == "reference"
            s["scripts"] += r["category"] == "skill_script"
            s["evals"] += r["category"] == "eval"
            if r["category"] == "skill_md":
                s["skill_md_bytes"] = r["bytes"]
                s["description"] = (r.get("frontmatter") or {}).get("description", "")[:200]
    cats = collections.Counter(r["category"] for r in files)
    return {"plugin_dir": plugin_dir, "generated": now().isoformat(timespec="seconds"), "file_count": len(files),
            "total_bytes": sum(r["bytes"] for r in files), "categories": dict(cats), "hooks": hooks, "skills": skills, "files": files,
            "codex_event_map": CODEX_EVENTS}


def parse_hooks(rel, text):
    out = []
    try:
        d = json.loads(text)
    except Exception:
        return out
    for ev, groups in (d.get("hooks") or {}).items():
        for g in groups:
            for h in g.get("hooks", []):
                cmd = h.get("command", "")
                m = re.search(r"scripts/[^\"\s]+", cmd)
                out.append({"manifest": rel, "event": ev, "matcher": g.get("matcher", ""), "type": h.get("type"), "script": m.group(0) if m else None,
                            "tool": h.get("tool"), "async": bool(h.get("async")), "timeout": h.get("timeout"), "codex_event": CODEX_EVENTS.get(ev)})
    return out


# ───────────────────────────── fanout ─────────────────────────────
LENSES = [
    ("hooks-lifecycle", "훅 수명주기: hooks.json 의 이벤트/matcher/timeout/async 설계 → Codex hooks 이벤트(SessionStart/UserPromptSubmit/PreToolUse/PostToolUse/Stop/SessionEnd) 1:1 매핑표, Codex 에 없는 이벤트(InstructionsLoaded 등)의 대체 수단, 신뢰(hash trust) 흐름",
     r"hooks\.json|hooks/|mlua-session|core-version", "hook_manifest hook_script"),
    ("skill-read-guard", "skill-read-guard 계열: 스킬/브리프/룰 문서 '부분 읽기' 기계적 차단(exit 2)과 통째 읽기 강제. 우회 env, 허용 목록(wc/ls), 오탐·미탐, Codex 에는 Read 툴이 없다는 차이. (router-reminder/inject-agents-md 는 커밋 410d524 에서 hooks.json 등록 제거됨 → 포팅 금지, DROPPED 로만 기록)",
     r"skill-read-guard|skill-router|inject-agent|AGENTS\.md", "hook_script doc"),
    ("structured-file-guard", "structured-file-guard + builder 프로토콜: 구조화 파일 raw 편집 차단 → 빌더/검증 CLI 강제. 정책 데이터화, 모드, 삭제 예외 안내 방식, builder-protocol 레퍼런스의 호출 규약·검증 단계",
     r"structured-file-guard|builder|protocol|msw_.*builder|build-spec", "hook_script reference skill_script"),
    ("post-edit-diagnostics", "편집 직후 즉시 진단: mlua-diagnose-post-tool-use / session-start(데몬 워밍업) / session-end / resolve-cmd(크로스플랫폼 명령 해석) / lsp-log. demo-1(Java/Spring+JS+Python+PowerShell+JSON/TOML)에서 stdlib+javac+node --check 로 동등 구현하는 설계와 타임아웃/실패시 fail-open 정책",
     r"mlua|lsp|resolve-cmd|diagnos", "hook_script"),
    ("observability-logs", "관측: skill-log / mcp-log / lsp-log / _lib/log-root — 로그 루트 단일화, 한 줄 포맷, 비동기 훅, 크기/지연 측정. 비밀 유출 방지·회전 등 개선점 포함, demo-1 var/ 및 channel 과의 연결",
     r"log", "hook_script"),
    ("evals-and-gates", "evals.json + static-consistency-results.json + non-negotiable gates + verification harness(레퍼런스): 증거 없는 통과 금지, OPEN/BLOCKED 원장, 미실행=미완료. demo-1 의 *_gate.py 들(agent_code_evidence_gate 등)과 합치는 방법",
     r"evals|verification|gate|execution-core|non-negotiable", "eval reference skill_md"),
    ("ui-lint-math", "ui_lint / preview_ui_layout / ui_recipe 의 '수학 검사'(월드 rect, 캔버스 이탈, 겹침, 예약영역, 미러 대칭): demo-1 MRBD 600x600 렌즈/디스플레이 레이아웃에 적용 가능한지 판정하고 가능하면 rect 규칙 이식안(rect_lint.py 확장)",
     r"ui_lint|preview_ui|ui_recipe|layout", "skill_script reference"),
    ("packaging-weakness-audit", "패키징(plugin.json/marketplace.json/README) + 약점 감사: 결정적 하드게이트가 사용자의 고자율 스웜(Codex 10 + Devin 다수 동시)과 충돌할 지점(오탐 데드락, 우회 env 남용, 비용), 크로스플랫폼, 보안(명령 주입/경로). 약점은 DROPPED 로, 완충책은 STRENGTH 로",
     r"plugin\.json|marketplace|README|\.gitignore", "manifest doc"),
]

DEMO1_CONTEXT = """## demo-1 맥락 (포팅 판단 기준)
- 사용자는 LLM/RAG 에이전트 demo-1(Java/Spring + JS, Project Root C:\\AbandonWare\\demo-1\\demo-1\\src)을 만든다. MSW/mLua 게임 도메인 내용은 필요 없다 — 메커니즘/스타일만 흡수한다.
- 메인 에이전트는 Codex(SOL 6.2). Codex 는 훅이 있다(공식 문서: SessionStart/SessionEnd/UserPromptSubmit/PreToolUse/PostToolUse/PreCompact/Stop 등, 신규/변경 훅은 /hooks 신뢰 검토 전까지 스킵). 기존 demo-1 훅: .codex/hooks.json(devin_pre_edit_guard, agent_work_guard, source_edit_triage, project_capabilities_hook, selfimprove end-hook, deliver_to_downloads).
- 사용자 철학: 고자율 스웜(Codex ~10 + Devin 최대 40 동시). T2SU 스타일은 '결정적 하드 게이트' — 이를 스웜 위에 얹어 '게으른 부분 읽기'와 '깨진 설정 편집'을 0 으로 만들되 에이전트 자율성은 줄이지 않는 것이 목표다. 오탐으로 스웜이 멈추는 설계는 단점이다.
- 이미 결정됨: skill-router-reminder, inject-agents-md 는 T2SU 본인이 커밋 410d524(2026-06-26, hooks.json 에서 등록 제거, +0 -10)로 뺐다 → 포팅 대상 아님(DROPPED).
- 우선순위: (1) skill-read-guard (2) structured-file-guard (3) PostToolUse 즉시 린트/진단 (4) ui_lint 류 수학 검사 (5) 로깅 (6) evals/게이트.
- 이미 키트가 구현한 것(중복 제안 금지, 개선·반례·누락만 제안): tools/skill_absorb/hooks/{skill_read_guard,structured_file_guard,post_edit_lint,hook_log}.py, safe_edit.py, rect_lint.py, eval_gate.py. 스펙 파일의 해당 파일을 읽고 '이 구현이 원본 대비 놓친 장점'을 찾는 것도 임무다.
- 공유 트리: 다른 세션이 계속 편집한다. 제품 소스/AGENTS.md/.codex/hooks.json 은 수정 금지(읽기만)."""

MAX_OUTPUT_RULE = """## 최대치 출력 규칙 (필수)
1. 요약하지 마라. 담당 파일을 전부 끝까지 읽고(부분 읽기 금지) 발견한 모든 장점을 빠짐없이 기록한다. 길이 제한 없음.
2. 장점만 기록한다. 단점/도메인 특수 항목은 결과의 `dropped` 배열에만 한 줄씩(이유 포함) 적는다. 장점 서술에 단점 논평을 섞지 마라.
3. 모든 장점에는 `file:line` 근거(담당 파일 기준, 라인은 직접 확인한 것만)와 구체적 포팅 제안(대상 경로, 훅 이벤트/함수 시그니처, 10~40줄 Python 스니펫 또는 의사코드)을 붙인다.
4. impact/effort/risk 는 1..5 정수(impact 5=효과 큼, effort 5=공수 큼, risk 5=스웜을 멈출 위험 큼). 근거 없는 점수 금지.
5. 확인 못 한 것은 `NOT_RUN`/`evidence_needed` 로 적는다. 추측으로 채우지 마라."""

RESULT_SCHEMA = """{
  "lane": "<lane id>", "status": "DONE|PARTIAL|BLOCKED",
  "files_read": ["<담당 파일 상대경로>", "..."],
  "strengths": [ {"id": "S-<lane>-1", "title": "...", "mechanism": "hooks|read-guard|structured-guard|post-lint|ui-math|logging|evals|authoring|packaging|other",
                  "impact": 1, "effort": 1, "risk": 1, "evidence": ["path:line"], "port": "구체 포팅 제안", "demo1_fit": "어디에 어떻게 붙나", "codex_surface": "hook:PreToolUse|wrapper|AGENTS.md|none"} ],
  "dropped": [ {"item": "...", "why": "도메인 특수|스웜 충돌|토큰 낭비|기타", "evidence": "path:line"} ],
  "notes": ""
}"""

PREAMBLE = """## skill_absorb 공통 프리앰블 (stateless headless 세션)
- 대화 없음. 스펙 파일 입력 → result.json + result.md + 종료코드 출력. 채팅 기억에 의존하지 마라.
- 비밀 읽기 금지(.env*, .secrets, auth.json), 값 출력 금지. git 쓰기 금지(commit/push/add -A/reset). 401/403/429 재시도 금지(원인 분류만).
- 쓰기는 이 레인의 출력 폴더 안에서만. 플러그인 폴더와 repo 는 읽기 전용(read-only). 다른 세션의 파일/락을 건드리지 마라, 프로세스를 죽이지 마라.
- 컨텍스트 80% 이상이면 breadcrumb.md(≤40줄)를 출력 폴더에 쓰고 원문은 raw/ 로 옮긴 뒤 이어간다.
- 전체 테스트 스위트/Gradle 빌드/18180 재시작 금지. 외부 API: 0회 (실호출 0) — 이번 분석은 구독 레인(Codex OAuth / Devin swe-2-max)만 사용, 유료 API 호출 불필요. `[AWX][api-spend]` 해당 없음."""


def text_files(inv):
    return [r for r in inv["files"] if r["ext"] in TEXT_EXT and r["bytes"] <= MAX_TEXT and r["category"] != "data"]


def unit_of(path):
    m = re.search(r"(?:^|/)skills/([^/]+)/", path)
    if m:
        return "skill:" + m.group(1)
    m = re.search(r"(?:^|/)scripts/([^/]+)/", path)
    if m:
        return "scripts:" + m.group(1)
    return "meta:" + path.split("/")[0]


def partition(files, n):
    """파일 목록을 서로소 n 조각으로. 같은 unit 이 가능하면 같은 조각에 머물게 한다(남은 바이트/남은 레인으로 목표 재계산)."""
    files = sorted(files, key=lambda r: (unit_of(r["path"]), r["path"]))
    n = max(1, min(n, len(files)))
    w = [max(r["bytes"], 1) for r in files]
    lanes, cur, acc = [], [], 0
    rest = sum(w)
    for i, r in enumerate(files):
        lanes_left = n - len(lanes)            # 현재 조각 포함
        target = (rest + acc) / lanes_left if lanes_left else rest
        files_left = len(files) - i
        same_unit = bool(cur) and unit_of(cur[-1]["path"]) == unit_of(r["path"])
        must_cut = bool(cur) and files_left <= lanes_left - 1
        want_cut = bool(cur) and lanes_left > 1 and (acc + w[i] / 2.0 > target * (1.25 if same_unit else 1.0))
        if must_cut or want_cut:
            lanes.append(cur)
            rest -= acc
            cur, acc = [], 0
        cur.append(r)
        acc += w[i]
    if cur:
        lanes.append(cur)
    return lanes


def lens_files(inv, rx, cats):
    cs = set(cats.split())
    pat = re.compile(rx, re.I)
    out = [r["path"] for r in inv["files"] if (r["category"] in cs or any(c == "eval" for c in cs) and r["category"] == "eval") and pat.search(r["path"])]
    if not out:
        out = [r["path"] for r in inv["files"] if r["category"] in cs][:30]
    return out


def out_dir(root, run, lane):
    return "data\\agent-handoff\\skill-absorb-%s\\%s" % (run, lane)


def lane_header(kind, run, lane, root, plugin, date, owner="sa"):
    od = out_dir(root, run, lane)
    return ("# %s_%s_%s\n- owner: %s\n- Project Root: %s\n- run: %s | lane: %s | model: %s\n"
            "Set-Location %s\n외부 API: 0회 (실호출 0)\nledger: %s\\\n") % (
        "PASTE_" + kind.upper(), lane, date, owner, root, run, lane, "swe-2-max" if kind == "devin" else "gpt-6.2-sol (effort ultra)", root, od)


def build_devin_spec(run, idx, lane, files, plugin, root, date):
    od = out_dir(root, run, lane)
    flist = "\n".join("- %s" % f["path"] for f in files)
    body = lane_header("devin", run, lane, root, plugin, date)
    body += """
@skill devin-cli-headless-spec
[ANTI-STOP] 끝까지 멈추지 말고 담당 파일을 모두 읽고 result.json/result.md 를 쓴 뒤 종료하세요.

## 0. 한 줄 목표
플러그인 `{plugin}` 의 담당 파일 조각({n}개)에서 demo-1/Codex 로 흡수할 '장점 메커니즘'만 최대치로 추출하고 구체 포팅안을 쓴다.

{preamble}

{ctx}

## 1. 입력 (읽기 전용) — 담당 파일 {n}개 (이 목록 밖 파일은 읽기만 가능, 분석 대상 아님)
플러그인 루트: {plugin}
{flist}

## 2. 수정 허용
수정 허용: {od}\\result.json, {od}\\result.md, {od}\\breadcrumb.md

## 3. 작업
D1: 담당 파일을 전부 끝까지 읽는다(파일당 1회 통째로, 부분 읽기 금지).
D2: 파일마다 '재사용 가능한 메커니즘/스타일'을 장점으로 추출. 우선순위: read-guard > structured-file-guard/builder > post-edit 즉시 린트 > ui_lint 수학검사 > 로깅 > evals/게이트 > 스킬 작성 스타일.
D3: 각 장점에 file:line 근거 + demo-1/Codex 포팅안(대상 경로, 훅 이벤트, Python 스니펫) + codex_surface 기재.
D4: result.json(아래 스키마) 과 result.md(사람용 전체 서술, 길이 제한 없음)를 {od}\\ 에 쓴다. 실패해도 status 와 이유를 남긴다.

{rule}

## 4. result.json 스키마 (UTF-8, 유효한 JSON 하나)
{schema}

## 수용 조건 (Acceptance)
- A1: {od}\\result.json 이 스키마대로 유효하고 files_read 가 담당 파일을 모두 포함한다.
- A2: 모든 strengths 항목에 evidence(file:line)와 port 가 있다. 미확인은 NOT_RUN.
- A3: 담당 파일 밖/repo 제품 소스 무변경. NOT_RUN 이 있으면 status=PARTIAL.
- A4: 마지막 stdout 줄: `STATUS: DONE` (또는 PARTIAL/BLOCKED) + 한 줄 요약.

## 절대 금지
- git push/commit/add -A/reset, .env/.secrets/auth.json 열람·출력, 유료 API 호출, 전체 테스트, 타 에이전트 lease/락 수정, repo 제품 소스·AGENTS.md·.codex/hooks.json 수정.

[ANTI-STOP] 작업을 완료하고 result.json 을 쓴 뒤 종료하세요.
""".format(plugin=plugin, n=len(files), preamble=PREAMBLE, ctx=DEMO1_CONTEXT, flist=flist, od=od, rule=MAX_OUTPUT_RULE, schema=RESULT_SCHEMA)
    return body


def build_codex_spec(run, idx, lane, desc, primary, plugin, root, date):
    od = out_dir(root, run, lane)
    plist = "\n".join("- %s" % p for p in primary)
    body = lane_header("codex", run, lane, root, plugin, date)
    body = "EFFORT: ultra\n" + body
    body += """
## 0. 한 줄 목표
렌즈 `{lane}` 로 플러그인 `{plugin}` 전체를 깊게 분석해 demo-1/Codex 에 흡수할 장점만 최대치로 추출하고, 포팅 프로토타입(Python stdlib)까지 만든다. (플러그인·repo 는 read-only)

## 렌즈
{desc}

{preamble}

{ctx}

## 1. 입력 (읽기 전용)
플러그인 루트: {plugin}
우선 읽을 파일(렌즈 기준 — 필요하면 다른 파일도 읽어도 된다):
{plist}
Codex 지원 사실은 추측하지 말고 확인하라: `codex --version`(0.163.0), https://developers.openai.com/codex/hooks 내용, ~/.codex/hooks.json 존재 여부, C:\\AbandonWare\\demo-1\\demo-1\\src\\.codex\\hooks.json (읽기 전용).

## 2. 수정 허용
수정 허용: {od}\\result.json, {od}\\result.md, {od}\\port\\README.md, {od}\\port\\proto.py, {od}\\port\\test_proto.py

## 3. 작업 (PLAN 형식으로 진행)
1. 우선 파일 + 렌즈 관련 모든 파일을 통째로 읽는다(부분 읽기 금지).
2. 메커니즘별 장점을 file:line 근거로 정리하고 Codex 표면(hook:이벤트 / wrapper / AGENTS.md / none)을 판정한다.
3. 키트가 이미 가진 구현(tools/skill_absorb/*)과 대조해 '놓친 장점·반례·오탐 위험'을 찾는다.
4. 가치 있는 포팅안은 {od}\\port\\proto.py + test_proto.py(unittest, stdlib)로 프로토타입을 만들고 로컬 실행한다(repo 외부 부작용 금지, 이 폴더 안에서만).
5. result.json(스키마) + result.md(전체 서술, 길이 제한 없음)를 쓴다.

{rule}

## 4. result.json 스키마 (UTF-8, 유효한 JSON 하나)
{schema}

## 수용 조건 (Acceptance)
- A1: result.json 유효, files_read 에 읽은 파일 전부, 모든 strengths 에 evidence+port.
- A2: 제안한 포팅 프로토타입은 실행 결과(명령, exit)를 result.md 에 남긴다. 실행 못 했으면 NOT_RUN.
- A3: 플러그인/repo 소스 무변경.
- A4: 최종 메시지 1행: `RESULT: PASS|PARTIAL|BLOCKED - <한 줄>`.

## 절대 금지
- git 쓰기, 비밀 열람·출력, 유료 API, 전체 테스트/Gradle 빌드, 18180 재시작, repo 제품 소스·AGENTS.md·.codex/hooks.json 수정, 타 세션 락/프로세스 건드리기.
""".format(lane=lane, plugin=plugin, desc=desc, preamble=PREAMBLE, ctx=DEMO1_CONTEXT, plist=plist, od=od, rule=MAX_OUTPUT_RULE, schema=RESULT_SCHEMA)
    return body


def cmd_fanout(a):
    inv = analyze(a.plugin)
    run = a.run
    date = now().strftime("%Y%m%d")
    run_dir = os.path.join(a.root, "var", "skill_absorb", "runs", run)
    lanes = []
    n_codex = min(a.codex, len(LENSES))
    for i in range(n_codex):
        name, desc, rx, cats = LENSES[i]
        lane = "sa-cx%02d" % (i + 1)
        prim = lens_files(inv, rx, cats)
        spec = build_codex_spec(run, i + 1, lane, desc, prim, a.plugin, a.root, date)
        p = os.path.join(run_dir, "codex", "PASTE_CODEX_%s_%s.txt" % (lane, date))
        write_text(p, spec)
        lanes.append({"lane": lane, "kind": "codex", "lens": name, "spec": p, "hash": sha(spec)[:16], "files": prim, "model": "gpt-6.2-sol", "effort": "ultra"})
    parts = partition(text_files(inv), a.devin)
    for i, fl in enumerate(parts):
        lane = "sa-dv%02d" % (i + 1)
        spec = build_devin_spec(run, i + 1, lane, fl, a.plugin, a.root, date)
        p = os.path.join(run_dir, "devin", "PASTE_DEVIN_sa-%02d_%s.txt" % (i + 1, date))
        write_text(p, spec)
        lanes.append({"lane": lane, "kind": "devin", "spec": p, "hash": sha(spec)[:16], "files": [f["path"] for f in fl], "model": "swe-2-max",
                      "units": sorted({unit_of(f["path"]) for f in fl})})
    # 서로소 검증
    seen = {}
    for L in lanes:
        if L["kind"] != "devin":
            continue
        for f in L["files"]:
            if f in seen:
                raise SystemExit("DISJOINT_VIOLATION %s in %s and %s" % (f, seen[f], L["lane"]))
            seen[f] = L["lane"]
    man = {"run": run, "created": now().isoformat(timespec="seconds"), "plugin": a.plugin, "root": a.root, "tools": a.tools,
           "codex_lanes": sum(1 for l in lanes if l["kind"] == "codex"), "devin_lanes": sum(1 for l in lanes if l["kind"] == "devin"),
           "devin_files_assigned": len(seen), "lanes": lanes}
    jdump(inv, os.path.join(run_dir, "inventory.json"))
    jdump(man, os.path.join(run_dir, "manifest.json"))
    print("FANOUT run=%s codex=%d devin=%d devin_files=%d dir=%s" % (run, man["codex_lanes"], man["devin_lanes"], len(seen), run_dir))
    return 0


# ───────────────────────────── launch ─────────────────────────────

def ps(cmd, timeout=60):
    r = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + cmd], capture_output=True, timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def free_ram_gb():
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("m", ctypes.c_ulong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong),
                        ("av", ctypes.c_ulonglong), ("tx", ctypes.c_ulonglong), ("ax", ctypes.c_ulonglong), ("ex", ctypes.c_ulonglong)]
        s = MS(); s.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
        return s.ap / 1024 ** 3
    except Exception:
        return 99.0


def live_counts():
    cmd = ("$p=Get-CimInstance Win32_Process;"
           "$c=@($p|?{$_.Name -match '^codex' -and $_.CommandLine -match '(?i)\\sexec\\s' -and $_.CommandLine -notmatch 'exec-server'}).Count;"
           "$d=@($p|?{$_.Name -match '^devin' -and $_.CommandLine -match '--prompt-file|\\s-p\\s'}).Count;"
           "$u=(Get-CimInstance Win32_Processor|Measure-Object LoadPercentage -Average).Average;"
           "@{codex=$c;devin=$d;cpu=$u}|ConvertTo-Json -Compress")
    try:
        rc, out, _ = ps(cmd)
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        return {"codex": 0, "devin": 0, "cpu": 0}


def codex_cap(tools):
    try:
        t = open(os.path.join(tools, "codex-dispatch", "pc_codex_gate.ps1"), encoding="utf-8", errors="replace").read()
        return int(re.search(r"\$cap\s*=\s*(\d+)", t).group(1))
    except Exception:
        return 10


def devin_cap(tools):
    c = jload(os.path.join(tools, "devin-dispatch", "dispatch.config.json"), {}) or {}
    return int(c.get("maxConcurrent", 20)), int(c.get("startStaggerSec", 20))


def last_json(text):
    for ln in reversed(text.strip().splitlines()):
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                return json.loads(ln)
            except Exception:
                continue
    return None


def cmd_launch(a):
    run_dir = os.path.join(a.root, "var", "skill_absorb", "runs", a.run)
    man = jload(os.path.join(run_dir, "manifest.json"))
    if not man:
        raise SystemExit("manifest 없음: 먼저 fanout")
    sp = os.path.join(run_dir, "launch_state.json")
    st = jload(sp, {})
    tools = a.tools
    ccap, dcap_stagger = codex_cap(tools), None
    dmax, stagger = devin_cap(tools)
    stagger = a.stagger if a.stagger is not None else stagger
    lc = live_counts()
    print("COST/CAP  codex: gpt-6.2-sol effort=ultra, live=%s cap=%s | devin: swe-2-max mode=dangerous(dispatcher default), live=%s cap=%s | freeRAM=%.1fGB cpu=%s%% | 외부 API 0회, 유료 호출 없음"
          % (lc.get("codex"), ccap, lc.get("devin"), dmax, free_ram_gb(), lc.get("cpu")))
    deadline = time.time() + a.max_min * 60
    while True:
        pending = [l for l in man["lanes"] if st.get(l["lane"], {}).get("status") not in ("launched", "duplicate", "failed")]
        # codex 먼저(확정 레인), 그 다음 devin
        pending.sort(key=lambda l: (l["kind"] != "codex", l["lane"]))
        progressed = False
        for l in pending:
            s = st.setdefault(l["lane"], {"status": "queued", "attempts": 0})
            if free_ram_gb() < a.min_ram:
                s["status"], s["note"] = "queued", "RAM<%sGB" % a.min_ram
                continue
            lc = live_counts()
            if lc.get("cpu", 0) >= 80:
                s["note"] = "cpu>=80"
                continue
            if l["kind"] == "codex" and lc.get("codex", 0) >= ccap:
                s["status"], s["note"] = "queued", "codex cap %s/%s" % (lc.get("codex"), ccap)
                continue
            if l["kind"] == "devin" and lc.get("devin", 0) >= dmax:
                s["status"], s["note"] = "queued", "devin cap %s/%s" % (lc.get("devin"), dmax)
                continue
            if not a.execute:
                s["status"], s["note"] = "dry_run", "would launch"
                continue
            res = dispatch(l, tools, a.root)
            s["attempts"] += 1
            s["at"] = now().isoformat(timespec="seconds")
            s["resp"] = res
            reason = (res or {}).get("reason", "")
            if res and (res.get("ok") is True or res.get("runDir") or res.get("started") or res.get("dispatched")) and not reason:
                s["status"] = "launched"
                progressed = True
                time.sleep(max(stagger, 0) + 2)
            elif reason in ("duplicate_brief_running", "duplicate", "already_done", "dedupe"):
                s["status"] = "duplicate"
            elif reason in ("cap", "pc_codex_cap", "owner_max", "owner_reserve", "lowmem", "conflict", "scope_conflict"):
                s["status"], s["note"] = "queued", reason
            else:
                s["status"] = "failed" if s["attempts"] >= 2 else "queued"
                s["note"] = "resp=%s" % json.dumps(res, ensure_ascii=False)[:300]
            jdump(st, sp)
        jdump(st, sp)
        left = [l for l in man["lanes"] if st.get(l["lane"], {}).get("status") in ("queued", None)]
        if not a.execute or not a.loop or not left or time.time() > deadline:
            break
        time.sleep(60)
    cnt = collections.Counter(v.get("status") for v in st.values())
    print("LAUNCH run=%s %s (execute=%s)" % (a.run, dict(cnt), a.execute))
    for l in man["lanes"]:
        v = st.get(l["lane"], {})
        print("  %-9s %-8s %s %s" % (l["lane"], v.get("status", "-"), l["kind"], v.get("note", "")))
    return 0


def dispatch(l, tools, root):
    if l["kind"] == "codex":
        script = os.path.join(tools, "codex-dispatch", "codex_dispatch.ps1")
        cmd = "& '%s' -Brief '%s' -Effort ultra -Model gpt-6.2-sol -Tag '%s' 2>&1 | Out-String" % (script, l["spec"], l["lane"])
    else:
        script = os.path.join(tools, "devin-dispatch", "devin_dispatch.ps1")
        cmd = "& '%s' -Brief '%s' -Model swe-2-max 2>&1 | Out-String" % (script, l["spec"])
    try:
        rc, out, err = ps(cmd, timeout=240)
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "dispatch_timeout"}
    j = last_json(out)
    if j is None:
        return {"ok": False, "reason": "unparsed", "raw": out.strip()[-300:], "rc": rc}
    if isinstance(j, dict) and "ok" not in j and j.get("runDir"):
        j["ok"] = True
    return j


# ───────────────────────────── collect ─────────────────────────────

def load_gate():
    import importlib.util
    spec = importlib.util.spec_from_file_location("eval_gate", os.path.join(KIT, "eval_gate.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def norm_title(t):
    return re.sub(r"[^0-9a-z가-힣]+", " ", (t or "").lower()).strip()


def cmd_collect(a):
    run_dir = os.path.join(a.root, "var", "skill_absorb", "runs", a.run)
    man = jload(os.path.join(run_dir, "manifest.json"))
    if not man:
        raise SystemExit("manifest 없음")
    base = os.path.join(a.root, "data", "agent-handoff", "skill-absorb-" + a.run)
    gate = load_gate()
    lanes, strengths, dropped = [], [], []
    for l in man["lanes"]:
        rp = os.path.join(base, l["lane"], "result.json")
        r = jload(rp)
        row = {"lane": l["lane"], "kind": l["kind"], "result": "MISSING", "problems": [], "strengths": 0}
        if r is not None:
            probs = gate.gate_lane(r)
            row.update({"result": "DONE" if (not probs and r.get("status") == "DONE") else ("PARTIAL" if r.get("status") in ("DONE", "PARTIAL") else str(r.get("status"))),
                        "problems": probs, "strengths": len(r.get("strengths") or [])})
            for s in r.get("strengths") or []:
                s = dict(s); s["lane"] = l["lane"]; s["kind"] = l["kind"]
                strengths.append(s)
            for d in r.get("dropped") or []:
                d = dict(d); d["lane"] = l["lane"]
                dropped.append(d)
        row["verdict_hint"] = dispatcher_verdict(a.tools, a.root, l)
        lanes.append(row)

    def score(s):
        try:
            return s["impact"] * 3 - s["effort"] - s["risk"] * 2
        except Exception:
            return -99
    merged = {}
    for s in sorted(strengths, key=score, reverse=True):
        k = norm_title(s.get("title"))
        if k in merged:
            merged[k]["also"].append(s["lane"])
            merged[k]["evidence"] = list(dict.fromkeys(merged[k]["evidence"] + (s.get("evidence") or [])))
        else:
            s["also"] = []
            s["evidence"] = list(s.get("evidence") or [])
            merged[k] = s
    ranked = sorted(merged.values(), key=score, reverse=True)
    md = ["# STRENGTHS (run %s)" % a.run, "", "생성: %s KST | 레인 결과 %d/%d | 장점 %d (중복 병합 후 %d)" % (
        now().strftime("%Y-%m-%d %H:%M"), sum(1 for x in lanes if x["result"] != "MISSING"), len(lanes), len(strengths), len(ranked)),
        "점수 = impact*3 - effort - risk*2 (높을수록 먼저)", ""]
    for i, s in enumerate(ranked, 1):
        md += ["## %d. %s  `%s` (score %s)" % (i, s.get("title", "?"), s.get("id", "?"), score(s)),
               "- 메커니즘: %s | impact %s / effort %s / risk %s | Codex 표면: %s | 레인: %s%s" % (
                   s.get("mechanism"), s.get("impact"), s.get("effort"), s.get("risk"), s.get("codex_surface"), s["lane"], (" +" + ",".join(s["also"])) if s["also"] else ""),
               "- 근거: " + "; ".join(s["evidence"][:6]),
               "- 포팅: " + str(s.get("port", "")).strip().replace("\n", "\n  "),
               "- demo-1 적합: " + str(s.get("demo1_fit", "")), ""]
    write_text(os.path.join(base, "STRENGTHS.md"), "\n".join(md))
    dm = ["# DROPPED (단점/도메인 특수 — 흡수 안 함) run %s" % a.run, "",
          "고정: skill-router-reminder, inject-agents-md — T2SU 본인이 커밋 410d524 에서 hooks.json 등록 제거(+0 -10) → 포팅 금지.", ""]
    seen = set()
    for d in dropped:
        k = norm_title(d.get("item"))
        if k in seen:
            continue
        seen.add(k)
        dm.append("- **%s** — %s (%s) [%s]" % (d.get("item"), d.get("why"), d.get("evidence", ""), d["lane"]))
    write_text(os.path.join(base, "DROPPED.md"), "\n".join(dm))
    rep = ["# RUN_REPORT %s" % a.run, "", "| lane | kind | 결과 | 장점수 | 디스패처 판정 | 문제 |", "|---|---|---|---|---|---|"]
    for x in lanes:
        rep.append("| %s | %s | %s | %s | %s | %s |" % (x["lane"], x["kind"], x["result"], x["strengths"], x["verdict_hint"], "; ".join(x["problems"][:2])))
    write_text(os.path.join(base, "RUN_REPORT.md"), "\n".join(rep))
    jdump({"lanes": lanes, "ranked": len(ranked)}, os.path.join(base, "collect.json"))
    c = collections.Counter(x["result"] for x in lanes)
    print("COLLECT run=%s lanes=%s ranked_strengths=%d dropped=%d -> %s" % (a.run, dict(c), len(ranked), len(seen), base))
    return 0


def dispatcher_verdict(tools, root, l):
    try:
        if l["kind"] == "devin":
            pat = re.compile(r"PASTE_DEVIN_" + re.escape(os.path.basename(l["spec"])[len("PASTE_DEVIN_"):-4]), re.I)
            rd = os.path.join(tools, "devin-dispatch", "runs")
            for d in sorted(os.listdir(rd), reverse=True):
                if pat.search(d):
                    v = os.path.join(rd, d, "verdict.txt")
                    return open(v, encoding="utf-8", errors="replace").read().strip()[:40] if os.path.exists(v) else "RUNNING"
        else:
            rd = os.path.join(root, "var", "grokbot-codex-runs")
            for d in sorted(os.listdir(rd), reverse=True):
                if d.endswith("-" + l["lane"]):
                    lm = os.path.join(rd, d, "last_message.md")
                    if os.path.exists(lm):
                        m = re.search(r"RESULT:\s*(\w+)", open(lm, encoding="utf-8", errors="replace").read())
                        return m.group(0) if m else "ENDED_NO_RESULT_LINE"
                    return "RUNNING"
    except Exception:
        pass
    return "-"


def cmd_status(a):
    run_dir = os.path.join(a.root, "var", "skill_absorb", "runs", a.run)
    st = jload(os.path.join(run_dir, "launch_state.json"), {})
    man = jload(os.path.join(run_dir, "manifest.json"), {"lanes": []})
    base = os.path.join(a.root, "data", "agent-handoff", "skill-absorb-" + a.run)
    for l in man["lanes"]:
        done = os.path.exists(os.path.join(base, l["lane"], "result.json"))
        print("%-9s %-8s launch=%-9s result.json=%s verdict=%s" % (l["lane"], l["kind"], st.get(l["lane"], {}).get("status", "-"), done, dispatcher_verdict(a.tools, a.root, l)))
    return 0


# ───────────────────────────── install ─────────────────────────────

def hook_entries():
    H = os.path.join(KIT, "hooks")

    def cmd(script):
        return "python -B \"%s\"" % os.path.join(H, script)
    return {
        "PreToolUse": [
            {"matcher": "^Bash$", "hooks": [{"type": "command", "command": cmd("skill_read_guard.py"), "commandWindows": cmd("skill_read_guard.py"), "timeout": 5,
                                              "statusMessage": "skill_absorb: 문서 부분읽기 가드"}]},
            {"matcher": "^(Bash|apply_patch|Edit|Write)$", "hooks": [{"type": "command", "command": cmd("structured_file_guard.py"), "commandWindows": cmd("structured_file_guard.py"),
                                                                       "timeout": 5, "statusMessage": "skill_absorb: 구조화 파일 가드"}]}],
        "PostToolUse": [
            {"matcher": "^(apply_patch|Edit|Write|Bash)$", "hooks": [{"type": "command", "command": cmd("post_edit_lint.py"), "commandWindows": cmd("post_edit_lint.py"),
                                                                       "timeout": 40, "statusMessage": "skill_absorb: 편집 직후 린트"}]},
            {"matcher": "^(Bash|mcp__.*)$", "hooks": [{"type": "command", "command": cmd("hook_log.py"), "commandWindows": cmd("hook_log.py"), "async": True, "timeout": 5}]}],
    }


def cmd_install(a):
    hp = os.path.join(os.path.expanduser("~"), ".codex", "hooks.json") if not a.hooks_file else a.hooks_file
    entries = hook_entries()
    cur = jload(hp, None)
    existed = cur is not None
    doc = cur if existed else {"description": "skill_absorb ports (T2SU msw-ai-coding-plugins 장점 이식): read-guard / structured-file-guard / post-edit-lint / hook_log", "hooks": {}}
    added = []
    for ev, groups in entries.items():
        lst = doc.setdefault("hooks", {}).setdefault(ev, [])
        have = json.dumps(lst, ensure_ascii=False)
        for g in groups:
            script = os.path.basename(re.search(r'([\w]+\.py)', g["hooks"][0]["command"]).group(1))
            if script in have:
                continue
            lst.append(g)
            added.append("%s:%s" % (ev, script))
    print("INSTALL target=%s existed=%s add=%s" % (hp, existed, added))
    print("  Codex 신뢰: 신규 훅은 /hooks 에서 한 번 검토·신뢰해야 실행됨(문서: 새/변경 훅은 신뢰 전까지 스킵). 이 키트는 trusted_hash 를 직접 쓰지 않는다.")
    if not a.apply:
        print("  (dry-run) --apply 로 실제 적용. 변경 전 백업: %s.bak-skill-absorb-<ts>" % hp)
        return 0
    if not added:
        print("  이미 설치됨 — 변경 없음")
        return 0
    if existed:
        b = "%s.bak-skill-absorb-%s" % (hp, now().strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(hp, b)
        print("  backup=" + b)
    os.makedirs(os.path.dirname(hp), exist_ok=True)
    tmp = hp + ".tmp-sa"
    jdump(doc, tmp)
    json.load(open(tmp, encoding="utf-8"))
    os.replace(tmp, hp)
    json.load(open(hp, encoding="utf-8"))
    print("  OK 설치·재파싱 검증 완료. 롤백: %s" % ("백업 파일로 복원" if existed else "새로 만든 파일 삭제(" + hp + ")"))
    return 0


# ───────────────────────────── check-hooks ─────────────────────────────

def cmd_check_hooks(a):
    import tempfile
    H = os.path.join(KIT, "hooks")
    results, evals = [], []

    def run(script, ev, env=None):
        e = dict(os.environ); e.update(env or {})
        r = subprocess.run([sys.executable, "-B", os.path.join(H, script)], input=json.dumps(ev).encode("utf-8"), capture_output=True, env=e, timeout=60)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    tmp = tempfile.mkdtemp(prefix="sa_check_")
    open(os.path.join(tmp, "bad.json"), "w").write("{oops")
    os.makedirs(os.path.join(tmp, ".git"))
    checks = [
        ("read-guard: 부분 읽기 차단(exit2)", lambda: run("skill_read_guard.py", {"tool_name": "Bash", "tool_input": {"command": "Get-Content .agents/skills/x/SKILL.md -TotalCount 40"}, "cwd": tmp})[0] == 2,
         "skill_read_guard.py exit==2"),
        ("read-guard: 통째 읽기 통과", lambda: run("skill_read_guard.py", {"tool_name": "Bash", "tool_input": {"command": "Get-Content -Raw -Encoding UTF8 .agents/skills/x/SKILL.md"}, "cwd": tmp})[0] == 0,
         "skill_read_guard.py exit==0"),
        ("structured-guard: 비밀파일 읽기 차단", lambda: run("structured_file_guard.py", {"tool_name": "Bash", "tool_input": {"command": "cat .env"}, "cwd": tmp})[0] == 2, "exit==2"),
        ("structured-guard: 설정 raw 편집 차단, 빌더 경유 통과",
         lambda: run("structured_file_guard.py", {"tool_name": "Write", "tool_input": {"file_path": "x\\dispatch.config.json"}})[0] == 2 and
         run("structured_file_guard.py", {"tool_name": "Bash", "tool_input": {"command": "python -B safe_edit.py set-json dispatch.config.json a 1"}})[0] == 0, "Write→2, safe_edit→0"),
        ("post-lint: 깨진 JSON 즉시 block 피드백", lambda: '"decision": "block"' in run("post_edit_lint.py", {"tool_name": "Write", "tool_input": {"file_path": os.path.join(tmp, "bad.json")}, "cwd": tmp})[1], "decision:block"),
        ("hook_log: mcp 로그에 값 미기록", lambda: (run("hook_log.py", {"tool_name": "mcp__s__t", "tool_input": {"token": "ZZSECRETZZ"}, "tool_response": "ok", "cwd": tmp}, {"SA_ROOT": tmp}) and
                                                 "ZZSECRETZZ" not in open(os.path.join(tmp, "var", "skill_absorb", "logs", "mcp.log"), encoding="utf-8").read()), "mcp.log no secret"),
    ]
    for i, (name, fn, ev) in enumerate(checks, 1):
        try:
            ok = bool(fn())
        except Exception as e:
            ok, ev = False, "exception %s" % e
        print("%s  %s" % ("PASS" if ok else "FAIL", name))
        evals.append({"id": i, "prompt": name, "assertions": [ev]})
        results.append({"eval_id": i, "passed": ok, "evidence": ["check-hooks live run: " + ev] if ok else []})
    ep = os.path.join(KIT, "evals")
    jdump({"skill_name": "skill_absorb", "evals": evals}, os.path.join(ep, "hooks_evals.json"))
    jdump({"scope": "check-hooks live subprocess run", "results": results}, os.path.join(ep, "hooks_results.json"))
    g = load_gate()
    rows, fail, inc = g.gate_evals({"evals": evals}, {"results": results})
    print("EVAL_GATE %s" % ("FAIL" if fail else ("INCOMPLETE" if inc else "PASS")))
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if fail else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT)
    ap.add_argument("--tools", default=DEFAULT_TOOLS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("analyze"); p.add_argument("plugin"); p.add_argument("--out")
    p = sub.add_parser("fanout"); p.add_argument("--plugin", required=True); p.add_argument("--run", required=True)
    p.add_argument("--codex", type=int, default=8); p.add_argument("--devin", type=int, default=20)
    p = sub.add_parser("launch"); p.add_argument("--run", required=True); p.add_argument("--execute", action="store_true")
    p.add_argument("--loop", action="store_true"); p.add_argument("--max-min", type=int, default=90, dest="max_min")
    p.add_argument("--stagger", type=int, default=None); p.add_argument("--min-ram", type=float, default=6.0, dest="min_ram")
    p = sub.add_parser("collect"); p.add_argument("--run", required=True)
    p = sub.add_parser("status"); p.add_argument("--run", required=True)
    p = sub.add_parser("install"); p.add_argument("--apply", action="store_true"); p.add_argument("--hooks-file", dest="hooks_file")
    sub.add_parser("check-hooks")
    a = ap.parse_args()
    if a.cmd == "analyze":
        inv = analyze(a.plugin)
        if a.out:
            jdump(inv, a.out)
        print("ANALYZE files=%d bytes=%d categories=%s hooks=%d skills=%d" % (inv["file_count"], inv["total_bytes"], inv["categories"], len(inv["hooks"]), len(inv["skills"])))
        return 0
    return {"fanout": cmd_fanout, "launch": cmd_launch, "collect": cmd_collect, "status": cmd_status, "install": cmd_install, "check-hooks": cmd_check_hooks}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
