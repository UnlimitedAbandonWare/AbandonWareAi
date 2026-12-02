# -*- coding: utf-8 -*-
"""pc_audit 리뷰어 어댑터 — 선택적(기본 OFF) 외부 리뷰어 프롬프트/verdict 규약.

- 프롬프트: var/pc-audit/review-prompt-<agent>-<ts>.md (항상 생성 가능)
- verdict 규약: 리뷰어가 var/pc-audit/verdict-<agent>-<ts>.md 에만 씀. 자동 승인 없음.
- 실제 호출: --invoke-reviewers AND configs/pc_audit/reviewers.json enabled:true 둘 다 필요.
  1일·에이전트별 호출 상한 + 예산 카운터(var/pc-audit/reviewer-budget.json).
"""
import argparse
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pca_common as pc  # noqa: E402

BUDGET_PATH = "reviewer-budget.json"


def build_prompt(root, agent, latest):
    ts = pc.now_kst().strftime("%Y%m%d%H%M%S")
    issues = latest.get("issues") or []
    lines = [
        "# pc_audit 리뷰 요청 (%s)" % agent, "",
        "당신은 읽기 전용 리뷰어다. 아래 감사 결과를 검토해 verdict 파일만 작성한다.",
        "verdict 경로: `var/pc-audit/verdict-%s-<ts>.md` — 형식:", agent, "",
        "```", "verdict: ok|concern|urgent", "notes: <한 줄 근거>",
        "rules_seen: <평가된 규칙 수>", "```", "",
        "자동 조치·파일 수정 금지. verdict는 사람/다음 에이전트가 읽기만 한다.", "",
        "## latest.json 요약", "",
        "- ts: %s" % latest.get("ts"),
        "- counts: %s" % json.dumps(latest.get("counts", {}), ensure_ascii=False),
        "- issues:"] + [
            "  - [%s] %s — %s" % (i.get("severity"), i.get("id"), i.get("desc")) for i in issues
        ] + ["", "## 판정 질문", "",
             "1. 이슈 중 오탐으로 보이는 것", "2. 누락된 모순 신호", "3. urgent 승격 필요 여부"]
    name = "review-prompt-%s-%s.md" % (agent, ts)
    path = os.path.join(root, "var", "pc-audit", name)
    pc.write_text(path, "\n".join(lines) + "\n")
    return path


def _budget_load(root):
    return pc.read_json(os.path.join(root, "var", "pc-audit", BUDGET_PATH), {}) or {}


def _budget_save(root, b):
    pc.write_json(os.path.join(root, "var", "pc-audit", BUDGET_PATH), b)


def _calls_today(budget, agent):
    day = pc.now_kst().strftime("%Y%m%d")
    return (budget.get(day) or {}).get(agent, 0)


def can_invoke(cfg, budget, agent):
    if not cfg.get("enabled"):
        return False, "enabled:false"
    cap = int((cfg.get("agents") or {}).get(agent, {}).get("dailyCap", cfg.get("dailyCap", 2)))
    if _calls_today(budget, agent) >= cap:
        return False, "daily-cap(%d) reached" % cap
    return True, "ok"


def invoke(root, agent, prompt_path, cfg):
    spec = (cfg.get("agents") or {}).get(agent) or {}
    cmd_tpl = spec.get("command")
    if not cmd_tpl:
        return {"ok": False, "reason": "no command configured for %s" % agent}
    cmd = [c.replace("{prompt}", prompt_path) for c in cmd_tpl]
    try:
        r = subprocess.run(cmd, timeout=int(spec.get("timeoutSec", 120)),
                           capture_output=True, text=True)
        return {"ok": r.returncode == 0, "exit": r.returncode,
                "stdoutTail": (r.stdout or "")[-400:]}
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"ok": False, "reason": str(e)[:200]}


def main(argv=None):
    ap = argparse.ArgumentParser(description="pc_audit 리뷰어 프롬프트 생성 / 선택적 호출")
    ap.add_argument("--root", default=".")
    ap.add_argument("--agents", default=None, help="쉼표 구분. 기본=reviewers.json enabled 목록")
    ap.add_argument("--invoke-reviewers", action="store_true",
                    help="실제 호출 — reviewers.json enabled:true도 함께 필요")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    cfg = pc.read_json(os.path.join(root, "configs", "pc_audit", "reviewers.json"), {}) or {}
    latest = pc.read_json(os.path.join(root, "var", "pc-audit", "latest.json"), {}) or {}
    agents = (args.agents.split(",") if args.agents
              else [a for a, s in (cfg.get("agents") or {}).items()])
    out = []
    budget = _budget_load(root)
    for agent in agents:
        p = build_prompt(root, agent, latest)
        rec = {"agent": agent, "prompt": p,
               "verdictConvention": "var/pc-audit/verdict-%s-<ts>.md" % agent}
        if args.invoke_reviewers:
            ok, why = can_invoke(cfg, budget, agent)
            if ok:
                rec["invoke"] = invoke(root, agent, p, cfg)
                day = pc.now_kst().strftime("%Y%m%d")
                budget.setdefault(day, {})[agent] = _calls_today(budget, agent) + 1
            else:
                rec["invoke"] = {"ok": False, "reason": why}
        else:
            rec["invoke"] = {"ok": False, "reason": "prompt-only (use --invoke-reviewers + enabled:true)"}
        out.append(rec)
    _budget_save(root, budget)
    print(json.dumps({"prompts": out}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
