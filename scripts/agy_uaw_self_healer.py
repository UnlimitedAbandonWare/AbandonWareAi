#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/agy_uaw_self_healer.py — Antigravity UAW Autonomous Anomaly Detection & Devin Self-Healing Engine.

Inspired by and implementing the core principles of UAW.txt:
  1. Self-Healing Infrastructure (UAW §553-557):
     - Periodic endpoint & runtime health checks (18180 Spring, 11434/11435 Ollama, etc.).
     - Differentiates between NORMAL, DEGRADED, and UNREACHABLE states.
  2. Mathematical Anomaly Scoring & Boltzmann Softmax Weighting (UAW §2064-2068):
     - Score Delta (Δ) penalty collection for detected anomaly events.
     - Temperature Annealing: τ = max(0.15, 1.0 / ln(2.0 + N_events)).
     - Boltzmann Weighting: w_i = exp(Δ_i / τ) / Σ exp(Δ_j / τ) to isolate THE ONE primary root cause.
  3. Dynamic Threshold & EWMA Anomaly Tracking (UAW §2088-2090):
     - Tracks Exponential Weighted Moving Average (EWMA) of error penalties to detect sudden spikes and drifts.
  4. Trace Anchors & Failure Points (UAW §2070-2075):
     - Tracks missing_future, qtx.llm.modelRequired, VectorFlushOutcome durability,
       CitationGate/FinalSigmoidGate suppression, stale locks, and vibe BAT omissions.
  5. Closed-Loop CFVM Feedback & Zero-Friction Devin SWE-2 Auto-Dispatch (UAW §589-620, §2093):
     - Pinpoints target files and generates SWE-2 compliant briefs with standard 18-skill preset.
     - Dispatches autonomously to Devin via devin_runner.py / agy_devin.py.
     - Stores diagnostic receipts in data/agent-handoff/uaw-self-healing/ and broadcasts to GROK_DOT_CHANNEL.md.

Usage:
    python -B scripts/agy_uaw_self_healer.py --scan               # Dry-run scan & Boltzmann report
    python -B scripts/agy_uaw_self_healer.py --scan --json        # Machine-readable JSON output
    python -B scripts/agy_uaw_self_healer.py --heal               # Auto detect & dispatch to Devin if threshold met
    python -B scripts/agy_uaw_self_healer.py --heal --force       # Force dispatch top anomaly even if below threshold
    python -B scripts/agy_uaw_self_healer.py --status             # View recent healing history and EWMA state
    python -B scripts/agy_uaw_self_healer.py --daemon --interval 300 # Autonomous self-healing loop
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import socket
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.uaw_self_healer.v1"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")
RECEIPT_DIR = PROJECT_ROOT / "data" / "agent-handoff" / "uaw-self-healing"
HISTORY_FILE = RECEIPT_DIR / "healing_history.json"
CHANNEL_MD = DOWNLOADS_DIR / "GROK_DOT_CHANNEL.md"
DEVIN_RUNNER = PROJECT_ROOT / "scripts" / "devin_runner.py"
AGY_DEVIN_PY = PROJECT_ROOT / "scripts" / "agy_devin.py"

# --- Devin Sub queue alignment: 401/403/429 no-retry, in-flight dedup, replaces= lineage ---
# Mirrors devin_fleet_rebalancer.LIVE_STATES and the devin_orch_router /
# devin_context_reset_plan classifiers so self-healing never retries quota or
# auth failures, never duplicates a live PENDING/free_capacity_wait run for the
# same anomaly, and records replaces=<old_run_id> lineage on supersede.
TOOLS_HOME = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "grokbot-tools"
SUB_RUNS_DIR = TOOLS_HOME / "devin-sub" / "runs"
IN_FLIGHT_SUB_STATES = frozenset({"PENDING", "QUEUED", "DISPATCHING", "RUNNING"})
NO_RETRY_REASON_RE = re.compile(
    r"rate_limit_no_replay|\b(?:401|403|429)\b|ratelimit|rate_limit|"
    r"usage[_\s-]?limit|auth_no_retry",
    re.I,
)
SUB_RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,100}")

# Standard 18-skill preset mandated for demo-1 Devin SWE-2 execution
STANDARD_SKILL_PRESET = (
    "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
    "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
    "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
    "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
    "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke "
    "@start-rag-reload @positive-negative-neutral-judge @SKILL.md"
)

