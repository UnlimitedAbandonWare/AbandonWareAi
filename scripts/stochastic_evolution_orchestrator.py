#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/stochastic_evolution_orchestrator.py — Jev 확률적 진화 및 22-군집 오케스트레이터.

[핵심 설계 철학: Non-Myopic Stochastic Emergence (명령 매몰 탈피 & 창발적 진화)]
  1. 목표 맹종 탈피 (Anti-Tunnel Vision):
     - 사용자가 지시한 고정된 명령/목표 텍스트에만 국소적으로 매몰(Local Minima)되지 않고,
       시스템 전체의 조화, 복원력, 확장성 관점에서 더 효율적인 진화 방향으로 궤도를 확률적 자율 선회.
  2. LLM 무작위성 기반 창발적 블록 조립 (Emergent Block Assembly):
     - LLM의 확률적 본질(9X% 성공 한계, Temperature, Stochastic Exploration)을 품질-다양성(Quality-Diversity,
       MAP-Elites)과 결합. 16종의 모듈형 아키텍처 블록을 무작위적/확률적으로 끼워 맞춰
       "어? 갑자기 성능이 도약하네?" 하는 창발적 성능 이득을 획득.
  3. Jev API 초고속 확률적 적합도 평가 (Jev Fast Probabilistic Fitness Engine):
     - Jev 평가 규약(Softmax, Temperature Annealing, Boltzmann Distribution)을 통해
       수십 밀리초 단위로 후보군을 채점. "단순 목표 맹종도"가 아닌 "우선순위 가치 + 시스템 조화도 + 혁신성"의
       확률 분포에 따라 최적의 진화 방향을 선택.
  4. 22-Node 하이브리드 군집 배분 (15 Devin + 7 Codex SOL 6.2 Ultra):
     - Devin 15 슬롯 (D01~D15): 대규모 변이 탐색, API-first 및 서버 운용, 하네스 실험 스윕.
     - Codex SOL 6.2 Ultra 7 슬롯 (S01~S07): gpt-6.2-sol ultra 전담, 심층 아키텍처 검증,
       결함 차단, 엘리트 아카이브(MAP-Elites) 승인 및 최종 조화도 판정.
  5. 안전 제일 시뮬레이션 / 도구 모드:
     - 실서버 파괴나 무분별한 유료 API 폭주 없이, 전체 과정을 안전하게 드라이런/시뮬레이션하고
       필요 시 완벽한 브리프 세트와 슬롯 맵을 산출.

사용법:
  # 1. 사용자 명령을 바탕으로 확률적 진화 시뮬레이션 및 블록 조립 (드라이런 기본)
  python -B scripts/stochastic_evolution_orchestrator.py evolve "채팅창 응답 지연을 줄이고 안정화해줘"

  # 2. 고온도(탐색 극대화) 기어로 더 과감한 창발적 블록 조합 탐색
  python -B scripts/stochastic_evolution_orchestrator.py evolve "RAG 검색 실패 방어" --temperature 1.4 --novelty-weight 0.6

  # 3. 22개 슬롯(Devin 15 + SOL 7) 브리프 및 지시서 파일 일괄 생성 (Downloads 배달 준비)
  python -B scripts/stochastic_evolution_orchestrator.py generate-briefs "18180 OAuth 헬스 엔드포인트 응답성 최적화"

  # 4. 현재 군집 슬롯 상태 및 진화 아카이브 조회
  python -B scripts/stochastic_evolution_orchestrator.py status

  # 5. JSON 형식 결과 출력
  python -B scripts/stochastic_evolution_orchestrator.py evolve "Nova Focus 음성 지연 개선" --json
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import stat
import sys
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data" / "agent-handoff" / "stochastic-evolution"
ARCHIVE_FILE = DATA_DIR / "evolution_archive.jsonl"
SLOTS_STATE_FILE = DATA_DIR / "swarm_slots_state.json"
HEURISTIC_EVIDENCE = {"kind": "heuristic-only", "observedGain": None}
DOWNLOADS_DIR = Path(r"C:\Users\nninn\Downloads")

G2_PATTERN_PRIORITIES = (
    "owner-scope", "grounded-answer", "provider-fail-soft", "korean-display", "bounded-latency", "safe-retry",
)
G2_DEADLINE_KST = dt.datetime(2026, 11, 30, 23, 59, 59, tzinfo=dt.timezone(dt.timedelta(hours=9)))
_G2_STOP_AT = G2_DEADLINE_KST + dt.timedelta(seconds=1)
_G2_COMPARISON_SCHEMA = "awx.g2-holdout-comparison.v1"
_G2_ARCHIVE_SCHEMA = "awx.g2-validated-promotions.v1"
_G2_CONTEXT_FIELDS = (
    "patternId", "corpusSha256", "evaluatorSha256", "settingsSha256", "model", "dimension", "evidenceKind", "cohort",
)
_G2_EVIDENCE_KINDS = ("synthetic", "isolated-harness", "live-g2")
_G2_DIGEST_FIELDS = ("candidateSha256", "evidenceSha256", "corpusSha256", "evaluatorSha256", "settingsSha256")
_G2_DIGEST = re.compile(r"[0-9a-f]{64}")
_G2_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,127}")
_G2_MAX_INPUT_BYTES = 2 * 1024 * 1024
_G2_MAX_ARCHIVE_BYTES = 32 * 1024 * 1024


def rank_g2_patterns(pattern_ids: Iterable[str] | None = None) -> List[str]:
    """Prioritize known G2 patterns independently of result arrival or random state."""
    selected = set(G2_PATTERN_PRIORITIES if pattern_ids is None else pattern_ids)
    if selected.difference(G2_PATTERN_PRIORITIES):
        raise ValueError("unknown-pattern")
    return [pattern for pattern in G2_PATTERN_PRIORITIES if pattern in selected]


def g2_next_delay(now: dt.datetime, previous_seconds: float, *, progress: bool,
                  min_seconds: float = 30, max_seconds: float = 900) -> float:
    """Adapt an existing scheduler interval and return zero after the KST cutoff."""
    if now.utcoffset() is None:
        raise ValueError("timezone-required")
    if not all(math.isfinite(value) for value in (previous_seconds, min_seconds, max_seconds)):
        raise ValueError("invalid-interval")
    if not 0 < min_seconds <= max_seconds or previous_seconds < 0:
        raise ValueError("invalid-interval")
    remaining = (_G2_STOP_AT - now).total_seconds()
    interval = previous_seconds * (0.5 if progress else 2.0)
    return max(0, min(remaining, max_seconds, max(min_seconds, interval)))


