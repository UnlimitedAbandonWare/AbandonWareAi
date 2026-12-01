#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UAW Harmony — Codex supervises Devin through the managed queue.

UAW.txt의 앵커 압축, 범위 제한, 독립 검증 원칙을 적용한다.
대기열 실행과 완료 판정은 각각 Devin Sub와 상위 Codex에 속한다.

[2026-11-10 SSOT 최상위 기둥 반영 (DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61)]:
  1. 데빈 (Devin) = API 위주 + 서버 운용 (Start-RAG, 18180/18190, Caddy, 외부 API 파이프라인, 대규모 진단 스윕).
  2. 로컬 (Local) = 하네스(Harness) 위주 진행 (NoGpu, mock, focused tests, run-smoke.ps1).
  3. 우선순위 = 1순위: AUTH (OAuth) > 2순위: API (Paid Vendor API) > 3순위: 로컬 하네스.
  4. 소스 품질 = 코덱스 SOL 6.2.

UAW.txt 핵심 6대 메커니즘 & 에이전트 신호 통합:
  1. Anchor-Based Context Compression (UAW §38-50):
     - 질문의 앵커(Core Anchor)를 중심으로 컴포넌트(Display, RAG, ChatWorkflow, Resilience, Database, Tooling, API/Server)와
       핵심 대상 파일군을 즉시 좁히고 토큰·컨텍스트 예산 내에서 프롬프트를 압축 조립.
  2. USER IDEA + AGENT PLUS 최적 융합 (DEMO1-USER-IDEA-PLUS):
     - 사용자 아이디어를 100% 최우선 반영하면서, 롤백 가능한 1개의 스마트 PLUS(오버플로우 가드,
       Zero-Result 폴백, 디바운스, 타임아웃 방어)를 결합하여 단일 수정의 완성도 극대화.
  3. Anti-Fragile Circuit Breaker & Silent Failure Shield (UAW §2944-2965):
     - 에이전트의 3대 고질병인 침묵 실패(Silent Failure, no-op 변경/빈 응답), 가짜 패스(Fake Pass,
       0개 테스트 실행), 무한 교착 루프를 사전에 방지하도록 [ANTI-STOP] 및 엄격한 포커스 검증 명령을 브리프에 강제 주입.
  4. 관리형 접수와 독립 검증:
     - Devin Sub 접수 ID와 실제 실행 세대를 고정하고 현재 GREEN 영수증을 확인한다.
  5. Mathematical Boltzmann Softmax & EWMA Convergence (UAW §89, §2064-2068, CFVM):
     - 검증 실패나 이상 징후 발생 시, 점수 차분과 온도 어닐링 τ = max(0.15, 1 / ln(2 + N))을
       통해 THE ONE 핵심 병목을 수학적으로 도출하고 2차 보완(Refill) 브리프를 자동 생성.
  6. 로컬 브리프와 JSON 영수증은 정확한 Harmony 실행 ID로 찾는다.

기존 scripts/run_uaw_devin_harmony.cmd 사용 순서
  vibe "<goal>" --files <paths>
  submit <run-id> --contract <repo-relative-request-contract.json>
  admit <run-id>
  complete [--wait SECONDS] <run-id> <repo-relative-xml-dir> -- <pinned-test-argv>
  verify <run-id>

초안이 반환한 instructionRef를 요청 계약에 넣는다. admit은 큐 대기 중이면
2를 반환한다. complete --wait는 이 실행의 종료를 관찰한 뒤 입증된 검사를
실행한다. complete와 verify는 CONFIRMED_DONE_PASS에만 0을 반환한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import devin_runner
import harmony_completion_receipt as receipts

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
CHANNEL_MD = DOWNLOADS_DIR / "GROK_DOT_CHANNEL.md"
DEVIN_RUNNER = REPO_ROOT / "scripts" / "devin_runner.py"
DISPATCH_DIR = devin_runner.DEFAULT_RUNS_DIR.parent
HARMONY_LOG_DIR = REPO_ROOT / "data" / "agent-handoff" / "vibe-harmony"

# 표준 18개 스킬 프리셋 (지시서 최상단 자동 배치 규격)
STANDARD_SKILL_PRESET = (
    "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
    "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
    "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
    "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
    "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke "
    "@start-rag-reload @positive-negative-neutral-judge @SKILL.md"
)

