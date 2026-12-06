#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/devin_fleet_sol62_orchestrator.py — Antigravity 7-Devin Fleet Orchestrator for SOL 6.2 Migration.

[HISTORICAL] Deprecated one-off for the November 2026 SOL 6.2 migration.
Use scripts/devin_fleet_orchestrate.py for new managed fleet work. This file
retains its migration CLI and offline regression coverage for reproducibility.

사용자 지시:
  "데빈 7기 투입해서 sol 6.1이 아니라 이제 sol 6.2쓰는데 와전되어서 sol 6.1쓸만한걸 전부 6.1로 바꾸게 바꾸는걸
   하는 무언가를 데빈투입해서 각기 역할을 적재적소에 배치해서 진행해봐."

7기 데빈 워커의 적재적소 역할 배치:
  Worker 1 (w1-governance-rules): 핵심 거버넌스 및 규칙 SSOT 승격 (AGENTS.md, GEMINI.md, DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md, DEMO1-RULE-SUPERSEDE-LEDGER.md 등)
  Worker 2 (w2-dispatch-gateways): 디스패처 및 런타임 게이트 전환 (scripts/friction_kit/codex_dispatch.ps1, awx_codex_review_adapter.py, agy_codex_sol.py 등)
  Worker 3 (w3-scaffold-memory): 도구 스캐폴딩, 브리지 및 공유 메모리 (scripts/dot_tool_pick.py, UAW.txt, data/agent-handoff/DOT_MEMORY_PACK.md 등)
  Worker 4 (w4-proctoolkit-skills): 프로시저 툴킷 및 에이전트 스킬 명세 (proc-toolkit/re-got/runners/prehook/prehook.py, skills 등)
  Worker 5 (w5-regression-tests): 리그레션 테스트 스위트 및 어설션 갱신 (scripts/test_awx_codex_review_adapter.py, test_model_deprecation_check.py 등)
  Worker 6 (w6-effort-audit-engine): 모델 노력도 감사기 및 재현 엔진 정합 (scripts/dotperf/model_effort_audit.py, reproduce_engine_preparation.py 등)
  Worker 7 (w7-audit-integrity-gate): 전체 드리프트 전수 감사, 회귀 검증 및 통합 판정 (scripts/devin_runner.py reap, doc_tier_check.py, 잔존 6.1 전수 스캔)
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

