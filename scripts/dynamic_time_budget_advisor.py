#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dynamic_time_budget_advisor.py - 에이전트 자율 동적 시간 예산 & 타임아웃 판단 엔진 (SSOT).

개정 계약 (2026-12-07):
  1. 추천 예산(recommended)과 승인된 상위 예산(approvedParentBudget)을 엄격히 분리한다.
  2. 이전 실패 횟수만으로 예산을 1.75배 자동 확대하지 않는다:
     - 동일 원인 반복(same_cause_repeat), 새 증거 없음(no_new_evidence), 컨텍스트 오염(context_pollution) -> 확대 0 (x1.00, 피벗/압축 권고)
     - 공급자 429 / 인증 401·403 -> STOP_NO_REPLAY (자동 재시도 및 예산 확대 금지)
     - 새로운 근거·경로 변경이 확인된 복구 가능 실패(has_new_evidence 또는 route_changed)에만 상한 내 완충 허용
  3. 병렬 에이전트 실행 시 벽시계 경과 시간(wallClockSec)과 누적 에이전트 투입 시간(cumulativeAgentSec)을 분리 계량한다.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCHEMA_VERSION = "demo1.dynamic-time-budget.v2"
DEFAULT_RESERVE_SEC = 90

FAILURE_CAUSES = (
    "none",
    "recoverable_new_evidence",
    "same_cause_repeat",
    "no_new_evidence",
    "rate_limit_429",
    "auth_401_403",
    "context_pollution",
    "local_wait_expired",
)

TASK_TYPE_BASELINES: Dict[str, Dict[str, Any]] = {
    "read_only": {
        "base_timeout_sec": 180,
        "base_budget_min": 10,
        "base_turns": 2,
        "desc": "단순 문서/인벤토리/코드 검색 및 읽기 전용 분석",
    },
    "quick_fix": {
        "base_timeout_sec": 420,
        "base_budget_min": 20,
        "base_turns": 4,
        "desc": "단일 파일 범위 경량 버그 픽스 및 국소 수정",
    },
    "standard_feature": {
        "base_timeout_sec": 720,
        "base_budget_min": 35,
        "base_turns": 6,
        "desc": "일반 신규 기능 구현, 엔드포인트 추가, 스크립트 도구 작성",
    },
    "deep_refactor": {
        "base_timeout_sec": 1200,
        "base_budget_min": 60,
        "base_turns": 10,
        "desc": "다중 컴포넌트 리팩터링, 코어 아키텍처 개선, 스키마 마이그레이션",
    },
    "max_saturation_loop": {
        "base_timeout_sec": 1800,
        "base_budget_min": 180,
        "base_turns": 25,
        "desc": "장시간 다중 웨이브 캠페인, 복합 이슈 일괄 해결, 통합 검증",
    },
}

EXT_WEIGHTS: Dict[str, Tuple[int, int]] = {
    ".java": (60, 4),
    ".ts": (30, 2),
    ".tsx": (35, 2),
    ".js": (20, 1),
    ".py": (15, 1),
    ".ps1": (15, 1),
    ".md": (5, 0),
    ".txt": (5, 0),
    ".json": (10, 0),
}


def classify_task_from_goal(goal: str, files: List[str]) -> str:
    """목표 문구와 파일 목록을 기반으로 작업 유형을 자율 추론한다."""
    g_lower = goal.lower()
    if any(k in g_lower for k in ["3h", "3시간", "saturation", "포화", "전수", "일괄", "unlimited", "long-loop"]):
        return "max_saturation_loop"
    if any(k in g_lower for k in ["refactor", "리팩토링", "리팩터링", "architecture", "아키텍처", "rearchitect", "전면 개편"]):
        return "deep_refactor"
    if any(k in g_lower for k in ["분석", "조사", "읽기", "inspect", "analyze", "survey", "check", "문서", "doc"]):
        if not any(k in g_lower for k in ["수정", "fix", "implement", "만들", "작성", "구현"]):
            return "read_only"
    if len(files) >= 4:
        return "deep_refactor"
    if any(k in g_lower for k in ["feature", "도구", "tool", "엔진", "구현", "implement", "create", "추가"]):
        return "standard_feature"
    return "quick_fix"


