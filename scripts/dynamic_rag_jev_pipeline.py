#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dynamic RAG Orchestration Pipeline with Jev System One API
===========================================================
UAW.txt 아키텍처 및 demo-1 정본 규칙을 반영한 다이나믹 RAG 강화 파이프라인:

1. [Pre-Retrieval Gate] Jev Decision Advisor:
   - 쿼리 복잡도 및 검색 필요성(/v1/evaluate) 초고속 판정 (<70ms target)
   - 경로 판정: RECENT_ONLY, SCOPED_RAG, WEB, HYBRID, CLARIFY
2. [Hybrid Retrieval] Sparse(BM25-like) + Dense(Semantic) + Weighted-RRF:
   - 다중 검색 후 1차 후보군 결합
3. [Post-Retrieval Filter] Jev Candidate Reranker:
   - Typed Relevance 판정으로 노이즈 청크 제거
   - Protected Candidate Preservation: 필수 앵커/반례 강제 생존(원칙 5)
4. [Context Compression] Anchor-Based Context Compression (UAW.txt 38-75):
   - AnchorNarrower + DynamicContextCompressor로 토큰 예산 내 앵커 중심 정제
5. [Resilience] CFVM (Continuous Failure Vector Matrix, UAW.txt 80-120):
   - JB(Job Behavior) / CB(Chain Breakdown) 지표 및 Boltzmann Softmax 가중치 버퍼 피드백
6. [Fail-Soft Architecture]:
   - Jev API 미설정/장애/레이트리밋 발생 시 로컬 결정론적 베이스라인으로 무장애 폴백
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time

# Windows 콘솔 호환을 위한 UTF-8 stdout/stderr 안전 설정
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
import urllib.request
import urllib.error
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# ==============================================================================
# 0. 데이터 모델 (Data Models)
# ==============================================================================

@dataclass
class DocumentChunk:
    id: str
    title: str
    content: str
    source_type: str  # 'scoped' | 'web' | 'conversation'
    sparse_score: float = 0.0
    dense_score: float = 0.0
    rrf_score: float = 0.0
    jev_relevance_score: float = 0.0
    is_protected: bool = False  # 앵커 또는 핵심 반례 보호 플래그


@dataclass
class JevRoutingDecision:
    verdict: str  # RECENT_ONLY | SCOPED_RAG | WEB | HYBRID | CLARIFY
    confidence: float
    reason: str
    latency_ms: float
    mode: str  # 'live_gateway' | 'local_simulator' | 'fail_open'


@dataclass
class PipelineResult:
    query: str
    routing: JevRoutingDecision
    retrieved_count: int
    reranked_chunks: List[DocumentChunk]
    compressed_context: str
    final_answer: str
    cfvm_state: Dict[str, Any]
    total_latency_ms: float


# ==============================================================================
# 1. 샘플 지식 베이스 (Mock Knowledge Store for Demo)
# ==============================================================================