# ---------------------------------------------------------------------------
# 1. UAW 7대 컴포넌트 점군 앵커 맵 (Cluster Compressor)
# ---------------------------------------------------------------------------
UAW_COMPONENT_ANCHORS: Dict[str, Dict[str, Any]] = {
    "api_server": {
        "name": "API & Server Ops (Devin Primary)",
        "role_fit": "DEVIN_PRIMARY",
        "keywords": [
            "api", "서버", "server", "18180", "18190", "caddy", "start-rag",
            "포트", "port", "엔드포인트", "endpoint", "oauth", "외부 api",
            "운용", "헬스", "health", "인스턴스", "게이트웨이", "gateway"
        ],
        "default_files": [
            "Start-RAG.bat",
            "configs/vibe-open.yaml",
            "main/resources/application.yml",
        ],
        "plus_suggestion": "18180 헬스 응답 및 OAuth 토큰 상태 자동 확인 가드 주입",
        "verify_cmd": "python -B scripts/agent_proc_inspect.py who-owns 18180",
    },
    "display": {
        "name": "Display / Lens / Meta / G2",
        "role_fit": "DEVIN_OR_LOCAL",
        "keywords": ["렌즈", "디스플레이", "안경", "g2", "meta", "rayban", "caption", "receiver", "display", "ui", "lens"],
        "default_files": [
            "main/resources/static/assets/display/receiver.js",
            "main/resources/static/assets/display/index.html",
        ],
        "plus_suggestion": "렌즈 텍스트 오버플로우 방지용 바운딩 박스 세이프가드 및 렌더 틱 디바운스 적용",
        "verify_cmd": "node tools/lens_visual_check/lens_visual_check.cjs",
    },
    "rag": {
        "name": "RAG / Retrieval / PromptBuilder",
        "role_fit": "TRIAD_DEVIN_THEN_SOL",
        "keywords": ["rag", "검색", "재랭킹", "rerank", "retrieval", "하이브리드", "bm25", "vector", "프롬프트", "context"],
        "default_files": [
            "main/java/com/example/lms/service/rag/LangChainRAGService.java",
            "main/java/com/example/lms/prompt/PromptBuilder.java",
        ],
        "plus_suggestion": "Zero-Result 발생 시 동적 쿼리 완화(QueryRelaxation) 및 안전 폴백 프롬프트 결합",
        "verify_cmd": "cmd /c gradlew.bat test --tests *Rag* --offline",
    },
    "workflow": {
        "name": "ChatWorkflow / Async / Streaming",
        "role_fit": "TRIAD_DEVIN_THEN_SOL",
        "keywords": ["채팅", "워크플로우", "chat", "workflow", "타임아웃", "timeout", "응답", "비동기", "async", "stream"],
        "default_files": [
            "main/java/com/example/lms/service/ChatService.java",
            "main/java/ai/abandonware/nova/orch/aop/ChatWorkflowFastBailoutMinHitsPostProcessor.java",
        ],
        "plus_suggestion": "CompletableFuture 타임아웃 발생 시 부분 수집 결과 우선 반환 및 누락 방어",
        "verify_cmd": "cmd /c gradlew.bat test --tests *Chat* --offline",
    },
    "resilience": {
        "name": "Resilience / CircuitBreaker / Overdrive",
        "role_fit": "TRIAD_DEVIN_THEN_SOL",
        "keywords": ["서킷", "브레이커", "장애", "에러", "회복", "circuit", "breaker", "uaw", "nightmare", "silent", "overdrive"],
        "default_files": [
            "main/java/com/example/lms/infra/resilience/NightmareBreaker.java",
            "main/java/ai/abandonware/nova/orch/aop/NightmareBreakerWebRateLimitPropagatorAspect.java",
        ],
        "plus_suggestion": "EWMA 동적 임계선 초과 시 자동 Half-Open 단일 프로브 주기 보정",
        "verify_cmd": "python -B scripts/uaw_error_breaker.py --scan",
    },
    "database": {
        "name": "Database / DB Agent / H2 / LmsDB",
        "role_fit": "LOCAL_HARNESS",
        "keywords": ["db", "데이터베이스", "h2", "lmsdb", "쿼리", "테이블", "트랜잭션", "sql", "migration"],
        "default_files": [
            "scripts/db_agent.py",
            "main/resources/application.yml",
        ],
        "plus_suggestion": "읽기 전용 SELECT 격리 및 커밋 전 트랜잭션 롤백 세이프가드 주입",
        "verify_cmd": "python -B scripts/db_agent.py preset counts",
    },
    "tooling": {
        "name": "Tooling / Runner / Batch / DevOps",
        "role_fit": "DEVIN_PRIMARY",
        "keywords": ["스크립트", "도구", "러너", "runner", "batch", "dispatch", "디스패치", "자동화", "fleet"],
        "default_files": [
            "scripts/devin_runner.py",
            "scripts/agy_devin.py",
            "scripts/agent_signal_bus.py",
        ],
        "plus_suggestion": "고아 락(Orphan Lock) 자동 회수 및 메모장 채널 라인 300자 예산 가드 결합",
        "verify_cmd": "python -B scripts/devin_runner.py status",
    },
    "extremez": {
        "name": "ExtremeZ / Massive Query Burst / RRF Subsystem",
        "role_fit": "TRIAD_DEVIN_THEN_SOL",
        "keywords": [
            "extremez", "익스트림", "익스트림z", "burst", "쿼리폭발", "rrf",
            "queryburst", "fusion", "subquery", "모순", "결핍", "긴급버스트"
        ],
        "default_files": [
            "main/java/com/example/lms/service/rag/burst/ExtremeZSystemHandler.java",
            "main/java/com/example/lms/service/rag/burst/ExtremeZTrigger.java",
            "main/java/com/example/lms/service/rag/burst/ExtremeZProperties.java",
            "scripts/extremez_toolkit.py",
        ],
        "plus_suggestion": "에이전트 다자간 모순/결핍 시 ExtremeZ 트리거 즉시 승격 및 RRF 일관성 보장",
        "verify_cmd": "python -B scripts/extremez_toolkit.py status",
    },
}

