#!/usr/bin/env python3
"""Offline Antigravity depth benchmark keys and scoring."""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# ---------- ground-truth extraction ----------

def read_lines(rel: str) -> list:
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace").splitlines()


def key_e() -> dict:
    """Find the reason emitted by the retired project launcher."""
    value = "antigravity_external_execution_disabled"
    lines = read_lines("Start-Agy-CLI.bat")
    return {"lines": [i for i, line in enumerate(lines, 1) if value in line], "value": value}


def key_m() -> dict:
    """name + start line of the same-tier picker fn and its two compare keys."""
    lines = read_lines("scripts/agy_model_latest.ps1")
    fname, fline = None, None
    for i, ln in enumerate(lines):
        if ln.startswith("function ") and "BestSameTier" in ln:
            fname = ln.split()[1].strip(); fline = i + 1; break
    criteria = []
    for ln in lines:
        criteria += re.findall(r"-ne \$Cur\.(\w+)", ln)
    return {"func": fname or "Get-BestSameTier", "line": fline or 0,
            "criteria": sorted(set(criteria)) or ["family", "tier"]}


def key_h() -> dict:
    """First five level-two sections and the PROTO_OPEN rule path."""
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8-sig")
    titles = []
    for line_number, ln in enumerate(text.splitlines(), 1):
        m = re.match(r"^##\s+(.+?)\s*$", ln)
        if m and len(titles) < 5:
            titles.append({"title": m.group(1)[:60],
                           "line": line_number})
    proto = ""
    for line in text.splitlines():
        if "PROTO_OPEN" in line:
            link = re.search(r"DEMO1-PROTOTYPE-AUTH[A-Z-]*\.md", line)
            if link:
                candidate = Path("docs/agents-rules") / link.group()
                if (ROOT / candidate).is_file():
                    proto = candidate.as_posix()
                    break
    return {"titles": titles, "protoDoc": proto}


# ---------- prompts ----------

def prompt_for(tid: str, arm: str) -> str:
    q = {
        "E": ("Start-Agy-CLI.bat에서 종료 사유를 출력하는 줄의 "
              "줄 번호와 값을 알려줘. 파일 수정 금지. 마지막 줄에 JSON 한 줄: "
              '{"line": <번호>, "value": "<값>"}'),
        "M": ("scripts\\agy_model_latest.ps1에서 '최신 같은 티어 모델'을 고르는 "
              "함수의 이름과 시작 줄 번호, 그리고 그 함수가 비교하는 두 기준을 "
              "알려줘. 파일 수정 금지. 마지막 줄에 JSON 한 줄: "
              '{"func": "<이름>", "line": <번호>, "criteria": ["<기준1>", "<기준2>"]}'),
        "H": ("AGENTS.md에서 "
              "첫 ## 절 제목 5개와 각 시작 줄 번호, 그리고 "
              "PROTO_OPEN 관련 절이 가리키는 상세 문서 경로(docs/...)를 알려줘. "
              "파일 수정 금지. 마지막 줄에 JSON 한 줄: "
              '{"titles": ["제목1","제목2","제목3","제목4","제목5"], '
              '"protoDoc": "<docs/... 경로>"}'),
    }[tid]
    if arm == "lite":
        return q
    return ("[지시] demo1-agy-depth-router 규칙으로 이 과제의 L1~L3 레벨을 먼저 "
            "판정하고 첫 줄에 [depth Lx: 이유]를 쓴 뒤 그 레벨의 절차대로 작업해. "
            "configs\\agy-depth.json 기준 적용. var\\agy-seed\\latest.md가 있으면 "
            "관련 부분만 참고하고, 인용하는 file:line 주장은 Select-String으로 "
            "재확인해. 초안이 끝나면 "
            ".agents\\skills\\demo1-agy-depth-router\\references\\depth-checklist.md "
            "기준으로 자기 검토 1회. L3라면 fact-verifier/red-team-reviewer "
            "서브에이전트를 invoke_subagent로 불러도 된다.\n\n" + q)


# ---------- grading ----------

def last_json(response: str):
    for ln in reversed(response.splitlines()):
        ln = ln.strip()
        if ln.startswith("{") and ln.endswith("}"):
            try:
                return json.loads(ln)
            except Exception:
                continue
    return None


def grade(tid: str, resp_json) -> float:
    key = KEYS[tid]
    if not isinstance(resp_json, dict):
        return 0.0
    if tid == "E":
        s = 0.0
        if resp_json.get("value") == key["value"]:
            s += 0.5
        try:
            if int(resp_json.get("line", -1)) in key["lines"]:
                s += 0.5
        except Exception:
            pass
        return s
    if tid == "M":
        s = 0.0
        if str(resp_json.get("func", "")).strip() == key["func"]:
            s += 0.5
        got = {str(c).lower() for c in (resp_json.get("criteria") or [])}
        for c in key["criteria"]:
            if c.lower() in got:
                s += 0.25
        return s
    if tid == "H":
        exp_titles = [t["title"] for t in key["titles"]]
        got = [str(t) for t in (resp_json.get("titles") or [])]
        hit = sum(1 for e in exp_titles
                  if any(e[:25].lower() in g.lower() or g[:25].lower() in e.lower()
                         for g in got))
        s = 0.6 * hit / max(1, len(exp_titles))
        proto = str(resp_json.get("protoDoc", "")).replace("\\", "/")
        if key["protoDoc"] and key["protoDoc"].lower() in proto.lower():
            s += 0.4
        return s
    return 0.0


TASKS = ["E", "M", "H"]
KEYS = {}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--tasks", default="E,M,H")
    ap.add_argument("--arm", default="both")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not args.dry_run:
        print(json.dumps({"status": "antigravity_external_execution_disabled"}))
        return 3
    tasks = [task for task in args.tasks.split(",") if task in TASKS]
    KEYS.update({task: {"E": key_e, "M": key_m, "H": key_h}[task]() for task in tasks})
    print(json.dumps({"keys": KEYS, "note": "dry run - no agy calls"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
