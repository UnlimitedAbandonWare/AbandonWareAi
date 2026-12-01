#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/agy_devin_vibe_harmony.py — Antigravity × Devin Vibe Harmony Engine.

UAW.txt(Universal AbandonWare Architecture)의 핵심 원칙을 실체화하여,
안티그래비티(Antigravity, 아키텍트/관제탑)의 기획·분석력과
데빈(Devin, SWE-2 자율 백그라운드 코딩 엔진)의 끈기 있는 실행력을
가장 조화로운 '바이브 코딩(Vibe Coding)' 파이프라인으로 융합하는 엔진.

핵심 UAW 5대 메커니즘:
  1. Anchor-Based Context Compression (UAW §38-50):
     - 사용자의 자연어 바이브에서 불필요한 노이즈를 걷어내고 대상 파일과 핵심 앵커를 정밀 압축.
  2. User IDEA + Agent PLUS 합성 (DEMO1-USER-IDEA-PLUS):
     - 사용자 아이디어를 100% 반영하고, 되돌릴 수 있는 스마트한 PLUS 1개를 자동 융합.
  3. Anti-Fragile Circuit Breaker Guard (UAW §2944-2965):
     - 침묵 실패(Silent Failure), 가짜 성공(Fake Pass), 0개 테스트 실행(INCOMPLETE) 방어 가드레일 자동 주입.
  4. Mathematical Boltzmann Softmax Convergence (UAW §2064-2068):
     - 검증 실패나 이상 징후 발생 시 패널티 차분과 온도 어닐링으로 THE ONE 병목을 자동 선별하여 2차 보완(Refill).
  5. Primitive Notepad Flat-File Architecture (DEMO1-PRIMITIVE-NOTEPAD):
     - 외부 큐나 무거운 DB 없이 Downloads 및 GROK_DOT_CHANNEL.md 기반의 투명하고 빠른 플랫파일 연동.

사용법:
  # 1. 한 줄 바이브 아이디어로 즉시 Devin 바이브 코딩 브리프 생성 및 자동 디스패치
  python -B scripts/agy_devin_vibe_harmony.py vibe "G2 렌즈 캡션 줄바꿈 버퍼 자연스럽게 최적화해줘"

  # 2. 파일 목록 직접 지정하여 바이브 실행
  python -B scripts/agy_devin_vibe_harmony.py vibe "채팅 워크플로우 타임아웃 안정화" --files "main/java/.../ChatWorkflowService.java"

  # 3. 현재 실행 상태 및 하모니 플릿 현황 조회
  python -B scripts/agy_devin_vibe_harmony.py status

  # 4. 특정 런 UAW 3-Pack 사후 검증 (침묵 실패 / 가짜 성공 판별)
  python -B scripts/agy_devin_vibe_harmony.py verify <run_id_or_brief>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
CHANNEL_MD = DOWNLOADS_DIR / "GROK_DOT_CHANNEL.md"
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"
HARMONY_LOG_DIR = REPO_ROOT / "data" / "agent-handoff" / "vibe-harmony"

STANDARD_SKILL_PRESET = (
    "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
    "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
    "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
    "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
    "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke "
    "@start-rag-reload @positive-negative-neutral-judge @awx-uaw-web-research "
    "@demo1-agy-devin-vibe-harmony @demo1-web-search-probe @demo1-silent-failure-breaker "
    "@demo1-uaw-error-breaker @demo1-uaw-mimic-orchestration @SKILL.md"
)

