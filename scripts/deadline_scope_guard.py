#!/usr/bin/env python3
"""deadline_scope_guard.py - guard-deadline-scope 정량 판정 CLI (읽기 전용).

demo-1 작업의 마감·범위 판단을 문서 규칙
(docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md)에서 실행 가능한
판정으로 내린다. 출력 판정은 권고이며 삭제·취소·기능 제거·규칙 우회의
권한이 아니다. 네트워크 0, 쓰기 0.

개정 계약 (2026-12-07):
  - 과거 문서 컨텍스트 날짜(2026-10-16)를 현재 작업의 기본 마감일로 강제 적용하지 않는다.
  - CLI에서 --deadline 생략 시 AWX_APPROVED_DEADLINE 환경변수가 있을 때만 승인 마감으로 채택하고,
    없으면 deadline=null 로 평가해 과거 마감일(-N일)로 인한 오판(reduce-scope/reject)을 방지한다.
  - 명시적으로 --deadline 또는 approved_budget_seconds 가 주어지면 해당 승인 한도를 엄격히 적용한다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime

SCHEMA = "awx.deadline-scope-guard.v1"
HISTORICAL_CONTEXT_DEADLINE = "2026-10-16"
DEFAULT_DEADLINE = HISTORICAL_CONTEXT_DEADLINE  # backward-compatible symbol for legacy imports
VERDICTS = (
    "adopt-minimal",
    "reduce-scope",
    "defer",
    "reject-current-design",
    "insufficient-evidence",
)
PLAN_FACTOR = 2.0          # 추정의 약 2배 = 초기 계획 여유
BROWSER_BUFFER_S = 120     # 브라우저/E2E 검증 버퍼
AI_DEFER_DAYS = 14         # 신규 외부 AI 도입 보류 마감 임계
SHORT_TASK_S = 3600        # 짧은 요청 상한
RISK_RE = re.compile(r"(?i)(auth|security|session|token|common)")
TASK_TYPES = ("P0", "fix", "feature", "refactor", "ai-integration")

# 신규 외부 AI/오케스트레이터(Jev 등) 도입 거절 3대 기준
EXTERNAL_AI_GATE = [
    "api-docs-missing: 공급자 공식 API 문서 부재",
    "circular-dependency-risk: 순환 의존 위험",
    "no-local-fallback-10ms: 10ms 로컬 폴백 불가",
]


def _parse_date(raw, flag):
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        raise SystemExit(
            "deadline-scope-guard: %s must be YYYY-MM-DD (got %r)" % (flag, raw))


def judge(task_type, targets, est_seconds, has_browser_verify,
          has_e2e_evidence, deadline=None, today=None,
          approved_budget_seconds=None, deadline_source="explicit"):
    """규칙 체인 -> 판정 dict. 첫 매칭 규칙이 verdict를 결정한다."""
    today = today or date.today()
    targets = [t for t in (targets or []) if t]
    risky = sorted(t for t in targets if RISK_RE.search(t))
    browser_buffer = BROWSER_BUFFER_S if has_browser_verify else 0
    planned_budget = (est_seconds * PLAN_FACTOR + browser_buffer
                      if est_seconds is not None else None)

    days_remaining = (deadline - today).days if deadline is not None else None
    deadline_rem_sec = days_remaining * 86400 if days_remaining is not None else None
    approved_sec = (max(0, int(approved_budget_seconds))
                    if approved_budget_seconds is not None else None)

    if deadline_rem_sec is not None and approved_sec is not None:
        remaining_seconds = min(deadline_rem_sec, approved_sec)
    elif deadline_rem_sec is not None:
        remaining_seconds = deadline_rem_sec
    else:
        remaining_seconds = approved_sec

    over_budget = (planned_budget is not None
                   and remaining_seconds is not None
                   and planned_budget > remaining_seconds)

    res = {
        "schemaVersion": SCHEMA,
        "verdict": None,
        "deadline": deadline.isoformat() if deadline is not None else None,
        "deadlineSource": deadline_source if deadline is not None else "unpinned_no_active_deadline",
        "now": today.isoformat(),
        "daysRemaining": days_remaining,
        "taskType": task_type,
        "targets": targets,
        "riskyTargets": risky,
        "estSeconds": est_seconds,
        "planFactor": PLAN_FACTOR,
        "browserBufferSeconds": browser_buffer,
        "plannedBudgetSeconds": planned_budget,
        "approvedBudgetSeconds": approved_sec,
        "remainingSeconds": remaining_seconds,
        "evidence": {
            "hasBrowserVerify": bool(has_browser_verify),
            "hasE2eEvidence": bool(has_e2e_evidence),
        },
        "reasons": [],
        "nextAction": "",
    }

    def done(verdict, reasons, next_action):
        res["verdict"] = verdict
        res["reasons"] = reasons
        res["nextAction"] = next_action
        return res

    # 1. P0·보안·정확성 결함은 마감을 이유로 미루지 않는다.
    if task_type == "P0":
        return done("adopt-minimal",
                    ["P0·보안·정확성 결함: 마감 압박과 무관하게 최소 수정과 "
                     "검증을 우선한다"],
                    "필요한 최소 diff와 관련 검증부터 진행")

    # 2. 판정 근거 전무
    if not targets and est_seconds is None \
            and not (has_browser_verify or has_e2e_evidence):
        return done("insufficient-evidence",
                    ["변경 대상·추정·재현 증거가 모두 없어 범위 판정 불가"],
                    "재현 증거 또는 대상 파일 목록을 먼저 확보")

    # 3. 신규 외부 AI/오케스트레이터 도입의 마감 검증 및 압박 보류
    if task_type == "ai-integration":
        if days_remaining is None:
            res["externalAiGate"] = list(EXTERNAL_AI_GATE)
            return done("insufficient-evidence",
                        ["신규 외부 AI/오케스트레이터 도입: 승인된 현재 마감일(--deadline) 미지정"]
                        + EXTERNAL_AI_GATE,
                        "승인된 마감일과 3대 기준 충족 증거를 먼저 확인")
        if days_remaining <= AI_DEFER_DAYS:
            res["externalAiGate"] = list(EXTERNAL_AI_GATE)
            return done("defer",
                        ["신규 외부 AI/오케스트레이터 도입: 마감 잔여 %d일 "
                         "(<=%d일) — 통합·검증·복구 비용 불확실" % (
                             days_remaining, AI_DEFER_DAYS)] + EXTERNAL_AI_GATE,
                        "기존 대안 유지 + 재검토 조건(3대 기준 충족 증거) 제시")

    # 4. 계획 예산이 승인된 잔여 마감/예산을 초과
    if over_budget:
        if task_type == "refactor":
            return done("reject-current-design",
                        ["계획 예산 %ds가 잔여 %ds 초과 — 현재 재설계 "
                         "설계로는 마감 내 완료 불가" % (
                             planned_budget, remaining_seconds)],
                        "더 단순한 기존 대안으로 목표 재구성")
        return done("reduce-scope",
                    ["계획 예산 %ds가 잔여 %ds 초과 — 범위 축소 필요" % (
                        planned_budget, remaining_seconds)],
                    "P0·검증·복구 시간을 cap 안에서 먼저 확보하고 범위 축소")

    # 5. 짧은 요청의 인증·공통 코드 침범
    if risky and task_type in ("fix", "feature") \
            and (est_seconds is None or est_seconds <= SHORT_TASK_S):
        return done("reduce-scope",
                    ["짧은 요청이 인증/공통 코드로 번짐: " + ", ".join(risky)],
                    "위험 경로를 분리 평가하고 허용된 최소 경로만 선택")

    # 6. 기본
    return done("adopt-minimal",
                ["최소 변경으로 목표 달성 가능"],
                "허용 범위에서 source RED -> 최소 diff -> GREEN 순서 유지")


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(
        description="guard-deadline-scope 정량 판정 CLI (읽기 전용, 권고)")
    ap.add_argument("--deadline", default=None,
                    help="승인된 마감일 YYYY-MM-DD (미지정 시 AWX_APPROVED_DEADLINE 확인, 과거 고정값 자동 적용 안 함)")
    ap.add_argument("--now", default=None,
                    help="YYYY-MM-DD 기준일 (기본 오늘, 로컬 날짜)")
    ap.add_argument("--approved-budget-seconds", type=int, default=None,
                    help="사용자가 승인한 상위 작업 잔여 시간 예산(초)")
    ap.add_argument("--target", action="append", default=[],
                    help="변경 대상 파일 경로 (반복 가능)")
    ap.add_argument("--task-type", default="fix", choices=TASK_TYPES,
                    help="작업 유형 (기본 fix)")
    ap.add_argument("--est-seconds", type=int, default=None,
                    help="추정 작업 시간(초); 미지정 시 예산 판정 생략")
    ap.add_argument("--has-browser-verify", action="store_true",
                    help="브라우저/E2E 검증 필요 시 120s 버퍼 추가")
    ap.add_argument("--has-e2e-evidence", action="store_true",
                    help="E2E/재현 증거 보유")
    ap.add_argument("--json", action="store_true", help="JSON 출력")
    args = ap.parse_args(argv)

    today = (_parse_date(args.now, "--now") if args.now else date.today())
    env_deadline = os.environ.get("AWX_APPROVED_DEADLINE", "").strip()
    if args.deadline:
        deadline = _parse_date(args.deadline, "--deadline")
        d_source = "cli_explicit"
    elif env_deadline:
        deadline = _parse_date(env_deadline, "AWX_APPROVED_DEADLINE")
        d_source = "env_approved"
    else:
        deadline = None
        d_source = "unpinned_no_active_deadline"

    res = judge(args.task_type, args.target, args.est_seconds,
                args.has_browser_verify, args.has_e2e_evidence,
                deadline, today,
                approved_budget_seconds=args.approved_budget_seconds,
                deadline_source=d_source)

    if args.json:
        print(json.dumps(res, ensure_ascii=True))
    else:
        print("verdict: %s" % res["verdict"])
        if res["deadline"] is not None:
            print("deadline: %s (daysRemaining=%d, source=%s)" % (
                res["deadline"], res["daysRemaining"], res["deadlineSource"]))
        else:
            print("deadline: unpinned (historical %s ignored)" % HISTORICAL_CONTEXT_DEADLINE)
        if res["plannedBudgetSeconds"] is not None:
            print("plannedBudgetSeconds: %d (est=%ds x%s + browser=%ds)" % (
                res["plannedBudgetSeconds"], res["estSeconds"],
                res["planFactor"], res["browserBufferSeconds"]))
        else:
            print("plannedBudgetSeconds: n/a (est 미지정)")
        print("remainingSeconds: %s" % (
            res["remainingSeconds"] if res["remainingSeconds"] is not None else "unpinned"))
        if res["riskyTargets"]:
            print("riskyTargets: %s" % ", ".join(res["riskyTargets"]))
        for reason in res["reasons"]:
            print("reason: %s" % reason)
        print("nextAction: %s" % res["nextAction"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