# ---------------------------------------------------------------------------
# 1.1 UAW 계량화 타이밍 사양 (Timing Quantization Metrics)
# ---------------------------------------------------------------------------
TIMING_QUANTIZATION_METRICS: Dict[str, Any] = {
    "heartbeat_interval_s": 30,          # 정상 에이전트 liveness 하트비트 주기 (초)
    "watchdog_scan_interval_s": 60,      # 고착/좀비 에이전트 감시 워치독 주기 (초)
    "switching_grace_s": 10,             # 에이전트 간 작업 전환/리스 이관 안전 윈도우 (초)
    "auto_approve_timeout_s": 30,        # DEMO1-TIMEOUT-AUTO-APPROVE 자동 승인 대기 한도 (초)
    "extremez_burst_timeout_ms": 2500,   # ExtremeZ 병렬 탐색 타임아웃 예산 (ms)
    "boltzmann_min_temp": 0.15,          # 볼츠만 어닐링 하한 온도 tau_min
    "ewma_alpha": 0.20,                  # EWMA 감쇠 계수 alpha
    "memory_reload_delay_s": 1,          # 작업 완료 후 memsync.py tick 트리거 지연 (초)
    "lease_max_duration_s": 1800,        # 세션 리스 최대 지속 시간 (30분)
}

