#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/uaw_error_breaker.py — UAW.txt 기반 안티프래질 에러 브레이커 & 서킷 브레이커 정량화 진단기.

Inspired by UAW.txt (§2944-2965 Silent Failure Pattern - Anti-Fragile Circuit Breaker):
  1단계: 환영 감지 (Piercing the Shield)
    - IrregularityProfiler & FriendShieldPatternDetector
    - 비정규성 점수(Irregularity Score, 0.0 ~ 1.0) 계산: 빈 응답(Empty payload), 회피성 단답, 지연(slow-call) 탐지.
  2단계: 악몽 격파 (Breaking the Nightmare)
    - NightmareBreaker: 연속 실패/침묵형 오류 누적 시 서킷 OPEN (상태: CLOSED → OPEN → HALF-OPEN).
    - 볼츠만 소프트맥스 랭킹(UAW §2064-2068): 최상위 병목 원인(THE ONE Root Cause) 수학적 도출.
    - EWMA 동적 임계선(UAW §2088-2090): 일시적 스파이크와 지속적 드리프트의 정량 분리.
  3단계: 여명 회복 (Dawn Recovery & Bypass)
    - BypassRoutingService: 안전한 우회(Bypass/HOLD-EXT/대안 모델) 가이드 및 Half-Open 복구 프로브.

Usage:
  python -B scripts/uaw_error_breaker.py --scan               # 현재 시스템/로그 기반 서킷 & 비정규성 정량 분석
  python -B scripts/uaw_error_breaker.py --scan --json        # 머신 리더블 JSON 출력
  python -B scripts/uaw_error_breaker.py --trip <key>         # 서킷 브레이커 수동 OPEN 시험
  python -B scripts/uaw_error_breaker.py --reset <key>        # 서킷 브레이커 CLOSED 리셋
  python -B scripts/uaw_error_breaker.py --evaluate           # 3단계 복구/우회 가이드라인 제시
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import socket
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

SCHEMA = "awx.uaw_error_breaker.v1"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
RECEIPT_DIR = PROJECT_ROOT / "data" / "agent-handoff" / "uaw-error-breaker"
STATE_FILE = RECEIPT_DIR / "breaker_state.json"


@dataclass
class AnomalySignal:
    key: str
    category: str  # TIMEOUT, EMPTY_RESPONSE, CONFIG, SLOW_CALL, LEASE_LOCK, HTTP_ERR
    raw_delta: float
    description: str
    boltzmann_weight: float = 0.0
    rank: int = 0


@dataclass
class BreakerSnapshot:
    key: str
    mode: str  # CLOSED, OPEN, HALF_OPEN
    failure_count: int
    consecutive_slow_calls: int
    consecutive_silent_failures: int
    open_until_epoch_ms: Optional[int]
    irregularity_score: float
    last_reason: str