# 7기 데빈 워커 사양 정의 (파일 비겹침 분할 원칙 준수)
SOL62_WORKERS: List[Dict[str, Any]] = [
    {
        "id": 1,
        "role_key": "governance_rules",
        "title": "Devin 1: 핵심 거버넌스 및 규칙 SSOT 승격 (SOL 6.1 -> SOL 6.2 전환 및 와전 교정)",
        "description": (
            "과거 와전되어 gpt-6.1-sol로 고정되었던 거버넌스 규칙을 gpt-6.2-sol(SOL 6.2)로 공식 승격. "
            "AGENTS.md, GEMINI.md, DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md, DEMO1-RULE-SUPERSEDE-LEDGER.md, "
            "DEMO1-ROUTING-TABLE.md의 Codex SOL 모델 기본값을 gpt-6.2-sol로 갱신하고 폐기 원장에 사유 기록."
        ),
        "target_files": [
            "AGENTS.md",
            "GEMINI.md",
            "docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md",
            "docs/agents-rules/DEMO1-RULE-SUPERSEDE-LEDGER.md",
            "docs/agents-rules/DEMO1-ROUTING-TABLE.md",
        ],
        "verify_cmd": "python -B scripts/doc_tier_check.py",
        "plus_suggestion": "T0/T1 규칙의 권위를 보존하고 gpt-6.2-sol 승격을 명확한 날짜(2026-11-19)와 함께 기록",
    },
    {
        "id": 2,
        "role_key": "dispatch_gateways",
        "title": "Devin 2: 디스패처 및 런타임 게이트 전환 (gpt-6.2-sol 정합)",
        "description": (
            "디스패처 및 게이트 스크립트에서 gpt-6.1-sol 하드코딩 제거 및 gpt-6.2-sol 통일. "
            "scripts/awx_codex_review_adapter.py (selfask 기본 모델 매핑), "
            "scripts/agy_codex_sol.py (문서/주석 및 DEFAULT_MODEL gpt-6.2-sol 확인), "
            "scripts/friction_kit/codex_dispatch.ps1 주석 및 옵션 정합."
        ),
        "target_files": [
            "scripts/awx_codex_review_adapter.py",
            "scripts/agy_codex_sol.py",
            "scripts/friction_kit/codex_dispatch.ps1",
        ],
        "verify_cmd": "python -B scripts/agy_codex_sol.py status",
        "plus_suggestion": "DEFAULT_MODEL = 'gpt-6.2-sol' 유지 및 selfask 매핑 딕셔너리 동기화",
    },
    {
        "id": 3,
        "role_key": "scaffold_memory",
        "title": "Devin 3: 도구 스캐폴딩, 브리지 및 공유 메모리 갱신 (SOL 6.2)",
        "description": (
            "도구 스캐폴드 및 어시스트 안내문에서 gpt-6.1-sol 표기를 gpt-6.2-sol로 승격. "
            "scripts/dot_tool_pick.py 안내 문구 정합, UAW.txt 내의 SOL 정의를 SOL 6.2 = codex exec -m gpt-6.2-sol로 승격, "
            "data/agent-handoff/DOT_MEMORY_PACK.md 내의 TIER 1 SOL 6.2 전환 내용 반영."
        ),
        "target_files": [
            "scripts/dot_tool_pick.py",
            "UAW.txt",
            "data/agent-handoff/DOT_MEMORY_PACK.md",
        ],
        "verify_cmd": "python -B scripts/dot_tool_pick.py \"codex think\"",
        "plus_suggestion": "DOT-THINKING-PROTOCOL 안내 문구와 도구 권장 매핑의 일관성 유지",
    },
    {
        "id": 4,
        "role_key": "proctoolkit_skills",
        "title": "Devin 4: 프로시저 툴킷 및 에이전트 스킬 명세 갱신",
        "description": (
            "re-got 툴킷 러너 및 스킬 명세에서 gpt-6.1-sol 고정 와전 교정. "
            "proc-toolkit/re-got/runners/prehook/prehook.py 의 runner 주입 문구를 gpt-6.2-sol; effort=ultra로 전환, "
            "proc-toolkit/re-got/skills/devin-cli-headless-spec/SKILL.md 및 README.md 내 확인 모델 갱신."
        ),
        "target_files": [
            "proc-toolkit/re-got/runners/prehook/prehook.py",
            "proc-toolkit/re-got/skills/devin-cli-headless-spec/SKILL.md",
            "proc-toolkit/re-got/skills/README.md",
        ],
        "verify_cmd": "python -B -m unittest proc-toolkit/re-got/runners/prehook/tests/test_prehook.py",
        "plus_suggestion": "강제 주입 prehook 문자열의 포맷 정확도 유지",
    },
    {
        "id": 5,
        "role_key": "regression_tests",
        "title": "Devin 5: 리그레션 테스트 스위트 및 어설션 갱신",
        "description": (
            "모델 명칭 변경에 따른 단위/회귀 테스트 실패 방지 및 어설션 갱신. "
            "scripts/test_awx_codex_review_adapter.py (selfask 모델 테스트), "
            "scripts/test_model_deprecation_check.py (모델 폐기 검사 fixture), "
            "scripts/test_selfask_triad.py (triad 모델 fixture)의 gpt-6.1-sol -> gpt-6.2-sol 갱신."
        ),
        "target_files": [
            "scripts/test_awx_codex_review_adapter.py",
            "scripts/test_model_deprecation_check.py",
            "scripts/test_selfask_triad.py",
        ],
        "verify_cmd": "python -B -m unittest scripts/test_awx_codex_review_adapter.py scripts/test_selfask_triad.py",
        "plus_suggestion": "테스트 픽스처의 이전 이력 검증과 신규 모델 검증을 분리하여 GREEN 유지",
    },
    {
        "id": 6,
        "role_key": "effort_audit_engine",
        "title": "Devin 6: 모델 노력도 감사기 및 재현 엔진 정합",
        "description": (
            "scripts/dotperf/model_effort_audit.py 의 DEFAULT_EXPECTED_MODEL을 gpt-6.2-sol로 승격하고 단위 테스트 정합. "
            "scripts/reproduce_engine_preparation.py 및 test_engine_preparation.py 모델 지정 갱신."
        ),
        "target_files": [
            "scripts/dotperf/model_effort_audit.py",
            "scripts/reproduce_engine_preparation.py",
            "scripts/test_engine_preparation.py",
        ],
        "verify_cmd": "python -B -m unittest scripts/dotperf/model_effort_audit.py",
        "plus_suggestion": "audit 히스토리의 이전 로그 파싱 호환성은 유지하면서 기본 기대값 승격",
    },
    {
        "id": 7,
        "role_key": "audit_integrity_gate",
        "title": "Devin 7: 전체 드리프트 전수 감사, 회귀 검증 및 통합 판정",
        "description": (
            "7개 데빈 플릿 출격 상태 감시, 오래된 락 정리(devin_runner reap), "
            "프로젝트 전역에서 gpt-6.1-sol 잔여 문자열 전수 스캔(Drift Audit) 실행, "
            "최종 SOL 6.2 완전 전환 무결성 판정 보고서(AUDIT_REPORT.md) 생성."
        ),
        "target_files": [
            "data/agent-queue/devin.md",
        ],
        "verify_cmd": "python -B scripts/devin_runner.py reap",
        "plus_suggestion": "모든 워커의 파일 소유권 충돌 유무 검증 및 결과 회수 자동화",
    },
]