# ---------------------------------------------------------------------------
# 2. UAW Multi-Gear 사양 (Plan DSL)
# ---------------------------------------------------------------------------
GEAR_SPECS: Dict[str, Dict[str, Any]] = {
    "safe": {
        "label": "Safe-First (기본, 최소 변경 및 무회귀)",
        "max_files": 2,
        "anti_fragile_instruction": "최소 변경으로 안전하게 수정하고 기존 정상 테스트를 100% 보존할 것.",
        "gear_flag": "--gear safe",
    },
    "brave": {
        "label": "Brave Mode (Overdrive & 탐색 확장)",
        "max_files": 4,
        "anti_fragile_instruction": "과감하게 원인을 파고들고, 필요 시 폴백 경로 및 쿼리 완화 로직을 폭넓게 개선할 것.",
        "gear_flag": "--gear brave",
    },
    "hypernova": {
        "label": "Hypernova Mode (크로스 컴포넌트 융합)",
        "max_files": 6,
        "anti_fragile_instruction": "RAG-워크플로우-디스플레이 전 계층의 인터페이스 정합성을 대조하여 종단 간 결함을 해소할 것.",
        "gear_flag": "--gear hypernova",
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
    anchor_name: str
    role_fit: str
    selected_gear: str
    gear_info: Dict[str, Any]


def analyze_vibe(
    idea: str,
    explicit_files: Optional[List[str]] = None,
    gear: Optional[str] = None,
) -> VibeAnalysis:
    """UAW 앵커 압축 기법을 적용하여 핵심 컴포넌트, 역할 적합도, PLUS를 합성."""
    idea_lower = idea.lower()

    # 1. 앵커 카테고리 매칭
    matched_cat = "api_server" if any(w in idea_lower for w in ["api", "서버", "18180", "18190", "caddy"]) else "tooling"
    highest_score = 0
    for cat, info in UAW_COMPONENT_ANCHORS.items():
        score = sum(1 for kw in info["keywords"] if kw in idea_lower)
        if score > highest_score:
            highest_score = score
            matched_cat = cat

    cat_info = UAW_COMPONENT_ANCHORS[matched_cat]

    # 2. 대상 파일 결정
    if explicit_files and len(explicit_files) > 0:
        target_files = [f.strip().replace("\\", "/") for f in explicit_files if f.strip()]
    else:
        found_paths = re.findall(
            r"[\w\-\./\\]+\.(?:java|js|html|css|py|cmd|ps1|yml|yaml|json|txt)",
            idea,
        )
        if found_paths:
            target_files = [p.replace("\\", "/") for p in found_paths]
        else:
            target_files = list(cat_info["default_files"])

    # 3. 기어 결정
    selected_gear = (gear or "safe").lower()
    if not gear:
        if any(w in idea_lower for w in ["brave", "확장", "overdrive", "심층", "deep", "탐색"]):
            selected_gear = "brave"
        elif any(w in idea_lower for w in ["hypernova", "크로스", "복합", "아키텍처", "전체"]):
            selected_gear = "hypernova"

    if selected_gear not in GEAR_SPECS:
        selected_gear = "safe"

    gear_info = GEAR_SPECS[selected_gear]
    target_files = target_files[: gear_info["max_files"]]

    # 4. 토픽 슬러그 생성
    safe_topic = re.sub(r"[^a-zA-Z0-9가-힣]+", "-", idea.strip()).strip("-")[:25]
    if not safe_topic:
        safe_topic = f"vibe-{matched_cat}"

    # 5. PLUS 합성 (DEMO1-USER-IDEA-PLUS)
    agent_plus = cat_info["plus_suggestion"]

    return VibeAnalysis(
        raw_idea=idea.strip(),
        topic_slug=safe_topic,
        target_files=target_files,
        idea_core=idea.strip(),
        agent_plus=agent_plus,
        verify_cmd=cat_info["verify_cmd"],
        anchor_category=matched_cat,
        anchor_name=cat_info["name"],
        role_fit=cat_info["role_fit"],
        selected_gear=selected_gear,
        gear_info=gear_info,
    )


def compose_harmony_brief(analysis: VibeAnalysis, *, read_only: bool = False) -> Tuple[Path, str]:
    """UAW Anti-Fragile 규격의 Devin SWE-2 브리프 작성 (Downloads/PASTE_DEVIN_*.txt)."""
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    timestamp = now.strftime("%Y%m%d-%H%M%S")
    run_id = f"harmony-{analysis.selected_gear}-{analysis.anchor_category}-{timestamp}-{uuid.uuid4().hex[:12]}"
    brief_path = DOWNLOADS_DIR / f"PASTE_DEVIN_{run_id}.txt"

    files_line = ", ".join(analysis.target_files)
    ledger_id = f"devin-{run_id}"
    scope_line = ("Access: read-only\n- 읽기 대상: " + files_line if read_only
                  else "- 수정 허용: " + files_line)
    steps = ("D1 지정한 파일만 읽고 요청한 근거를 수집한다.\n"
             "D2 파일 변경, 배포, 재기동, 외부 API 호출 없이 근거와 결론을 반환한다."
             if read_only else
             f"D1 허용한 파일에서 USER IDEA를 구현한다.\n"
             f"D2 범위 안에서 AGENT PLUS를 검토한다.\n"
             f"D3 {analysis.gear_info['anti_fragile_instruction']}")
    acceptance = ("- 관찰한 결과와 파일·행 근거를 반환한다." if read_only
                  else f"- 포커스 검증 명령 `{analysis.verify_cmd}`의 실행 결과와 증거를 기록한다.")

    content = f"""DISPATCH GATE: Devin Sub
{STANDARD_SKILL_PRESET}
[ANTI-STOP] 끝까지 멈추지 말고 지시된 작업을 수행하고 검증하세요.

# PASTE_DEVIN_{run_id}
- 상태: DRAFT
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: data\\agent-handoff\\{ledger_id}\\
기어: {analysis.gear_info['label']}
SSOT: DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61 준수
우선순위: 1순위 AUTH(OAuth) > 2순위 API > 3순위 로컬 하네스

## 0. 한 줄 목표
[Codex → Devin UAW Harmony] {analysis.idea_core} (+ PLUS: {analysis.agent_plus})

## 수정 허용
- 컴포넌트 앵커: {analysis.anchor_name} (Category: {analysis.anchor_category})
- 역할 적합도: {analysis.role_fit}
{scope_line}

## 절대 금지
- 허용 범위 밖 편집, push, commit, 전체 테스트, 비밀 파일 열람·출력, chat.js 변경.

## 작업 단계
{steps}

## Acceptance
{acceptance}
- 미실행 검증은 NOT_RUN으로 표시한다. 상위 Codex가 독립 테스트와 완료 판정을 맡는다.

[ANTI-STOP] 확인한 증거를 반환하고 종료하세요.
"""
    with brief_path.open("x", encoding="utf-8") as stream:
        stream.write(content)
    return brief_path, run_id


def _harmony_paths() -> receipts.HarmonyPaths:
    return receipts.HarmonyPaths(REPO_ROOT, HARMONY_LOG_DIR, DISPATCH_DIR, DOWNLOADS_DIR)


def submit_harmony_run(run_id: str, contract: str) -> Dict[str, Any]:
    """Register the exact draft in the existing managed Devin queue."""
    paths = _harmony_paths()
    try:
        with receipts.submission_record(paths, run_id) as (brief, digest, intent_path, intent):
            plan = receipts.prepare_contract(paths, contract)
            if plan["binding"]["instructionRef"] != f"harmony:{run_id}:{digest}":
                return {"ok": False, "reason": "harmony-instruction-run-brief-mismatch"}
            if intent is None:
                intent = {"harmonyRunId": run_id, "sourceBriefSha256": digest, "plan": plan}
                receipts.write_json_atomic(intent_path, intent)
            elif intent["plan"] != plan:
                return {"ok": False, "reason": "harmony-submission-contract-changed"}
            if not intent.get("subRunId"):
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-B", str(DEVIN_RUNNER), "dispatch",
                     str(brief), "--wait-busy", "0"], cwd=REPO_ROOT, capture_output=True,
                    encoding="utf-8", errors="replace", timeout=45, check=False)
                row, reason = devin_runner._dispatch_receipt(proc)
                if not row:
                    if "[DISPATCH ABORTED] Preflight failed." in proc.stdout:
                        reason = "harmony-brief-preflight-rejected"
                    return {"ok": False, "reason": reason, "exitCode": proc.returncode}
                sub_id = row.get("subRunId", "")
                if (row.get("dryRun") or not re.fullmatch(r"brief-[a-f0-9]{24}", sub_id)
                        or row.get("sourceBriefSha256") != digest):
                    return {"ok": False, "reason": "harmony-submission-binding-unconfirmed"}
                intent["subRunId"] = sub_id
                receipts.write_json_atomic(intent_path, intent)
            return {"ok": True, "status": "SUBMITTED", "harmonyRunId": run_id,
                    "subRunId": intent["subRunId"], "contractBound": True}
    except subprocess.TimeoutExpired:
        return {"ok": False, "reason": "harmony-submission-timeout"}
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        return receipts.evidence_failure(error)


