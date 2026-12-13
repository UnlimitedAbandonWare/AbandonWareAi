# DEMO1-VECTOR-STORE-SYNERGY — 벡터 스토어 배합 최적화 및 점진적 성능 개선 규칙

> 상태: **ACTIVE** · 검증 기준선: 2026-12-13 (`codex/owned-runtime-browser-restart`)  
> 연계 정본: [DEMO1-EMBEDDING-API-FIRST.md](DEMO1-EMBEDDING-API-FIRST.md) · [DEMO1-LOCAL-FIRST-RAG.md](DEMO1-LOCAL-FIRST-RAG.md) · [DEMO1-GRAPH-RAG-HYBRID-SEAM.md](DEMO1-GRAPH-RAG-HYBRID-SEAM.md) · [DEMO1-JEV-RERANK-BOUNDARY.md](DEMO1-JEV-RERANK-BOUNDARY.md) · `CDR-01` · `CDR-03`

본 문서는 단일 벡터 DB나 알고리즘의 국소 점수보다 **전체 RAG 파이프라인 배합 효율·정합성·복구력**을 우선하기 위한 운영 규칙이다. 일회성 실패를 영구 금지로 만들지 않으며, 모든 제한에는 **적용 조건·근거·예외·재검증 기준**을 함께 남긴다.

---

## 1. 벡터 DB·검색 경로 변경 전 필수 확인

1. **지도·결정 근거 먼저 조회**: 넓은 소스 열람 전에 `python -B scripts/orch/know.py vector --json` 으로 최신 `CURRENT` 맵과 `CDR-*` 항목을 확인한다.
2. **활성 vs 휴면 경계 유지**: `retrieval.fusion.mode=rrf`(`application.properties:376`)는 융합 방식 선택 프로퍼티이며, 실제로 비활성화된 경로(메인 채팅 독립 BM25 `CDR-01`, `ONNX_ENABLED=false`, `RETRIEVAL_KG_NEO4J_ENABLED=false`, `RAG_LANGGRAPH_MODE=off`, `uaw.autolearn.enabled=false`, `vector.upstash.write-enabled=false`, `vector.dlq.enabled=false`, `vector.ingest-protection.enabled=false`)는 소스 기본값상 OFF를 유지한다(라이브 프로세스 실효 플래그 확인은 별도 `18180` 실행 검증 범위다).
3. **공유 직렬화·풀 상호작용 확인**: `FederatedEmbeddingStore`는 스토어당 1-허가(`Semaphore(1, true)`) + 타임아웃 워커 수(`timedOutWorkers > 0`이면 0ms 고속 펜스, 정상 대기 시 유휴 스토어 우선 2-패스 제출 후 공정 폴링)를 사용하며, `LangChainRAGService`는 4슬롯 `SynchronousQueue`(`vectorBudgetExecutor`)를 사용한다. 동일 스토어에 대해 같은 풀 내부에서 병렬 relaxation/팬아웃을 겹치지 않으며, 풀 포화(`RejectedExecutionException`) 시 호출 스레드 동기 우회 실행을 금지한다.
4. **기계적 리스/프리티지 게이트**: Java 17·Spring Boot·LangChain4j `1.0.1`·`@Value` 프로퍼티명·기존 공급자 클라이언트를 보존한다.

## 2. 호환성 검증 기준 (기존 구성 vs 신규 구성)

- **LangChain4j `1.0.1` `Filter` AST 일관성**: `topic` 추출은 `IsEqualTo` / `And` / `Or` / `Not` AST를 우선 순회하고, `Not(topic=X)` 또는 `Or(topic=A, sid=B)`·충돌 `And`는 `default` 라우트로 안전 폴백한다. 미등록 `Filter` 구현에만 사전 컴파일 정규식 폴백을 사용한다.
- **유사도 스케일 보존**: `[0.0, 1.0]` 코사인 정규화 스토어(`Pinecone`, `InMemory`)는 단일 스토어·다중 스토어 모두 원시 점수를 보존한다(`vector.federated.scoreCalibration=preserved_unit_range`). 비정규화 스토어(`score < 0` 또는 `score > 1`)만 해당 스토어 내부에서 min-max 스케일링한다.
- **메타데이터 키 계약**: 청크(`DocumentChunkingService`)와 인용 승격(`RagEvidenceAttributionService`) 간 `url` / `source_url` / `origin_url` 및 `parent_doc_id` / `doc_id` 키를 비파괴 투영(`Metadata.copy()`)으로 정합한다.

## 3. 임베딩·인덱스 데이터 정합성 보호

- **프로듀서 지문(`EmbeddingFingerprint`) 및 차원 잠금**: `EmbeddingStoreProducerFingerprint`와 `dimension_lock` 계약([DEMO1-EMBEDDING-API-FIRST.md](DEMO1-EMBEDDING-API-FIRST.md))에 따라 모델·차원이 불일치하면 교차 검색·혼합을 금지한다.
- **인덱스·스냅샷 보존**: 기존 Pinecone 인덱스·네임스페이스를 임의로 삭제하거나 재색인하지 않는다. 로컬 스냅샷/인제스트 체크포인트는 `VectorFlushOutcome.durable()` 및 `tmp -> bak -> ATOMIC_MOVE` 영수증이 확인된 경우에만 전진한다([subagent-resilience-and-common-verifier.md](../../.agents/rules/subagent-resilience-and-common-verifier.md)).
- **네임스페이스·권한 격리**: `sid` 필터(및 그래프/세션 범위)는 `docType` 완화 시에도 보존하며, 서로 다른 사용자·세션·네임스페이스 결과를 혼합하지 않는다.

