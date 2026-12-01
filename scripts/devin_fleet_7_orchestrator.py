#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/devin_fleet_7_orchestrator.py — Antigravity 7-Devin Fleet Orchestrator.

코덱스 데스크탑 세션(01a1ed*, SPEED18B) 분석 기반 7개 특화 역할 배치 및
CPU 87% 동적 스로틀링(Wait Loop) 안전 출격 오케스트레이터.

주요 기능:
  1. 코덱스 데스크탑 세션 분석 기반 7개 Devin 워커 정의 (빌드, G2, 메타, 다바크, 하이브리드, 세션브리지, 재니터)
  2. CPU 87% 초과 시 잠시 출격 보류 후 회복 시 출격 (psutil / WMI Fallback)
  3. 여유 RAM (최소 4GB) 및 프로세스 스태거 간격 보장
  4. Downloads/PASTE_DEVIN_fleet7_*.txt 브리프 생성 및 devin_runner.py 자동 인계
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

# LLM & RAG 개량 및 레거시 삭제 특화 7대 워커 스펙 (User Directive: 2026-11-19)
FLEET_WORKERS: List[Dict[str, Any]] = [
    {
        "id": 1,
        "role_key": "rag_deadcode_cleaner",
        "title": "Devin 1: RAG 더미/레거시 코드 제거 및 사장된 파일 영구 삭제",
        "description": "RAG 패키지 내 사장된 스텁/더미 파일(test_mod.java 영구 삭제) 및 미참조 레거시(LegacyLexicalReranker 등) 안전 정리",
        "target_files": [
            "main/java/com/example/lms/service/rag/test_mod.java",
            "main/java/com/example/lms/service/rag/LegacyLexicalReranker.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "참조 없는 잔여물만 최소 삭제하고 정상 소스 심볼 무결성 유지",
    },
    {
        "id": 2,
        "role_key": "hybrid_retriever_rrf",
        "title": "Devin 2: HybridRetriever & RRF 랭킹 융합 파이프라인 개량",
        "description": "BM25 점수와 밀집 벡터 점수 스케일 분리 및 Reciprocal Rank Fusion(RRF) 기반 검색 융합 정합성 최적화",
        "target_files": [
            "main/java/com/example/lms/service/rag/HybridRetriever.java",
            "main/java/com/example/lms/service/rag/HybridRetrieverSupport.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "dense/sparse 랭크 역순 융합 시 0점 스킵 및 스케일 왜곡 방어",
    },
    {
        "id": 3,
        "role_key": "reranker_opt",
        "title": "Devin 3: Bi-Encoder / Cross-Encoder 리랭커 및 ONNX 스코어 컷오프 강화",
        "description": "리랭킹 단계 타임아웃 방어 및 저품질 청크 필터링을 위한 스코어 임계치(Cutoff) 적용 강화",
        "target_files": [
            "main/java/com/example/lms/service/rag/BiEncoderReranker.java",
            "main/java/com/example/lms/service/rag/EmbeddingModelCrossEncoderReranker.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "임계치 미달 저품질 컨텍스트는 LLM에 주입하지 않고 사전 제거하여 환각 차단",
    },
    {
        "id": 4,
        "role_key": "rag_zero_fallback",
        "title": "Devin 4: RAG Zero-Result (Starvation) 복구 및 환각 방지 Fallback 안전망",
        "description": "검색 결과 0건 또는 웹 검색 장애(401/429/타임아웃) 발생 시 LLM이 거짓 근거를 만들지 않고 안전 Fallback하도록 보장",
        "target_files": [
            "main/java/com/example/lms/service/rag/EnhancedSearchService.java",
            "main/java/com/example/lms/service/rag/WebSearchRetriever.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "disabledReason 및 starved 상태 명확한 분류로 가짜 검색 결과 방출 금지",
    },
    {
        "id": 5,
        "role_key": "prompt_augment_diet",
        "title": "Devin 5: PromptBuilder & Context Augmentation 컨텍스트 압축 및 중복 제거",
        "description": "LangChain4j RAG 컨텍스트 주입 시 중복 청크 제거, 불필요한 시스템 프롬프트 접두어 중복 제거, 토큰 다이어트 규격 준수",
        "target_files": [
            "main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java",
            "main/java/com/example/lms/service/rag/EvidenceAnswerComposer.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "PromptBuilder.build(PromptContext) 정규화 유지 및 400~512 토큰 유효 청크만 압축 전달",
    },
    {
        "id": 6,
        "role_key": "query_classifier_fastpath",
        "title": "Devin 6: Query Complexity Classifier & 의도 분류기 단순화 및 Fast-Path 최적화",
        "description": "복합 분류기 오버헤드 축소, 단순 질의(Fast-Path)와 심층 질의(Deep RAG) 분기 레이턴시 단축 및 키워드 사전 정돈",
        "target_files": [
            "main/java/com/example/lms/service/rag/QueryComplexityClassifier.java",
            "main/java/com/example/lms/service/rag/ModelBasedQueryComplexityClassifier.java",
        ],
        "verify_cmd": "powershell -NoProfile -Command \"./gradlew.bat :compileJava\"",
        "plus_suggestion": "불필요한 중복 분류 체인 건너뛰고 캐시 적중률 극대화",
    },
    {
        "id": 7,
        "role_key": "rag_e2e_harness",
        "title": "Devin 7: RAG & LLM 통합 엔드투엔드 하네스 검증 및 상태 큐 정합성 가드",
        "description": "RAG 파이프라인 정합성 스모크 점검, 죽은 락 정리, SHARED_MEMORY 및 devin.md 큐 동기화",
        "target_files": [
            "data/agent-queue/devin.md",
            "data/agent-handoff/SHARED_MEMORY.md",
        ],
        "verify_cmd": "python scripts/devin_runner.py reap",
        "plus_suggestion": "Codex Desktop 작업 진행과 Devin 간 큐 상태 어긋남 방지 및 잔여 락 정리",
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
    return 0.0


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
    run_tag = f"fleet7-{stamp}-w{wid}-{rkey}"
    ledger_path = f"data\\agent-handoff\\devin-{run_tag}\\"
    files_line = ", ".join(files)
    files_bullet = "\n".join(f"- {f}" for f in files)

    lens_extra = ""
    if any("meta" in f for f in files):
        lens_extra = "\n- lens_visual_check: node tools\\lens_visual_check\\lens_visual_check.cjs PASS (600x600 렌더 증거 필수)"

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
[Devin Fleet 7 - Worker {wid}] {title}

수정 허용: {files_line}

## 절대 금지
- git push, git commit, commit -a, add -A 절대 금지
- 전체 테스트 (:test, full suite) 금지 (타겟 집중 테스트만 수행)
- .env, auth.json, .secrets 등 비밀값 및 환경변수 원문 출력/조회 금지
- chat.js 수정 금지

## 작업 단계
### D1 현황 점검
- 담당 대상 파일의 현재 내용 및 직전 상태 확인

### D2 핵심 수복 및 구현
- {desc}
- PLUS 권고: {plus}

### D3 집중 검증
- 필수 검증 명령 실행: {verify}
- 확인하지 못한 항목은 추정하지 말고 반드시 NOT_RUN으로 기록

## Acceptance
- A1: 담당 타겟 파일({files[0]})의 수정이 완료되고 무결성이 입증됨
- A2: 검증 명령({verify}) 결과 정상 종료(Exit 0 / PASS)
- A3: 미검증 항목은 정직하게 NOT_RUN 명시{lens_extra}

## 보고
data\\agent-handoff\\devin-{run_tag}\\result.md 에 변경 사항과 검증 결과를 기록하고 채널에 | DONE | 보고를 남기세요.

[ANTI-STOP] 끝까지 멈추지 말고 지시된 작업을 수행하고 검증하세요.
"""


def write_brief_file(worker: Dict[str, Any], stamp: Optional[str] = None) -> Path:
    """Downloads 디렉터리에 PASTE_DEVIN 브리프 파일 저장."""
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = stamp or dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_tag = f"fleet7-{stamp}-w{worker['id']}-{worker['role_key']}"
    file_path = DOWNLOADS_DIR / f"PASTE_DEVIN_{run_tag}.txt"
    content = generate_brief_content(worker, stamp=stamp)
    file_path.write_text(content, encoding="utf-8")
    return file_path


def broadcast_channel_log(message: str) -> None:
    """GROK_DOT_CHANNEL.md에 오케스트레이션 기록 추가."""
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M KST")
    line = f"[{now_str}] agy -> devin | PLAN | {message}\n"
    try:
        with open(CHANNEL_MD, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def sync_cpu_limit_in_config(target_cpu_limit: int = 87) -> bool:
    """dispatch.config.json의 cpuPegPercent를 101에서 target_cpu_limit(87)로 복원."""
    if not DISPATCH_CONFIG.is_file():
        print(f"[-] dispatch.config.json 없음: {DISPATCH_CONFIG}")
        return False
    try:
        text = DISPATCH_CONFIG.read_text(encoding="utf-8-sig")
        data = json.loads(text)

        old_peg = data.get("cpuPegPercent")
        old_soft = data.get("cpuSoftCapPercent")
        print(f"[*] 현재 config 설정: cpuPegPercent={old_peg}, cpuSoftCapPercent={old_soft}")

        # 백업 생성
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        bak_file = DISPATCH_CONFIG.with_suffix(f".json.bak-cpu{target_cpu_limit}-{stamp}")
        bak_file.write_text(text, encoding="utf-8")
        print(f"[+] 백업 완료: {bak_file.name}")

        data["cpuPegPercent"] = target_cpu_limit
        data["cpuSoftCapPercent"] = target_cpu_limit
        data[f"_note_cpu_throttle_{stamp}"] = (
            f"Restored CPU throttle to {target_cpu_limit}% by Antigravity fleet orchestrator."
        )

        DISPATCH_CONFIG.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[+] dispatch.config.json CPU 제한 {target_cpu_limit}%로 복구 완료!")
        return True
    except Exception as e:
        print(f"[-] config 업데이트 실패: {e}")
        return False


def dispatch_worker(worker: Dict[str, Any], dry_run: bool = False) -> bool:
    """단일 워커 브리프를 작성하고 devin_runner를 통해 출격."""
    wid = worker["id"]
    brief_path = write_brief_file(worker)
    print(f"\n[Worker {wid} 브리프 준비] {brief_path.name}")

    if dry_run:
        print(f"  [DRY-RUN] 출격 시뮬레이션 성공 (실행 안 함)")
        return True

    if not DEVIN_RUNNER.is_file():
        print(f"[-] devin_runner.py 없음: {DEVIN_RUNNER}")
        return False

    cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "auto", str(brief_path), "--no-wait"]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                if any(k in line for k in ("Assigned RunDir", "ASYNC", "SUCCESS", "REUSED", "QUEUED")):
                    print(f"    {line.strip()}")
            print(f"  [+] Worker {wid} 출격 완료! (devin_runner auto 접수 성공)")
            broadcast_channel_log(f"Worker {wid} ({worker['role_key']}) dispatched with CPU<87% gate")
            return True
        else:
            print(f"  [-] Worker {wid} 출격 접수 실패 (exit={proc.returncode}): {proc.stderr[:200]}")
            if proc.stdout:
                for line in proc.stdout.splitlines()[-4:]:
                    print(f"    {line.strip()}")
            return False
    except subprocess.TimeoutExpired:
        print(f"  [!] Worker {wid} 출격 타임아웃 (백그라운드 인계 확인 필요)")
        return True
    except Exception as e:
        print(f"  [-] Worker {wid} 출격 프로세스 에러: {e}")
        return False


def orchestrate_fleet(
    worker_ids: Optional[List[int]] = None,
    cpu_limit: float = 87.0,
    stagger_sec: float = 8.0,
    dry_run: bool = False,
) -> None:
    """전체 7기 워커를 CPU 87% 게이트 하에 순차 오케스트레이션 출격."""
    print("=" * 70)
    print("🚀 Antigravity 7-Devin Fleet Orchestrator (CPU 87% Throttle Gate)")
    print("=" * 70)

    selected = FLEET_WORKERS
    if worker_ids:
        selected = [w for w in FLEET_WORKERS if w["id"] in worker_ids]

    print(f"[*] 출격 대상 워커 수: {len(selected)}개")
    print(f"[*] CPU 사용률 제한: {cpu_limit:.1f}% | 기동 간격: {stagger_sec:.1f}초")
    print(f"[*] 실행 모드: {'DRY-RUN (시뮬레이션)' if dry_run else 'REAL DISPATCH (실제 출격)'}")

    broadcast_channel_log(f"Fleet orchestrator started for {len(selected)} workers (CPU limit={cpu_limit}%)")

    for i, w in enumerate(selected):
        wid = w["id"]
        print(f"\n--- [Step {i+1}/{len(selected)}] Devin Worker {wid} ({w['role_key']}) 검사 ---")

        # 1. CPU 및 RAM 점검 및 대기 루프
        ok, cpu_val, ram_val = wait_for_cpu_headroom(
            threshold_percent=cpu_limit,
            min_ram_gb=4.0,
            check_interval=5.0,
            max_wait_sec=300.0,
        )
        if not ok:
            print(f"[!] Worker {wid} 자원 미확보로 보류되었습니다. 다음 워커 진행.")
            continue

        print(f"[PASS] 시스템 자원 안정: CPU {cpu_val:.1f}% (<{cpu_limit}%), 여유 RAM {ram_val:.1f}GB (>=4GB)")

        # 2. 워커 출격
        success = dispatch_worker(w, dry_run=dry_run)

        # 3. 다음 워커 출격 전 스태거 대기 (스파이크 방지)
        if i < len(selected) - 1:
            print(f"[*] 다음 기동 전 안정화 스태거 대기 ({stagger_sec}초)...")
            time.sleep(stagger_sec)

    print("\n" + "=" * 70)
    print("✅ 7-Devin Fleet 오케스트레이션 단계 완료.")
    print("=" * 70)


def print_plan() -> None:
    """7기 워커의 역할 배치와 현재 자원 상태 출력."""
    cpu = get_current_cpu_percent(1.0)
    ram = get_free_ram_gb()
    print("=" * 70)
    print(f"📋 7-Devin Fleet 배치 계획 (현재 시스템 CPU: {cpu:.1f}%, 여유 RAM: {ram:.1f}GB)")
    print("=" * 70)
    for w in FLEET_WORKERS:
        print(f"[{w['id']}] {w['title']}")
        print(f"    - 역할: {w['description']}")
        print(f"    - 파일: {', '.join(w['target_files'])}")
        print(f"    - 검증: {w['verify_cmd']}")
        print()


def main() -> int:
    parser = argparse.ArgumentParser(description="Antigravity 7-Devin Fleet Orchestrator")
    parser.add_argument("--plan", action="store_true", help="7기 워커 배치 계획 및 역할 출력")
    parser.add_argument("--dispatch", action="store_true", help="CPU 87% 제한 하에 7기 순차 출격")
    parser.add_argument("--worker", type=int, choices=range(1, 8), help="특정 워커 번호만 출격 (1~7)")
    parser.add_argument("--cpu-limit", type=float, default=87.0, help="CPU 상한 임계치 퍼센트 (기본: 87.0)")
    parser.add_argument("--stagger", type=float, default=8.0, help="기동 간격 초 (기본: 8.0)")
    parser.add_argument("--dry-run", action="store_true", help="출격 시뮬레이션만 수행")
    parser.add_argument("--sync-config", action="store_true", help="dispatch.config.json CPU 제한 87%로 복구")

    args = parser.parse_args()

    if args.sync_config:
        sync_cpu_limit_in_config(int(args.cpu_limit))

    if args.plan:
        print_plan()
        return 0

    if args.dispatch or args.dry_run:
        wids = [args.worker] if args.worker else None
        orchestrate_fleet(
            worker_ids=wids,
            cpu_limit=args.cpu_limit,
            stagger_sec=args.stagger,
            dry_run=args.dry_run,
        )
        return 0

    # 아무 인자도 없으면 플랜 출력
    print_plan()
    print("사용법:")
    print("  python scripts/devin_fleet_7_orchestrator.py --plan           # 배치 계획 확인")
    print("  python scripts/devin_fleet_7_orchestrator.py --dry-run        # CPU 87% 대기 시뮬레이션")
    print("  python scripts/devin_fleet_7_orchestrator.py --dispatch       # 7기 실제 출격")
    print("  python scripts/devin_fleet_7_orchestrator.py --sync-config    # dispatch.config.json CPU 87% 복구")
    return 0


if __name__ == "__main__":
    sys.exit(main())