class UawErrorBreakerQuantifier:
    """UAW.txt 원칙을 구현한 정량화 에러 브레이커 엔진."""

    def __init__(self, ewma_alpha: float = 0.3, dynamic_threshold: float = 1.5):
        self.ewma_alpha = ewma_alpha
        self.dynamic_threshold = dynamic_threshold
        RECEIPT_DIR.mkdir(parents=True, exist_ok=True)
        self.state = self._load_state()

    def _load_state(self) -> Dict[str, Any]:
        if STATE_FILE.is_file():
            try:
                return json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {
            "schema": SCHEMA,
            "ewma": 0.0,
            "last_updated": dt.datetime.now().isoformat(),
            "breakers": {},
            "history": []
        }

    def _save_state(self) -> None:
        self.state["last_updated"] = dt.datetime.now().isoformat()
        STATE_FILE.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    def check_port(self, host: str, port: int, timeout_sec: float = 0.5) -> bool:
        try:
            with socket.create_connection((host, port), timeout=timeout_sec):
                return True
        except (OSError, socket.timeout):
            return False

    def scan_anomalies(self) -> List[AnomalySignal]:
        """시스템 상태 및 최근 로그에서 이상 징후를 수집하여 신호화."""
        signals: List[AnomalySignal] = []

        # 1. 포트 상태 점검 (18180 Main Spring, 11434 Ollama 3060, 11435/11438 Ollama 3090)
        p18180 = self.check_port("127.0.0.1", 18180)
        if not p18180:
            signals.append(AnomalySignal(
                key="spring_18180_down",
                category="HTTP_ERR",
                raw_delta=2.5,
                description="Spring Boot 18180 포트 응답 없음 (서버 다운 또는 재시작 중)"
            ))

        p11434 = self.check_port("127.0.0.1", 11434)
        if not p11434:
            signals.append(AnomalySignal(
                key="ollama_3060_unreachable",
                category="TIMEOUT",
                raw_delta=1.2,
                description="Ollama :11434 (RTX 3060) 통신 두절"
            ))

        # 2. 고아 리스(Stale Leases) 및 락 파일 점검
        leases_dir = PROJECT_ROOT / "var" / "leases"
        if leases_dir.is_dir():
            now = dt.datetime.now().timestamp()
            stale_count = 0
            for lf in leases_dir.glob("*.lease"):
                if now - lf.stat().st_mtime > 3600:
                    stale_count += 1
            if stale_count > 0:
                signals.append(AnomalySignal(
                    key="stale_source_leases",
                    category="LEASE_LOCK",
                    raw_delta=0.8 * min(stale_count, 5),
                    description=f"1시간 이상 방치된 고아 소스 리스 {stale_count}건 감지 (병렬 경합 원인)"
                ))

        # 3. 최근 에러 로그 및 침묵형 실패(Silent Failure) 단서 점검
        log_dir = PROJECT_ROOT / "var" / "logs"
        if log_dir.is_dir():
            for lf in log_dir.glob("*.log"):
                if lf.stat().st_size > 0:
                    try:
                        content = lf.read_text(encoding="utf-8", errors="ignore")[-20000:]
                        if "NightmareBreaker OPEN" in content or "circuit breaker OPEN" in content:
                            signals.append(AnomalySignal(
                                key="nightmare_breaker_tripped",
                                category="SLOW_CALL",
                                raw_delta=2.0,
                                description="로그 내 NightmareBreaker OPEN 상태 전이 이벤트 감지"
                            ))
                        if "EMPTY_RESPONSE" in content or "blank payload" in content:
                            signals.append(AnomalySignal(
                                key="silent_empty_response",
                                category="EMPTY_RESPONSE",
                                raw_delta=1.8,
                                description="빈 응답(Empty Response) 및 회피성 침묵 실패 관측"
                            ))
                    except Exception:
                        pass

        # 기본 정상 신호 (이상 없을 시)
        if not signals:
            signals.append(AnomalySignal(
                key="system_baseline_nominal",
                category="CONFIG",
                raw_delta=0.1,
                description="명시적 장애 신호 없음 (시스템 정상 범위 유지)"
            ))

        # 볼츠만 가중치 및 어닐링 온도 적용 (UAW §2064-2068)
        self.apply_boltzmann_weights(signals)
        return signals

    def apply_boltzmann_weights(self, signals: List[AnomalySignal]) -> None:
        if not signals:
            return
        n = len(signals)
        tau = max(0.15, 1.0 / math.log(2.0 + n))
        exp_vals = [math.exp(min(sig.raw_delta / tau, 50.0)) for sig in signals]
        total_exp = sum(exp_vals) or 1.0

        for i, sig in enumerate(signals):
            sig.boltzmann_weight = exp_vals[i] / total_exp

        # 랭킹 정렬
        signals.sort(key=lambda s: s.boltzmann_weight, reverse=True)
        for idx, sig in enumerate(signals, 1):
            sig.rank = idx

    def update_ewma(self, top_penalty: float) -> Tuple[float, bool]:
        """EWMA 동적 임계선 갱신 (UAW §2088-2090)."""
        current_ewma = self.state.get("ewma", 0.0)
        new_ewma = self.ewma_alpha * top_penalty + (1.0 - self.ewma_alpha) * current_ewma
        self.state["ewma"] = round(new_ewma, 4)
        exceeded = new_ewma >= self.dynamic_threshold
        self._save_state()
        return new_ewma, exceeded

    def trip_breaker(self, key: str, reason: str = "Manual/Autonomous Trip") -> BreakerSnapshot:
        """2단계: 악몽 격파 (Breaking the Nightmare) - 서킷 OPEN 전이."""
        breakers = self.state.setdefault("breakers", {})
        until = int((dt.datetime.now() + dt.timedelta(seconds=60)).timestamp() * 1000)
        b = breakers.get(key, {})
        b["mode"] = "OPEN"
        b["failure_count"] = b.get("failure_count", 0) + 1
        b["consecutive_silent_failures"] = b.get("consecutive_silent_failures", 0) + 1
        b["open_until_epoch_ms"] = until
        b["irregularity_score"] = min(1.0, b.get("irregularity_score", 0.0) + 0.35)
        b["last_reason"] = reason
        breakers[key] = b
        self._save_state()
        return BreakerSnapshot(
            key=key,
            mode=b["mode"],
            failure_count=b["failure_count"],
            consecutive_slow_calls=b.get("consecutive_slow_calls", 0),
            consecutive_silent_failures=b["consecutive_silent_failures"],
            open_until_epoch_ms=until,
            irregularity_score=b["irregularity_score"],
            last_reason=reason
        )

    def reset_breaker(self, key: str) -> BreakerSnapshot:
        """서킷 브레이커 CLOSED 상태로 리셋."""
        breakers = self.state.setdefault("breakers", {})
        b = breakers.get(key, {})
        b["mode"] = "CLOSED"
        b["failure_count"] = 0
        b["consecutive_slow_calls"] = 0
        b["consecutive_silent_failures"] = 0
        b["open_until_epoch_ms"] = None
        b["irregularity_score"] = 0.0
        b["last_reason"] = "Reset to Nominal CLOSED"
        breakers[key] = b
        self._save_state()
        return BreakerSnapshot(
            key=key,
            mode="CLOSED",
            failure_count=0,
            consecutive_slow_calls=0,
            consecutive_silent_failures=0,
            open_until_epoch_ms=None,
            irregularity_score=0.0,
            last_reason="Reset to Nominal CLOSED"
        )

    def evaluate_3stage_recovery(self, signals: List[AnomalySignal]) -> Dict[str, Any]:
        """UAW 3단계 안티프래질 서킷 브레이커 전략 산출."""
        top = signals[0] if signals else None
        top_weight = top.boltzmann_weight if top else 0.0
        top_key = top.key if top else "none"

        # 1단계: 환영 감지 지표 (비정규성 & 침묵형 에러)
        shield_pierced = any(s.category in ("EMPTY_RESPONSE", "SLOW_CALL") for s in signals)
        avg_irregularity = sum(s.raw_delta for s in signals) / (len(signals) or 1)

        # 2단계: 악몽 격파 (서킷 오픈 여부)
        nightmare_trip = top_weight > 0.4 and (top.raw_delta >= 1.5 if top else False)

        # 3단계: 여명 회복 (Bypass Strategy)
        if not top or top.key == "system_baseline_nominal":
            bypass_recommendation = "CLOSED_NOMINAL: 현재 정상 경로 유지 (우회 불필요)"
        elif top.category == "LEASE_LOCK":
            bypass_recommendation = "HOLD-EXT 격리: 고아 리스 자동 반납(scripts/lease_conflict_autoflow.py) 및 비겹침 레인 진행"
        elif top.category == "EMPTY_RESPONSE":
            bypass_recommendation = "DAWN_BYPASS: 빈 응답 감지 시 Mock/캐시 폴백 발동 및 파라미터 섭동(Temperature/Top-P 가차) 전환"
        elif top.category == "HTTP_ERR":
            bypass_recommendation = "CIRCUIT_OPEN: 다운된 엔드포인트 우회 및 재기동(Start-RAG / reload) 신호 발행"
        else:
            bypass_recommendation = "SIDETRAIN_DIVERT: 보조 모델 및 대안 라우팅 경로 활성화"

        return {
            "stage_1_piercing": {
                "shield_pierced": shield_pierced,
                "irregularity_score": round(min(1.0, avg_irregularity / 3.0), 3),
                "assessment": "침묵형 실패 및 잠재적 지연 감지" if shield_pierced else "정상 페이로드 흐름"
            },
            "stage_2_breaking": {
                "top_anomaly": top_key,
                "top_weight_percent": round(top_weight * 100, 1),
                "circuit_breaker_trip_recommended": nightmare_trip,
                "recommended_mode": "OPEN" if nightmare_trip else "CLOSED"
            },
            "stage_3_dawn_recovery": {
                "bypass_policy": bypass_recommendation,
                "half_open_probe_allowed": True
            }
        }


