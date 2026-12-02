#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dynamic_time_budget_advisor.py - 에이전트 자율 동적 시간 예산 & 타임아웃 판단 엔진 (SSOT).

상황(Task Complexity, Target Files, Verification Depth, System Load)에 따라
에이전트가 최적의 실행 시간 제약(Timeout, Session Budget, Max Turns)을 정량 계산한다.

사용 예시:
  python -B scripts/dynamic_time_budget_advisor.py --goal "fix authentication bug" --files "main/java/Foo.java"
  python -B scripts/dynamic_time_budget_advisor.py --task-type refactor --files "A.java,B.java,C.java" --has-gradle --has-server --json
  python -B scripts/dynamic_time_budget_advisor.py --goal "docs sync" --format shell
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

# 표준 출력/오류 UTF-8 강제
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCHEMA_VERSION = "demo1.dynamic-time-budget.v1"

# 작업 유형별 기본 베이스라인 (초 단위 timeout, 분 단위 budget)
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
        "desc": "3시간 무중단 맥스 포화 루프, 복합 이슈 일괄 해결, 전수 점검",
    },
}

# 파일 확장자별 컴파일/검증 부하 가중치 (초 가산)
EXT_WEIGHTS: Dict[str, Tuple[int, int]] = {
    # (추가 timeout 초, 추가 budget 분)
    ".java": (60, 4),      # javac / gradle 빌드 부하
    ".ts": (30, 2),        # tsc / bundling
    ".tsx": (35, 2),
    ".js": (20, 1),
    ".py": (15, 1),        # pytest
    ".ps1": (15, 1),
    ".md": (5, 0),         # markdown
    ".txt": (5, 0),
    ".json": (10, 0),
}


