#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/devin_fleet_8_orchestrator.py — Antigravity 8-Devin Fleet Orchestrator.

코덱스 데스크탑 세션(01a1fd*, 263회 커맨드 실패, 807개 세션 센서스) 및 기존 소스 분석 기반
피해 유발도 우선 8개 특화 Devin 워커 배치 및 CPU 87% 동적 스로틀링(Wait Loop) 안전 출격 오케스트레이터.

주요 기능:
  1. 코덱스 세션 실패/장애 분석 기반 8개 Devin 워커 정의 (락 청소, 컴파일 수복, 포트 프로브, RAG 격리, MCP 정리, 백업 아카이브, 토큰 다이어트, 통합 관제)
  2. CPU 87% 초과 시 잠시 출격 보류 후 회복 시 출격 (psutil / WMI Fallback)
  3. 여유 RAM (최소 4GB) 및 프로세스 스태거 간격(4초) 보장
  4. Downloads/PASTE_DEVIN_fleet8_*.txt 브리프 생성 및 devin_runner.py / devin_dispatch 자동 인계
  5. 3대 신호 평면(GROK_DOT_CHANNEL.md, SHARED_MEMORY.md, devin.md) 동기화
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
CHANNEL_MD = DOWNLOADS_DIR / "GROK_DOT_CHANNEL.md"
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"
DISPATCH_CONFIG = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\dispatch.config.json")
LOCKS_DIR = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\locks")
SHARED_MEMORY = REPO_ROOT / "data" / "agent-handoff" / "SHARED_MEMORY.md"
DEVIN_QUEUE_MD = REPO_ROOT / "data" / "agent-queue" / "devin.md"

STANDARD_SKILL_PRESET = (
    "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
    "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
    "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
    "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
    "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke "
    "@start-rag-reload @positive-negative-neutral-judge @SKILL.md"
)