def get_current_cpu_percent(sample_sec: float = 1.0) -> float:
    """현재 시스템 CPU 사용률(%) 측정."""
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
    check_interval: float = 3.0,
    max_wait_sec: float = 120.0,
) -> Tuple[bool, float, float]:
    """CPU 87% 이하 및 RAM 4GB 이상 확보될 때까지 대기."""
    start_t = time.time()
    while True:
        cpu = get_current_cpu_percent(sample_sec=0.5)
        ram = get_free_ram_gb()
        elapsed = time.time() - start_t

        if cpu < threshold_percent and ram >= min_ram_gb:
            return True, cpu, ram

        if elapsed >= max_wait_sec:
            print(f"[!] 자원 대기 시간 초과 ({max_wait_sec}초). 현재 CPU: {cpu:.1f}%, RAM: {ram:.1f}GB")
            return False, cpu, ram

        print(f"[THROTTLE] CPU: {cpu:.1f}%, RAM: {ram:.1f}GB - 대기 중... ({int(elapsed)}초)")
        time.sleep(check_interval)


def generate_brief_content(worker: Dict[str, Any]) -> str:
    """SWE-2 규격 100% 준수 브리프 생성."""
    wid = worker["id"]
    rkey = worker["role_key"]
    title = worker["title"]
    desc = worker["description"]
    files = worker["target_files"]
    verify = worker["verify_cmd"]
    plus = worker["plus_suggestion"]

    run_tag = f"fleet7-sol62-w{wid}-{rkey}"
    ledger_path = f"data\\agent-handoff\\devin-{run_tag}\\"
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
Model policy: Use the managed Free Devin model selected by the dispatcher.

## 한 줄 목표
[Devin Fleet 7 - Worker {wid}] {title}

## 수정 허용
{files_bullet}

## 절대 금지
- git push, git commit, commit -a, add -A 절대 금지
- 전체 테스트 (:test, full suite) 금지 (타겟 집중 테스트만 수행)
- .env, auth.json, .secrets 등 비밀값 및 환경변수 원문 출력/조회 금지
- chat.js 수정 금지
- 선언되지 않은 타 워커 파일 수정 금지 (파일 소유권 절대 격리)