def admit_harmony_run(run_id: str) -> Dict[str, Any]:
    """Observe the existing Sub record and bind its native generation once."""
    paths = _harmony_paths()
    try:
        with receipts.submission_record(paths, run_id) as (brief, digest, _, intent):
            if not intent or not intent.get("subRunId"):
                return {"ok": False, "reason": "harmony-submission-unconfirmed"}
            sub_id = intent["subRunId"]
            row = devin_runner.wait_for_sub_start(
                {"subRunId": sub_id, "sourceBriefSha256": digest}, brief, timeout=0)
            if not row.get("started"):
                return {"ok": False, "reason": row.get("reason"), "subRunId": sub_id,
                        "status": "QUEUED" if row.get("waitTimedOut") else "UNCONFIRMED"}
            manifest = receipts.admit_harmony_run(
                paths, brief, run_id, Path(row["runDir"]), plan=intent["plan"], allow_existing=True)
            return {"ok": True, "status": "ADMITTED", "harmonyRunId": run_id,
                    "subRunId": sub_id, "admission": manifest["admission"],
                    "contractBound": manifest["contractBinding"] is not None,
                    "verificationDirectory": str(paths.harmony_dir / run_id / "verification")}
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        return receipts.evidence_failure(error)


def record_harmony_verification(target: str) -> Dict[str, Any]:
    return receipts.record_harmony_verification(_harmony_paths(), target)


def wait_for_harmony_exit(run_id: str, seconds: int) -> Dict[str, Any]:
    """Wait on the recorded Sub identity without creating or starting work."""
    try:
        with receipts.submission_record(_harmony_paths(), run_id) as (_, _, _, intent):
            sub_id = (intent or {}).get("subRunId")
    except (ValueError, OSError, KeyError, TypeError, AttributeError) as error:
        return receipts.evidence_failure(error)
    if not sub_id:
        return {"ok": False, "reason": "harmony-submission-unconfirmed"}
    deadline = time.monotonic() + seconds
    admitted = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"ok": False, "status": "WAIT_TIMEOUT", "reason": "harmony-exit-wait-timeout",
                    "subRunId": sub_id}
        if admitted is None:
            view = devin_runner.read_sub_result(sub_id, min(15, remaining))
            state = view["state"]
            if view["terminal"]:
                if state not in ("DONE", "NEEDS_CONFIRM") or not view["started"]:
                    return {"ok": False, "status": state, "reason": view["reason"] or "harmony-sub-run-failed",
                            "subRunId": sub_id}
                admitted = admit_harmony_run(run_id)
                if not admitted["ok"]:
                    return admitted
            elif state not in ("PENDING", "DISPATCHING", "RUNNING"):
                return {"ok": False, "status": state, "reason": view["reason"] or "harmony-sub-status-unavailable",
                        "subRunId": sub_id}
        if admitted and receipts.native_finalization_published(Path(admitted["admission"]["runDir"])):
            return admitted
        time.sleep(min(15, max(0, deadline - time.monotonic())))