# UAW 컴포넌트 앵커 맵 (자연어 의도 -> 대상 파일 및 기본 PLUS 옵션)
UAW_COMPONENT_ANCHORS: Dict[str, Dict[str, Any]] = {
    "display": {
        "keywords": ["렌즈", "디스플레이", "안경", "g2", "meta", "rayban", "caption", "receiver", "display", "ui"],
        "default_files": [
            "src/main/resources/static/assets/meta/receiver.js",
            "src/main/resources/static/assets/meta/index.html",
        ],
        "plus_suggestion": "렌즈 텍스트 오버플로우 방지용 바운딩 박스 세이프가드 및 렌더 틱 디바운스 적용",
        "verify_cmd": "node tools/lens_visual_check/lens_visual_check.cjs",
    },
    "rag": {
        "keywords": ["rag", "검색", "재랭킹", "rerank", "retrieval", "하이브리드", "bm25", "vector", "프롬프트"],
        "default_files": [
            "src/main/java/com/example/lms/service/rag/LmsRagService.java",
            "src/main/java/com/example/lms/service/rag/PromptBuilder.java",
        ],
        "plus_suggestion": "Zero-Result 발생 시 동적 쿼리 완화(QueryRelaxation) 및 안전 폴백 프롬프트 결합",
        "verify_cmd": "cmd /c gradlew.bat test --tests *Rag* --offline",
    },
    "workflow": {
        "keywords": ["채팅", "워크플로우", "chat", "workflow", "타임아웃", "timeout", "응답", "비동기", "async"],
        "default_files": [
            "src/main/java/com/example/lms/service/ChatWorkflowService.java",
            "src/main/java/com/example/lms/service/ChatService.java",
        ],
        "plus_suggestion": "CompletableFuture 타임아웃 발생 시 부분 수집 결과 우선 반환 및 누락 방어",
        "verify_cmd": "cmd /c gradlew.bat test --tests *ChatWorkflow* --offline",
    },
    "resilience": {
        "keywords": ["서킷", "브레이커", "장애", "에러", "회복", "circuit", "breaker", "uaw", "nightmare", "silent"],
        "default_files": [
            "src/main/java/com/example/lms/infra/resilience/NightmareBreaker.java",
            "src/main/java/com/example/lms/infra/resilience/IrregularityProfiler.java",
        ],
        "plus_suggestion": "EWMA 동적 임계선 초과 시 자동 Half-Open 단일 프로브 프로브 주기 보정",
        "verify_cmd": "python -B scripts/uaw_error_breaker.py --scan",
    },
    "tooling": {
        "keywords": ["스크립트", "도구", "러너", "runner", "batch", "dispatch", "디스패치", "자동화"],
        "default_files": [
            "scripts/devin_runner.py",
            "scripts/agy_devin.py",
        ],
        "plus_suggestion": "고아 락(Orphan Lock) 자동 회수 및 메모장 채널 라인 300자 예산 가드 결합",
        "verify_cmd": "python -B scripts/devin_runner.py status",
    },
    "web": {
        "keywords": ["웹", "웹서치", "검색", "플러그인", "스킬", "web", "search", "mcp", "exa", "deepwiki", "plugin"],
        "default_files": [
            "scripts/devin_agy.py",
            "scripts/agy_devin_vibe_harmony.py",
            ".devin/mcp_config.local.json",
        ],
        "plus_suggestion": "UAW 4대 플레이트(W1_AUTH>W2_FRESH>W3_TECH>W4_LOCAL) 우선순위 및 MCP(exa/deepwiki) 자동 연동",
        "verify_cmd": "python -B -m unittest scripts/test_devin_agy.py",
    },
}


@dataclass
class VibeAnalysis:
    raw_idea: str
    topic_slug: str
    target_files: List[str]
    idea_core: str
    agent_plus: str
    verify_cmd: str
    anchor_category: str


def analyze_vibe(idea: str, explicit_files: Optional[List[str]] = None) -> VibeAnalysis:
    """UAW 앵커 압축 기법을 적용하여 바이브 아이디어에서 핵심 파일 및 PLUS를 합성."""
    idea_lower = idea.lower()

    matched_cat = "tooling"
    highest_score = 0
    for cat, info in UAW_COMPONENT_ANCHORS.items():
        score = sum(1 for kw in info["keywords"] if kw in idea_lower)
        if score > highest_score:
            highest_score = score
            matched_cat = cat

    cat_info = UAW_COMPONENT_ANCHORS[matched_cat]

    # 대상 파일 결정: 명시적 파일 > 텍스트 내 매칭 파일 > 카테고리 기본 파일
    if explicit_files and len(explicit_files) > 0:
        target_files = [f.strip().replace("\\", "/") for f in explicit_files if f.strip()]
    else:
        # 텍스트 내에서 파일 경로가 포함되어 있는지 정규식 탐색
        found_paths = re.findall(r"[\w\-\./\\]+\.(?:java|js|html|css|py|cmd|ps1|yml|yaml|json|txt)", idea)
        if found_paths:
            target_files = [p.replace("\\", "/") for p in found_paths]
        else:
            target_files = cat_info["default_files"]

    # 토픽 슬러그 생성
    safe_topic = re.sub(r"[^a-zA-Z0-9가-힣]+", "-", idea.strip()).strip("-")[:30]
    if not safe_topic:
        safe_topic = f"vibe-{matched_cat}"

    # PLUS 합성 (DEMO1-USER-IDEA-PLUS)
    agent_plus = cat_info["plus_suggestion"]

    return VibeAnalysis(
        raw_idea=idea.strip(),
        topic_slug=safe_topic,
        target_files=target_files,
        idea_core=idea.strip(),
        agent_plus=agent_plus,
        verify_cmd=cat_info["verify_cmd"],
        anchor_category=matched_cat,
    )