def get_system_load_factor() -> float:
    """로컬 시스템 리소스(RAM/CPU) 기반 안전 완충 계수를 산출한다."""
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()
        free_gb = mem.available / (1024 ** 3)
        factor = 1.0
        if cpu > 75.0:
            factor += 0.25
        if free_gb < 6.0:
            factor += 0.25
        return factor
    except Exception:
        return 1.0


def compute_parallel_accounting(
    worker_durations_sec: Optional[Sequence[float]] = None,
    wall_elapsed_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """병렬 에이전트 벽시계 시간과 누적 에이전트 실행 시간을 분리 계량한다."""
    cleaned = [max(0.0, float(x)) for x in (worker_durations_sec or []) if x is not None and math.isfinite(float(x))]
    cumulative_sec = round(sum(cleaned), 2)
    inferred_wall = max(cleaned) if cleaned else 0.0
    wall_sec = round(max(0.0, float(wall_elapsed_sec)) if wall_elapsed_sec is not None else inferred_wall, 2)
    parallelism_ratio = round(cumulative_sec / wall_sec, 3) if wall_sec > 0 else (1.0 if cumulative_sec > 0 else 0.0)
    return {
        "workerCount": len(cleaned),
        "wallElapsedSec": wall_sec,
        "cumulativeAgentSec": cumulative_sec,
        "effectiveParallelism": parallelism_ratio,
    }


def calculate_dynamic_time_budget(
    goal: str,
    files: Optional[List[str]] = None,
    task_type: Optional[str] = None,
    has_gradle: bool = False,
    has_browser: bool = False,
    has_server: bool = False,
    has_test: bool = False,
    previous_failed_turns: int = 0,
    system_safety_factor: Optional[float] = None,
    *,
    failure_cause: str = "none",
    has_new_evidence: bool = False,
    route_changed: bool = False,
    approved_parent_budget_sec: Optional[int] = None,
    parent_remaining_sec: Optional[int] = None,
    reserve_sec: int = DEFAULT_RESERVE_SEC,
    parallel_worker_durations_sec: Optional[Sequence[float]] = None,
    wall_elapsed_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """상황 기반 동적 시간 예산 산출 및 상위 예산 클램핑 엔진."""
    files = files or []
    files_clean = [f.strip() for f in files if f.strip()]
    norm_cause = failure_cause if failure_cause in FAILURE_CAUSES else "none"

    inferred_type = classify_task_from_goal(goal, files_clean)
    final_type = task_type if task_type and task_type in TASK_TYPE_BASELINES else inferred_type
    baseline = TASK_TYPE_BASELINES[final_type]

    timeout_sec = float(baseline["base_timeout_sec"])
    budget_min = float(baseline["base_budget_min"])
    turns = int(baseline["base_turns"])

    receipt: List[str] = [
        f"Base tier [{final_type}]: timeout={timeout_sec:.0f}s, budget={budget_min:.0f}m, turns={turns}"
    ]

    file_timeout_add = 0
    file_budget_add = 0
    for f in files_clean:
        _, ext = os.path.splitext(f.lower())
        w_t, w_b = EXT_WEIGHTS.get(ext, (15, 1))
        file_timeout_add += w_t
        file_budget_add += w_b

    if files_clean:
        timeout_sec += file_timeout_add
        budget_min += file_budget_add
        receipt.append(f"Target files (+{len(files_clean)} items): +{file_timeout_add}s timeout, +{file_budget_add}m budget")

    verify_timeout_add = 0
    verify_budget_add = 0
    if has_gradle:
        verify_timeout_add += 240
        verify_budget_add += 15
        turns += 2
        receipt.append("Gradle build/verification (+240s timeout, +15m budget)")
    if has_server:
        verify_timeout_add += 180
        verify_budget_add += 10
        turns += 1
        receipt.append("Live server 18180 runtime check (+180s timeout, +10m budget)")
    if has_browser:
        verify_timeout_add += 150
        verify_budget_add += 10
        turns += 1
        receipt.append("Browser/E2E visual check (+150s timeout, +10m budget)")
    if has_test and not has_gradle:
        verify_timeout_add += 90
        verify_budget_add += 5
        receipt.append("Focused unit test run (+90s timeout, +5m budget)")

    timeout_sec += verify_timeout_add
    budget_min += verify_budget_add

    # 4. 실패 원인 및 다음 시도의 차별성 검증 기반 보정 (무조건 1.75배 확대 금지)
    reconvergence_policy = "NORMAL"
    execution_allowed = True
    prev_fails = max(0, int(previous_failed_turns or 0))
    differentiated_retry = bool(has_new_evidence or route_changed or norm_cause == "recoverable_new_evidence")

    if norm_cause in ("rate_limit_429", "auth_401_403"):
        reconvergence_policy = "STOP_NO_REPLAY"
        execution_allowed = False
        receipt.append(f"Non-retryable provider/auth cause ({norm_cause}): x1.00, execution blocked (STOP_NO_REPLAY)")
    elif norm_cause == "local_wait_expired":
        reconvergence_policy = "RECONCILE_REMOTE_FIRST"
        receipt.append("Local wait expired: x1.00, reconcile remote worker before new dispatch")
    elif norm_cause == "context_pollution":
        reconvergence_policy = "COMPACT_NO_INFLATION"
        receipt.append("Context pollution detected: x1.00, compact verified facts instead of inflating budget")
    elif prev_fails > 0:
        if norm_cause in ("same_cause_repeat", "no_new_evidence") or not differentiated_retry:
            reconvergence_policy = "PIVOT_OR_REDUCE_NO_INFLATION"
            receipt.append(
                f"Repeated failure ({prev_fails}x, cause={norm_cause}, differentiated=False): "
                "x1.00 (budget inflation suppressed; require pivot or new evidence)"
            )
        else:
            reconvergence_policy = "RECONVERGENCE_WITH_NEW_EVIDENCE"
            backoff_mult = 1.0 + min(prev_fails * 0.20, 0.50)
            timeout_sec *= backoff_mult
            budget_min *= backoff_mult
            turns += min(prev_fails, 3)
            receipt.append(
                f"Differentiated recovery ({prev_fails}x prev failures + new evidence/route): x{backoff_mult:.2f}"
            )

    s_factor = system_safety_factor if system_safety_factor is not None else get_system_load_factor()
    if s_factor > 1.0:
        timeout_sec *= s_factor
        budget_min *= s_factor
        receipt.append(f"System resource pressure multiplier (x{s_factor:.2f})")

    rec_timeout_sec = int(max(60, min(3600, math.ceil(timeout_sec))))
    rec_budget_min = int(max(5, min(180, math.ceil(budget_min))))
    rec_turns = int(max(1, min(50, math.ceil(turns))))

    # 5. 승인된 상위 예산(approvedParentBudget) 및 예약 시간(reserveSec) 강제 보존
    safe_reserve_sec = max(0, int(reserve_sec))
    parent_cap_sec: Optional[int] = None
    if approved_parent_budget_sec is not None and parent_remaining_sec is not None:
        parent_cap_sec = min(max(0, int(approved_parent_budget_sec)), max(0, int(parent_remaining_sec)))
    elif parent_remaining_sec is not None:
        parent_cap_sec = max(0, int(parent_remaining_sec))
    elif approved_parent_budget_sec is not None:
        parent_cap_sec = max(0, int(approved_parent_budget_sec))

    if parent_cap_sec is not None:
        usable_parent_sec = max(0, parent_cap_sec - safe_reserve_sec)
        if usable_parent_sec <= 0:
            execution_allowed = False
            alloc_timeout_sec = 0
            alloc_budget_min = 0
            reconvergence_policy = "PARENT_BUDGET_EXHAUSTED"
            receipt.append(
                f"Parent budget exhausted after reserve (remaining={parent_cap_sec}s, reserve={safe_reserve_sec}s): new start blocked"
            )
        elif not execution_allowed:
            alloc_timeout_sec = 0
            alloc_budget_min = 0
        else:
            alloc_timeout_sec = min(rec_timeout_sec, usable_parent_sec)
            alloc_budget_min = max(1, min(rec_budget_min, usable_parent_sec // 60 or 1))
            if alloc_timeout_sec < rec_timeout_sec:
                receipt.append(
                    f"Clamped to approved parent budget (usable={usable_parent_sec}s after {safe_reserve_sec}s reserve)"
                )
    else:
        usable_parent_sec = None
        alloc_timeout_sec = rec_timeout_sec if execution_allowed else 0
        alloc_budget_min = rec_budget_min if execution_allowed else 0

    if rec_budget_min <= 15:
        tier = "TIER_1_MICRO"
    elif rec_budget_min <= 45:
        tier = "TIER_2_STANDARD"
    elif rec_budget_min <= 100:
        tier = "TIER_3_HEAVY"
    else:
        tier = "TIER_4_MAX_LOOP"

    parallel_stats = compute_parallel_accounting(parallel_worker_durations_sec, wall_elapsed_sec)

    signal_guards = {
        "sandbox_tier": "read-only" if final_type == "read_only" else "workspace-write",
        "auto_approve": True,
        "execution_allowed": execution_allowed,
        "max_budget_minutes": alloc_budget_min,
        "timeout_seconds": alloc_timeout_sec,
        "reserve_seconds": safe_reserve_sec,
        "max_turns": rec_turns if execution_allowed else 0,
        "complexity_tier": tier,
        "reconvergence_policy": reconvergence_policy,
    }

    return {
        "schemaVersion": SCHEMA_VERSION,
        "goal": goal,
        "taskType": final_type,
        "complexityTier": tier,
        "reconvergencePolicy": reconvergence_policy,
        "executionAllowed": execution_allowed,
        "recommended": {
            "timeoutSec": rec_timeout_sec,
            "budgetMin": rec_budget_min,
            "maxTurns": rec_turns,
        },
        "approvedAllocation": {
            "approvedParentBudgetSec": approved_parent_budget_sec,
            "parentRemainingSec": parent_remaining_sec,
            "reserveSec": safe_reserve_sec,
            "usableParentRemainingSec": usable_parent_sec,
            "allocatedTimeoutSec": alloc_timeout_sec,
            "allocatedBudgetMin": alloc_budget_min,
        },
        "parallelAccounting": parallel_stats,
        "formulaBreakdown": receipt,
        "runtimeGuards": signal_guards,
        "summary": (
            f"[{tier}] {final_type.upper()} => recommended={rec_timeout_sec}s/{rec_budget_min}m, "
            f"allocated={alloc_timeout_sec}s/{alloc_budget_min}m, policy={reconvergence_policy}, allowed={execution_allowed}"
        ),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="에이전트 자율 동적 시간 예산 & 타임아웃 판단 엔진 (SSOT)")
    parser.add_argument("--goal", default="general task", help="작업 목표 프롬프트")
    parser.add_argument("--files", default="", help="대상 파일 목록 (쉼표 구분)")
    parser.add_argument("--task-type", choices=list(TASK_TYPE_BASELINES.keys()), default=None, help="작업 유형 명시")
    parser.add_argument("--has-gradle", action="store_true", help="Gradle 빌드/테스트 포함 여부")
    parser.add_argument("--has-browser", action="store_true", help="브라우저/UI 시각 검증 포함 여부")
    parser.add_argument("--has-server", action="store_true", help="서버 18180 런타임 검증 포함 여부")
    parser.add_argument("--has-test", action="store_true", help="단위 테스트 실행 포함 여부")
    parser.add_argument("--prev-failures", type=int, default=0, help="이전 실패 턴 수")
    parser.add_argument("--failure-cause", choices=list(FAILURE_CAUSES), default="none", help="이전 실패 원인 분류")
    parser.add_argument("--has-new-evidence", action="store_true", help="이전 시도와 구별되는 새 근거 확보 여부")
    parser.add_argument("--route-changed", action="store_true", help="이전 시도와 다른 실행 경로/접근법 전환 여부")
    parser.add_argument("--approved-parent-budget-sec", type=int, default=None, help="승인된 상위 총 시간 예산(초)")
    parser.add_argument("--parent-remaining-sec", type=int, default=None, help="현재 상위 잔여 시간 예산(초)")
    parser.add_argument("--reserve-sec", type=int, default=DEFAULT_RESERVE_SEC, help="검증·정리 예약 시간(초)")
    parser.add_argument("--parallel-agent-durations", default="", help="병렬 에이전트별 실행 시간(초, 쉼표 구분)")
    parser.add_argument("--wall-elapsed-sec", type=float, default=None, help="병렬 작업 벽시계 경과 시간(초)")
    parser.add_argument("--safety-factor", type=float, default=None, help="외부 지정 안전 계수")
    parser.add_argument("--json", action="store_true", help="결과를 JSON 포맷으로 출력")
    parser.add_argument("--format", choices=["text", "json", "shell", "signal"], default="text", help="출력 형식")

    args = parser.parse_args(argv)
    file_list = [f.strip() for f in args.files.split(",") if f.strip()]
    worker_durs = [float(x.strip()) for x in args.parallel_agent_durations.split(",") if x.strip()]

    res = calculate_dynamic_time_budget(
        goal=args.goal,
        files=file_list,
        task_type=args.task_type,
        has_gradle=args.has_gradle,
        has_browser=args.has_browser,
        has_server=args.has_server,
        has_test=args.has_test,
        previous_failed_turns=args.prev_failures,
        system_safety_factor=args.safety_factor,
        failure_cause=args.failure_cause,
        has_new_evidence=args.has_new_evidence,
        route_changed=args.route_changed,
        approved_parent_budget_sec=args.approved_parent_budget_sec,
        parent_remaining_sec=args.parent_remaining_sec,
        reserve_sec=args.reserve_sec,
        parallel_worker_durations_sec=worker_durs,
        wall_elapsed_sec=args.wall_elapsed_sec,
    )

    if args.json or args.format == "json":
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.format == "shell":
        r = res["recommended"]
        a = res["approvedAllocation"]
        print(f"DYNAMIC_TIMEOUT_SEC={a['allocatedTimeoutSec']}")
        print(f"DYNAMIC_BUDGET_MIN={a['allocatedBudgetMin']}")
        print(f"RECOMMENDED_TIMEOUT_SEC={r['timeoutSec']}")
        print(f"DYNAMIC_MAX_TURNS={r['maxTurns'] if res['executionAllowed'] else 0}")
        print(f"COMPLEXITY_TIER={res['complexityTier']}")
        print(f"EXECUTION_ALLOWED={'1' if res['executionAllowed'] else '0'}")
    elif args.format == "signal":
        print(json.dumps(res["runtimeGuards"], indent=2, ensure_ascii=False))
    else:
        print(f"=== Dynamic Time Budget Advisor ({SCHEMA_VERSION}) ===")
        print(f"Goal             : {res['goal']}")
        print(f"Classified Type  : {res['taskType']}")
        print(f"Complexity Tier  : {res['complexityTier']}")
        print(f"Recommended      : {res['recommended']['timeoutSec']}s ({res['recommended']['budgetMin']} min, {res['recommended']['maxTurns']} turns)")
        print(f"Allocated        : {res['approvedAllocation']['allocatedTimeoutSec']}s ({res['approvedAllocation']['allocatedBudgetMin']} min, allowed={res['executionAllowed']})")
        print(f"Policy           : {res['reconvergencePolicy']}")
        print("\n[Breakdown]")
        for b in res["formulaBreakdown"]:
            print(f"  - {b}")
        print(f"\n[Summary Line] {res['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