## 4. 검색 성능과 최종 답변 근거 동시 검증

- **복합 지표 평가**: `Recall@K`, `MRR@10`, `nDCG@10`과 **P50/P95/P99 지연시간**, **중복 부모 청크 비율**, **고유 인용 가능 로케이터 수(`vectorCitableLocatorCount >= 2`)**, **컨텐션(`worker_unfinished`) 비율**을 함께 본다.
- **단일 지표 과신 금지**: 예컨대 동일 모델 `BiEncoderReranker` top-20 재임베딩은 Dense 단독 입력에서 `0/84` 순위 변화(`ΔMRR@10=0.0`)이면서 `p50 +1,770ms` / `p95 +2,039ms` 지연을 추가하므로 Dense 단독 경로에 무조건 적용하지 않고 이종(Web+KG+Vector) 혼합 후보에만 한정한다.
- **한계 명시 원칙**: 정답 qrels나 라이브 승인이 없는 `/chat` 종단 답변 정확도는 임의로 추정하지 않고 `NOT_RUN`과 범위를 기록한다.

## 5. 성능 역전 원인 분석 및 점진적 복구 절차

다음 10단계 순환으로 충돌을 격리하고 검증된 기존 개선은 보존한다.

1. 기존 구성 분석 → 2. 기준선 고정(SHA·벤치) → 3. 제한적 변경 → 4. 복합 지표 측정 → 5. 충돌 감지 → 6. 원인 분리(예: `Semaphore(1)` 자기충돌 vs 스코어 왜곡 vs 청크 독점) → 7. 후처리·예외 분리 → 8. 재검증 → 9. 조건부 채택 → 10. 근거 축적(`MAP.md` / `CDR`).

- 성능 역전이 발생해도 무관한 유효 패치를 일괄 롤백하지 않는다. 실패 조건(질문 유형·데이터 분포·공급자 상태)을 분리해 프로퍼티·라우팅 조건으로 격리한다.

## 6. 과거 성공 및 실패 기록의 재활용 조건

| 사례 | 과거 판정 | 재활성화 / 재검증 조건 |
| --- | --- | --- |
| 독립 Lucene BM25 + RRF(`CDR-01`) | 84쿼리 `MRR@10 0.8161 -> 0.6964` (`6W/29L/49T`), 0건 구조 → 보류 | 버전·권한이 정렬된 인덱스 + 30개 이상 독립 트리거 쿼리에서 Recall·MRR·P95·인용·비용 동시 개선 시 |
| 동일 모델 `BiEncoderReranker` top-20 | Dense 단독 `0/84` 변화, `p95 +2,039ms` → Dense 단독 비권장 | Web/KG/Vector **이종 후보** 혼합 후 `ChatRerankStep` 정밀 재정렬 시 |
| 공유 Pinecone 60-섹션 일괄 KB 적재 | heldout `Recall@5=0.7368`이나 60Q 회귀 Jaccard `0.0833` → 철회 | `sid`/`docType`/shadow 네임스페이스 격리 + 회귀 60Q 유지율 게이트 통과 시 |

## 7. 조건부 활성화, 비활성화 및 예외 분리 기준

- **우선 단계 충족 단락(`minMatches`)**: 1차 `sid + docType` 필터 결과가 `docTypeFilterMinMatches` 이상이면 후속 완화 쿼리를 생략해 원격 호출·지연을 절감한다.
- **부모 문서 다양성 상한(`vector.retrieval.max-chunks-per-doc`, 기본 `2`)**: 1패스에서 동일 부모 문서(`parent_doc_id` / `doc_id` / `url`, 단 범용 `"KB"` 라벨 제외) 청크를 상한까지 뽑고, 후보 부족 시 2패스에서 지연 후보를 백필(backfill)해 단일 문서 질문의 Recall 손실을 `0`으로 유지한다.
- **예외 클래스 분리(재시도 루프 금지)**:
  - `401 / 403`: 영구 인증/권한 차단 래치(자동 재시도 0).
  - `429`: 쿨다운·서킷 오픈 + 제로히트 캐시 오염 방지(`zeroCacheable=false`).
  - 시간예산 초과 / `worker_unfinished`: 부모 `TimeBudget` 상속 및 미확인 텔레메트리 오염 방지.
  - 차원·지문 불일치: 교차 검색 스킵 + 명시적 진단 trace.

## 8. 회귀 방지 검증 게이트

벡터 스토어·검색 경로 수정 후 다음 검사를 함께 실행한다.
- Java 단위·조합 시너지: `FederatedEmbeddingStoreTest`, `VectorStoreCombinationSynergyTest`, `EmbeddingStoreProducerFingerprintTest`, `ChatVectorRetrievalStepTest`
- 정량 벤치·계수 회귀: `python -B scripts/vector_store_synergy_bench.py` + `python -B -m pytest scripts/test_vector_store_synergy_bench.py`
- 정적 가드: `python -B scripts/embed_provider_order_guard.py`, `python -B scripts/orch/know.py vector --json`, `python -B scripts/doc_tier_check.py`

## 9. 근거 축적 및 후속 재사용

- 새로운 배합 실험·수치 근거는 `data/agent-handoff/<campaign>/MAP.md`의 JSON 프론트매터(`verified_at`, 소문자 `sources[].path`, `sha12`)와 `configs/decision-rationale-registry.json` 후보 JSON으로 남겨 후속 에이전트가 `know.py`에서 즉시 발견하게 한다.