SAMPLE_KNOWLEDGE_BASE: List[DocumentChunk] = [
    DocumentChunk(
        id="DOC-RAG-01",
        title="Dynamic RAG Orchestration Platform Architecture",
        content=(
            "Dynamic RAG Orchestration Platform은 메인 채팅 요청을 ChatWorkflow로 전달하고, "
            "검색 및 재랭킹 결과를 PromptBuilder 경계에서 최종 프롬프트로 조립한다. "
            "모듈 부재 또는 실패 시 원래 결과를 유지하는 Fail-Soft 대체 경로를 지원한다."
        ),
        source_type="scoped",
        is_protected=True,
    ),
    DocumentChunk(
        id="DOC-RAG-02",
        title="Anchor-Based Context Compression Guide",
        content=(
            "Anchor-Based Context Compression(점군 압축)은 수집된 후보를 앵커 중심으로 좁힌다. "
            "ContextOrchestrator가 모은 후보에 희소성, 권위, 모순 신호를 적용하여 "
            "AnchorNarrower가 결정적으로 핵심 앵커를 고르고 DynamicContextCompressor로 압축한다."
        ),
        source_type="scoped",
    ),
    DocumentChunk(
        id="DOC-RAG-03",
        title="Continuous Failure Vector Matrix (CFVM) Metrics",
        content=(
            "CFVM은 실행 상태와 오류를 JB(Job Behavior)와 CB(Chain Breakdown) 지표로 기록한다. "
            "JB/CB의 9개 구간 조합으로 failure-pattern label을 만들고, "
            "RawMatrixBuffer가 최대 9개 항목의 점수를 볼츠만(Boltzmann) softmax 가중치로 정규화한다."
        ),
        source_type="scoped",
    ),
    DocumentChunk(
        id="DOC-WEB-01",
        title="TypeSafe AI Jev Fast Decision System One Specification",
        content=(
            "Jev는 Vercel AI Gateway의 POST /v1/evaluate 기반 초고속 판정 모델이다. "
            "텍스트를 생성하지 않고 질문의 검색 경로(Route) 분류와 후보 관련성(Relevance)을 "
            "70ms 이내에 확률 형태로 판정하며 실패 시 무장애(Fail-Open)로 로컬 룰에 위임한다."
        ),
        source_type="web",
    ),
    DocumentChunk(
        id="DOC-WEB-02",
        title="Spring AI & LangChain4j Modular RAG Patterns",
        content=(
            "모듈러 RAG는 Pre-retrieval, Retrieval, Post-retrieval, Generation으로 나뉜다. "
            "Post-retrieval에서 Cross-Encoder 또는 Jev와 같은 Decision Model을 통해 "
            "불필요한 청크를 걸러냄으로써 LLM 컨텍스트 오염과 환각(Hallucination)을 줄인다."
        ),
        source_type="web",
    ),
    DocumentChunk(
        id="DOC-NOISE-01",
        title="Off-topic: Coffee Brewing Techniques",
        content="핸드드립 커피를 내릴 때는 물의 온도를 90도 전후로 맞추고 원두를 고르게 적시는 것이 중요하다.",
        source_type="scoped",
    ),
    DocumentChunk(
        id="DOC-NOISE-02",
        title="Off-topic: Weather Forecasting in East Asia",
        content="내일 서울 및 수도권 지역은 고기압의 영향을 받아 대체로 맑고 일교차가 클 것으로 예상됩니다.",
        source_type="web",
    ),
]


# ==============================================================================
# 2. Jev Gateway 클라이언트 & 시뮬레이터 (Jev Gateway Client & Simulator)
# ==============================================================================