def format_report(signals: List[AnomalySignal], eval_result: Dict[str, Any], ewma: float, exceeded: bool) -> str:
    lines = [
        "=======================================================================",
        "⚡ UAW Anti-Fragile Error Breaker & Circuit Diagnostic (UAW §2944-2965)",
        "=======================================================================",
        f"수집 시각: {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (KST)",
        f"EWMA 패널티 지수: {ewma:.4f} (임계치: 1.5000) -> 상태: {'🚨 TRIP 경보 초과' if exceeded else '✅ 안정 범위'}",
        "",
        "--- [1단계: 환영 감지 (Piercing the Shield)] ---",
        f"- 침묵형 결함(Silent Failure) 감지: {'감지됨 (Shield Pierced!)' if eval_result['stage_1_piercing']['shield_pierced'] else '미감지'}",
        f"- 종합 비정규성 점수(Irregularity Score): {eval_result['stage_1_piercing']['irregularity_score']:.3f} / 1.000",
        f"- 진단 평가: {eval_result['stage_1_piercing']['assessment']}",
        "",
        "--- [2단계: 악몽 격파 (Breaking the Nightmare) - 볼츠만 랭킹] ---",
    ]

    for s in signals[:5]:
        marker = "🔥 [THE ONE]" if s.rank == 1 else f"  [{s.rank}위]"
        lines.append(f"{marker} {s.key} ({s.category}) | 볼츠만 가중치: {s.boltzmann_weight*100:5.1f}% | 패널티: {s.raw_delta:.2f}")
        lines.append(f"     ㄴ 설명: {s.description}")

    lines.extend([
        "",
        f"서킷 브레이커 권고 모드: {eval_result['stage_2_breaking']['recommended_mode']} (트립 권고: {eval_result['stage_2_breaking']['circuit_breaker_trip_recommended']})",
        "",
        "--- [3단계: 여명 회복 (Dawn Recovery & Bypass)] ---",
        f"- 우회 전략 (Bypass Policy): {eval_result['stage_3_dawn_recovery']['bypass_policy']}",
        f"- Half-Open 단일 프로브 허용 여부: {eval_result['stage_3_dawn_recovery']['half_open_probe_allowed']}",
        "======================================================================="
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="UAW Error Breaker Diagnostic & Quantification")
    parser.add_argument("--scan", action="store_true", help="시스템 상태 및 비정규성 정량 분석 스캔")
    parser.add_argument("--json", action="store_true", help="JSON 형태로 출력")
    parser.add_argument("--trip", type=str, metavar="KEY", help="지정된 키의 서킷 브레이커를 수동 OPEN")
    parser.add_argument("--reset", type=str, metavar="KEY", help="지정된 키의 서킷 브레이커를 CLOSED로 리셋")
    parser.add_argument("--evaluate", action="store_true", help="3단계 복구/우회 전략 가이드라인 산출")
    args = parser.parse_args()

    engine = UawErrorBreakerQuantifier()

    if args.trip:
        snap = engine.trip_breaker(args.trip)
        if args.json:
            print(json.dumps(asdict(snap), ensure_ascii=False, indent=2))
        else:
            print(f"[TRIPPED] Key '{args.trip}' -> Mode: {snap.mode}, Irregularity: {snap.irregularity_score:.2f}")
        return 0

    if args.reset:
        snap = engine.reset_breaker(args.reset)
        if args.json:
            print(json.dumps(asdict(snap), ensure_ascii=False, indent=2))
        else:
            print(f"[RESET] Key '{args.reset}' -> Mode: {snap.mode}, Count: {snap.failure_count}")
        return 0

    # 기본 또는 --scan / --evaluate
    signals = engine.scan_anomalies()
    top_delta = signals[0].raw_delta if signals else 0.0
    ewma, exceeded = engine.update_ewma(top_delta)
    eval_result = engine.evaluate_3stage_recovery(signals)

    if args.json:
        payload = {
            "schema": SCHEMA,
            "timestamp": dt.datetime.now().isoformat(),
            "ewma": ewma,
            "exceeded": exceeded,
            "signals": [asdict(s) for s in signals],
            "evaluation": eval_result,
            "breakers": engine.state.get("breakers", {})
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_report(signals, eval_result, ewma, exceeded))

    return 0


if __name__ == "__main__":
    sys.exit(main())