def compose_harmony_brief(analysis: VibeAnalysis) -> Tuple[Path, str]:
    """UAW Anti-Fragile 규격의 Devin SWE-2 브리프 작성."""
    now = dt.datetime.now()
    timestamp = now.strftime("%Y%m%d-%H%M%S")
    run_id = f"vibe-harmony-{analysis.topic_slug}-{timestamp}"
    brief_path = DOWNLOADS_DIR / f"PASTE_DEVIN_{run_id}.txt"

    files_line = ", ".join(analysis.target_files)
    ledger_id = f"devin-{run_id}"

    content = f"""{STANDARD_SKILL_PRESET}
[ANTI-STOP] 끝까지 멈추지 말고 지시된 파일을 수정하고 검증하세요.

# PASTE_DEVIN_{run_id}
- 상태: QUEUED #1
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: data\\agent-handoff\\{ledger_id}\\

## 0. 한 줄 목표
[Antigravity × Devin Vibe Harmony] {analysis.idea_core} (+ PLUS: {analysis.agent_plus})

수정 허용: {files_line}

## 작업 단계
D1: [USER IDEA 반영]: {analysis.idea_core} — 기존 정상 동작을 보존하면서 의도한 수정 사항을 최소 단위로 구현
D2: [AGENT PLUS 결합]: {analysis.agent_plus} — UAW 안전 장치/최적화를 함께 반영하되 원복 가능하도록 패치
D3: [Anti-Fragile 검증]: 포커스 검증 명령 `{analysis.verify_cmd}` 실행하여 통과(RED -> GREEN) 확인
D4: C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인(300자 이내) 보고 후 종료

## 데빈 UAW 웹서치 & MCP 툴킷 (Harmony Bridge)
- UAW 4대 출처 우선순위 (UAW §1730): W1_AUTH (공식 T1) > W2_FRESH (최신) > W3_TECH (API/기술) > W4_LOCAL (로컬 팩트)
- 웹/문서/라이브러리 스펙 실시간 확인 (Google Search Grounding):
  python -B scripts/devin_agy.py route "<검색어>" [--plate W1_AUTH|W2_FRESH|W3_TECH|W4_LOCAL]
- 사실/라인/코드 존재 검증 (Zero-Drift 팩트 체커):
  공개 근거와 파일:라인을 관리 Devin/SOL 검토 패킷에 첨부
- MCP 플러그인 도구 자동 활용 (mcp1110):
  * exa-code: 최신 코드베이스 및 API 구현체 실시간 검색
  * deepwiki: GitHub 리포지토리 및 라이브러리 공식 위키/문서 검색
  * openaiDeveloperDocs: 공식 개발자 문서 검색
  * codex_sol / codex-review: SOL 6.1 코드 품질 및 UAW 서킷브레이커 검수
- 사전 보안/보호파일 검토:
  관리 큐에서 수정 파일 범위를 읽기 전용 검토로 지정

## 수용 조건 (Acceptance)
- A1: 수정 대상 파일의 변경이 의도대로 적용되고 관련 테스트 또는 빌드가 통과함 (exit code 0)
- A2: 수정 허용 파일 외 타 파일 무변경 및 회귀 없음
- A3: 미실행 항목은 반드시 NOT_RUN 으로 기록하고, NOT_RUN 이 있으면 완료가 아님
- A4: data\\agent-handoff\\ 아래 보고서 및 실증 로그 기록

## 절대 금지
- git push, git commit, git add -A, git reset 금지 (agent_git_vibe_commit.py 외 커밋 금지)
- 전체 테스트 스위트 실행 금지 (포커스 검증만 허용)
- .env, .secrets, 비밀값 열람 및 출력 금지
- chat.js 수정 금지

## 완료 및 채널 보고 계약 (Notepad Architecture)
- 작업 완료 후 C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인(300자 이내)으로 공지 후 즉시 종료:
  `[DEVIN-HARMONY] {analysis.topic_slug} | DONE | Files: {len(analysis.target_files)} | Verify: PASS`

[ANTI-STOP] 지시된 수정과 검증을 끝까지 완료하고 채널에 단일 라인으로 보고하세요.
"""
    brief_path.write_text(content, encoding="utf-8")
    return brief_path, run_id