## 작업 단계
### D1 현황 점검
- 담당 대상 파일의 현재 내용 확인 및 와전된 'gpt-6.1-sol' / 'SOL 6.1' 패턴 정밀 식별

### D2 핵심 수복 및 구현
- {desc}
- PLUS 권고: {plus}

### D3 집중 검증
- 필수 검증 명령 실행: {verify}
- 확인하지 못한 항목은 추정하지 말고 반드시 NOT_RUN으로 기록

## Acceptance
- A1: 담당 타겟 파일들의 수정이 완료되고 'gpt-6.2-sol' / 'SOL 6.2' 정합성이 입증됨
- A2: 검증 명령({verify}) 결과 정상 종료(Exit 0 / PASS)
- A3: 미검증 항목은 정직하게 NOT_RUN 명시

## 보고
data\\agent-handoff\\devin-{run_tag}\\result.md 에 변경 사항과 검증 결과를 기록하고 채널에 | DONE | 보고를 남기세요.

[ANTI-STOP] 끝까지 멈추지 말고 지시된 작업을 수행하고 검증하세요.
"""


def write_brief_file(worker: Dict[str, Any]) -> Path:
    """Downloads 디렉터리에 PASTE_DEVIN 브리프 파일 저장."""
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    run_tag = f"fleet7-sol62-w{worker['id']}-{worker['role_key']}"
    file_path = DOWNLOADS_DIR / f"PASTE_DEVIN_{run_tag}.txt"
    content = generate_brief_content(worker)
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
            broadcast_channel_log(f"Worker {wid} ({worker['role_key']}) dispatched for SOL 6.2 migration")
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
    dry_run: bool = False,
    stagger_sec: float = 2.0,
) -> Dict[str, Any]:
    """7기 데빈 플릿을 순차적으로 자원 점검하며 출격시킴."""
    targets = [w for w in SOL62_WORKERS if worker_ids is None or w["id"] in worker_ids]

    print(f"=== Antigravity 7-Devin Fleet Orchestrator: SOL 6.2 Migration ===")
    print(f"대상 워커 수: {len(targets)}기 | 모드: {'DRY-RUN' if dry_run else 'LIVE DISPATCH'}")
    print(f"시간: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S KST')}\n")

    broadcast_channel_log(
        f"7-Devin Fleet Orchestrator 시작: SOL 6.2 전환 및 와전 교정 (총 {len(targets)}기)"
    )

    results: Dict[int, bool] = {}

    for idx, worker in enumerate(targets):
        wid = worker["id"]
        # 자원 여유 확인 (CPU < 87%, RAM >= 4GB)
        ok, cpu, ram = wait_for_cpu_headroom()
        if not ok:
            print(f"[!] Worker {wid} 출격 보류: 시스템 자원 임계 초과 (CPU={cpu:.1f}%, RAM={ram:.1f}GB)")
            results[wid] = False
            continue

        print(f"[*] Worker {wid} ({worker['role_key']}) 출격 진행... (CPU: {cpu:.1f}%, RAM 여유: {ram:.1f}GB)")
        res = dispatch_worker(worker, dry_run=dry_run)
        results[wid] = res

        if idx < len(targets) - 1 and stagger_sec > 0:
            time.sleep(stagger_sec)

    succeeded = sum(1 for v in results.values() if v)
    print(f"\n=== 출격 결과 종합: {succeeded}/{len(targets)} 완료 ===")
    return {
        "total": len(targets),
        "succeeded": succeeded,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Antigravity 7-Devin Fleet Orchestrator for SOL 6.2 Migration")
    parser.add_argument("--dry-run", action="store_true", help="브리프만 생성하고 디스패치 실행 안 함")
    parser.add_argument("--workers", nargs="*", type=int, help="특정 워커 번호만 실행 (예: --workers 1 2 3)")
    parser.add_argument("--stagger", type=float, default=2.0, help="워커 출격 간격 초 (기본: 2.0)")
    args = parser.parse_args()

    summary = orchestrate_fleet(worker_ids=args.workers, dry_run=args.dry_run, stagger_sec=args.stagger)
    return 0 if summary["succeeded"] == summary["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
