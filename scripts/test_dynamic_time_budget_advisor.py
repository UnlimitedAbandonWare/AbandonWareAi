#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_dynamic_time_budget_advisor.py - 동적 시간 예산 판단 엔진 단위 테스트."""
import os
import subprocess
import sys

# 프로젝트 루트 및 scripts 디렉터리 경로 등록
_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_DIR, ".."))
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import pytest
from dynamic_time_budget_advisor import (
    calculate_dynamic_time_budget,
    classify_task_from_goal,
    TASK_TYPE_BASELINES,
)


def test_classify_task_from_goal():
    assert classify_task_from_goal("3시간 포화 루프 구동", []) == "max_saturation_loop"
    assert classify_task_from_goal("아키텍처 전면 리팩터링 진행", []) == "deep_refactor"
    assert classify_task_from_goal("버그 코드 조사 및 분석 리포트", []) == "read_only"
    assert classify_task_from_goal("신규 도구 구현", []) == "standard_feature"
    assert classify_task_from_goal("오탈자 수정", []) == "quick_fix"
    assert classify_task_from_goal("작업 진행", ["A.java", "B.java", "C.java", "D.java"]) == "deep_refactor"


def test_calculate_read_only_minimal():
    res = calculate_dynamic_time_budget(
        goal="단순 문서 확인",
        files=[],
        task_type="read_only",
        system_safety_factor=1.0,
    )
    assert res["taskType"] == "read_only"
    assert res["complexityTier"] == "TIER_1_MICRO"
    assert res["recommended"]["timeoutSec"] == 180
    assert res["recommended"]["budgetMin"] == 10
    assert res["recommended"]["maxTurns"] == 2
    assert res["runtimeGuards"]["sandbox_tier"] == "read-only"


def test_calculate_with_files_and_gradle():
    res = calculate_dynamic_time_budget(
        goal="스프링 서비스 수정",
        files=["main/java/Service.java", "main/java/Controller.java"],
        task_type="quick_fix",
        has_gradle=True,
        system_safety_factor=1.0,
    )
    # base quick_fix: 420s timeout, 20m budget, 4 turns
    # 2 java files: +120s timeout, +8m budget
    # gradle: +240s timeout, +15m budget, +2 turns
    # total timeout: 420 + 120 + 240 = 780s
    # total budget: 20 + 8 + 15 = 43m
    # turns: 4 + 2 = 6
    assert res["recommended"]["timeoutSec"] == 780
    assert res["recommended"]["budgetMin"] == 43
    assert res["recommended"]["maxTurns"] == 6
    assert res["complexityTier"] == "TIER_2_STANDARD"


def test_calculate_reconvergence_and_browser():
    res = calculate_dynamic_time_budget(
        goal="UI 렌더링 수정",
        files=["frontend/view.tsx"],
        task_type="standard_feature",
        has_browser=True,
        previous_failed_turns=2,
        system_safety_factor=1.0,
    )
    # base: 720s, 35m, turns=6
    # tsx: +35s, +2m
    # browser: +150s, +10m, +1 turn -> subtotal 905s, 47m, turns=7
    # prev_failures=2 -> mult = 1.0 + min(0.5, 0.75) = 1.5, turns=7+2=9
    # timeout: round(905 * 1.5) = 1358s
    # budget: round(47 * 1.5) = 71m
    assert res["recommended"]["timeoutSec"] == 1358
    assert res["recommended"]["budgetMin"] == 71
    assert res["recommended"]["maxTurns"] == 9
    assert res["complexityTier"] == "TIER_3_HEAVY"


def test_cli_execution():
    cmd = [
        sys.executable,
        "-B",
        "scripts/dynamic_time_budget_advisor.py",
        "--goal",
        "단위 테스트 확인",
        "--json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    assert proc.returncode == 0
    assert '"schemaVersion": "demo1.dynamic-time-budget.v1"' in proc.stdout