# Known UAW Trace Anchors and default file mappings
UAW_TRACE_ANCHOR_MAP: Dict[str, Dict[str, Any]] = {
    "missing_future": {
        "severity": 3.0,
        "files": ["main/java/com/example/lms/service/ChatWorkflowService.java", "main/java/com/example/lms/service/rag/LmsRagService.java"],
        "goal": "비동기 CompletableFuture 누락(missing_future) 방어 로직 강화 및 null 완료 타임아웃 처리",
        "description": "비동기 태스크 실행 중 CompletableFuture 반환이 null이거나 조기 취소되어 응답이 영구 지연되는 현상",
    },
    "qtx_llm_model_required": {
        "severity": 2.8,
        "files": ["main/java/com/example/lms/routing/DynamicChatModelFactory.java", "main/java/com/example/lms/routing/LlmRouteClassifier.java"],
        "goal": "모델 요구 신호(qtx.llm.modelRequired) 시 대체 route/fail-soft 핸들러 안정화",
        "description": "요청된 LLM 모델 라우트가 오프라인이거나 부재할 때 대체 경로 폴백 미비",
    },
    "vector_flush_durability": {
        "severity": 2.5,
        "files": ["main/java/com/example/lms/service/vector/FederatedEmbeddingStore.java", "main/java/com/example/lms/service/train/TrainRagIngestService.java"],
        "goal": "VectorFlushOutcome 내구성(durable) 보장 및 체크포인트 드리프트 방지",
        "description": "벡터 저장소 flush 도중 durable 확인 누락 또는 checkpoint 저장 실패 감지",
    },
    "citation_gate_suppression": {
        "severity": 2.2,
        "files": ["main/java/com/example/lms/service/rag/CitationGate.java", "main/java/com/example/lms/service/rag/FinalSigmoidGate.java"],
        "goal": "CitationGate/FinalSigmoidGate 임계치 판정 및 답변 과도 거절(False Refusal) 완화",
        "description": "충분한 근거가 있음에도 게이트가 오탐하여 정상 응답을 차단하거나 억제하는 현상",
    },
    "silent_failure_circuit_breaker": {
        "severity": 2.7,
        "files": [
            "main/java/com/example/lms/infra/resilience/FriendShieldPatternDetector.java",
            "main/java/com/example/lms/infra/resilience/FaultMaskingLayerMonitor.java",
            "src/test/java/com/example/lms/infra/resilience/FriendShieldPatternDetectorTest.java"
        ],
        "goal": "UAW Silent Failure Pattern 개량(빈 구조체/회피 단문 포착) 및 결함 은폐 계층 언마스킹 강화",
        "description": "응답 코드는 정상이나 빈 페이로드({}) 또는 회피 단문으로 결함이 은폐되는 무음 장애 감지",
    },
    "vibe_bat_omission": {
        "severity": 2.0,
        "files": ["scripts/vibe_bat_watchdog.py", "scripts/dot_bat_run.py"],
        "goal": "Vibe 코딩 후 필수 BAT 검증/재기동 누락 자동 해소 및 워치독 트리거",
        "description": "제품 소스가 수정되었으나 Start-RAG.bat 또는 Verify-RAG.bat 검증이 실행되지 않음",
    },
    "stale_devin_locks": {
        "severity": 1.8,
        "files": ["scripts/devin_runner.py", "scripts/agy_devin.py"],
        "goal": "Devin 실행 고아(Stale/Dead) 락 파일 자동 청소 및 동시성 슬롯 회수",
        "description": "종료되거나 비정상 중단된 Devin 프로세스의 PID 락이 슬롯을 점유하고 있음",
    },
    "port_unreachable_spring": {
        "severity": 3.0,
        "files": ["scripts/agent_run.cmd", "Start-RAG.bat"],
        "goal": "Spring Boot (Port 18180) 서비스 부팅 실패 복구 및 자가 치유 기동",
        "description": "로컬 18180 포트 연결 불가 또는 비정상 종료",
    },
    "port_unreachable_ollama": {
        "severity": 1.5,
        "files": ["scripts/demo1-local-llm-gpu-gateway.cmd", "main/resources/application.properties"],
        "goal": "로컬 Ollama LLM 인프라 (Port 11434/11435) 헬스체크 복구 및 API 폴백 확인",
        "description": "로컬 Ollama GPU 포트가 응답하지 않음 (API 우선 정책 적용 필요)",
    },
    "general_test_regression": {
        "severity": 2.4,
        "files": ["src/test/java/com/example/lms/api/ChatApiControllerTest.java"],
        "goal": "최근 발생한 단위/통합 테스트 실패 격리 및 회귀 버그 해결",
        "description": "빌드 또는 검증 단계에서 테스트 실패(exit != 0) 감지",
    },
}


@dataclass
class AnomalyEvent:
    """Represents a single detected anomaly event with UAW metrics."""
    anchor_id: str
    title: str
    severity: float  # Base severity (0.5 - 3.0)
    count: int = 1
    evidence: str = ""
    target_files: List[str] = field(default_factory=list)
    remediation_goal: str = ""
    first_seen: str = ""
    last_seen: str = ""
    score_delta: float = 0.0  # Computed Δ penalty
    boltzmann_weight: float = 0.0  # Computed Boltzmann probability (0.0 - 1.0)


@dataclass
class DiagnosticReport:
    """Comprehensive diagnostic outcome containing ranking and actionability."""
    timestamp: str
    total_events: int
    temperature: float
    ewma_penalty: float
    dynamic_threshold: float
    threshold_exceeded: bool
    top_anomaly: Optional[AnomalyEvent]
    all_anomalies: List[AnomalyEvent]
    dispatch_recommended: bool
    status_summary: str
    previous_ewma: float = 0.0


def check_port_open(host: str, port: int, timeout_sec: float = 1.0) -> bool:
    """Checks if a TCP port is accepting connections."""
    try:
        with socket.create_connection((host, port), timeout=timeout_sec):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