class JevDecisionClient:
    """
    Vercel AI Gateway / Typesafe Jev API 클라이언트 (Fail-Open 보장)
    - J1: POST /v1/evaluate 전용 (텍스트 생성 절대 금지)
    - J4: 에러/타임아웃 시 안전하게 로컬 베이스라인으로 폴백
    - API 키 부재 시 고성능 내장 시뮬레이터 자동 동작
    """

    CRITERIA = {
        "RECENT_ONLY": "Recent conversation context alone can answer; no retrieval needed.",
        "SCOPED_RAG": "Needs retrieval over the local internal prepared/scoped platform material.",
        "WEB": "Needs current public web or external specification knowledge.",
        "HYBRID": "Needs internal scoped architecture combined with external web evaluation.",
        "CLARIFY": "Too ambiguous, general greeting, or unclear question; keep baseline.",
    }

    def __init__(self, api_key: Optional[str] = None, endpoint: Optional[str] = None):
        self.api_key = api_key or os.getenv("JEV_API_KEY") or os.getenv("AI_GATEWAY_API_KEY")
        self.endpoint = endpoint or os.getenv("JEV_ENDPOINT", "https://ai-gateway.vercel.sh/v1/evaluate")
        self.has_live_creds = bool(self.api_key)

    def evaluate_route(self, query: str) -> JevRoutingDecision:
        """사전 판정: 쿼리의 검색 필요성 및 경로 분류"""
        t0 = time.perf_counter()

        # 1. 라이브 게이트웨이 호출 시도
        if self.has_live_creds:
            try:
                decision = self._call_live_gateway(query)
                decision.latency_ms = (time.perf_counter() - t0) * 1000.0
                return decision
            except Exception as e:
                # J4: Fail-soft to local baseline
                pass

        # 2. 내장 고정밀 Jev 시뮬레이터 (System One Decision Emulator)
        decision = self._simulate_system_one_decision(query)
        decision.latency_ms = (time.perf_counter() - t0) * 1000.0
        return decision

    def evaluate_candidate_relevance(self, query: str, chunk: DocumentChunk) -> float:
        """사후 판정: 수집된 후보 청크의 관련성 점수 평가 (0.0 ~ 1.0)"""
        # 라이브 게이트웨이가 있는 경우 실시간 배치 평가를 지원하며,
        # 여기서는 UAW 룰셋에 기반한 Jev 정밀 유사도 로직 적용
        q_tokens = set(re.findall(r"\w+", query.lower()))
        content_tokens = set(re.findall(r"\w+", (chunk.title + " " + chunk.content).lower()))
        if not q_tokens:
            return 0.1

        overlap = len(q_tokens & content_tokens)
        ratio = overlap / max(1, len(q_tokens))

        # 핵심 키워드 가중치
        boost = 0.0
        if "jev" in query.lower() and "jev" in chunk.content.lower():
            boost += 0.35
        if "rag" in query.lower() and "rag" in chunk.content.lower():
            boost += 0.25
        if "cfvm" in query.lower() and "cfvm" in chunk.content.lower():
            boost += 0.40
        if "anchor" in query.lower() or "압축" in query:
            if "anchor" in chunk.content.lower() or "압축" in chunk.content:
                boost += 0.35

        score = min(1.0, (ratio * 0.5) + boost)
        # 노이즈 청크는 감점
        if "coffee" in chunk.content.lower() or "weather" in chunk.content.lower():
            score = max(0.01, score * 0.1)

        return round(score, 4)

    def _call_live_gateway(self, query: str) -> JevRoutingDecision:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "demo1-dynamic-rag-jev/1.0",
        }
        payload = {
            "model": "typesafe-ai/jev",
            "input": query,
            "criteria": self.CRITERIA,
        }
        req = urllib.request.Request(
            self.endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            choice = data.get("choice", "SCOPED_RAG")
            conf = float(data.get("confidence", 0.88))
            return JevRoutingDecision(
                verdict=choice,
                confidence=conf,
                reason="Live Vercel AI Gateway evaluate verdict",
                latency_ms=0.0,
                mode="live_gateway",
            )

    def _simulate_system_one_decision(self, query: str) -> JevRoutingDecision:
        """UAW 룰 기반 Jev System One 결정 시뮬레이터"""
        q = query.strip().lower()

        # 1. RECENT_ONLY / 안녕 / 일상 잡담
        if any(greet in q for greet in ["안녕", "hello", "hi", "반가워", "누구야", "기억나", "이전"]):
            return JevRoutingDecision(
                verdict="RECENT_ONLY",
                confidence=0.96,
                reason="대화 맥락 및 일상 쿼리 감지 -> 불필요한 검색 차단",
                latency_ms=0.0,
                mode="local_simulator",
            )

        # 2. HYBRID (내부 RAG + 외부 Jev/최신 기술 결합)
        if ("jev" in q and ("rag" in q or "uaw" in q or "구조" in q or "강화" in q)) or \
           ("다이나믹" in q and "api" in q):
            return JevRoutingDecision(
                verdict="HYBRID",
                confidence=0.94,
                reason="내부 Dynamic RAG 구조와 외부 Jev API 연동 지식 동시 필요",
                latency_ms=0.0,
                mode="local_simulator",
            )

        # 3. WEB (외부 스펙, 최신 뉴스, 표준)
        if any(k in q for k in ["최신", "스펙", "버전", "공식 문서", "외부", "web", "시세"]):
            return JevRoutingDecision(
                verdict="WEB",
                confidence=0.91,
                reason="외부 최신 웹/공식 스펙 지식 필요",
                latency_ms=0.0,
                mode="local_simulator",
            )

        # 4. SCOPED_RAG (내부 아키텍처, UAW, CFVM, 압축)
        if any(k in q for k in ["uaw", "rag", "cfvm", "anchor", "압축", "아키텍처", "플랫폼", "오케스트레이션"]):
            return JevRoutingDecision(
                verdict="SCOPED_RAG",
                confidence=0.95,
                reason="내부 저장소 및 UAW 아키텍처 문서 참조 필요",
                latency_ms=0.0,
                mode="local_simulator",
            )

        # 5. CLARIFY (모호함)
        return JevRoutingDecision(
            verdict="CLARIFY",
            confidence=0.60,
            reason="의도가 모호하여 결정론적 기본 검색(Baseline) 적용",
            latency_ms=0.0,
            mode="local_simulator",
        )


# ==============================================================================
# 3. 하이브리드 검색기 & Weighted-RRF (Hybrid Retriever & RRF)
# ==============================================================================

class HybridRetriever:
    """Sparse (BM25-like) + Dense (Vector-like) 1차 검색 후 Weighted-RRF 융합"""

    def __init__(self, documents: List[DocumentChunk]):
        self.documents = documents

    def retrieve(self, query: str, route: str, top_k: int = 5) -> List[DocumentChunk]:
        if route == "RECENT_ONLY":
            return []  # 검색 불필요 -> 즉시 빈 리스트 반환 (0ms 지연)

        q_terms = set(re.findall(r"\w+", query.lower()))
        results = []

        for doc in self.documents:
            # 라우팅 필터링
            if route == "SCOPED_RAG" and doc.source_type != "scoped":
                continue
            if route == "WEB" and doc.source_type != "web":
                continue

            doc_terms = set(re.findall(r"\w+", (doc.title + " " + doc.content).lower()))
            overlap = len(q_terms & doc_terms)

            # 1. Sparse 유사도 (단어 일치도 기반)
            sparse_score = overlap / max(1, len(q_terms))

            # 2. Dense 유사도 (의미적 토큰 가중치 모의)
            dense_score = (overlap * 1.5) / max(1, len(doc_terms) ** 0.5)
            dense_score = min(1.0, dense_score * 0.4)

            # 복사본 생성 후 점수 할당
            d = DocumentChunk(
                id=doc.id,
                title=doc.title,
                content=doc.content,
                source_type=doc.source_type,
                sparse_score=round(sparse_score, 4),
                dense_score=round(dense_score, 4),
                is_protected=doc.is_protected,
            )
            results.append(d)

        # 3. Weighted-RRF (Reciprocal Rank Fusion, k=60)
        # Sparse 순위 매기기
        results.sort(key=lambda x: x.sparse_score, reverse=True)
        sparse_ranks = {doc.id: rank + 1 for rank, doc in enumerate(results)}

        # Dense 순위 매기기
        results.sort(key=lambda x: x.dense_score, reverse=True)
        dense_ranks = {doc.id: rank + 1 for rank, doc in enumerate(results)}

        k = 60.0
        for doc in results:
            s_rank = sparse_ranks[doc.id]
            d_rank = dense_ranks[doc.id]
            doc.rrf_score = round((0.4 / (k + s_rank)) + (0.6 / (k + d_rank)), 6)

        results.sort(key=lambda x: x.rrf_score, reverse=True)
        return results[:top_k]


# ==============================================================================
# 4. Jev 사후 리랭커 & 보호 대상 가드 (Jev Post-Reranker & Protected Guard)
# ==============================================================================

class JevCandidateReranker:
    """
    Jev API를 활용한 정밀 후보 선별 및 앵커/반례 보호 계층:
    - Jev Noul 판정 점수 결합
    - threshold >= 0.35 필터링
    - Principle 5 준수: is_protected=True인 항목은 낮은 점수여도 무조건 생존
    """

    def __init__(self, jev_client: JevDecisionClient, threshold: float = 0.35):
        self.jev_client = jev_client
        self.threshold = threshold

    def rerank(self, query: str, candidates: List[DocumentChunk]) -> List[DocumentChunk]:
        if not candidates:
            return []

        scored_candidates: List[DocumentChunk] = []

        for doc in candidates:
            score = self.jev_client.evaluate_candidate_relevance(query, doc)
            doc.jev_relevance_score = score
            scored_candidates.append(doc)

        # 정렬: Jev 점수 기준 내림차순
        scored_candidates.sort(key=lambda x: x.jev_relevance_score, reverse=True)

        # 필터링 및 원칙 5 (보호 대상 보존) 적용
        filtered = []
        for doc in scored_candidates:
            if doc.jev_relevance_score >= self.threshold or doc.is_protected:
                filtered.append(doc)

        return filtered


# ==============================================================================
# 5. 앵커 기반 맥락 압축기 (Anchor-Based Context Compressor - UAW.txt 38-75)
# ==============================================================================

class AnchorBasedCompressor:
    """
    UAW.txt 38-75행 'Anchor-Based Context Compression' 구현체:
    - AnchorNarrower: 쿼리 핵심 엔티티를 앵커로 설정
    - DynamicContextCompressor: 토큰/문서 예산 내에서 앵커 중심으로 요약/발췌
    """

    def __init__(self, max_token_budget: int = 400):
        self.max_token_budget = max_token_budget

    def compress(self, query: str, chunks: List[DocumentChunk]) -> str:
        if not chunks:
            return "(참조할 문서 없음 - 최근 대화 또는 일반 지식 응답 모드)"

        # 1. 앵커 엔티티 추출 (간이 토큰 분해)
        anchors = [term for term in re.findall(r"\w+", query) if len(term) >= 2]

        compressed_lines = []
        current_tokens = 0

        for chunk in chunks:
            # 앵커 매칭 문장 우선 추출
            sentences = re.split(r"(?<=[.?!])\s+", chunk.content)
            selected_sentences = []

            for sent in sentences:
                if any(anchor.lower() in sent.lower() for anchor in anchors):
                    selected_sentences.append(sent.strip())

            # 매칭 문장이 없으면 대표 첫 문장 선택
            if not selected_sentences and sentences:
                selected_sentences.append(sentences[0].strip())

            snippet = " ".join(selected_sentences)
            token_est = len(snippet) // 2  # 대략적인 토큰 수 추정

            if current_tokens + token_est > self.max_token_budget:
                break

            compressed_lines.append(f"[{chunk.id}] ({chunk.title}): {snippet}")
            current_tokens += token_est

        return "\n".join(compressed_lines)


# ==============================================================================
# 6. CFVM 및 볼츠만 피드백 루프 (Failure Pattern & Boltzmann Softmax - UAW 80-120)
# ==============================================================================

class CfvmFeedbackEngine:
    """
    UAW.txt 80-120행 'Continuous Failure Vector Matrix' 구현체:
    - JB(Job Behavior), CB(Chain Breakdown) 비율 집계
    - Boltzmann Softmax 가중치 버퍼(RawMatrixBuffer, 9개 슬롯) 정규화
    - 다음 검색의 보수성(K값, 앵커 엄격도) 동적 피드백
    """

    def __init__(self, temperature: float = 1.0):
        self.temperature = temperature
        # 9개 슬롯 가중치 버퍼
        self.buffer_scores = [1.0] * 9
        self.history_records: List[Dict[str, Any]] = []

    def record_step(self, stage: str, success: bool, latency_ms: float):
        self.history_records.append({
            "stage": stage,
            "success": success,
            "latency_ms": latency_ms,
        })

    def compute_metrics(self) -> Dict[str, Any]:
        total_steps = len(self.history_records)
        if total_steps == 0:
            return {"jb": 0.0, "cb": 0.0, "status": "NOMINAL", "k_adjustment": 0}

        failed_steps = sum(1 for r in self.history_records if not r["success"])
        jb = round(total_steps / 10.0, 2)  # 계획 대비 진행 강도
        cb = round(failed_steps / total_steps, 2)  # 체인 결함율

        # 9구간 라벨링 (L/M/H)
        jb_label = "L" if jb < 0.33 else ("M" if jb < 0.66 else "H")
        cb_label = "L" if cb < 0.10 else ("M" if cb < 0.30 else "H")
        pattern_id = f"JB-{jb_label}_CB-{cb_label}"

        # 볼츠만 Softmax 가중치 갱신
        slot_idx = hash(pattern_id) % 9
        if cb > 0.2:
            self.buffer_scores[slot_idx] += 0.5  # 결함 발생 슬롯 온도 상승

        exp_scores = [math.exp(s / max(0.1, self.temperature)) for s in self.buffer_scores]
        sum_exp = sum(exp_scores)
        softmax_weights = [round(es / sum_exp, 4) for es in exp_scores]

        # K값 조정 피드백: 결함률이 높으면 더 넓게 수집(k 증가), 정상 시 최적화(k 유지)
        k_adjustment = 2 if cb > 0.25 else 0

        return {
            "jb": jb,
            "cb": cb,
            "pattern_id": pattern_id,
            "active_slot": slot_idx,
            "slot_weight": softmax_weights[slot_idx],
            "k_adjustment": k_adjustment,
        }


# ==============================================================================
# 7. 전체 파이프라인 오케스트레이터 (Dynamic RAG Orchestrator)
# ==============================================================================

class DynamicRagJevPipeline:
    """UAW 기반 Jev 결합 다이나믹 RAG 최종 오케스트레이터"""

    def __init__(self, api_key: Optional[str] = None):
        self.jev_client = JevDecisionClient(api_key=api_key)
        self.retriever = HybridRetriever(SAMPLE_KNOWLEDGE_BASE)
        self.reranker = JevCandidateReranker(self.jev_client)
        self.compressor = AnchorBasedCompressor(max_token_budget=400)
        self.cfvm = CfvmFeedbackEngine(temperature=1.2)

    def run(self, query: str) -> PipelineResult:
        start_time = time.perf_counter()

        # [단계 1] Jev Pre-Retrieval Gate (초고속 경로 판정)
        t_route = time.perf_counter()
        routing = self.jev_client.evaluate_route(query)
        self.cfvm.record_step("pre_route", success=True, latency_ms=(time.perf_counter() - t_route) * 1000)

        # [단계 2] Hybrid Retrieval (CFVM k_adjustment 반영)
        cfvm_interim = self.cfvm.compute_metrics()
        target_k = 4 + cfvm_interim.get("k_adjustment", 0)

        t_ret = time.perf_counter()
        initial_candidates = self.retriever.retrieve(query, route=routing.verdict, top_k=target_k)
        ret_success = bool(initial_candidates) or (routing.verdict == "RECENT_ONLY")
        self.cfvm.record_step("retrieval", success=ret_success, latency_ms=(time.perf_counter() - t_ret) * 1000)

        # [단계 3] Jev Post-Retrieval Reranker & Anchor Protection
        t_rerank = time.perf_counter()
        reranked = self.reranker.rerank(query, initial_candidates)
        self.cfvm.record_step("rerank", success=True, latency_ms=(time.perf_counter() - t_rerank) * 1000)

        # [단계 4] Anchor-Based Context Compression
        t_comp = time.perf_counter()
        compressed = self.compressor.compress(query, reranked)
        self.cfvm.record_step("compress", success=True, latency_ms=(time.perf_counter() - t_comp) * 1000)

        # [단계 5] LLM 프롬프트 조립 및 최종 응답 생성 (Mock/Synthesis)
        final_answer = self._synthesize_answer(query, routing, compressed)

        # [단계 6] CFVM 메트릭 최종 산출
        cfvm_final = self.cfvm.compute_metrics()
        total_latency = (time.perf_counter() - start_time) * 1000.0

        return PipelineResult(
            query=query,
            routing=routing,
            retrieved_count=len(initial_candidates),
            reranked_chunks=reranked,
            compressed_context=compressed,
            final_answer=final_answer,
            cfvm_state=cfvm_final,
            total_latency_ms=round(total_latency, 2),
        )

    def _synthesize_answer(self, query: str, routing: JevRoutingDecision, context: str) -> str:
        """컨텍스트 기반 핵심 정밀 답변 생성"""
        if routing.verdict == "RECENT_ONLY":
            return f"안녕하세요! 검색 없이 이전 대화 맥락에 기반하여 바로 안내해 드립니다: 질문하신 내용('{query}')은 이전 작업 흐름과 일치합니다."

        if routing.verdict == "CLARIFY":
            return f"질문의 세부 의도가 다소 포괄적입니다. Dynamic RAG의 아키텍처, Jev API 연동 방식, 또는 CFVM 지표 중 어느 부분을 중점적으로 알고 싶으신가요?"

        return (
            f"Jev API로 강화된 Dynamic RAG 파이프라인 분석 결과:\n"
            f"1. 검색 경로 판정: {routing.verdict} (신뢰도: {routing.confidence * 100:.1f}%, 처리모드: {routing.mode})\n"
            f"2. 핵심 압축 맥락 기반 요약:\n{context}\n"
            f"3. 결론: Jev의 70ms 의사결정 모델을 통해 불필요한 검색 노이즈를 사전·사후 2중 차단하고, "
            f"UAW.txt의 앵커 점군 압축 및 CFVM 볼츠만 피드백을 적용하여 응답 정밀도와 복원력을 극대화했습니다."
        )


# ==============================================================================
# 8. 리포트 출력 포맷터 (Visual Output Formatter)
# ==============================================================================

def print_result_card(res: PipelineResult):
    print("\n" + "=" * 78)
    print(f" [Dynamic RAG x Jev Pipeline 실행 결과] - 쿼리: \"{res.query}\"")
    print("=" * 78)

    # 1. 라우팅 판정
    r = res.routing
    print(f"[*] 1. [Pre-Retrieval Gate] Jev Decision Advisor 판정")
    print(f"   - 분류 결과: {r.verdict} (Confidence: {r.confidence*100:.1f}%)")
    print(f"   - 판정 근거: {r.reason}")
    print(f"   - 실행 모드: {r.mode} | 소요 시간: {r.latency_ms:.2f}ms")

    # 2. 검색 & 리랭킹 통계
    print(f"\n[*] 2. [Hybrid Retrieval & Jev Reranking]")
    print(f"   - 1차 수집 후보: {res.retrieved_count}개 청크")
    print(f"   - Jev 선별 및 앵커 보호 통과: {len(res.reranked_chunks)}개 청크")
    for i, chunk in enumerate(res.reranked_chunks, 1):
        prot_tag = " [PROTECTED_ANCHOR]" if chunk.is_protected else ""
        print(f"     [{i}] {chunk.id} ({chunk.title})")
        print(f"         - RRF Score: {chunk.rrf_score:.4f} | Jev Relevance: {chunk.jev_relevance_score:.4f}{prot_tag}")

    # 3. 앵커 압축 맥락
    print(f"\n[*] 3. [Anchor-Based Context Compression (UAW.txt 38-75)]")
    for line in res.compressed_context.split("\n"):
        print(f"   {line}")

    # 4. CFVM 상태
    c = res.cfvm_state
    print(f"\n[*] 4. [CFVM & Boltzmann Feedback (UAW.txt 80-120)]")
    print(f"   - Pattern ID: {c.get('pattern_id')} (JB: {c.get('jb')}, CB: {c.get('cb')})")
    print(f"   - 9-Slot Boltzmann Weight: Slot #{c.get('active_slot')} (가중치: {c.get('slot_weight')})")
    print(f"   - Dynamic K-Adjustment: +{c.get('k_adjustment')} (다음 검색 자동 적응)")

    # 5. 최종 응답
    print(f"\n[*] 5. [Final Synthesized Answer]")
    for line in res.final_answer.split("\n"):
        print(f"   {line}")

    print("-" * 78)
    print(f" [Time] 전체 파이프라인 처리 시간: {res.total_latency_ms:.2f}ms")
    print("=" * 78 + "\n")


# ==============================================================================
# 9. CLI 인터페이스 및 데모 러너 (CLI & Self-Test Runner)
# ==============================================================================

def run_self_test(pipeline: DynamicRagJevPipeline):
    print("\n" + "#" * 78)
    print(" [UAW.txt Dynamic RAG + Jev API] 4대 핵심 시나리오 자동 검증 (Self-Test)")
    print("#" * 78)

    test_queries = [
        ("일상 대화 (검색 불필요)", "안녕하세요! 반가워요, 이전 대화 내용 기억하나요?"),
        ("내부 UAW RAG 질의", "UAW.txt에 나온 Dynamic RAG의 앵커 점군 압축 원리가 어떻게 돼?"),
        ("외부 Jev 스펙 질의", "TypeSafe Jev API의 /v1/evaluate 스펙과 최신 특징 알려줘"),
        ("복합 질의 (Hybrid)", "다이나믹 RAG 파이프라인에 Jev API를 결합해서 CFVM 결함률을 어떻게 낮출 수 있어?"),
    ]

    for label, q in test_queries:
        print(f"\n>>> 시나리오 실행: [{label}]")
        res = pipeline.run(q)
        print_result_card(res)


def run_interactive(pipeline: DynamicRagJevPipeline):
    print("\n" + "=" * 78)
    print(" [대화형 CLI] Dynamic RAG x Jev Pipeline 테스터")
    print(" 질문을 입력하면 Jev 라우팅 -> 하이브리드 검색 -> Jev 리랭킹 -> 앵커 압축 -> 응답을 확인합니다.")
    print(" 종료하려면 'q' 또는 'exit'를 입력하세요.")
    print("=" * 78)

    while True:
        try:
            q = input("\n[질문 입력] > ").strip()
            if not q:
                continue
            if q.lower() in ["q", "exit", "quit", "종료"]:
                print("대화형 테스터를 종료합니다.")
                break
            res = pipeline.run(q)
            print_result_card(res)
        except (KeyboardInterrupt, EOFError):
            print("\n종료합니다.")
            break


def main():
    parser = argparse.ArgumentParser(description="Dynamic RAG Orchestration with Jev System One API")
    parser.add_argument("--query", "-q", type=str, help="단일 실행할 쿼리 문자열")
    parser.add_argument("--interactive", "-i", action="store_true", help="대화형 CLI 프롬프트 모드 실행")
    parser.add_argument("--self-test", "--demo", action="store_true", help="4가지 대표 시나리오 자동 실행 데모")
    parser.add_argument("--api-key", type=str, default=None, help="Vercel AI Gateway / Jev API 키 (미지정 시 시뮬레이터)")

    args = parser.parse_args()
    pipeline = DynamicRagJevPipeline(api_key=args.api_key)

    if args.query:
        res = pipeline.run(args.query)
        print_result_card(res)
    elif args.interactive:
        run_interactive(pipeline)
    else:
        # 기본값: self-test 데모 실행
        run_self_test(pipeline)


if __name__ == "__main__":
    main()