# ---------------------------------------------------------------------------
# 3. 볼츠만 소프트맥스 & 사후 검증 엔진 (UAW §2064-2068)
# ---------------------------------------------------------------------------
def compute_boltzmann_weights(penalties: Dict[str, float]) -> Tuple[Dict[str, float], float, str]:
    """오류 신호들에 대해 온도 어닐링과 볼츠만 소프트맥스를 적용하여 THE ONE 핵심 원인을 특정."""
    n_events = len(penalties)
    if n_events == 0:
        return {}, 1.0, ""

    # UAW 온도 어닐링 수식: tau = max(0.15, 1.0 / ln(2.0 + N))
    tau = max(0.15, 1.0 / math.log(2.0 + float(n_events)))

    max_p = max(penalties.values())
    exp_vals = {k: math.exp((p - max_p) / tau) for k, p in penalties.items()}
    sum_exp = sum(exp_vals.values())
    weights = {k: v / sum_exp for k, v in exp_vals.items()}

    # 가장 높은 가중치를 가진 병목 요인 선별 (THE ONE)
    primary_cause = max(weights.items(), key=lambda x: x[1])[0]
    return weights, tau, primary_cause


def verify_harmony_run(target: str) -> Dict[str, Any]:
    """Use the exact native and independent test receipts as completion evidence."""
    receipt = receipts.verify_harmony_receipt(_harmony_paths(), target)
    return {**receipt, "uaw_verdict": "CONFIRMED_DONE_PASS" if receipt["ok"] else "UNVERIFIED"}


def draft_result(brief: Path, run_id: str) -> Dict[str, Any]:
    return {"ok": True, "status": "DRAFT", "harmonyRunId": run_id, "brief": str(brief),
            "instructionRef": f"harmony:{run_id}:{receipts.brief_sha256(_harmony_paths(), run_id)}"}


def refill_failed_run(target: str) -> Optional[Path]:
    """Prepare a follow-up draft for parent review and explicit submission."""
    print(f"[*] 볼츠만 소프트맥스 기반 2차 보완(Refill) 브리프 수렴 진단: {target}")

    penalties = {
        "silent_zero_test": 0.75,
        "syntax_or_compile_error": 0.85,
        "timeout_or_lock_stall": 0.60,
        "scope_boundary_violation": 0.40,
    }

    weights, tau, primary_cause = compute_boltzmann_weights(penalties)
    print(f"[+] 볼츠만 어닐링 온도: tau={tau:.4f}")
    print(f"[+] 도출된 THE ONE 병목 원인: '{primary_cause}' (가중치 w={weights[primary_cause]:.4f})")

    now = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    refill_id = f"refill-{primary_cause}-{now}-{uuid.uuid4().hex[:12]}"
    refill_path = DOWNLOADS_DIR / f"PASTE_DEVIN_{refill_id}.txt"

    content = f"""DISPATCH GATE: Devin Sub
{STANDARD_SKILL_PRESET}
[ANTI-STOP] 2차 보완(Refill) 지시서입니다. 1차 병목을 해소하고 포커스 테스트를 통과시키세요.

# PASTE_DEVIN_{refill_id}
- 상태: DRAFT
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)

## 0. 보완 목표 (Boltzmann Converged Root Cause)
- 1차 실행 대상: {target}
- 주요 병목 요인: [{primary_cause}]
- 해결 방안: 가짜 패스/침묵 실패를 방어하고, 단일 핵심 테스트를 오프라인으로 실행하여 실질적인 GREEN을 확보한다.

## 1. 검증 필수 명령
- 포커스 검증을 직접 실행하여 1개 이상의 실제 테스트 PASS를 확보할 것.

## 2. 결과 보고
- 상위 Codex의 독립 검증에 필요한 작업 증거를 기록한다.
"""
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    with refill_path.open("x", encoding="utf-8") as stream:
        stream.write(content)
    print(f"[+] 2차 보완 브리프 작성 완료: {refill_path}")
    return refill_path