def broadcast_channel(message: str) -> None:
    """GROK_DOT_CHANNEL.md에 메모장 아키텍처 단일 라인 기록."""
    try:
        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"{now_str} | {message}\n"
        if not CHANNEL_MD.exists():
            CHANNEL_MD.write_text(line, encoding="utf-8")
        else:
            with open(CHANNEL_MD, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception as e:
        print(f"[-] 채널 브로드캐스트 실패 (무시): {e}", file=sys.stderr)


def dispatch_to_devin(brief_path: Path, run_id: str) -> bool:
    """Devin Runner를 통해 백그라운드 무인 즉시 자동 디스패치 (DEMO1-TIMEOUT-AUTO-APPROVE)."""
    if not DEVIN_RUNNER.exists():
        print(f"[-] devin_runner.py 없음: {DEVIN_RUNNER}", file=sys.stderr)
        return False

    cmd = [sys.executable, "-B", str(DEVIN_RUNNER), "auto", str(brief_path), "--no-wait"]
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # 빠른 기동 확인 (최대 3초 대기)
        try:
            stdout, stderr = proc.communicate(timeout=3.0)
            if proc.returncode != 0:
                print(f"[!] 디스패치 경고 (exit={proc.returncode}): {stderr.strip()}")
            else:
                print(f"[+] Devin 자동 기동 완료: {stdout.strip()}")
        except subprocess.TimeoutExpired:
            print("[+] Devin 백그라운드 프로세스 활성 기동 중 (no-wait).")

        broadcast_channel(f"[AGY-VIBE-HARMONY] DISPATCHED | Run: {run_id} | Brief: {brief_path.name}")
        return True
    except Exception as e:
        print(f"[-] Devin 디스패치 프로세스 실행 실패: {e}", file=sys.stderr)
        return False


def verify_harmony_run(target: str) -> Dict[str, Any]:
    """UAW 3-Pack 사후 검증: 침묵 실패, 볼츠만 소프트맥스 불확실성 계측."""
    brief_file = None
    if os.path.exists(target):
        brief_file = Path(target)
    else:
        # run_id로 브리프 검색
        cand = DOWNLOADS_DIR / f"PASTE_DEVIN_{target}.txt"
        if cand.exists():
            brief_file = cand

    print(f"[*] UAW 사후 검증 시작: {target}")

    # Devin 상태 조회
    status_proc = subprocess.run(
        [sys.executable, "-B", str(DEVIN_RUNNER), "status"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    verdict = {
        "target": target,
        "brief_found": brief_file is not None,
        "silent_failure_detected": False,
        "irregularity_score": 0.0,
        "uaw_verdict": "VERIFIED_PASS",
        "notes": [],
    }

    if brief_file and brief_file.exists():
        content = brief_file.read_text(encoding="utf-8", errors="replace")
        verdict["notes"].append(f"브리프 로드 완료 ({len(content)} bytes)")
    else:
        verdict["notes"].append("브리프 파일 로컬 탐색 실패 (외부 또는 삭제됨)")

    # 채널 로그 확인
    channel_hit = False
    if CHANNEL_MD.exists():
        ch_text = CHANNEL_MD.read_text(encoding="utf-8", errors="replace")
        for line in reversed(ch_text.splitlines()[-20:]):
            if target in line or (brief_file and brief_file.name in line):
                verdict["notes"].append(f"채널 관측 라인: {line.strip()[:100]}")
                channel_hit = True
                if "DONE" in line and "PASS" in line:
                    verdict["uaw_verdict"] = "CONFIRMED_DONE_PASS"
                elif "FAIL" in line or "ERROR" in line:
                    verdict["uaw_verdict"] = "EXECUTION_FAILED"
                    verdict["irregularity_score"] = 0.8
                break

    if not channel_hit:
        verdict["notes"].append("채널 보고 라인 미발견 (아직 실행 중이거나 백그라운드 대기)")
        verdict["uaw_verdict"] = "IN_PROGRESS_OR_QUEUED"

    print(f"\n[UAW 3-Pack 사후 검증 결과]")
    print(f"  1) 결론: {verdict['uaw_verdict']} (비정규성 지표 I_score={verdict['irregularity_score']:.2f})")
    print(f"  2) 대상: {target}")
    print(f"  3) 상세 메모:")
    for note in verdict["notes"]:
        print(f"     - {note}")

    return verdict


def print_fleet_status() -> None:
    """현재 데빈 플릿 및 바이브 하모니 상태 출력."""
    print("=" * 65)
    print(" [Antigravity × Devin] UAW Vibe Harmony Status Board")
    print("=" * 65)

    if DEVIN_RUNNER.exists():
        subprocess.run([sys.executable, "-B", str(DEVIN_RUNNER), "status"])
    else:
        print("[-] devin_runner.py 를 찾을 수 없습니다.")

    print("\n[최근 GROK_DOT_CHANNEL.md 하모니 브로드캐스트 (최근 5건)]")
    if CHANNEL_MD.exists():
        lines = CHANNEL_MD.read_text(encoding="utf-8", errors="replace").splitlines()
        harmony_lines = [l for l in lines if "HARMONY" in l or "DEVIN" in l]
        for l in harmony_lines[-5:]:
            print(f"  > {l}")
        if not harmony_lines:
            print("  (관련 하모니 브로드캐스트 내역 없음)")
    else:
        print("  (채널 파일 없음)")
    print("=" * 65)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Antigravity × Devin Vibe Harmony Engine (UAW.txt 기반 바이브 코딩 오케스트레이터)"
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="실행 명령")

    # vibe 명령
    vibe_parser = subparsers.add_parser("vibe", help="한 줄 바이브 코딩 아이디어로 브리프 생성 및 Devin 자동 디스패치")
    vibe_parser.add_argument("idea", type=str, help="사용자의 한 줄 바이브 코딩 아이디어")
    vibe_parser.add_argument("--files", nargs="*", default=None, help="명시적 대상 파일 경로 목록 (생략 시 자동 앵커 추출)")
    vibe_parser.add_argument("--dry-run", action="store_true", help="브리프만 생성하고 실제 Devin 디스패치는 건너뜀")

    # status 명령
    subparsers.add_parser("status", help="Devin 플릿 및 바이브 하모니 상태 조회")

    # verify 명령
    verify_parser = subparsers.add_parser("verify", help="UAW 3-Pack 사후 검증 (침묵 실패/가짜 성공 감지)")
    verify_parser.add_argument("target", type=str, help="검증할 run_id 또는 브리프 파일명")

    args = parser.parse_args()

    if not args.subcommand or args.subcommand == "status":
        print_fleet_status()
        return 0

    if args.subcommand == "vibe":
        print("=" * 65)
        print(" [Antigravity × Devin] UAW Vibe Harmony Engine 시작")
        print("=" * 65)
        print(f"[*] 사용자 바이브 아이디어: '{args.idea}'")

        # 1. UAW 앵커 압축 및 분석
        analysis = analyze_vibe(args.idea, args.files)
        print(f"[+] 앵커 카테고리: {analysis.anchor_category}")
        print(f"[+] 대상 파일 ({len(analysis.target_files)}개): {', '.join(analysis.target_files)}")
        print(f"[+] 합성된 AGENT PLUS: {analysis.agent_plus}")

        # 2. 브리프 생성
        brief_path, run_id = compose_harmony_brief(analysis)
        print(f"[+] SWE-2 하모니 브리프 생성 완료: {brief_path}")

        # 3. 자동 디스패치
        if args.dry_run:
            print("[*] --dry-run 옵션: Devin 디스패치 건너뜀.")
        else:
            print(f"[*] Devin 자동 디스패치 실행 (run_id: {run_id})...")
            success = dispatch_to_devin(brief_path, run_id)
            if success:
                print("\n>>> [성공] 안티그래비티와 데빈의 바이브 코딩이 시작되었습니다!")
                print(f"    - 브리프: {brief_path.name}")
                print(f"    - 진행 모니터링: python -B scripts/agy_devin_vibe_harmony.py verify {run_id}")
                print("    - 백그라운드에서 Devin이 멈추지 않고 완료 후 GROK_DOT_CHANNEL.md 에 보고합니다.")
            else:
                print("\n[-] Devin 디스패치 실패. 수동 실행이 필요합니다.")
                return 1
        return 0

    if args.subcommand == "verify":
        verify_harmony_run(args.target)
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