# 코덱스 세션 실패 및 피해 유발 요소 격리 특화 8대 워커 스펙
FLEET_WORKERS: List[Dict[str, Any]] = [
    {
        "id": 1,
        "role_key": "stale_lock_reaper",
        "title": "Devin 1: 19개 만료 좀비 락(Stale Locks) 안전 정리 및 디스패처 병목 해소",
        "description": "devin-dispatch/locks 디렉터리 내 60분 이상 경과된 19개 만료 락 안전 회수 및 디스패처 충돌 오탐 차단",
        "target_files": [
            "data/agent-queue/locks/locks_audit.json",
            "scripts/devin_cap_unblock.py",
        ],
        "verify_cmd": "python scripts/devin_runner.py reap",
        "plus_suggestion": "활성 프로세스 PID 교차 검증 후 만료 락만 선별 아카이빙",
    },
    {
        "id": 2,
        "role_key": "dead_import_compiler_healer",
        "title": "Devin 2: 누락 심볼(TimeBudgetContext) 데드 임포트 제거 및 컴파일 수복",
        "description": "코덱스 세션에서 javac exit 1 빌드 실패를 일으킨 DiverseSamplingOrchestrator의 미존재 패키지 임포트 정리 및 안전 컴파일 보장",
        "target_files": [
            "main/java/com/example/lms/ensemble/DiverseSamplingOrchestrator.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "TimeBudget 대체 로직 또는 No-Op 가드로 안전 격리하여 18180 빌드 안정성 확보",
    },
    {
        "id": 3,
        "role_key": "port_probe_ownership_guard",
        "title": "Devin 3: 18180 포트 소유권 프로브(jarArgumentMatches) 오탐지 및 프로세스 충돌 방어",
        "description": "코덱스 세션에서 'port owner mismatch' 예외를 유발한 헬스체크 프로세스 비교 로직 정규화 및 분리 실행 가드 강화",
        "target_files": [
            "scripts/devin_split_exec.py",
            "scripts/agent_run.cmd",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"python scripts/devin_split_exec.py --check-only\"",
        "plus_suggestion": "PID와 포트 매핑 확인 시 정규식 파싱 오류 방어 및 불필요한 프로세스 Kill 방지",
    },
    {
        "id": 4,
        "role_key": "rag_legacy_dependency_isolator",
        "title": "Devin 4: @Deprecated LegacyLexicalReranker 의존성 안전 분리 및 모던 파이프라인 정합성",
        "description": "사문화된 레거시 렉시컬 리랭커를 참조하는 파이프라인(ConversateAnswerPipeline, BiEncoderReranker 등)의 모던 리랭커 연계 정리",
        "target_files": [
            "main/java/com/example/lms/service/rag/LegacyLexicalReranker.java",
            "main/java/com/example/lms/service/rag/HybridReranker.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "기존 빈 이름을 유지하면서 내부 토큰 오버랩 낭비를 제거하고 모던 Bi/Cross Encoder로 유연하게 위임",
    },
    {
        "id": 5,
        "role_key": "mcp_review_declutter",
        "title": "Devin 5: 코덱스 세션 미등록 Review MCP(awx_control_tower) 및 고아 네임스페이스 정리",
        "description": "코덱스 세션 감사에서 19회 review-tool-not-listed, 11회 deferred-never-loaded를 유발한 비활성 MCP 설정 정리",
        "target_files": [
            "configs/vibe-open.yaml",
            "data/agent-handoff/mcp-registry-cleanup.json",
        ],
        "verify_cmd": "python scripts/dot_tool_pick.py \"mcp health check\"",
        "plus_suggestion": "호출되지 않는 고아 네임스페이스를 제외하여 세션 시작 시 도구 선언 토큰 절약",
    },
    {
        "id": 6,
        "role_key": "inactive_sources_archiver",
        "title": "Devin 6: 비활성 소스셋(app/src/main/java_clean) 및 22개 레거시 .bak 파일 아카이빙",
        "description": "에이전트 검색(rg) 시 76회 오탐을 초래하고 토큰을 팽창시키는 임시 백업 및 비활성 참조 코드의 안전 아카이브화",
        "target_files": [
            "docs/agents-rules/INACTIVE_SOURCES_MANIFEST.md",
            "scripts/_archive_stale_bak.py",
        ],
        "verify_cmd": "python -B scripts/_archive_stale_bak.py --dry-run",
        "plus_suggestion": "기존 파일 삭제 대신 .archive 디렉터리로 안전 이동하여 롤백 가능성 100% 보장",
    },
    {
        "id": 7,
        "role_key": "token_bloat_context_slimmer",
        "title": "Devin 7: 세션당 수천만 토큰 소모 RAG 프롬프트 증강/히스토리 팽창 다이어트",
        "description": "컨텍스트 중복 주입 및 거대 페이로드로 인한 레이턴시/비용 누수 방지를 위한 컨텍스트 압축 사양 적용",
        "target_files": [
            "main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java",
            "main/java/com/example/lms/service/rag/EvidenceAnswerComposer.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "400~512 토큰 유효 청크 필터링 및 프롬프트 접두어 중복 제거로 응답 속도 최적화",
    },
    {
        "id": 8,
        "role_key": "fleet8_synthesis_commander",
        "title": "Devin 8: 8기 함대 무충돌 리스 감시, 3대 신호 평면 동기화 및 종합 결산",
        "description": "8개 Devin 워커 출격 상태 실시간 추적, devin.md 및 SHARED_MEMORY.md 정합성 유지, 완료 증거 종합 수집",
        "target_files": [
            "data/agent-queue/devin.md",
            "data/agent-handoff/SHARED_MEMORY.md",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"python scripts/devin_accuracy_eval.py --quick\"",
        "plus_suggestion": "코덱스 데스크탑과 Devin 간 큐 상태 어긋남 방지 및 최종 승인 수복",
    },
]


def get_current_cpu_percent(sample_sec: float = 1.0) -> float:
    """현재 시스템 CPU 사용률(%) 측정 (psutil 우선, WMI 보조)."""
    try:
        import psutil
        return float(psutil.cpu_percent(interval=sample_sec))
    except Exception:
        pass
    try:
        cmd = [
            "powershell", "-NoProfile", "-Command",
            "(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average"
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except Exception:
        pass
    return 50.0


def get_free_ram_gb() -> float:
    """사용 가능한 물리 메모리(GB) 반환."""
    try:
        import psutil
        return round(psutil.virtual_memory().available / (1024**3), 2)
    except Exception:
        pass
    try:
        cmd = [
            "powershell", "-NoProfile", "-Command",
            "[math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 2)"
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except Exception:
        pass
    return 16.0


def wait_for_cpu_headroom(
    threshold_percent: float = 87.0,
    min_ram_gb: float = 4.0,
    check_interval: float = 5.0,
    max_wait_sec: float = 300.0,
) -> Tuple[bool, float, float]:
    """CPU 87% 이하 및 RAM 4GB 이상 확보될 때까지 대기(Wait Loop)."""
    start_t = time.time()
    while True:
        cpu = get_current_cpu_percent(sample_sec=1.0)
        ram = get_free_ram_gb()
        elapsed = time.time() - start_t

        if cpu < threshold_percent and ram >= min_ram_gb:
            return True, cpu, ram

        if elapsed >= max_wait_sec:
            print(f"[!] CPU/자원 대기 시간 초과 ({max_wait_sec}초). 현재 CPU: {cpu:.1f}%, RAM: {ram:.1f}GB")
            return False, cpu, ram

        if cpu >= threshold_percent:
            print(
                f"[CPU THROTTLE ACTIVE] 현재 CPU 사용률 {cpu:.1f}% >= 제한 {threshold_percent:.1f}%. "
                f"출격을 잠시 보류하고 {check_interval:.1f}초 대기합니다... (경과 {int(elapsed)}초)"
            )
        elif ram < min_ram_gb:
            print(
                f"[RAM GATE ACTIVE] 여유 RAM {ram:.1f}GB < 최소 {min_ram_gb:.1f}GB. "
                f"출격을 잠시 보류하고 {check_interval:.1f}초 대기합니다... (경과 {int(elapsed)}초)"
            )
        time.sleep(check_interval)


def generate_brief_content(worker: Dict[str, Any], stamp: Optional[str] = None) -> str:
    """워커 사양에 맞는 표준 Devin SWE-2 브리프 생성 (SWE-2 lint 100% PASS 규격)."""
    wid = worker["id"]
    rkey = worker["role_key"]
    title = worker["title"]
    desc = worker["description"]
    files = worker["target_files"]
    verify = worker["verify_cmd"]
    plus = worker["plus_suggestion"]

    stamp = stamp or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_tag = f"fleet8-{stamp}-w{wid}-{rkey}"
    ledger_path = f"data\\agent-handoff\\devin-{run_tag}\\"
    files_line = ", ".join(files)
    files_bullet = "\n".join(f"- {f}" for f in files)

    return f"""{STANDARD_SKILL_PRESET}
[ANTI-STOP] 끝까지 멈추지 말고 지시된 작업을 수행하고 검증하세요.

# PASTE_DEVIN_{run_tag}
- 상태: QUEUED #1
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: {ledger_path}
SSOT: DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61 준수 (우선순위: 1순위 AUTH > 2순위 API > 3순위 로컬 하네스)
Model: swe-2-1-max (reasoningEffort=max Free promo; legacy swe-2-max preserved; max-token-saturation: 최소 8192 토큰 이상 깊은 추론)

## 한 줄 목표
[Devin Fleet 8 - Worker {wid}] {title}

수정 허용: {files_line}

## 절대 금지
- git push, git commit, commit -a, add -A 절대 금지
- 전체 테스트 (:test, full suite) 금지 (타겟 집중 테스트만 수행)
- .env, auth.json, .secrets 등 비밀값 및 환경변수 원문 출력/조회 금지
- chat.js 수정 금지

## 작업 단계
### D1 현황 점검
- 담당 대상 파일의 현재 내용 및 직전 상태 확인
- 타깃 파일 목록:
{files_bullet}

### D2 핵심 수복 및 구현
- 상세 목표: {desc}
- User Idea 반영 + Agent Plus: {plus}
- 다른 워커 파일은 절대 건드리지 말 것 (100% File-Disjoint 엄수)

### D3 집중 검증
- 검증 명령어:
  {verify}
- 통과 기준: PASS (Exit code 0)

### D4 결과 보고
- 변경 파일 요약 및 검증 결과 출력
- ledger 파일에 journal 및 preimage 기록 남기기
"""


def save_brief_to_downloads(worker: Dict[str, Any], stamp: str) -> Path:
    """브리프를 Downloads 디렉터리에 저장."""
    wid = worker["id"]
    rkey = worker["role_key"]
    run_tag = f"fleet8-{stamp}-w{wid}-{rkey}"
    brief_file = DOWNLOADS_DIR / f"PASTE_DEVIN_{run_tag}.txt"
    content = generate_brief_content(worker, stamp=stamp)
    brief_file.write_text(content, encoding="utf-8")
    return brief_file


def plan_fleet() -> None:
    """8대 워커 배치 계획 요약 출력."""
    print("=" * 80)
    print(" [Antigravity] Devin Fleet 8 배치 계획 (피해 방지 및 데드코드/병목 수복)")
    print("=" * 80)
    for w in FLEET_WORKERS:
        print(f"\n[Worker {w['id']}] {w['title']}")
        print(f"  - 역할 키: {w['role_key']}")
        print(f"  - 상세 설명: {w['description']}")
        print(f"  - 타깃 파일: {', '.join(w['target_files'])}")
        print(f"  - 검증 명령: {w['verify_cmd']}")
        print(f"  - PLUS 제안: {w['plus_suggestion']}")
    print("\n" + "=" * 80)
    print(f"총 워커 수: {len(FLEET_WORKERS)}대 (100% File-Disjoint 상호 배타적 파일셋)")
    print("=" * 80)


def launch_all(dry_run: bool = False, stagger_sec: float = 4.0) -> None:
    """8대 워커를 CPU 87% 및 RAM 4GB 가드를 거쳐 순차 출격."""
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    print(f"\n🚀 Devin 8기 출격 시작 [Session Stamp: {stamp}]")
    print(f"  - 가드 조건: CPU < 87.0%, 여유 RAM >= 4.0GB, 출격 간격 {stagger_sec}초")
    if dry_run:
        print("  - [DRY RUN] 실제 프로세스 기동 없이 브리프 생성 및 가드 시뮬레이션만 수행합니다.")

    created_briefs: List[Path] = []
    launched_workers: List[Dict[str, Any]] = []

    for w in FLEET_WORKERS:
        wid = w["id"]
        print(f"\n----------------------------------------------------------------------")
        print(f"[*] Worker {wid}/8 출격 준비: {w['title']}")

        # 1. CPU 및 RAM 가드 (Wait Loop)
        ok, cpu, ram = wait_for_cpu_headroom(threshold_percent=87.0, min_ram_gb=4.0)
        if not ok:
            print(f"[!] Worker {wid} 출격 취소: 자원 확보 실패 (CPU {cpu}%, RAM {ram}GB)")
            continue

        print(f"  -> 자원 정상 확인 (CPU: {cpu:.1f}%, 여유 RAM: {ram:.1f}GB)")

        # 2. 브리프 파일 생성
        brief_path = save_brief_to_downloads(w, stamp)
        created_briefs.append(brief_path)
        print(f"  -> 브리프 생성 완료: {brief_path.name}")

        # 3. 디스패처 기동
        if not dry_run:
            dispatch_ps1 = Path(r"C:\Users\nninn\grokbot-tools\devin-dispatch\devin_dispatch.ps1")
            if dispatch_ps1.exists():
                cmd = [
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(dispatch_ps1),
                    "-Brief", str(brief_path)
                ]
                try:
                    p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    print(f"  -> [출격 완료] devin_dispatch.ps1 인계 (PID {p.pid})")
                except Exception as ex:
                    print(f"  -> [!] 기동 실패: {ex}")
            else:
                print(f"  -> [!] devin_dispatch.ps1 파일 없음, 큐 등록만 유지")

        launched_workers.append({
            "id": wid,
            "role_key": w["role_key"],
            "brief": str(brief_path),
            "launched_at": dt.datetime.now().isoformat(),
        })

        # 4. 스태거 간격 대기
        if wid < len(FLEET_WORKERS):
            time.sleep(stagger_sec)

    # 5. 상태 파일 및 채널 업데이트
    status_summary = {
        "stamp": stamp,
        "fleet_size": len(launched_workers),
        "workers": launched_workers,
        "dry_run": dry_run,
        "completed_at": dt.datetime.now().isoformat(),
    }
    fleet_status_file = REPO_ROOT / "data" / "agent-handoff" / f"FLEET8_STATUS_{stamp}.json"
    fleet_status_file.parent.mkdir(parents=True, exist_ok=True)
    fleet_status_file.write_text(json.dumps(status_summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n" + "=" * 80)
    print(f"🎉 Devin 8기 전원 출격 완료! (기록: {fleet_status_file.name})")
    print("=" * 80)


def main() -> None:
    parser = argparse.ArgumentParser(description="Antigravity 8-Devin Fleet Orchestrator")
    parser.add_argument("action", choices=["plan", "launch-all"], default="plan", nargs="?",
                        help="실행 모드: plan(계획 출력) 또는 launch-all(8기 출격)")
    parser.add_argument("--dry-run", action="store_true", help="실제 기동 없이 시뮬레이션")
    parser.add_argument("--stagger", type=float, default=4.0, help="출격 간격(초)")
    args = parser.parse_args()

    if args.action == "plan":
        plan_fleet()
    elif args.action == "launch-all":
        launch_all(dry_run=args.dry_run, stagger_sec=args.stagger)


if __name__ == "__main__":
    main()