def classify_task_from_goal(goal: str, files: List[str]) -> str:
    """목표 문구와 파일 목록을 기반으로 작업 유형을 자율 추론한다."""
    g_lower = goal.lower()
    
    # 3시간 루프 / 대규모 포화
    if any(k in g_lower for k in ["3h", "3시간", "saturation", "포화", "전수", "일괄", "unlimited", "long-loop"]):
        return "max_saturation_loop"
    
    # 대규모 리팩터링 / 아키텍처
    if any(k in g_lower for k in ["refactor", "리팩토링", "리팩터링", "architecture", "아키텍처", "rearchitect", "전면 개편"]):
        return "deep_refactor"
        
    # 읽기 전용 / 분석
    if any(k in g_lower for k in ["분석", "조사", "읽기", "inspect", "analyze", "survey", "check", "문서", "doc"]):
        if not any(k in g_lower for k in ["수정", "fix", "implement", "만들", "작성", "구현"]):
            return "read_only"
            
    # 파일 수가 4개 이상이면 deep_refactor 쪽으로 상향
    if len(files) >= 4:
        return "deep_refactor"
        
    # 기본은 quick_fix 또는 standard_feature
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
        # psutil 미설치 또는 조회 실패 시 표준 안전치 1.0 반환
        return 1.0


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
) -> Dict[str, Any]:
    """상황 기반 다이나믹 시간 제약 산출 엔진."""
    files = files or []
    files_clean = [f.strip() for f in files if f.strip()]
    
    # 1. 작업 유형 확정
    inferred_type = classify_task_from_goal(goal, files_clean)
    final_type = task_type if task_type and task_type in TASK_TYPE_BASELINES else inferred_type
    baseline = TASK_TYPE_BASELINES[final_type]
    
    timeout_sec = float(baseline["base_timeout_sec"])
    budget_min = float(baseline["base_budget_min"])
    turns = int(baseline["base_turns"])
    
    receipt: List[str] = [
        f"Base tier [{final_type}]: timeout={timeout_sec:.0f}s, budget={budget_min:.0f}m, turns={turns}"
    ]
    
    # 2. 대상 파일 확장자 및 개수 가중치 적용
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
        
    # 3. 검증 하네스 부하 가중치 (과거 사용자의 deadline_scope_guard 및 하네스 규칙 반영)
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
        # deadline_scope_guard의 BROWSER_BUFFER_S=120s 및 UI 렌더링 검증 버퍼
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
    
    # 4. 이전 턴 실패/재시도 여부에 따른 Reconvergence 보정 (UAW 회복력)
    if previous_failed_turns > 0:
        backoff_mult = 1.0 + min(previous_failed_turns * 0.25, 0.75)
        timeout_sec *= backoff_mult
        budget_min *= backoff_mult
        turns += previous_failed_turns
        receipt.append(f"Reconvergence buffer ({previous_failed_turns} prev failures: x{backoff_mult:.2f})")
        
    # 5. 시스템 리소스 안전 계수 곱연산
    s_factor = system_safety_factor if system_safety_factor is not None else get_system_load_factor()
    if s_factor > 1.0:
        timeout_sec *= s_factor
        budget_min *= s_factor
        receipt.append(f"System resource pressure multiplier (x{s_factor:.2f})")
        
    # 최종 정수화 및 경계 클램핑 (시간 예산은 넉넉하게 math.ceil로 올림 처리)
    final_timeout_sec = int(max(60, min(3600, math.ceil(timeout_sec))))
    final_budget_min = int(max(5, min(300, math.ceil(budget_min))))
    final_turns = int(max(1, min(50, math.ceil(turns))))
    
    # 티어 분류
    if final_budget_min <= 15:
        tier = "TIER_1_MICRO"
    elif final_budget_min <= 45:
        tier = "TIER_2_STANDARD"
    elif final_budget_min <= 100:
        tier = "TIER_3_HEAVY"
    else:
        tier = "TIER_4_MAX_LOOP"
        
    # DEMO1-OPENAI-DOTS-SIGNAL-SPEC 준수 런타임 가드 블록 생성
    signal_guards = {
        "sandbox_tier": "read-only" if final_type == "read_only" else "workspace-write",
        "auto_approve": True,
        "max_budget_minutes": final_budget_min,
        "timeout_seconds": final_timeout_sec,
        "max_turns": final_turns,
        "complexity_tier": tier,
    }
    
    return {
        "schemaVersion": SCHEMA_VERSION,
        "goal": goal,
        "taskType": final_type,
        "complexityTier": tier,
        "recommended": {
            "timeoutSec": final_timeout_sec,
            "budgetMin": final_budget_min,
            "maxTurns": final_turns,
        },
        "formulaBreakdown": receipt,
        "runtimeGuards": signal_guards,
        "summary": f"[{tier}] {final_type.upper()} => timeout: {final_timeout_sec}s ({round(final_timeout_sec/60, 1)}m), budget: {final_budget_min}m, turns: {final_turns}",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="에이전트 자율 동적 시간 예산 & 타임아웃 판단 엔진 (SSOT)")
    parser.add_argument("--goal", default="general task", help="작업 목표 프롬프트")
    parser.add_argument("--files", default="", help="대상 파일 목록 (쉼표 구분)")
    parser.add_argument("--task-type", choices=list(TASK_TYPE_BASELINES.keys()), default=None, help="작업 유형 명시 (미지정 시 자동 추론)")
    parser.add_argument("--has-gradle", action="store_true", help="Gradle 빌드/테스트 포함 여부")
    parser.add_argument("--has-browser", action="store_true", help="브라우저/UI 시각 검증 포함 여부")
    parser.add_argument("--has-server", action="store_true", help="서버 18180 런타임 검증 포함 여부")
    parser.add_argument("--has-test", action="store_true", help="단위 테스트 실행 포함 여부")
    parser.add_argument("--prev-failures", type=int, default=0, help="이전 실패 턴 수 (재시도 완충)")
    parser.add_argument("--safety-factor", type=float, default=None, help="외부 지정 안전 계수 (테스트용)")
    parser.add_argument("--json", action="store_true", help="결과를 JSON 포맷으로 출력")
    parser.add_argument("--format", choices=["text", "json", "shell", "signal"], default="text", help="출력 형식")
    
    args = parser.parse_args()
    
    file_list = [f.strip() for f in args.files.split(",") if f.strip()]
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
    )
    
    if args.json or args.format == "json":
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.format == "shell":
        r = res["recommended"]
        print(f"DYNAMIC_TIMEOUT_SEC={r['timeoutSec']}")
        print(f"DYNAMIC_BUDGET_MIN={r['budgetMin']}")
        print(f"DYNAMIC_MAX_TURNS={r['maxTurns']}")
        print(f"COMPLEXITY_TIER={res['complexityTier']}")
    elif args.format == "signal":
        print(json.dumps(res["runtimeGuards"], indent=2, ensure_ascii=False))
    else:
        print(f"=== Dynamic Time Budget Advisor ({SCHEMA_VERSION}) ===")
        print(f"Goal            : {res['goal']}")
        print(f"Classified Type : {res['taskType']}")
        print(f"Complexity Tier : {res['complexityTier']}")
        print(f"Timeout         : {res['recommended']['timeoutSec']}s ({round(res['recommended']['timeoutSec']/60, 1)} min)")
        print(f"Session Budget  : {res['recommended']['budgetMin']} min")
        print(f"Max Turns       : {res['recommended']['maxTurns']}")
        print("\n[Breakdown]")
        for b in res["formulaBreakdown"]:
            print(f"  - {b}")
        print(f"\n[Summary Line] {res['summary']}")
        
    return 0


if __name__ == "__main__":
    sys.exit(main())