class UawAnomalyScanner:
    """Scans workspace, runtime traces, build logs, and endpoints for anomalies."""

    def __init__(self, root: Path = PROJECT_ROOT):
        self.root = root

    def scan_all(self) -> List[AnomalyEvent]:
        events: List[AnomalyEvent] = []

        # 1. Infrastructure Health Checks (UAW §553-557)
        events.extend(self._scan_infrastructure_health())

        # 2. Vibe BAT Omission Check
        events.extend(self._scan_vibe_bat_omissions())

        # 3. Devin Stale Locks & Fleet Check
        events.extend(self._scan_devin_stale_locks())

        # 4. Agent Trace Anchors Check (UAW §2070-2075)
        events.extend(self._scan_trace_anchors())

        # 5. Build & Test Failure Logs
        events.extend(self._scan_build_and_test_logs())

        return events

    def _scan_infrastructure_health(self) -> List[AnomalyEvent]:
        found: List[AnomalyEvent] = []
        now_iso = dt.datetime.now().isoformat()

        # Check Spring Boot 18180
        spring_live = check_port_open("127.0.0.1", 18180, timeout_sec=0.8)
        if not spring_live:
            anchor = UAW_TRACE_ANCHOR_MAP["port_unreachable_spring"]
            found.append(AnomalyEvent(
                anchor_id="port_unreachable_spring",
                title="Spring Boot 포트 (18180) 무응답",
                severity=anchor["severity"],
                count=1,
                evidence="TCP connect to 127.0.0.1:18180 failed",
                target_files=anchor["files"],
                remediation_goal=anchor["goal"],
                first_seen=now_iso,
                last_seen=now_iso,
            ))

        # Check Ollama 11434 (3090)
        ollama_3090_live = check_port_open("127.0.0.1", 11434, timeout_sec=0.5)
        if not ollama_3090_live:
            anchor = UAW_TRACE_ANCHOR_MAP["port_unreachable_ollama"]
            found.append(AnomalyEvent(
                anchor_id="port_unreachable_ollama",
                title="로컬 Ollama 3090 (Port 11434) 연결 끊김",
                severity=anchor["severity"],
                count=1,
                evidence="TCP connect to 127.0.0.1:11434 refused/timeout",
                target_files=anchor["files"],
                remediation_goal=anchor["goal"],
                first_seen=now_iso,
                last_seen=now_iso,
            ))

        return found

    def _scan_vibe_bat_omissions(self) -> List[AnomalyEvent]:
        found: List[AnomalyEvent] = []
        now_iso = dt.datetime.now().isoformat()
        watchdog_script = self.root / "scripts" / "vibe_bat_watchdog.py"

        if watchdog_script.is_file():
            try:
                res = subprocess.run(
                    [sys.executable, "-B", str(watchdog_script), "--check", "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                )
                if res.returncode != 0:
                    try:
                        data = json.loads(res.stdout)
                        reason = data.get("reason", "Changes detected without BAT run")
                        missing = data.get("missingBats", ["Start-RAG.bat"])
                    except Exception:
                        reason = res.stdout.strip()[:200]
                        missing = ["Start-RAG.bat"]

                    anchor = UAW_TRACE_ANCHOR_MAP["vibe_bat_omission"]
                    found.append(AnomalyEvent(
                        anchor_id="vibe_bat_omission",
                        title=f"Vibe 코딩 후 BAT 누락 ({', '.join(missing)})",
                        severity=anchor["severity"],
                        count=1,
                        evidence=reason,
                        target_files=anchor["files"],
                        remediation_goal=anchor["goal"],
                        first_seen=now_iso,
                        last_seen=now_iso,
                    ))
            except Exception as e:
                pass
        return found

    def _scan_devin_stale_locks(self) -> List[AnomalyEvent]:
        found: List[AnomalyEvent] = []
        now_iso = dt.datetime.now().isoformat()
        lock_dir = Path(r"C:\Users\nninn\.devin\runs\locks")
        if not lock_dir.is_dir():
            return found

        stale_count = 0
        samples = []
        now_ts = time.time()

        for lock_file in lock_dir.glob("*.json"):
            try:
                data = json.loads(lock_file.read_text(encoding="utf-8", errors="ignore"))
                pid = data.get("pid")
                ts = data.get("timestamp", 0)
                age_m = (now_ts - ts) / 60.0

                # If lock is older than 20 minutes and not alive
                if age_m > 20:
                    stale_count += 1
                    if len(samples) < 3:
                        samples.append(f"{lock_file.name} (age={age_m:.1f}m, pid={pid})")
            except Exception:
                pass

        if stale_count > 0:
            anchor = UAW_TRACE_ANCHOR_MAP["stale_devin_locks"]
            found.append(AnomalyEvent(
                anchor_id="stale_devin_locks",
                title=f"Devin 고아(Stale) 락 파일 누적 ({stale_count}건)",
                severity=anchor["severity"],
                count=stale_count,
                evidence=f"{stale_count} stale locks found: {', '.join(samples)}",
                target_files=anchor["files"],
                remediation_goal=anchor["goal"],
                first_seen=now_iso,
                last_seen=now_iso,
            ))
        return found

    def _scan_trace_anchors(self) -> List[AnomalyEvent]:
        """Scans var/agent-trace and recent reports for UAW trace anchors."""
        found: List[AnomalyEvent] = []
        now_iso = dt.datetime.now().isoformat()
        trace_file = self.root / "var" / "agent-trace" / "latest.json"

        content = ""
        if trace_file.is_file():
            try:
                content += trace_file.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                pass

        # Also peek recent diagnostic logs
        diag_dir = self.root / "data" / "diagnostics"
        if diag_dir.is_dir():
            for p in list(diag_dir.glob("*.log"))[:5]:
                try:
                    content += "\n" + p.read_text(encoding="utf-8", errors="ignore")[:5000]
                except Exception:
                    pass

        # Check for missing_future
        if "missing_future" in content or "CompletableFuture" in content and "null" in content:
            anchor = UAW_TRACE_ANCHOR_MAP["missing_future"]
            found.append(AnomalyEvent(
                anchor_id="missing_future",
                title="비동기 CompletableFuture 누락 (missing_future 앵커)",
                severity=anchor["severity"],
                count=content.count("missing_future") or 1,
                evidence="Trace indicates missing_future or null CompletableFuture handling",
                target_files=anchor["files"],
                remediation_goal=anchor["goal"],
                first_seen=now_iso,
                last_seen=now_iso,
            ))

        # Check for qtx.llm.modelRequired
        if "qtx.llm.modelRequired" in content or "modelRequired" in content:
            anchor = UAW_TRACE_ANCHOR_MAP["qtx_llm_model_required"]
            found.append(AnomalyEvent(
                anchor_id="qtx_llm_model_required",
                title="모델 요구 대비 부재 신호 (qtx.llm.modelRequired 앵커)",
                severity=anchor["severity"],
                count=content.count("modelRequired") or 1,
                evidence="Trace anchor qtx.llm.modelRequired observed in recent run log",
                target_files=anchor["files"],
                remediation_goal=anchor["goal"],
                first_seen=now_iso,
                last_seen=now_iso,
            ))

        # Check for vector durability failure
        if "VectorFlushOutcome" in content and ("backoff" in content or "failure" in content):
            anchor = UAW_TRACE_ANCHOR_MAP["vector_flush_durability"]
            found.append(AnomalyEvent(
                anchor_id="vector_flush_durability",
                title="벡터 Flush 내구성 실패 (VectorFlushOutcome 미충족)",
                severity=anchor["severity"],
                count=1,
                evidence="VectorFlushOutcome indicates non-durable batch or saveState retry",
                target_files=anchor["files"],
                remediation_goal=anchor["goal"],
                first_seen=now_iso,
                last_seen=now_iso,
            ))

        return found

    def _scan_build_and_test_logs(self) -> List[AnomalyEvent]:
        found: List[AnomalyEvent] = []
        now_iso = dt.datetime.now().isoformat()
        
        # Check only the most recent subdirectories in data/agent-handoff for speed
        handoff_dir = self.root / "data" / "agent-handoff"
        if handoff_dir.is_dir():
            try:
                # Sort entries by mtime descending and check top 15 candidates
                subdirs = [p for p in handoff_dir.iterdir() if p.is_dir()]
                subdirs.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True)
                for sdir in subdirs[:15]:
                    report_path = sdir / "report.md"
                    if report_path.is_file():
                        try:
                            text = report_path.read_text(encoding="utf-8", errors="ignore")[:3000]
                            if "BUILD FAILED" in text or ("Tests run: " in text and "Failures: 0" not in text):
                                m = re.search(r"Failures:\s*([1-9]\d*)", text)
                                failures = int(m.group(1)) if m else 1
                                anchor = UAW_TRACE_ANCHOR_MAP["general_test_regression"]
                                found.append(AnomalyEvent(
                                    anchor_id="general_test_regression",
                                    title=f"최근 테스트 실패 감지 ({failures}개 실패)",
                                    severity=anchor["severity"],
                                    count=failures,
                                    evidence=f"Report {sdir.name}/report.md records test failure: {failures} fail",
                                    target_files=anchor["files"],
                                    remediation_goal=anchor["goal"],
                                    first_seen=now_iso,
                                    last_seen=now_iso,
                                ))
                                break  # Capture first found recent report
                        except Exception:
                            pass
            except Exception:
                pass
        return found


class UawBoltzmannRanker:
    """Applies UAW §2064-2068 mathematical diagnostics: Temperature Annealing and Boltzmann Softmax."""

    def __init__(self, ewma_alpha: float = 0.3, dynamic_threshold: float = 1.5):
        self.ewma_alpha = ewma_alpha
        self.dynamic_threshold = dynamic_threshold

    def rank(self, events: List[AnomalyEvent], previous_ewma: float = 0.0) -> DiagnosticReport:
        now_iso = dt.datetime.now().isoformat()
        if not events:
            return DiagnosticReport(
                timestamp=now_iso,
                total_events=0,
                temperature=1.0,
                ewma_penalty=round(previous_ewma * (1.0 - self.ewma_alpha), 3),
                dynamic_threshold=self.dynamic_threshold,
                threshold_exceeded=False,
                top_anomaly=None,
                all_anomalies=[],
                dispatch_recommended=False,
                status_summary="이상 징후 없음 (ALL CLEAR: 시스템 상태 정상)",
                previous_ewma=previous_ewma,
            )

        total_n = sum(e.count for e in events)

        # 1. Temperature Annealing: τ = max(0.15, 1.0 / ln(2.0 + total_n)) (UAW §2067)
        temperature = max(0.15, 1.0 / math.log(2.0 + float(total_n)))

        # 2. Score Delta (Δ) Calculation per Event (UAW §2066)
        # Δ = severity + 0.2 * min(5, count)
        for ev in events:
            freq_bonus = 0.2 * min(5.0, float(ev.count))
            ev.score_delta = round(ev.severity + freq_bonus, 3)

        # 3. Boltzmann Softmax Weighting: w_i = exp(Δ_i / τ) / Σ exp(Δ_j / τ) (UAW §2068)
        # Numerical stability shift by max(Δ)
        max_delta = max(ev.score_delta for ev in events)
        exp_vals = [math.exp((ev.score_delta - max_delta) / temperature) for ev in events]
        sum_exp = sum(exp_vals) or 1.0

        for ev, exp_v in zip(events, exp_vals):
            ev.boltzmann_weight = round(exp_v / sum_exp, 4)

        # Sort descending by boltzmann_weight
        events.sort(key=lambda x: (x.boltzmann_weight, x.score_delta), reverse=True)
        top_ev = events[0]

        # 4. EWMA Update (UAW §2088-2090)
        current_penalty = sum(ev.score_delta for ev in events)
        new_ewma = round(self.ewma_alpha * current_penalty + (1.0 - self.ewma_alpha) * previous_ewma, 3)
        threshold_exceeded = new_ewma >= self.dynamic_threshold

        status_summary = (
            f"이상 징후 {len(events)}건 감지됨 | Top: [{top_ev.anchor_id}] "
            f"가중치: {top_ev.boltzmann_weight * 100:.1f}%, 패널티 Δ: {top_ev.score_delta} | "
            f"EWMA: {new_ewma:.2f} (임계선: {self.dynamic_threshold})"
        )

        return DiagnosticReport(
            timestamp=now_iso,
            total_events=len(events),
            temperature=round(temperature, 4),
            ewma_penalty=new_ewma,
            dynamic_threshold=self.dynamic_threshold,
            threshold_exceeded=threshold_exceeded,
            top_anomaly=top_ev,
            all_anomalies=events,
            dispatch_recommended=threshold_exceeded,
            status_summary=status_summary,
            previous_ewma=previous_ewma,
        )


TRIGGER_CONDITIONS = ("ewma", "ewma-spike", "always")
DEFAULT_EWMA_SPIKE_THRESHOLD = 1.0


def evaluate_trigger(report: DiagnosticReport, condition: str = "ewma",
                     spike_threshold: float = DEFAULT_EWMA_SPIKE_THRESHOLD,
                     force: bool = False) -> Tuple[bool, str]:
    """Dispatch gate: decide whether the top anomaly may trigger a Devin heal run.

    - "ewma": fire when the smoothed EWMA penalty crosses the dynamic threshold.
    - "ewma-spike": fire when the top anomaly's instantaneous score delta spikes
      >= spike_threshold above the previous EWMA — catches sudden regressions
      that stay below the smoothed threshold. Pure spike check; EWMA crossing
      alone does not fire this condition.
    - "always": fire on any detected anomaly.
    force=True overrides the selected condition (still requires an anomaly).
    Returns (fire, reason).
    """
    if report.top_anomaly is None or report.total_events == 0:
        return False, "no_anomaly"
    if force:
        return True, "force_override"
    cond = str(condition or "ewma").strip().lower()
    if cond == "always":
        return True, "condition=always"
    if cond == "ewma-spike":
        spike = round(report.top_anomaly.score_delta - report.previous_ewma, 3)
        if spike >= spike_threshold:
            return True, f"ewma_spike {spike} >= {spike_threshold}"
        return False, f"ewma_spike {spike} < {spike_threshold}"
    if cond == "ewma":
        if report.threshold_exceeded:
            return True, f"ewma {report.ewma_penalty} >= {report.dynamic_threshold}"
        return False, f"ewma {report.ewma_penalty} < {report.dynamic_threshold}"
    return False, f"unknown_condition:{cond}"


def sub_run_matches_heal_lane(record: Dict[str, Any], topic_slug: str) -> bool:
    """True when a devin-sub run record belongs to this anomaly's UAW heal lane."""
    needle = f"uaw_heal_{topic_slug}".lower()
    for key in ("brief", "title", "goal", "runDir", "run_dir", "id"):
        if needle in str(record.get(key) or "").lower():
            return True
    return False


def scan_uaw_heal_sub_runs(topic_slug: str, runs_dir: Optional[Path] = None,
                           limit: int = 500) -> Dict[str, List[Dict[str, Any]]]:
    """Scan devin-sub run records for this anomaly's heal lane.

    submit-brief registrations use brief-<sha256(path)> ids, so every new
    timestamped PASTE_DEVIN_UAW_HEAL_<slug>_<ts>.txt brief creates a distinct
    run with no native dedup — this scan is the healer-side dedup. All brief-*
    records are checked (the only submit-brief lane); other run ids are bounded
    to the newest `limit` by directory name (timestamp-prefixed ids sort
    chronologically). Returns {"live": [...], "terminal": [...]} newest-first;
    live = PENDING/QUEUED/DISPATCHING/RUNNING (never duplicate those).
    """
    base = Path(runs_dir) if runs_dir else SUB_RUNS_DIR
    live: List[Dict[str, Any]] = []
    terminal: List[Dict[str, Any]] = []
    if not base.is_dir():
        return {"live": live, "terminal": terminal}

    candidates: List[Path] = []
    others: List[Path] = []
    try:
        for child in base.iterdir():
            if child.is_dir():
                (candidates if child.name.startswith("brief-") else others).append(child)
    except OSError:
        return {"live": live, "terminal": terminal}
    others.sort(key=lambda p: p.name, reverse=True)
    candidates.extend(others[: max(0, int(limit))])

    for run_dir in candidates:
        rec_file = run_dir / "sub-run.json"
        if not rec_file.is_file():
            continue
        try:
            data = json.loads(rec_file.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        if not isinstance(data, dict) or not sub_run_matches_heal_lane(data, topic_slug):
            continue
        state = str(data.get("state") or "").upper()
        if not state or state.startswith("DRY_"):
            continue
        entry = {
            "run_id": str(data.get("id") or data.get("run_id") or run_dir.name),
            "state": state,
            "reason": str(data.get("reason") or "")[:300],
            "brief": str(data.get("brief") or ""),
            "run_dir": str(data.get("runDir") or data.get("run_dir") or ""),
            "created_at": str(data.get("createdAt") or data.get("created_at") or ""),
            "updated_at": str(data.get("updatedAt") or data.get("updated_at") or ""),
        }
        (live if state in IN_FLIGHT_SUB_STATES else terminal).append(entry)

    live.sort(key=lambda e: e.get("updated_at") or e.get("created_at") or "", reverse=True)
    terminal.sort(key=lambda e: e.get("updated_at") or e.get("created_at") or "", reverse=True)
    return {"live": live, "terminal": terminal}


def is_no_retry_reason(reason: Any) -> bool:
    """True when text carries a 401/403/429/quota/auth signal that forbids retry."""
    return bool(NO_RETRY_REASON_RE.search(str(reason or "")))


def classify_dispatch_output(exit_code: int, stdout: str, stderr: str) -> str:
    """Return a no-retry reason tag on 401/403/429/quota/auth dispatch failure, else ''.

    The caller records a persistent hold instead of retrying — aligned with
    devin_orch_router HOLD_RATELIMIT_NEEDS_CONFIRM / reset_plan STOP_NO_RETRY.
    """
    text = f"{stdout or ''}\n{stderr or ''}"
    m = NO_RETRY_REASON_RE.search(text)
    if m:
        return f"dispatch_output:{m.group(0)[:60]}"
    if exit_code in (401, 403, 429):
        return f"exit_code:{exit_code}"
    return ""


def extract_sub_run_id(text: str) -> str:
    """Best-effort devin-sub run id extraction from devin_runner auto output."""
    for pat in (
        r'"subRunId"\s*:\s*"([A-Za-z0-9][A-Za-z0-9_-]{0,100})"',
        r"Sub request registered:\s*([A-Za-z0-9][A-Za-z0-9_-]{0,100})",
        r"Assigned RunDir:\s*(\S+)",
    ):
        m = re.search(pat, text or "")
        if m:
            return m.group(1).strip().strip('"')
    return ""


class DevinSelfHealingDispatcher:
    """Creates a SWE-2 brief and dispatches autonomously to Devin CLI."""

    def __init__(self, root: Path = PROJECT_ROOT):
        self.root = root

    def formulate_and_dispatch(self, anomaly: AnomalyEvent, dry_run: bool = False,
                               replaces_run_id: str = "") -> Dict[str, Any]:
        now = dt.datetime.now()
        date_str = now.strftime("%Y%m%d-%H%M")
        topic_slug = anomaly.anchor_id.replace("_", "-")
        brief_filename = f"PASTE_DEVIN_UAW_HEAL_{topic_slug}_{date_str}.txt"
        brief_path = DOWNLOADS_DIR / brief_filename

        # replaces=<old_run_id> lineage: only well-formed run ids are injected.
        replaces = ""
        if replaces_run_id:
            rid = str(replaces_run_id).strip()
            if SUB_RUN_ID_RE.fullmatch(rid):
                replaces = rid
        lineage = f"replaces={replaces}\n" if replaces else ""

        clean_files = [f.strip().replace("\\", "/") for f in anomaly.target_files if f.strip()]
        files_line = ", ".join(clean_files) if clean_files else "scripts/vibe_bat_watchdog.py"

        content = f"""{STANDARD_SKILL_PRESET}
[ANTI-STOP] 끝까지 멈추지 말고 지시된 파일을 수정하고 검증하세요.

# PASTE_DEVIN_UAW_HEAL_{topic_slug}_{date_str}
- 상태: QUEUED #1
- Project Root: C:\\AbandonWare\\demo-1\\demo-1\\src
Set-Location C:\\AbandonWare\\demo-1\\demo-1\\src
외부 API: 0회 (실호출 0)
ledger: data\\agent-handoff\\uaw-self-heal-{topic_slug}-{date_str}\\
{lineage}
## 0. 한 줄 목표
[UAW 자가 치유] {anomaly.remediation_goal} (근거: {anomaly.evidence})

수정 허용: {files_line}

## 작업 단계
D1: {anomaly.title}의 이상 원인을 정밀 분석하고 최소 단위 코드/스크립트 수정 (불필요한 프레임워크/의존성 추가 절대 금지)
D2: 포커스 테스트 및 재현 검증을 수행하여 정상 동작 확인 (RED -> GREEN 실증)
D3: data\\agent-handoff\\uaw-self-heal-{topic_slug}-{date_str}\\report.md 작성 및 C:\\Users\\nninn\\Downloads\\GROK_DOT_CHANNEL.md 에 단일 라인 보고 후 종료

## 수용 조건 (Acceptance)
- A1: 수정 대상 파일의 변경이 의도대로 적용되고 관련 테스트 또는 컴파일 통과 (exit code 0)
- A2: 수정 허용 파일 외 타 파일 무변경 및 회귀 없음
- A3: 미실행 항목은 반드시 NOT_RUN 으로 기록하고, NOT_RUN 이 있으면 완료가 아님
- A4: UAW 자가 치유 볼츠만 이상 지표(가중치 {anomaly.boltzmann_weight * 100:.1f}%)를 해소하는 실증 증적 제시

## 절대 금지
- git push, git commit, git add -A, git reset 금지 (agent_git_vibe_commit.py 외 커밋 금지)
- .env, .secrets, 토큰 및 비밀값 열람·출력·커밋 금지 (환경변수 이름만 사용)
- 외부 유료 API 실호출 금지
- 전체 테스트 스위트(:test) 실행 금지
- chat.js 파일 수정 금지 (예외 불가)
- 타 에이전트 lease 파일 수정 금지

[ANTI-STOP] 작업을 완료하고 보고서를 작성한 뒤 종료하세요.
"""
        if dry_run:
            return {
                "dry_run": True,
                "brief_path": str(brief_path),
                "brief_preview": content[:400] + "...",
                "dispatch_status": "SKIPPED_DRY_RUN",
                "replaces": replaces or None,
            }

        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        brief_path.write_text(content, encoding="utf-8")

        # Dispatch via devin_runner.py auto
        dispatch_cmd = [
            sys.executable,
            "-B",
            str(DEVIN_RUNNER),
            "auto",
            str(brief_path),
            "--no-wait",
        ]

        try:
            res = subprocess.run(
                dispatch_cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            stdout = res.stdout.strip()
            stderr = res.stderr.strip()
            exit_code = res.returncode
            success = (exit_code == 0)
        except Exception as e:
            stdout = ""
            stderr = str(e)
            exit_code = -1
            success = False

        # 401/403/429/quota/auth failures are terminal: tag STOP_NO_RETRY so the
        # engine records a persistent hold instead of retrying next cycle.
        no_retry_reason = "" if success else classify_dispatch_output(exit_code, stdout, stderr)
        dispatch_status = "STOP_NO_RETRY" if no_retry_reason else ("DISPATCHED" if success else "FAILED")
        sub_run_id = extract_sub_run_id(f"{stdout}\n{stderr}")

        # Broadcast to GROK_DOT_CHANNEL.md (UAW & demo-1 channel convention)
        self._notify_channel(anomaly, brief_path, success, status_tag=dispatch_status)

        return {
            "dry_run": False,
            "brief_path": str(brief_path),
            "exit_code": exit_code,
            "success": success,
            "dispatch_status": dispatch_status,
            "no_retry": bool(no_retry_reason),
            "no_retry_reason": no_retry_reason,
            "replaces": replaces or None,
            "run_id": sub_run_id or None,
            "stdout": stdout,
            "stderr": stderr,
            "dispatched_at": dt.datetime.now().isoformat(),
        }

    def _notify_channel(self, anomaly: AnomalyEvent, brief_path: Path, success: bool,
                        status_tag: Optional[str] = None):
        """Appends a concise one-line announcement to GROK_DOT_CHANNEL.md."""
        now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        tag = status_tag or ("DISPATCHED" if success else "FAILED")
        line = f"\n[AGY-UAW-HEAL] {now_str} | Status: {tag} | Top Anomaly: {anomaly.title} (Weight={anomaly.boltzmann_weight * 100:.1f}%) | Brief: {brief_path.name}\n"
        try:
            with open(CHANNEL_MD, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass


class UawSelfHealingEngine:
    """Full lifecycle manager: Scan -> Rank -> Decide -> Dispatch -> Record."""

    def __init__(self, root: Path = PROJECT_ROOT):
        self.root = root
        self.scanner = UawAnomalyScanner(root)
        self.ranker = UawBoltzmannRanker()
        self.dispatcher = DevinSelfHealingDispatcher(root)
        RECEIPT_DIR.mkdir(parents=True, exist_ok=True)

    def _read_history_state(self) -> Dict[str, Any]:
        if HISTORY_FILE.is_file():
            try:
                data = json.loads(HISTORY_FILE.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def load_previous_ewma(self) -> float:
        try:
            return float(self._read_history_state().get("latest_ewma", 0.0))
        except (TypeError, ValueError):
            return 0.0

    def load_no_retry_holds(self) -> Dict[str, Dict[str, Any]]:
        holds = self._read_history_state().get("no_retry_holds")
        return holds if isinstance(holds, dict) else {}

    def active_no_retry_hold(self, anchor_id: str) -> Optional[Dict[str, Any]]:
        hold = self.load_no_retry_holds().get(anchor_id)
        return hold if isinstance(hold, dict) else None

    def record_no_retry_hold(self, anchor_id: str, reason: str, run_id: str = "") -> None:
        """Persist a 401/403/429/quota/auth no-retry hold for an anchor.

        Holds are never auto-cleared: retrying auth/quota failures is forbidden
        (devin_orch_router HOLD_RATELIMIT_NEEDS_CONFIRM / reset_plan
        STOP_NO_RETRY). Clear manually by removing the anchor entry from
        no_retry_holds in data/agent-handoff/uaw-self-healing/healing_history.json.
        """
        try:
            state = self._read_history_state()
            holds = state.get("no_retry_holds")
            if not isinstance(holds, dict):
                holds = {}
            holds[anchor_id] = {
                "reason": str(reason)[:200],
                "run_id": str(run_id)[:120],
                "at": dt.datetime.now().isoformat(),
            }
            state["no_retry_holds"] = holds
            HISTORY_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def save_history(self, report: DiagnosticReport, dispatch_res: Optional[Dict[str, Any]] = None):
        history_entry = {
            "timestamp": report.timestamp,
            "ewma_penalty": report.ewma_penalty,
            "total_events": report.total_events,
            "top_anomaly": asdict(report.top_anomaly) if report.top_anomaly else None,
            "dispatch": dispatch_res,
        }
        try:
            # Save latest state, preserving sibling keys (e.g. no_retry_holds).
            state = self._read_history_state()
            state.update({
                "latest_ewma": report.ewma_penalty,
                "last_run": report.timestamp,
                "last_top_anomaly": asdict(report.top_anomaly) if report.top_anomaly else None,
            })
            HISTORY_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

            # Append to receipt markdown
            receipt_md = RECEIPT_DIR / f"receipt-{dt.datetime.now().strftime('%Y%m%d')}.md"
            with open(receipt_md, "a", encoding="utf-8") as f:
                f.write(f"\n### [{report.timestamp}] UAW Self-Healing Run\n")
                f.write(f"- Summary: {report.status_summary}\n")
                if report.top_anomaly:
                    f.write(f"- Top Anomaly: **{report.top_anomaly.title}** (Weight: {report.top_anomaly.boltzmann_weight*100:.1f}%, Δ: {report.top_anomaly.score_delta})\n")
                    f.write(f"- Evidence: `{report.top_anomaly.evidence}`\n")
                if dispatch_res:
                    d_status = dispatch_res.get("dispatch_status") or (
                        "DISPATCHED" if dispatch_res.get("success") else "FAILED")
                    f.write(f"- Dispatch: `{dispatch_res.get('brief_path')}` (Status: {d_status}, Success: {dispatch_res.get('success')})\n")
                    if dispatch_res.get("replaces"):
                        f.write(f"- Lineage: `replaces={dispatch_res.get('replaces')}`\n")
                    if dispatch_res.get("in_flight_run_id"):
                        f.write(f"- In-Flight Run: `{dispatch_res.get('in_flight_run_id')}` ({dispatch_res.get('in_flight_state')})\n")
                    if dispatch_res.get("blocked_by_run_id"):
                        f.write(f"- Blocked By: `{dispatch_res.get('blocked_by_run_id')}` ({dispatch_res.get('blocked_reason')})\n")
                f.write("\n---\n")
        except Exception:
            pass

    def _dispatch_with_guards(self, anomaly: AnomalyEvent, dry_run: bool = False) -> Dict[str, Any]:
        """Apply Devin queue safety guards before dispatching a heal brief.

        Order: persistent 401/403/429 no-retry hold -> live PENDING/QUEUED/
        DISPATCHING/RUNNING dedup -> terminal prior-run no-retry -> dispatch with
        replaces=<old_run_id> lineage -> post-dispatch no-retry classification.
        Guards are unconditional: --force overrides the EWMA threshold only.
        """
        topic_slug = anomaly.anchor_id.replace("_", "-")

        hold = self.active_no_retry_hold(anomaly.anchor_id)
        if hold:
            return {
                "dry_run": dry_run,
                "dispatch_status": "SKIPPED_NO_RETRY_HOLD",
                "success": False,
                "no_retry": True,
                "hold_reason": hold.get("reason"),
                "hold_run_id": hold.get("run_id"),
                "brief_path": None,
            }

        lane = scan_uaw_heal_sub_runs(topic_slug)
        if lane["live"]:
            top = lane["live"][0]
            return {
                "dry_run": dry_run,
                "dispatch_status": "SKIPPED_IN_FLIGHT",
                "success": False,
                "in_flight": True,
                "in_flight_run_id": top["run_id"],
                "in_flight_state": top["state"],
                "in_flight_reason": top["reason"],
                "brief_path": None,
            }

        replaces = ""
        if lane["terminal"]:
            newest = lane["terminal"][0]
            if is_no_retry_reason(newest["reason"]):
                self.record_no_retry_hold(anomaly.anchor_id, newest["reason"], newest["run_id"])
                return {
                    "dry_run": dry_run,
                    "dispatch_status": "STOP_NO_RETRY",
                    "success": False,
                    "no_retry": True,
                    "blocked_by_run_id": newest["run_id"],
                    "blocked_reason": newest["reason"],
                    "brief_path": None,
                }
            if SUB_RUN_ID_RE.fullmatch(newest["run_id"]):
                replaces = newest["run_id"]

        res = self.dispatcher.formulate_and_dispatch(
            anomaly, dry_run=dry_run, replaces_run_id=replaces)
        if not dry_run and isinstance(res, dict) and res.get("no_retry"):
            self.record_no_retry_hold(
                anomaly.anchor_id,
                res.get("no_retry_reason") or "dispatch_no_retry",
                res.get("run_id") or "",
            )
        return res

    def run_cycle(self, auto_heal: bool = False, force: bool = False, dry_run: bool = False,
                  trigger_condition: str = "ewma",
                  ewma_spike_threshold: float = DEFAULT_EWMA_SPIKE_THRESHOLD) -> Tuple[DiagnosticReport, Optional[Dict[str, Any]]]:
        prev_ewma = self.load_previous_ewma()
        events = self.scanner.scan_all()
        report = self.ranker.rank(events, previous_ewma=prev_ewma)

        dispatch_res = None
        fire, trigger_reason = evaluate_trigger(
            report, condition=trigger_condition,
            spike_threshold=ewma_spike_threshold, force=force)
        should_dispatch = fire and (report.top_anomaly is not None)

        if auto_heal and should_dispatch:
            dispatch_res = self._dispatch_with_guards(report.top_anomaly, dry_run=dry_run)
            if isinstance(dispatch_res, dict):
                dispatch_res.setdefault("trigger_condition", trigger_condition)
                dispatch_res.setdefault("trigger_reason", trigger_reason)

        self.save_history(report, dispatch_res)
        return report, dispatch_res


def render_markdown_dashboard(report: DiagnosticReport, dispatch_res: Optional[Dict[str, Any]] = None) -> str:
    """Creates a user-friendly Markdown presentation of the diagnosis and action."""
    lines = []
    lines.append("# 🛡️ Antigravity UAW Self-Healing Engine Dashboard")
    lines.append(f"- **Scan Timestamp**: `{report.timestamp}`")
    lines.append(f"- **Diagnostic Status**: {report.status_summary}")
    lines.append(f"- **System Temperature (τ)**: `{report.temperature:.4f}` | **EWMA Penalty**: `{report.ewma_penalty:.2f}` (Threshold: `{report.dynamic_threshold}`)")
    lines.append("")

    if report.top_anomaly:
        lines.append("## 🎯 THE ONE Anomaly (최우선 치유 대상)")
        lines.append(f"- **Anchor ID**: `{report.top_anomaly.anchor_id}`")
        lines.append(f"- **제목**: **{report.top_anomaly.title}**")
        lines.append(f"- **볼츠만 가중치 (기여도)**: **`{report.top_anomaly.boltzmann_weight * 100:.1f}%`** (Score Δ: `{report.top_anomaly.score_delta}`)")
        lines.append(f"- **발생 근거**: `{report.top_anomaly.evidence}`")
        lines.append(f"- **처방 목표**: {report.top_anomaly.remediation_goal}")
        lines.append(f"- **수정 대상 파일**: `{', '.join(report.top_anomaly.target_files)}`")
        lines.append("")

    if report.all_anomalies:
        lines.append("## 📊 볼츠만 가중치 랭킹 (Boltzmann Anomaly Spectrum)")
        lines.append("| 순위 | Anchor ID | 이상 징후 제목 | 점수(Δ) | 볼츠만 기여도 | 건수 |")
        lines.append("|:---:|:---|:---|:---:|:---:|:---:|")
        for i, ev in enumerate(report.all_anomalies, 1):
            lines.append(f"| {i} | `{ev.anchor_id}` | {ev.title} | `{ev.score_delta}` | `{ev.boltzmann_weight * 100:.1f}%` | {ev.count} |")
        lines.append("")

    if dispatch_res:
        lines.append("## 🚀 Devin Auto-Dispatch 결과")
        lines.append(f"- **Brief Path**: `{dispatch_res.get('brief_path')}`")
        d_status = dispatch_res.get("dispatch_status") or (
            "SUCCESS (Running)" if dispatch_res.get("success") else "DRY_RUN / FAILED")
        lines.append(f"- **Status**: `{d_status}`")
        if dispatch_res.get("replaces"):
            lines.append(f"- **Lineage**: `replaces={dispatch_res.get('replaces')}`")
        if dispatch_res.get("in_flight_run_id"):
            lines.append(f"- **In-Flight Run**: `{dispatch_res.get('in_flight_run_id')}` ({dispatch_res.get('in_flight_state')})")
        if dispatch_res.get("blocked_by_run_id"):
            lines.append(f"- **Blocked By**: `{dispatch_res.get('blocked_by_run_id')}` ({dispatch_res.get('blocked_reason')})")
        if dispatch_res.get("stdout"):
            lines.append(f"- **CLI Response**: `{dispatch_res.get('stdout')[:150]}`")
        lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Antigravity UAW Autonomous Anomaly Detection & Devin Self-Healing Engine")
    parser.add_argument("--scan", action="store_true", help="Perform scan and output diagnosis without modifying state")
    parser.add_argument("--heal", action="store_true", help="Perform scan and auto-dispatch to Devin if anomaly threshold is met")
    parser.add_argument("--force", action="store_true", help="Force Devin dispatch even if EWMA threshold is not exceeded")
    parser.add_argument("--dry-run", action="store_true", help="Generate brief and simulate dispatch without running devin CLI")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON format")
    parser.add_argument("--status", action="store_true", help="Show recent self-healing status and history")
    parser.add_argument("--daemon", action="store_true", help="Run continuously in background daemon loop")
    parser.add_argument("--interval", type=int, default=300, help="Daemon cycle interval in seconds (default: 300)")
    parser.add_argument("--trigger-condition", choices=list(TRIGGER_CONDITIONS), default="ewma",
                        help="Dispatch gate condition (default: ewma)")
    parser.add_argument("--ewma-spike-threshold", type=float, default=DEFAULT_EWMA_SPIKE_THRESHOLD,
                        help="Score-delta spike threshold for --trigger-condition ewma-spike (default: 1.0)")

    args = parser.parse_args()
    engine = UawSelfHealingEngine()

    if args.status:
        if HISTORY_FILE.is_file():
            print(HISTORY_FILE.read_text(encoding="utf-8"))
        else:
            print(json.dumps({"status": "NO_PREVIOUS_HISTORY"}, indent=2))
        return

    if args.daemon:
        print(f"[AGY-UAW-DAEMON] Starting autonomous self-healing loop (interval: {args.interval}s)...")
        while True:
            try:
                report, dispatch_res = engine.run_cycle(
                    auto_heal=True, force=args.force, dry_run=args.dry_run,
                    trigger_condition=args.trigger_condition,
                    ewma_spike_threshold=args.ewma_spike_threshold)
                print(f"[{dt.datetime.now().strftime('%H:%M:%S')}] {report.status_summary}")
                if dispatch_res and dispatch_res.get("success"):
                    print(f"  └─> Dispatched Devin brief: {dispatch_res.get('brief_path')}")
                elif dispatch_res and dispatch_res.get("dispatch_status"):
                    detail = (dispatch_res.get("in_flight_run_id")
                              or dispatch_res.get("blocked_by_run_id")
                              or dispatch_res.get("hold_run_id") or "")
                    print(f"  └─> {dispatch_res.get('dispatch_status')}: {detail}")
            except Exception as e:
                print(f"[ERROR] Daemon cycle failed: {e}")
            time.sleep(args.interval)

    # Single cycle execution
    auto_heal = args.heal or (not args.scan and not args.json)
    # Default to scan if neither is specified
    if not args.heal:
        auto_heal = False

    report, dispatch_res = engine.run_cycle(
        auto_heal=auto_heal, force=args.force, dry_run=args.dry_run,
        trigger_condition=args.trigger_condition,
        ewma_spike_threshold=args.ewma_spike_threshold)

    if args.json:
        out = {
            "schemaVersion": SCHEMA,
            "report": asdict(report),
            "dispatch": dispatch_res,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(render_markdown_dashboard(report, dispatch_res))


if __name__ == "__main__":
    main()