def _g2_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _g2_matches(pattern: re.Pattern, value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _g2_cases(profile: dict) -> dict:
    if not isinstance(profile, dict) or not all(_g2_matches(_G2_DIGEST, profile.get(key)) for key in _G2_DIGEST_FIELDS):
        raise ValueError("invalid-profile-digest")
    # A named quality dimension or an explicit positive embedding dimension.
    dimension = profile.get("dimension")
    valid_dimension = _g2_matches(_G2_LABEL, dimension) or (type(dimension) is int and dimension > 0)
    if (profile.get("cohort") != "holdout" or profile.get("patternId") not in G2_PATTERN_PRIORITIES
            or profile.get("evidenceKind") not in _G2_EVIDENCE_KINDS
            or not _g2_matches(_G2_LABEL, profile.get("model")) or not valid_dimension):
        raise ValueError("invalid-holdout-context")
    rows = profile.get("cases")
    if not isinstance(rows, list) or not 3 <= len(rows) <= 10_000:
        raise ValueError("invalid-case-count")
    cases = {}
    for row in rows:
        if not isinstance(row, dict) or not _g2_matches(_G2_LABEL, row.get("caseId")):
            raise ValueError("invalid-case")
        case_id = row["caseId"]
        if case_id in cases:
            raise ValueError("duplicate-case")
        quality, guard, latency = row.get("quality"), row.get("guardPass"), row.get("latencyMs")
        if type(quality) not in (float, int) or not 0 <= quality <= 1 or type(guard) is not bool:
            raise ValueError("invalid-case-score")
        if latency is not None and (type(latency) not in (int, float) or not 0 <= latency <= 86_400_000):
            raise ValueError("invalid-case-latency")
        cases[case_id] = (quality, guard, latency)
    return cases


def _g2_verdict(verdict: str, reason: str, fields: dict | None = None) -> dict:
    return {**(fields or {}), "schemaVersion": _G2_COMPARISON_SCHEMA, "verdict": verdict, "reason": reason}


def compare_g2_holdout(baseline: dict, challenger: dict) -> dict:
    """Compare normalized case scores, emitting hashes and aggregate metrics only."""
    try:
        before, after = _g2_cases(baseline), _g2_cases(challenger)
    except ValueError as exc:
        return _g2_verdict("hold", str(exc))
    context = {key: baseline[key] for key in _G2_CONTEXT_FIELDS}
    if any(challenger[key] != value for key, value in context.items()):
        return _g2_verdict("hold", "context-mismatch")
    if before.keys() != after.keys():
        return _g2_verdict("hold", "case-mismatch")
    if any(baseline[key] == challenger[key] for key in ("candidateSha256", "evidenceSha256")):
        return _g2_verdict("hold", "non-distinct-evidence")

    case_ids = sorted(before)
    left = [before[case_id] for case_id in case_ids]
    right = [after[case_id] for case_id in case_ids]
    count = len(case_ids)
    latency_count = sum(row[2] is not None for row in left + right)
    latency_pattern = context["patternId"] == "bounded-latency"
    if latency_count != 2 * count and (latency_count or latency_pattern):
        return _g2_verdict("hold", "incomplete-paired-latency")
    before_p95 = after_p95 = None
    if latency_count:
        p95_index = math.ceil(count * 0.95) - 1
        before_p95 = sorted(row[2] for row in left)[p95_index]
        after_p95 = sorted(row[2] for row in right)[p95_index]
    quality_delta = math.fsum(new[0] - old[0] for old, new in zip(left, right)) / count
    fields = {
        "contextSha256": _g2_hash({**context, "caseIds": case_ids}), "patternId": context["patternId"],
        "evidenceKind": context["evidenceKind"], "caseCount": count, "qualityDelta": quality_delta,
        "baselineP95Ms": before_p95, "challengerP95Ms": after_p95,
        "baselineSha256": baseline["candidateSha256"], "challengerSha256": challenger["candidateSha256"],
        "baselineEvidenceSha256": baseline["evidenceSha256"], "challengerEvidenceSha256": challenger["evidenceSha256"],
        "baselineQualitySha256": _g2_hash([float(row[0]) for row in left]),
        "challengerQualitySha256": _g2_hash([float(row[0]) for row in right]),
    }
    if not all(row[1] for row in left + right):
        return _g2_verdict("keep", "guard-failed", fields)
    if any(new[0] < old[0] for old, new in zip(left, right)):
        return _g2_verdict("keep", "quality-regression", fields)
    if latency_count and after_p95 > before_p95:
        return _g2_verdict("keep", "latency-regression", fields)
    if quality_delta >= 0.01 - 1e-12:
        return _g2_verdict("win", "quality-improved", fields)
    if latency_pattern and before_p95 > 0 and after_p95 <= before_p95 * 0.95:
        return _g2_verdict("win", "latency-improved", fields)
    return _g2_verdict("keep", "minimum-improvement-not-met", fields)


def _g2_plain_file(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("invalid-file")


@contextmanager
def _g2_archive_lock(path: Path):
    """Serialize admissions using OS locks, which release if a writer exits."""
    for parent in path.absolute().parents:
        if parent.exists():
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("invalid-archive-parent")
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    try:
        _g2_plain_file(lock_path)
    except FileNotFoundError:
        pass
    with lock_path.open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("archive-busy") from exc
        yield


def _g2_promotions(path: Path) -> list:
    try:
        bundle = _g2_input(path, _G2_MAX_ARCHIVE_BYTES)
    except FileNotFoundError:
        return []
    if (not isinstance(bundle, dict) or bundle.get("schemaVersion") != _G2_ARCHIVE_SCHEMA
            or not isinstance(bundle.get("promotions"), list)):
        raise ValueError("invalid-archive")
    rows = bundle["promotions"]
    for row in rows:
        if (not isinstance(row, dict) or row.get("verdict") != "promoted"
                or not all(_g2_matches(_G2_DIGEST, row.get(key)) for key in (
                    "contextSha256", "baselineSha256", "challengerSha256", "baselineQualitySha256",
                    "challengerQualitySha256", "baselineEvidenceSha256", "challengerEvidenceSha256",
                ))):
            raise ValueError("invalid-archive")
        prior_p95 = row.get("challengerP95Ms")
        if "challengerP95Ms" not in row or (prior_p95 is not None and (
                type(prior_p95) not in (int, float) or not 0 <= prior_p95 <= 86_400_000)):
            raise ValueError("invalid-archive")
    return rows


def record_g2_holdout(archive_path: Path, baseline: dict, challenger: dict, *, now: dt.datetime | None = None,
                      verify_evidence: Callable[[dict], bool] | None = None) -> dict:
    """Admit a win after an independent verifier binds both profiles to real receipts.

    The caller owns the first baseline and evidence verifier. Subsequent comparisons
    in the same context must reproduce the most recently admitted candidate's
    case quality. They may refresh latency observations without ratcheting up
    the incumbent's previously recorded latency ceiling.
    """
    observed = now if now is not None else dt.datetime.now(dt.timezone.utc)
    if observed.utcoffset() is None:
        return _g2_verdict("hold", "timezone-required")
    if observed >= _G2_STOP_AT:
        return _g2_verdict("hold", "deadline-reached")
    compared = compare_g2_holdout(baseline, challenger)
    if compared["verdict"] != "win":
        return compared

    if compared["evidenceKind"] == "synthetic":
        return _g2_verdict("hold", "synthetic-evidence", compared)
    try:
        verified = verify_evidence is not None and all(
            verify_evidence(profile) is True for profile in (baseline, challenger)
        )
    except (OSError, ValueError):
        verified = False
    if not verified or compare_g2_holdout(baseline, challenger) != compared:
        return _g2_verdict("hold", "evidence-unverified", compared)

    from agent_change_plane import atomic_write

    path = Path(archive_path)
    try:
        with _g2_archive_lock(path):
            observed = now if now is not None else dt.datetime.now(dt.timezone.utc)
            if observed >= _G2_STOP_AT:
                return _g2_verdict("hold", "deadline-reached", compared)
            promotions = _g2_promotions(path)
            history = [row for row in promotions if row["contextSha256"] == compared["contextSha256"]]
            if any(row["challengerSha256"] == compared["challengerSha256"] for row in history):
                return _g2_verdict("duplicate", "already-promoted", compared)
            if history:
                incumbent = history[-1]
                if incumbent["challengerSha256"] != compared["baselineSha256"]:
                    return _g2_verdict("hold", "stale-baseline", compared)
                if incumbent["challengerQualitySha256"] != compared["baselineQualitySha256"]:
                    return _g2_verdict("hold", "baseline-score-drift", compared)
                previous_p95, candidate_p95 = incumbent["challengerP95Ms"], compared["challengerP95Ms"]
                if previous_p95 is not None and (candidate_p95 is None or candidate_p95 > previous_p95):
                    return _g2_verdict("hold", "incumbent-latency-regression", compared)
                if (compared["reason"] == "latency-improved" and previous_p95 is not None
                        and (previous_p95 <= 0 or candidate_p95 > previous_p95 * 0.95)):
                    return _g2_verdict("hold", "incumbent-latency-not-improved", compared)
            promoted = _g2_verdict("promoted", compared["reason"], compared)
            promoted["atUtc"] = observed.astimezone(dt.timezone.utc).isoformat()
            promotions.append(promoted)
            raw = json.dumps({"schemaVersion": _G2_ARCHIVE_SCHEMA, "promotions": promotions})
            if len(raw) >= _G2_MAX_ARCHIVE_BYTES:
                return _g2_verdict("hold", "archive-capacity", compared)
            atomic_write(path, raw)
            return promoted
    except (OSError, ValueError) as exc:
        reason = "archive-busy" if str(exc) == "archive-busy" else "archive-unavailable"
        return _g2_verdict("hold", reason, compared)


def _g2_unique_fields(pairs: list) -> dict:
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate-input-field")
    return value


def _g2_input(path: Path, maximum: int = _G2_MAX_INPUT_BYTES) -> dict:
    _g2_plain_file(path)
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("input-too-large")
    return json.loads(raw, object_pairs_hook=_g2_unique_fields)


def cmd_g2_compare(args) -> int:
    try:
        result = compare_g2_holdout(_g2_input(args.baseline), _g2_input(args.challenger))
    except (OSError, ValueError):
        result = _g2_verdict("hold", "input-unavailable")
    print(json.dumps(result))
    return 2 if result["verdict"] == "hold" else 0


# 표준 18개 스킬 프리셋
STANDARD_SKILL_PRESET = (
    "@objective-executor @demo1-devin-source-orchestrator @demo1-vibe-max-agency "
    "@demo1-core-request-router @meta-rayban-display @demo1-meta-display-simple-caption "
    "@demo1-meta-display-resume @frontend-display-debug @demo1-conversate-hint-context "
    "@demo1-evidence-debugging @demo1-repairing-from-live-evidence @rag-search-diagnosis "
    "@search-zero-result-recovery @safe-source-edit @compile-verify-smoke "
    "@start-rag-reload @positive-negative-neutral-judge @SKILL.md"
)

# ---------------------------------------------------------------------------
# 1. 16종의 모듈형 아키텍처 블록 라이브러리 (Emergent Architectural Blocks)
# ---------------------------------------------------------------------------
@dataclass
class ArchBlock:
    id: str
    name: str
    category: str
    description: str
    performance_gain: float  # 기대 성능 향상치 (0.05 ~ 0.35)
    harmony_score: float     # 시스템 조화도 및 롤백 안전성 (0.7 ~ 1.0)
    complexity_cost: float   # 복잡도 비용
    target_layer: str        # API, Service, Gateway, Harness, UI, Resilience

ARCH_BLOCKS: List[ArchBlock] = [
    ArchBlock(
        id="BLK-ASYNC-DEBOUNCE",
        name="비동기 디바운스 배리어 (AsyncDebounceBarrier)",
        category="Resilience",
        description="연속 중복 요청 인입 시 이전 연산을 부드럽게 병합하고 스레드 풀 과열 방어",
        performance_gain=0.22,
        harmony_score=0.95,
        complexity_cost=0.10,
        target_layer="Service",
    ),
    ArchBlock(
        id="BLK-CIRCUIT-BREAKER",
        name="NightmareBreaker 서킷 브레이커 (NightmareCircuitBreaker)",
        category="Resilience",
        description="외부 API/다운스트림 지연 3회 연속 감지 시 즉시 안전 캐시로 선회하여 침묵 실패 방지",
        performance_gain=0.28,
        harmony_score=0.98,
        complexity_cost=0.12,
        target_layer="Gateway",
    ),
    ArchBlock(
        id="BLK-ZERO-DRIFT-ANCHOR",
        name="Zero-Drift 불변 앵커 (ZeroDriftAnchor)",
        category="Architecture",
        description="런타임 진화 과정 중에도 사용자의 근본 설계 규약과 롤백 앵커를 100% 불변 보존",
        performance_gain=0.15,
        harmony_score=1.00,
        complexity_cost=0.08,
        target_layer="Architecture",
    ),
    ArchBlock(
        id="BLK-BOLTZMANN-RERANK",
        name="볼츠만 어닐링 리랭커 (BoltzmannAnnealingReranker)",
        category="RAG",
        description="고정 임계값 대신 온도 감소 함수를 적용하여 국소 최적점(Local Minima) 탈출",
        performance_gain=0.31,
        harmony_score=0.92,
        complexity_cost=0.18,
        target_layer="Service",
    ),
    ArchBlock(
        id="BLK-SPARSE-DENSE-HYBRID",
        name="Sparse-Dense 이중 회수기 (SparseDenseDualRetriever)",
        category="RAG",
        description="키워드 BM25와 Dense Vector를 RRF(Reciprocal Rank Fusion)로 결합하여 검색 누락 제로화",
        performance_gain=0.27,
        harmony_score=0.94,
        complexity_cost=0.15,
        target_layer="Service",
    ),
    ArchBlock(
        id="BLK-FAIL-SOFT-SENTINEL",
        name="그레이스풀 폴백 센티넬 (FailSoftFallbackSentinel)",
        category="Resilience",
        description="모든 예외 상황에서 500 에러 대신 정제된 진단 메시지와 기본 컨텍스트 반환",
        performance_gain=0.19,
        harmony_score=0.99,
        complexity_cost=0.07,
        target_layer="Gateway",
    ),
    ArchBlock(
        id="BLK-EWMA-CONVERGENCE",
        name="EWMA 적응형 수렴기 (EWMAConvergenceTracker)",
        category="Optimization",
        description="지수이동평균으로 런타임 지연시간과 실패율을 실시간 추적하여 자동 기어 조율",
        performance_gain=0.24,
        harmony_score=0.96,
        complexity_cost=0.11,
        target_layer="Service",
    ),
    ArchBlock(
        id="BLK-DPP-DIVERSITY",
        name="DPP 다양성 필터 (DPPDiversityFilter)",
        category="Optimization",
        description="Determinantal Point Process로 중복되고 뻔한 응답을 억제하고 다각도 해결책 도출",
        performance_gain=0.26,
        harmony_score=0.91,
        complexity_cost=0.16,
        target_layer="RAG",
    ),
    ArchBlock(
        id="BLK-DECOUPLED-BATCH",
        name="비동기 분리 배치 실행기 (DecoupledBatchExecutor)",
        category="Performance",
        description="사용자 인터랙션 스레드와 무거운 백그라운드 후처리를 완벽히 격리",
        performance_gain=0.33,
        harmony_score=0.93,
        complexity_cost=0.14,
        target_layer="API",
    ),
    ArchBlock(
        id="BLK-ADAPTIVE-TIMEOUT",
        name="적응형 타임아웃 거버너 (AdaptiveTimeoutGovernor)",
        category="Resilience",
        description="부하 상황에 따라 동적으로 타임아웃 윈도우를 탄력적으로 신축하여 불필요한 중단 방지",
        performance_gain=0.21,
        harmony_score=0.97,
        complexity_cost=0.09,
        target_layer="API",
    ),
    ArchBlock(
        id="BLK-CACHED-MEMO",
        name="무손실 인메모리 메모이제이션 (CachedMemoization)",
        category="Performance",
        description="반복되는 동일 쿼리 및 프롬프트 계산 결과를 LRU 캐시로 초고속(1ms 미만) 반환",
        performance_gain=0.35,
        harmony_score=0.95,
        complexity_cost=0.08,
        target_layer="Service",
    ),
    ArchBlock(
        id="BLK-MUTATION-SEED",
        name="확률적 변이 탐침 (StochasticMutationProbe)",
        category="Evolution",
        description="전통적 접근법 대신 대안 경로(API 우선, 경량 프록시, 선제적 프리페치)를 무작위 시도",
        performance_gain=0.29,
        harmony_score=0.89,
        complexity_cost=0.19,
        target_layer="Architecture",
    ),
    ArchBlock(
        id="BLK-REDUNDANCY-PRUNER",
        name="레거시 중복 래퍼 프루너 (RedundancyPruner)",
        category="Refactoring",
        description="오래된 중복 래퍼와 불필요한 미들웨어를 제거하여 호출 스택을 얇고 날렵하게 유지",
        performance_gain=0.25,
        harmony_score=0.96,
        complexity_cost=0.12,
        target_layer="Architecture",
    ),
    ArchBlock(
        id="BLK-SELF-HEALING-HARNESS",
        name="자가 치유 테스트 하네스 (SelfHealingHarness)",
        category="Harness",
        description="테스트 실패 시 원인 로그(file:line)를 즉시 파싱하고 롤백/수정 힌트를 자동 공급",
        performance_gain=0.20,
        harmony_score=0.99,
        complexity_cost=0.10,
        target_layer="Harness",
    ),
    ArchBlock(
        id="BLK-TOKEN-BUDGET-GUARD",
        name="토큰 예산 압축 가드 (TokenBudgetGuard)",
        category="Optimization",
        description="프롬프트 토큰 팽창을 감시하고 핵심 앵커 중심으로 4KB 이내 압축하여 지연시간 단축",
        performance_gain=0.23,
        harmony_score=0.97,
        complexity_cost=0.09,
        target_layer="Service",
    ),
    ArchBlock(
        id="BLK-TRIAD-SIGNAL-BUS",
        name="3대 신호 평면 동시 버스 (TriadSignalBus)",
        category="Orchestration",
        description="채널(GROK_DOT_CHANNEL) + 메모리(memsync) + 오케스트라 신호를 병렬 비동기 전송",
        performance_gain=0.18,
        harmony_score=1.00,
        complexity_cost=0.07,
        target_layer="Orchestration",
    ),
]

ARCH_BLOCKS_MAP = {b.id: b for b in ARCH_BLOCKS}


# ---------------------------------------------------------------------------
# 2. Jev 고속 확률적 평가 엔진 (Jev Probabilistic Fitness Engine)
# ---------------------------------------------------------------------------
@dataclass
class EvolutionCandidate:
    candidate_id: str
    title: str
    blocks: List[str]  # 블록 ID 목록
    goal_alignment: float   # 0.0 ~ 1.0 (사용자 직접 목표 일치도)
    novelty_score: float    # 0.0 ~ 1.0 (창발적 혁신도 및 명령 매몰 탈피도)
    harmony_score: float    # 0.0 ~ 1.0 (시스템 조화도 및 복원력)
    expected_gain: float    # 결합 기대 성능 이득
    raw_fitness: float = 0.0
    probability: float = 0.0
    is_elite: bool = False
    steering_verdict: str = "STEERED_EVOLUTION"
    rationale: str = ""


class JevProbabilisticEvaluator:
    """Rank exploratory combinations with a local heuristic and a weighted draw."""

    def __init__(
        self,
        temperature: float = 1.0,
        novelty_weight: float = 0.45,
        harmony_weight: float = 0.35,
        goal_weight: float = 0.20,
        seed: Optional[int] = None,
    ):
        self.temperature = max(0.05, float(temperature))
        self.novelty_weight = float(novelty_weight)
        self.harmony_weight = float(harmony_weight)
        self.goal_weight = float(goal_weight)
        self.rng = random.Random(seed if seed is not None else int(dt.datetime.now().timestamp()))

    def generate_candidates(self, user_command: str, count: int = 6) -> List[EvolutionCandidate]:
        """사용자 명령에 얽매이지 않고, 무작위적 블록을 조합하여 다양한 진화 후보군 생성."""
        candidates = []
        user_terms = set(re.findall(r"[a-zA-Z가-힣0-9]+", user_command.lower()))

        for i in range(count):
            # 블록 2~4개를 확률적으로 무작위 샘플링
            num_blocks = self.rng.randint(2, 4)
            chosen_blocks = self.rng.sample(ARCH_BLOCKS, num_blocks)
            block_ids = [b.id for b in chosen_blocks]

            # 1. Goal Alignment: 사용자 입력 키워드와 블록 매핑 유사도
            overlap = 0
            for b in chosen_blocks:
                b_terms = set(re.findall(r"[a-zA-Z가-힣0-9]+", (b.name + " " + b.description).lower()))
                overlap += len(user_terms.intersection(b_terms))
            goal_align = min(0.95, 0.40 + 0.12 * overlap)

            # 2. Novelty Score: 사용자가 말하지 않은 레이어나 블록이 섞여 있을수록 높음 (명령 탈피)
            novelty = 0.50 + 0.10 * (4 - overlap) + self.rng.uniform(0.05, 0.25)
            novelty = min(0.99, max(0.10, novelty))

            # 3. Harmony Score: 블록들의 평균 조화도 및 롤백 안전성
            harmony = sum(b.harmony_score for b in chosen_blocks) / len(chosen_blocks)

            # 4. Expected Gain: 블록들의 누적 성능 이득 (상호작용 할인 적용)
            raw_gain = sum(b.performance_gain for b in chosen_blocks)
            interaction_discount = 0.85 ** (len(chosen_blocks) - 1)
            expected_gain = raw_gain * interaction_discount + self.rng.uniform(-0.02, 0.05)
            expected_gain = max(0.05, expected_gain)

            cid = f"EVO-{i+1:02d}-{hashlib.sha1(f'{i}-{block_ids}'.encode()).hexdigest()[:6]}"
            title = f"{chosen_blocks[0].name.split()[0]} + {chosen_blocks[1].name.split()[0]} 창발 결합"

            candidates.append(
                EvolutionCandidate(
                    candidate_id=cid,
                    title=title,
                    blocks=block_ids,
                    goal_alignment=round(goal_align, 3),
                    novelty_score=round(novelty, 3),
                    harmony_score=round(harmony, 3),
                    expected_gain=round(expected_gain, 3),
                )
            )

        return candidates

    def evaluate_and_blend(self, candidates: List[EvolutionCandidate]) -> Tuple[List[EvolutionCandidate], EvolutionCandidate]:
        """Jev 볼츠만 소프트맥스로 후보별 확률을 계산하고, 창발적 최적 엘리트(Elite)를 선출."""
        if not candidates:
            raise ValueError("후보 목록이 비어 있습니다.")

        # 복합 적합도 (Raw Fitness) = (목표 20% + 혁신도 45% + 조화도 35%) * (1 + 기대성능)
        for c in candidates:
            base_score = (
                self.goal_weight * c.goal_alignment
                + self.novelty_weight * c.novelty_score
                + self.harmony_weight * c.harmony_score
            )
            c.raw_fitness = round(base_score * (1.0 + c.expected_gain), 4)

        # 볼츠만 소프트맥스 분포 계산: P_i = exp(F_i / tau) / sum(exp(F_j / tau))
        peak = max(c.raw_fitness for c in candidates)
        exps = [math.exp(min(700.0, (c.raw_fitness - peak) / self.temperature)) for c in candidates]
        total_exp = sum(exps)
        if total_exp <= 0 or not math.isfinite(total_exp):
            probs = [1.0 / len(candidates)] * len(candidates)
        else:
            probs = [e / total_exp for e in exps]

        for c, p in zip(candidates, probs):
            c.probability = round(p, 4)

        # 확률적 샘플링 vs 최고점 선택 블렌딩
        # 명령 매몰을 탈피하기 위해 상위 확률군 중 확률적 휠(Roulette Wheel) 샘플링 진행
        selected = self.rng.choices(candidates, weights=probs, k=1)[0]
        selected.is_elite = True

        # 선택 이유 (Rationale) 구성
        selected_blocks_desc = ", ".join(ARCH_BLOCKS_MAP[bid].name.split()[0] for bid in selected.blocks if bid in ARCH_BLOCKS_MAP)
        selected.rationale = (
            f"명령 맹종도({selected.goal_alignment:.2f})에 갇히지 않고, "
            f"창발적 혁신도({selected.novelty_score:.2f})와 시스템 조화도({selected.harmony_score:.2f})를 최우선 결합. "
            f"선택 블록 [{selected_blocks_desc}]의 휴리스틱 추정 이득 +{selected.expected_gain*100:.1f}%. "
            "실측 성능 미평가."
        )

        return candidates, selected


# ---------------------------------------------------------------------------
# 3. 22-Node 하이브리드 군집 배분기 (15 Devin + 7 Codex SOL 6.2 Ultra)
# ---------------------------------------------------------------------------
@dataclass
class SwarmSlot:
    slot_id: str             # D01~D15 (Devin), S01~S07 (SOL 6.2)
    agent_type: str          # "devin" | "codex_sol_ultra"
    role_name: str           # 역할 명칭
    assigned_blocks: List[str] # 배정된 아키텍처 블록
    exploration_gear: str    # "brave" | "safe" | "hypernova" | "ultra_sentinel"
    brief_filename: str      # 생성될 지시서 파일명
    status: str = "READY"    # READY, SIMULATED, DISPATCHED, COMPLETED
    focus_objective: str = ""


class SwarmFleetAllocator:
    """15개 Devin 슬롯과 7개 Codex SOL 6.2 Ultra 슬롯으로 작업을 조화롭게 분할 배분."""

    DEVIN_ROLES = [
        ("D01", "고빈도 변이 탐색기 A", ["BLK-MUTATION-SEED", "BLK-ASYNC-DEBOUNCE"], "brave"),
        ("D02", "고빈도 변이 탐색기 B", ["BLK-MUTATION-SEED", "BLK-CACHED-MEMO"], "brave"),
        ("D03", "고빈도 변이 탐색기 C", ["BLK-DPP-DIVERSITY", "BLK-BOLTZMANN-RERANK"], "brave"),
        ("D04", "고빈도 변이 탐색기 D", ["BLK-SPARSE-DENSE-HYBRID", "BLK-TOKEN-BUDGET-GUARD"], "brave"),
        ("D05", "고빈도 변이 탐색기 E", ["BLK-DECOUPLED-BATCH", "BLK-ADAPTIVE-TIMEOUT"], "brave"),
        ("D06", "API/서버 운용 파이프라인 1", ["BLK-CIRCUIT-BREAKER", "BLK-FAIL-SOFT-SENTINEL"], "safe"),
        ("D07", "API/서버 운용 파이프라인 2", ["BLK-ADAPTIVE-TIMEOUT", "BLK-ASYNC-DEBOUNCE"], "safe"),
        ("D08", "API/서버 운용 파이프라인 3", ["BLK-DECOUPLED-BATCH", "BLK-TRIAD-SIGNAL-BUS"], "safe"),
        ("D09", "Caddy/Start-RAG 헬스 선제 운용", ["BLK-FAIL-SOFT-SENTINEL", "BLK-EWMA-CONVERGENCE"], "safe"),
        ("D10", "외부 유료/OAuth API 스트리밍", ["BLK-TOKEN-BUDGET-GUARD", "BLK-CIRCUIT-BREAKER"], "safe"),
        ("D11", "하네스 모의 검증 스윕 1", ["BLK-SELF-HEALING-HARNESS", "BLK-ZERO-DRIFT-ANCHOR"], "hypernova"),
        ("D12", "하네스 모의 검증 스윕 2", ["BLK-SELF-HEALING-HARNESS", "BLK-FAIL-SOFT-SENTINEL"], "hypernova"),
        ("D13", "Zero-Result 회귀 방어 스윕", ["BLK-SPARSE-DENSE-HYBRID", "BLK-BOLTZMANN-RERANK"], "hypernova"),
        ("D14", "레거시 중복 래퍼 프루닝", ["BLK-REDUNDANCY-PRUNER", "BLK-ZERO-DRIFT-ANCHOR"], "safe"),
        ("D15", "EWMA 동적 기어 적응 관측", ["BLK-EWMA-CONVERGENCE", "BLK-TRIAD-SIGNAL-BUS"], "safe"),
    ]

    SOL_ROLES = [
        ("S01", "코어 아키텍처 정합성 센티넬", ["BLK-ZERO-DRIFT-ANCHOR", "BLK-REDUNDANCY-PRUNER"], "ultra_sentinel"),
        ("S02", "Zero-Drift 불변 앵커 검수관", ["BLK-ZERO-DRIFT-ANCHOR", "BLK-CIRCUIT-BREAKER"], "ultra_sentinel"),
        ("S03", "변이 블록 결함/침묵실패 차단관", ["BLK-CIRCUIT-BREAKER", "BLK-FAIL-SOFT-SENTINEL"], "ultra_sentinel"),
        ("S04", "MAP-Elites 엘리트 솔루션 수호관", ["BLK-DPP-DIVERSITY", "BLK-BOLTZMANN-RERANK"], "ultra_sentinel"),
        ("S05", "복원력 및 회귀 방지 심층 감사관", ["BLK-SELF-HEALING-HARNESS", "BLK-EWMA-CONVERGENCE"], "ultra_sentinel"),
        ("S06", "토큰/비용 예산 및 스위트 거버너", ["BLK-TOKEN-BUDGET-GUARD", "BLK-CACHED-MEMO"], "ultra_sentinel"),
        ("S07", "창발적 블록 융합 및 최종 조화 판정관", ["BLK-TRIAD-SIGNAL-BUS", "BLK-DECOUPLED-BATCH"], "ultra_sentinel"),
    ]

    def __init__(self, selected_elite: EvolutionCandidate, user_goal: str):
        self.selected_elite = selected_elite
        self.user_goal = user_goal

    def build_slots(self) -> List[SwarmSlot]:
        slots = []
        timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")

        # Devin 15 Slots
        for slot_id, role, default_blocks, gear in self.DEVIN_ROLES:
            # 엘리트 선택 블록 중 일부를 결합하여 일관성 유지
            merged_blocks = list(dict.fromkeys(default_blocks + self.selected_elite.blocks[:2]))
            brief_fn = f"PASTE_DEVIN_SWARM_{slot_id}_{timestamp}.txt"
            focus_obj = (
                f"[Devin Swarm {slot_id}: {role}] {self.user_goal} 관련, "
                f"명령 텍스트에 매몰되지 않고 아키텍처 블록 {merged_blocks} 기반 창발적 최적화 수행. "
                f"기어: {gear}, 모의 하네스/API 우선 검증."
            )
            slots.append(
                SwarmSlot(
                    slot_id=slot_id,
                    agent_type="devin",
                    role_name=role,
                    assigned_blocks=merged_blocks,
                    exploration_gear=gear,
                    brief_filename=brief_fn,
                    status="READY",
                    focus_objective=focus_obj,
                )
            )

        # Codex SOL 6.2 Ultra 7 Slots
        for slot_id, role, default_blocks, gear in self.SOL_ROLES:
            merged_blocks = list(dict.fromkeys(default_blocks + self.selected_elite.blocks))
            brief_fn = f"DIRECTIVE_CODEX_SOL_{slot_id}_{timestamp}.md"
            focus_obj = (
                f"[Codex SOL 6.2 Ultra {slot_id}: {role}] Devin 탐색 결과 및 창발 블록 {merged_blocks} "
                f"심층 아키텍처 검증(gpt-6.2-sol ultra). Zero-Drift 불변성 및 MAP-Elites 조화도 심사."
            )
            slots.append(
                SwarmSlot(
                    slot_id=slot_id,
                    agent_type="codex_sol_ultra",
                    role_name=role,
                    assigned_blocks=merged_blocks,
                    exploration_gear=gear,
                    brief_filename=brief_fn,
                    status="READY",
                    focus_objective=focus_obj,
                )
            )

        return slots

    def write_brief_files(self, slots: List[SwarmSlot]) -> List[Path]:
        """생성된 슬롯의 지시서 파일들을 Downloads 디렉터리에 실제 배치."""
        created_paths = []
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)

        for s in slots:
            file_path = DOWNLOADS_DIR / s.brief_filename
            content_lines = []

            if s.agent_type == "devin":
                content_lines.extend([
                    STANDARD_SKILL_PRESET,
                    f"# DEVIN SWARM SLOT BRIEF: {s.slot_id} ({s.role_name})",
                    f"# GEAR: {s.exploration_gear} | AGENT: Devin SWE-2 Max",
                    f"# NON-MYOPIC STOCHASTIC EVOLUTION DISPATCH",
                    "",
                    "## 1. OBJECTIVE & EMERGENCE FOCUS",
                    f"- 원본 요청: {self.user_goal}",
                    f"- 진화적 지향점: {s.focus_objective}",
                    f"- 결합 아키텍처 블록: {', '.join(s.assigned_blocks)}",
                    "- 제안 블록은 탐색용이다. 성능은 같은 고정 문항에서 기준안과 후보안을 비교해 보고한다.",
                    "",
                    "## 2. STRICT OPERATING BOUNDARIES",
                    "- API-First 및 서버 운용 중심, 로컬은 하네스(Harness) 우선 검증.",
                    "- No GPU, 유료 API 임의 폭주 금지 (Mock/Offline 하네스 및 18180 라이브 상태 확인).",
                    "- 비밀 키 열람/출력 엄격 금지, .env 수정 금지.",
                    "- 롤백 가능한 변경 1개에 집중.",
                    "",
                    "## 3. VERIFICATION & HANDOFF",
                    "- focused 테스트 및 curl 18180 헬스체크 실행.",
                    f"- 완료 시 Codex SOL 6.2 연계를 위해 file:line 근거 3-Pack 형식으로 보고서 작성.",
                ])
            else:
                content_lines.extend([
                    f"# CODEX SOL 6.2 ULTRA REVIEW DIRECTIVE: {s.slot_id} ({s.role_name})",
                    "# MODEL: gpt-6.2-sol | EFFORT: ultra | ROLE: Architecture Sentinel",
                    "# DEMO1 NON-MYOPIC MAP-ELITES DEFENSE",
                    "",
                    "## 1. ARCHITECTURAL REVIEW OBJECTIVE",
                    f"- 사용자 목표: {self.user_goal}",
                    f"- 심층 심사 역할: {s.focus_objective}",
                    f"- 불변 앵커 및 감시 블록: {', '.join(s.assigned_blocks)}",
                    "",
                    "## 2. DEEP REASONING PROTOCOL",
                    "- 15개 Devin 슬롯의 탐색 변이 결과 중 무작위성으로 인한 결함/침묵실패(Silent Failure) 원천 필터링.",
                    "- Zero-Drift 앵커 위반 여부 확인 (기존 Spring Boot 3.3.4, LangChain4j 1.0.1 핀 유지).",
                    "- MAP-Elites 아카이브에 엘리트 솔루션으로 보존할 가치가 있는지 최종 조화도 판정.",
                ])

            file_path.write_text("\n".join(content_lines), encoding="utf-8")
            created_paths.append(file_path)

        return created_paths


# ---------------------------------------------------------------------------
# 4. CLI 명령 구현 (CLI Commands)
# ---------------------------------------------------------------------------
def cmd_evolve(args) -> int:
    evaluator = JevProbabilisticEvaluator(
        temperature=args.temperature,
        novelty_weight=args.novelty_weight,
        harmony_weight=args.harmony_weight,
        goal_weight=args.goal_weight,
        seed=args.seed,
    )

    print("\n[1/4] 로컬 휴리스틱으로 블록 조합 탐색 (실측 성능 미평가)")
    print(f"  - 입력 명령: \"{args.command}\"")
    print(f"  - 파라미터: 온도 tau={evaluator.temperature:.2f}, 혁신가중치={evaluator.novelty_weight:.2f}, 조화가중치={evaluator.harmony_weight:.2f}")

    candidates = evaluator.generate_candidates(args.command, count=6)
    evaluated_candidates, elite = evaluator.evaluate_and_blend(candidates)

    print(f"\n[2/4] Jev 확률적 블렌딩 후보군 평가 결과 (총 {len(evaluated_candidates)}개 생성):")
    print("-" * 88)
    print(f"{'ID':<12} | {'목표일치':<8} | {'혁신도':<6} | {'조화도':<6} | {'추정이득':<8} | {'추첨확률':<8} | {'선택'}")
    print("-" * 88)
    for c in evaluated_candidates:
        flag = "★ [ELITE 당선]" if c.is_elite else ""
        print(f"{c.candidate_id:<12} | {c.goal_alignment:>6.2f}   | {c.novelty_score:>5.2f}  | {c.harmony_score:>5.2f}  | {c.expected_gain:>+6.1%}   | {c.probability:>6.1%}   | {flag}")
    print("-" * 88)

    print(f"\n[3/4] 당선된 창발적 진화 방향: {elite.title}")
    print(f"  - 선출 사유: {elite.rationale}")
    print(f"  - 결합 아키텍처 블록 ({len(elite.blocks)}개):")
    for bid in elite.blocks:
        b = ARCH_BLOCKS_MAP.get(bid)
        if b:
            print(f"    * [{b.id}] {b.name} (사전 추정 +{b.performance_gain*100:.0f}%, 조화도 {b.harmony_score:.2f})")

    allocator = SwarmFleetAllocator(elite, args.command)
    slots = allocator.build_slots()

    devin_slots = [s for s in slots if s.agent_type == "devin"]
    sol_slots = [s for s in slots if s.agent_type == "codex_sol_ultra"]

    print(f"\n[4/4] 22-Node 하이브리드 군집 슬롯 배분 (Devin {len(devin_slots)}개 + Codex SOL 6.2 Ultra {len(sol_slots)}개):")
    print(f"  - Devin 슬롯 ({len(devin_slots)}개):")
    for s in devin_slots[:5]:
        print(f"    [{s.slot_id}] {s.role_name} | 기어: {s.exploration_gear} | 블록: {s.assigned_blocks}")
    print(f"    ... 외 {len(devin_slots)-5}개 슬롯 대기")

    print(f"  - Codex SOL 6.2 Ultra 슬롯 ({len(sol_slots)}개, gpt-6.2-sol ultra):")
    for s in sol_slots:
        print(f"    [{s.slot_id}] {s.role_name} | 기어: {s.exploration_gear} | 블록: {s.assigned_blocks}")

    # 아카이브 기록
    archive_record = {
        "timestamp": dt.datetime.now().isoformat(),
        "user_command": args.command,
        "elite_candidate": asdict(elite),
        "total_devin_slots": len(devin_slots),
        "total_sol_slots": len(sol_slots),
        "dry_run": True,
        "evaluationEvidence": HEURISTIC_EVIDENCE,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(ARCHIVE_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(archive_record, ensure_ascii=False) + "\n")

    if args.json:
        result_payload = {
            "status": "SUCCESS",
            "mode": "SIMULATION_DRY_RUN",
            "evaluationEvidence": HEURISTIC_EVIDENCE,
            "user_command": args.command,
            "elite": asdict(elite),
            "candidates": [asdict(c) for c in evaluated_candidates],
            "swarm_allocation": {
                "devin_count": len(devin_slots),
                "sol_ultra_count": len(sol_slots),
                "slots": [asdict(s) for s in slots],
            },
        }
        print("\n=== JSON OUTPUT ===")
        print(json.dumps(result_payload, indent=2, ensure_ascii=False))

    print("\n탐색 후보와 배정안 생성 완료. 실측 성능 미평가.")
    print(f"  지시서 파일 일괄 생성을 원하시면: python -B scripts/stochastic_evolution_orchestrator.py generate-briefs \"{args.command}\"")
    return 0


def cmd_generate_briefs(args) -> int:
    evaluator = JevProbabilisticEvaluator()
    candidates = evaluator.generate_candidates(args.command, count=4)
    _, elite = evaluator.evaluate_and_blend(candidates)

    allocator = SwarmFleetAllocator(elite, args.command)
    slots = allocator.build_slots()
    created_files = allocator.write_brief_files(slots)

    print(f"\n=== 22개 군집 지시서 파일 생성 완료 (Downloads 디렉터리) ===")
    print(f"  - 대상 디렉터리: {DOWNLOADS_DIR}")
    print(f"  - 생성된 지시서 총계: {len(created_files)}개 (Devin 15개 + SOL 6.2 Ultra 7개)")
    for p in created_files[:6]:
        print(f"    * {p.name}")
    print(f"    ... 외 {len(created_files)-6}개 파일 저장 완료")

    # 상태 저장
    state_payload = {
        "last_generated": dt.datetime.now().isoformat(),
        "command": args.command,
        "elite": asdict(elite),
        "slots": [asdict(s) for s in slots],
        "evaluationEvidence": HEURISTIC_EVIDENCE,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SLOTS_STATE_FILE.write_text(json.dumps(state_payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n✔ 슬롯 상태 파일 저장: {SLOTS_STATE_FILE.relative_to(REPO_ROOT)}")
    return 0


def cmd_status(args) -> int:
    print("\n=== Stochastic Evolution Swarm Status ===")
    print(f"  - 레포지토리 루트: {REPO_ROOT}")
    print(f"  - 아카이브 파일: {ARCHIVE_FILE.relative_to(REPO_ROOT) if ARCHIVE_FILE.exists() else '아직 없음'}")
    print(f"  - 상태 파일: {SLOTS_STATE_FILE.relative_to(REPO_ROOT) if SLOTS_STATE_FILE.exists() else '아직 없음'}")
    print(f"  - 지원 아키텍처 블록 라이브러리: {len(ARCH_BLOCKS)}종 등록")

    if SLOTS_STATE_FILE.exists():
        try:
            data = json.loads(SLOTS_STATE_FILE.read_text(encoding="utf-8"))
            print(f"  - 최근 생성 일시: {data.get('last_generated')}")
            print(f"  - 최근 목표: {data.get('command')}")
            elite = data.get("elite", {})
            print(f"  - 탐색에서 선택된 후보: {elite.get('title')} (추첨 확률 {elite.get('probability', 0)*100:.1f}%)")
            print("  - 실측 성능 미평가")
            slots = data.get("slots", [])
            print(f"  - 배정안 슬롯: 총 {len(slots)}개 (Devin {sum(1 for s in slots if s['agent_type']=='devin')}, SOL {sum(1 for s in slots if s['agent_type']=='codex_sol_ultra')})")
        except Exception as e:
            print(f"  ! 상태 파일 읽기 오류: {e}")
    else:
        print("  - 현재 생성된 활성 슬롯이 없습니다. 'evolve' 또는 'generate-briefs' 명령을 실행하세요.")

    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Jev 확률적 진화 및 22-군집(Devin 15 + SOL 6.2 Ultra 7) 오케스트레이터"
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="실행 서브커맨드")

    # evolve 서브커맨드
    p_evolve = subparsers.add_parser("evolve", help="사용자 명령 기반 확률적 진화 시뮬레이션 및 창발 블록 조립")
    p_evolve.add_argument("command", help="사용자 입력 명령 또는 목표")
    p_evolve.add_argument("--temperature", type=float, default=1.0, help="볼츠만 어닐링 온도 tau (기본 1.0)")
    p_evolve.add_argument("--novelty-weight", type=float, default=0.45, help="명령 탈피 혁신 가중치 (기본 0.45)")
    p_evolve.add_argument("--harmony-weight", type=float, default=0.35, help="시스템 조화 가중치 (기본 0.35)")
    p_evolve.add_argument("--goal-weight", type=float, default=0.20, help="목표 일치 가중치 (기본 0.20)")
    p_evolve.add_argument("--seed", type=int, default=None, help="재현용 난수 시드")
    p_evolve.add_argument("--json", action="store_true", help="JSON 포맷 출력")

    # generate-briefs 서브커맨드
    p_briefs = subparsers.add_parser("generate-briefs", help="22개 슬롯(Devin 15 + SOL 7) 지시서 파일 일괄 생성")
    p_briefs.add_argument("command", help="사용자 입력 명령 또는 목표")

    # status 서브커맨드
    p_status = subparsers.add_parser("status", help="슬롯 상태 및 진화 아카이브 조회")

    p_g2_compare = subparsers.add_parser("g2-compare", help="Compare local G2 holdout profiles")
    p_g2_compare.add_argument("--baseline", type=Path, required=True)
    p_g2_compare.add_argument("--challenger", type=Path, required=True)

    args = parser.parse_args()
    if not args.subcommand:
        parser.print_help()
        sys.exit(1)

    if args.subcommand == "evolve":
        sys.exit(cmd_evolve(args))
    elif args.subcommand == "generate-briefs":
        sys.exit(cmd_generate_briefs(args))
    elif args.subcommand == "status":
        sys.exit(cmd_status(args))
    elif args.subcommand == "g2-compare":
        sys.exit(cmd_g2_compare(args))


if __name__ == "__main__":
    main()