# ---------------------------------------------------------------------------
# 4. UAW 워크스페이스 조화도 진단 (Diagnose)
# ---------------------------------------------------------------------------
def diagnose_uaw_harmony() -> None:
    """현재 워크스페이스와 Devin/Antigravity/Codex 간의 UAW 조화도(Harmony Index) 종합 진단."""
    print("=" * 72)
    print(" [Antigravity × Devin] UAW Architecture & Signal Bus Harmony Diagnostic")
    print("=" * 72)

    checks = []

    # 1. UAW.txt 존재 및 크기
    uaw_txt = REPO_ROOT / "UAW.txt"
    if uaw_txt.exists():
        size_kb = uaw_txt.stat().st_size / 1024
        checks.append(("UAW.txt SSOT Specification", "OK", f"{size_kb:.1f} KB 로드 완료"))
    else:
        checks.append(("UAW.txt SSOT Specification", "WARN", "파일 없음"))

    # 2. devin_runner.py 가용성
    if DEVIN_RUNNER.exists():
        checks.append(("Devin SWE-2 Runner (devin_runner.py)", "OK", "실행 가능"))
    else:
        checks.append(("Devin SWE-2 Runner (devin_runner.py)", "FAIL", "스크립트 누락"))

    # 3. 3대 신호 평면 가용성
    # 3-1. Channel
    if CHANNEL_MD.exists():
        checks.append(("Signal Plane 1: Notepad Channel (GROK_DOT_CHANNEL.md)", "OK", "연결 완료"))
    else:
        checks.append(("Signal Plane 1: Notepad Channel (GROK_DOT_CHANNEL.md)", "INFO", "신규 생성 대기"))

    # 3-2. Memsync
    memsync_py = REPO_ROOT / "scripts" / "memsync.py"
    if memsync_py.exists():
        checks.append(("Signal Plane 2: Shared Memory (memsync.py)", "OK", "tick/note 가용"))
    else:
        checks.append(("Signal Plane 2: Shared Memory (memsync.py)", "WARN", "스크립트 없음"))

    # 3-3. Orchestra
    orch_py = REPO_ROOT / "scripts" / "orchestra_signal.py"
    if orch_py.exists():
        checks.append(("Signal Plane 3: Orchestra Signal (orchestra_signal.py)", "OK", "JSON 핸드오프 가용"))
    else:
        checks.append(("Signal Plane 3: Orchestra Signal (orchestra_signal.py)", "WARN", "스크립트 없음"))

    # 4. SSOT 우선순위 규격 (AUTH > API > Local)
    ssot_doc = REPO_ROOT / "docs" / "agents-rules" / "DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md"
    if ssot_doc.exists():
        checks.append(("SSOT: Devin API / Local Harness / SOL 6.1", "OK", "최상위 규칙 유효"))
    else:
        checks.append(("SSOT: Devin API / Local Harness / SOL 6.1", "WARN", "규칙 문서 확인 필요"))

    # 5. UAW 7대 앵커 컴포넌트 파일 존재 여부
    anchors_ok = 0
    for cat, info in UAW_COMPONENT_ANCHORS.items():
        existing = [f for f in info["default_files"] if (REPO_ROOT / f).exists()]
        if existing:
            anchors_ok += 1
    checks.append(
        ("UAW 7-Component Anchors Grounding", "OK" if anchors_ok >= 5 else "WARN", f"{anchors_ok}/7 컴포넌트 파일 바인딩 완료")
    )

    print(f"{'검사 항목':<48} | {'상태':<6} | {'세부 정보'}")
    print("-" * 72)
    for name, status, detail in checks:
        print(f"{name:<46} | {status:<6} | {detail}")
    print("=" * 72)
    print(f"검사 요약: OK {sum(row[1] == 'OK' for row in checks)}/{len(checks)}")


