# Campaign Brief: AbandonWareAi 레거시 전면 재평가 및 진보적 적응형 아키텍처 고도화

- **Campaign ID**: `agy-adaptive-arch-20261206`
- **Fleet Manifest**: `data/agent-handoff/devin-fleet/agy-5455ddf803b739a9b8687c6b.fleet-progress.json`
- **Repository / Branch**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart`
- **Directive Reference Commit**: `fec34fa862a0dd3451d91be8acd33d43d9994488`
- **Pinned Live Baseline Commit**: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (+447 commits ahead of `fec34fa8`, plus verified `agy-codex-chat-20261206` working-tree deltas preserved intact)
- **Active Peer Fence**: `rule-breaker/**` (`tg-rb-v3-*` live leases — strictly off-limits).

## 1. 핵심 철학 및 6대 역량 목표
단순 안정성·회피형 가드레일을 거부하고, 답변 능력을 확장하면서 안정성을 확보한다:
1. **진보성**: 레거시 관성 탈피, 대안 경쟁을 통한 우월 메커니즘 채택 (`KEEP` / `REFINE` / `CONSOLIDATE` / `DECOUPLE` / `REPLACE` / `RETIRE_CANDIDATE`).
2. **답변 능력**: 근거가 불완전하거나 복합적인 질문에서도 확인된 범위의 실질적 답변 제공 + 미확인 범위 투명 분리.
3. **적응성**: 질문 성격·근거 상태·위험도·복잡도 기반 동적 실행 예산 및 경로 제어(단순 질문 정숙·저비용, 복합 질문 다단계 확장).
4. **개선성**: 일회성 예외 하드코딩 지양, 계약 위반 지점 관측·격리 실험·회귀 자산화(`selfimprove` 실험과 운영 정책 자동 변경 분리).
5. **예외 처리성**: 10대 실패 유형별 원인 맞춤형 복구(단순 재시도/무조건 상위 모델 호출/순환 폴백 금지, 401/403/429 무재시도).
6. **근거 신뢰성**: ALCE 스타일 주장-출처 정합성(Citation Recall & Precision) 및 9단계 근거 계보(`retrieved -> usable -> prompt -> citable -> claims -> supported -> accuracy -> freshness -> completeness`) 검증.

## 2. 초기 실측으로 포착된 핵심 구조 결함 후보 (검증·반박 대상)
- **H1 (`PROMOTION_EVIDENCE_GAP`)**: 라이브 영수증(`live-w2-dev-receipt.json`, `uaw-followup-20261129-public-receipt.json`)에서 `retrievedCount=3~5`, `promptEvidenceCount=3~5`임에도 `promptCitableCount=0`, `finalPublicCount=0`으로 탈락하여 답변이 과소 공개되거나 불충분 안내로 후퇴함 (`RagEvidenceAttributionService`, `CitationGate`, `ChatWorkflow` 경계).
- **H2 (CitationGate·Retriever 다중 중복 및 비활성 잔존)**: `main/java` 내 `CitationGate.java` 5종(`lms.service.guard`, `lms.guard`, `abandonware.ai.gates`, `abandonware.ai.agent.integrations.guard`, `nova.protocol.guard`), `HybridRetriever.java` 2종, `ContextOrchestrator`(`Overdrive`/`AnchorNarrower`) vs `DynamicContextCompressor` 공존으로 책임 경계가 불투명함.
- **H3 (`FactVerifierService` 전량 폐기·과잉 차단 경향)**: 일부 주장만 근거가 부족하거나 일반 개념 설명이 가능한 저위험 질문에서도 어휘/엔티티 게이트 또는 메타 판정 불일치 시 확인된 부분 답변까지 차단되거나 보수적 안내문으로 치환되는 경로 점검 필요.
- **H4 (동적 제어 진동 및 중복 실행 이벤트)**: 단일 RAG 턴에서 `SEARCH_STARTED` 중복 방출, 검색 확장→압축 손실→검증 실패→재검색 사이클의 요청 단위 상태 전이/예산 상한 계약 정제 필요.
- **H5 (GraphRAG 활성 및 구절 단위 계보 정밀도)**: 관계형 질문에서 `graphRetrievedCount=0` 미활성 구간 및 동일 URL 내 타 구절 오집계(`graphDeliveredCount`) 문제 정밀화 필요.

## 3. 가드레일 (고정 불변)
- `git commit/push/reset/clean/checkout` 금지 · `.env`/`.secrets`/`auth.json` 열람 금지 · 유료 API/클라우드/Ultrafast 전환 금지 · 401/403/429 자동 재시도 0 · Java 17 / Spring Boot 기존 버전 / LangChain4j `1.0.1` 고정 · 타 에이전트 활성 리스(`rule-breaker/**`) 절대 침범 금지.