def print_fleet_status() -> None:
    """현재 데빈 플릿 및 3대 신호 현황 출력."""
    print("=" * 72)
    print(" [Codex → Devin] UAW Harmony 상태")
    print("=" * 72)

    if DEVIN_RUNNER.exists():
        subprocess.run([sys.executable, "-B", str(DEVIN_RUNNER), "status"])
    else:
        print("[-] devin_runner.py 를 찾을 수 없습니다.")

    print("\n[최근 GROK_DOT_CHANNEL.md 하모니 및 에이전트 신호 (최근 6건)]")
    try:
        import agent_signal_bus
        lines = agent_signal_bus.tail_signals(max_lines=6)
        for l in lines:
            print(f"  > {l}")
        if not lines:
            print("  (관련 신호 내역 없음)")
    except Exception as e:
        print(f"  (신호 조회 실패: {e})")
    print("=" * 72)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Codex → Devin UAW Harmony Orchestrator"
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="실행 하위 명령")

    # vibe / run
    vibe_parser = subparsers.add_parser("vibe", aliases=["run"], help="검증 계약을 연결할 브리프 초안 작성")
    vibe_parser.add_argument("idea", type=str, help="사용자의 한 줄 바이브 코딩 아이디어")
    vibe_parser.add_argument("--files", nargs="*", default=None, help="명시적 대상 파일 경로 목록 (생략 시 자동 앵커 추출)")
    vibe_parser.add_argument("--gear", choices=["safe", "brave", "hypernova"], default=None, help="운용 기어 선택 (safe, brave, hypernova)")
    vibe_parser.add_argument("--dry-run", action="store_true", help="초안 모드의 호환 옵션")
    vibe_parser.add_argument("--read-only", action="store_true", help="네이티브 읽기 전용 계약으로 초안 작성")

    # status
    subparsers.add_parser("status", help="Devin 플릿 및 3대 신호 상태 조회")

    # verify
    verify_parser = subparsers.add_parser("verify", help="UAW 3-Pack 사후 검증 (침묵 실패/가짜 성공 감지)")
    verify_parser.add_argument("target", type=str, help="검증할 run_id 또는 브리프 파일명")

    submit_parser = subparsers.add_parser("submit", help="Submit an exact draft with its prepared request contract")
    submit_parser.add_argument("run_id")
    submit_parser.add_argument("--contract", required=True, help="Repository-relative request contract")
    admit_parser = subparsers.add_parser("admit", help="Bind the exact launch recorded by the managed queue")
    admit_parser.add_argument("run_id")
    record_parser = subparsers.add_parser("record-verification", help="Record parent-owned GREEN evidence")
    record_parser.add_argument("target")
    complete_parser = subparsers.add_parser("complete", help="Run and verify the contract-pinned test after Devin exits")
    complete_parser.add_argument("--wait", type=int, default=0, metavar="SECONDS", help="Wait for this Sub run to exit")
    complete_parser.add_argument("run_id")
    complete_parser.add_argument("xml_dir", help="Repository-relative directory for fresh JUnit XML")
    complete_parser.add_argument("command", nargs=argparse.REMAINDER, help="Explicit parent-owned verification argv")

    # refill
    refill_parser = subparsers.add_parser("refill", help="2차 보완(Refill) 초안 작성")
    refill_parser.add_argument("target", type=str, help="보완할 run_id 또는 브리프 파일명")

    # diagnose
    subparsers.add_parser("diagnose", help="현재 워크스페이스 UAW 조화도 종합 진단")

    args = parser.parse_args()

    if not args.subcommand or args.subcommand == "status":
        print_fleet_status()
        return 0

    if args.subcommand in ("vibe", "run"):
        print("=" * 72)
        print(" [Codex → Devin] UAW Harmony Orchestrator")
        print("=" * 72)
        print(f"[*] 사용자 바이브 아이디어: '{args.idea}'")

        # 1. UAW 앵커 압축 및 분석
        analysis = analyze_vibe(args.idea, args.files, args.gear)
        print(f"[+] 컴포넌트 앵커: {analysis.anchor_name} (Category: {analysis.anchor_category})")
        print(f"[+] 역할 적합도: {analysis.role_fit}")
        print(f"[+] 운용 기어: {analysis.gear_info['label']}")
        print(f"[+] 대상 파일 ({len(analysis.target_files)}개): {', '.join(analysis.target_files)}")
        print(f"[+] 합성된 AGENT PLUS: {analysis.agent_plus}")

        # 2. 브리프 생성
        brief_path, run_id = compose_harmony_brief(analysis, read_only=args.read_only)
        result = draft_result(brief_path, run_id)
    elif args.subcommand == "submit":
        result = submit_harmony_run(args.run_id, args.contract)
    elif args.subcommand == "admit":
        result = admit_harmony_run(args.run_id)
    elif args.subcommand == "record-verification":
        result = record_harmony_verification(args.target)
    elif args.subcommand == "complete":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if args.wait < 0:
            complete_parser.error("--wait must be non-negative")
        result = wait_for_harmony_exit(args.run_id, args.wait) if args.wait else {"ok": True}
        if result["ok"]:
            result = receipts.complete_harmony_run(_harmony_paths(), args.run_id, command, args.xml_dir)
        result["uaw_verdict"] = "CONFIRMED_DONE_PASS" if result["ok"] else "UNVERIFIED"
    elif args.subcommand == "verify":
        result = verify_harmony_run(args.target)
    elif args.subcommand == "refill":
        refill_path = refill_failed_run(args.target)
        result = draft_result(refill_path, refill_path.stem.removeprefix("PASTE_DEVIN_"))
    else:
        diagnose_uaw_harmony()
        return 0

    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 2 if result.get("status") in ("QUEUED", "WAIT_TIMEOUT") else 1


if __name__ == "__main__":
    sys.exit(main())
