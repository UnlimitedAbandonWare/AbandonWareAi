# AbandonWareAi GPT Pro · DOT(UnlimitedAbandon) · Codex Web 시너지 피드 (2단계 상세 기억)

> **자동 동기화 금지 경계**: GitHub 커밋/푸시만으로 ChatGPT GPT Pro Web Memory나 DOT 내부 메모리가 자동 갱신되지 않는다. 새 웹 세션이나 학습 세션을 열 때는 아래 진입 블록과 정본 링크를 함께 제공한다. (비밀값·로컬 사용자 경로·내부 세션 원문 제외)

---

## 1. GPT Pro 심층 분석 진입 블록 (GitHub Connector / 고정 SHA 조회용)

```text
저장소: UnlimitedAbandonWare/AbandonWareAi (작업 브랜치: codex/owned-runtime-browser-restart)
우선 열람(1단계): .ai-context/INDEX.md, docs/kb/GITHUB_MEMORY_HUB.ko.md
상세 판단(2단계): docs/kb/historical-dev-knowledge-catalog.json, docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md
공유 컨텍스트 스냅샷: ai-context/codex/owned-runtime-browser-restart (INDEX.md / LATEST.md / DELTA.json)

요청 규칙:
1. main 스냅샷과 작업 브랜치를 혼동하지 말고, 읽은 브랜치와 소스 커밋 SHA를 보고서에 먼저 기록할 것.
2. 기존 판단 재검증 시 아래 반례/조건을 전제로 분석할 것:
   - BM25/RRF(84질의): Dense Recall@10 95.24%/MRR 0.8161 vs 동일비중 RRF 94.05%/0.6964(6W/29L/49T), Lucene 단독 복구 0건 -> 보류(docs/rag_sparse_status.md).
   - Pinecone 60섹션 일괄 업서트: 회귀 60문항 Jaccard 0.0833(1위 유지 3/60) 붕괴 -> 전량 철회(docs/kb/historical-dev-knowledge-catalog.json#HK-202612-KB-60-BULK-UPSERT-RETRACTION).
   - 콜드 git log 회상: 201ms -> 7,672ms(38배 악화) -> 정적 카탈로그(Git 0회) 채택.
3. 제안의 긍정·부정·반례(Self-Ask)와 재검증 조건을 함께 반환할 것.
```

---

## 2. DOT(UnlimitedAbandon) 기술 학습 · 면접 · 포트폴리오 검증 요약

> 상세 원본(로컬/후보 포함): `docs/portfolio/GITHUB_CONTEXT.ko.md`, `TECHNICAL_ASSETS.ko.md`, `INTERVIEW_POINTS.ko.md`, `SOURCE_ISSUES.ko.md`, `EVIDENCE_INDEX.ko.md`.

### 핵심 면접 스토리라인 (과장 금지 · 반례 동시 제시)
1. **답변별 `[W1]` 출처 계보 및 이력 복원** (`ChatApiController` → `ChatWorkflow` → `AnswerExecutionTrace`)
   - *방어 포인트*: 검색 결과 건수가 아니라 "어떤 답변의 어떤 문장이 어느 원본 문서·리비전에 귀속되는지"를 추적한다.
   - *정직한 반례*: 동일 `[W1]` 마커/문서 교체 시 서버 전달 수 집계(`ChatApiController`)와 JS 평문 폴백(`chat-evidence-graph.js`)의 경계 반례가 존재해 후보 패치(`12/12` Node PASS)와 공개 기준(`6 PASS / 2 FAIL`)을 구분해 설명한다.
2. **권한·원본 리비전 결합 GraphRAG 및 종단 경로 압축 보존** (`KnowledgeGraphHandler` · `Neo4jKnowledgeGraphClient` · `DynamicContextCompressor`)
   - *방어 포인트*: 문서 삭제·동의 철회 뒤 오래된 그래프 간선을 쓰지 않도록 시드/간선/최종 hit을 요청 권한으로 재검증하고, 유일 종단 경로를 개수 cap 절단과 분리 보존한다.
   - *재검증 경계*: `RETRIEVAL_KG_NEO4J_ENABLED`는 기본 비활성 조건부 기능이며, 실모델 최종 2-hop 인용 E2E는 별도 수락 항목이다.
3. **검색·저장 계층의 정량적 실패 경험과 철회 판단**
   - **`[현재 비교 가능]` BM25/RRF 84질의 오프라인 재현**: Dense `0.8161` vs RRF `0.6964`(6승 29패 49무)로 도입 보류 결정; Pinecone `cosine` 인덱스에 `sparse` 직접 결합 불가(`dotproduct` 필요) 확인.
   - **`[현재 비교 가능]` Pinecone 60섹션 일괄 업서트 철회**: 전용 38문항 Recall@10 `0.7895` 달성에도 회귀 60문항 `Jaccard 0.0833`·P95 `1,111.5ms → 1,319.1ms` 저하를 실측하고 즉시 전량 철회(`Jaccard 1.0000` 복구).
   - **`[과거 참고 전용]` Orchestra 저장소 ADR (`550d71f0`)**: 2,020건 합성 벤치마크에서 SQLite WAL(`10.317ms`)이 JSON(`350.130ms`)보다 빠름에도, 다중 에이전트 복구·원자적 교체를 위해 파일별 JSON을 의도적 트레이드오프로 선택.
4. **G2 기한 차단 & 개발 에이전트 중복 제거**
   - `FastPathRouter` 생성 직전 소진 차단(독립 fixture `7/7`), `agent_method_policy` 전환 비용 불변성(`4/4`), `trace_reuse_index.py` 중복 태스크 `618/1,417` 탐지 및 SHA-256 검증 기반 `DIRECT_REUSE`.

---

## 3. 자동 생성된 8대 기억 신호 최신 요약 (`dev_knowledge_catalog.py export-synergy`)

- 정본 카탈로그: `docs/kb/historical-dev-knowledge-catalog.json` (`44`개 `HK-*` + 가상 프로젝션 `CDR` = `51`건, 시크릿 0건)

### 1. 기술적 기억 (구현 구조·메커니즘)
- **HK-202612-GITHUB-3TIER-EXTERNAL-MEMORY** (`IMMEDIATE_REUSE`): 1단계 핵심 기억(`GITHUB_MEMORY_HUB.ko.md`, `.ai-context/INDEX.md`) → 2단계 상세 기억(`historical-dev-knowledge-catalog.json`, `CDR-01..09`, `DOT_AND_GPTPRO_SYNERGY_FEED.ko.md`) → 3단계 원본 근거 연결.
- **HK-202612-BM25-SPARSE-RRF-DEFER** (`IMMEDIATE_REUSE`): 84질의 재현 Dense Recall@10 `95.24%`·MRR `0.8161` vs RRF `94.05%`·`0.6964`, Lucene 단독 복구 `0` → 보류 (`docs/rag_sparse_status.md`, `CDR-01`).
- **HK-202612-PINECONE-COSINE-SPARSE-GUARD** (`FAILURE_LESSON_PRESERVE`): `PineconeVectorStoreAdapter` cosine 인덱스 계약 vs 단일 인덱스 dense+sparse `dotproduct` 필수.

### 2. 판단 기억 (채택·보류·철회 이유 및 조건)
- **HK-202612-TRACE-REUSE-618-DEDUPE** (`IMMEDIATE_REUSE`): 89플랜 1,417태스크 중 618건 중복 탐지 → 대소문자/공백/SHA-256 일치 시만 `DIRECT_REUSE`.
- **HK-202612-BM25-SPARSE-RRF-DEFER** (`IMMEDIATE_REUSE`): 재검증 조건 = 버전·접근 범위 정렬 색인 + `>=30` 독립 트리거 질의(Recall/MRR/인용/P95/비용 동시 입증).
- **CDR-09** (`IMMEDIATE_REUSE`): Progressive `SKILL.md`, 2MiB UAW tail scan, `<=1600B` 선택적 근거 주입.

### 3. 정량 기억 (성능 측정·비교 조건)
- **HK-202612-KB-60-BULK-UPSERT-RETRACTION** (`FAILURE_LESSON_PRESERVE`): 60섹션 적재 후 `Jaccard 0.0833`, 기존 1위 `3/60` → 전량 철회(`Jaccard 1.0000`).
- **HK-DORMANT-SELFASK-AND-REFINER** (`ADAPT_FOR_CURRENT`): 2026-12-06 오프라인 4원 비교 `2/12 → 12/12` (unseen `2/6 → 6/6`), 라이브 승격 전 기본 비활성 유지.
- **HK-202610-ORCHESTRA-JSON-VS-SQLITE** (`IMMEDIATE_REUSE`): SQLite WAL `10.317ms` vs JSON `350.130ms` (`2,020`건) 측정 근거.

### 4. 경험 기억 (반복 오류·검증된 해결책)
- **HK-202612-COLD-GIT-RECALL-38X-FAIL** (`FAILURE_LESSON_PRESERVE`): 콜드 `git log` 매 요청 호출 시 `201ms → 7,672ms`(38배 악화) → 정적 JSON 인메모리 조회로 대체.
- **HK-202609-JEV-RERANK-BOUNDARY** (`FAILURE_LESSON_PRESERVE`): 검색 필요성/복잡도 보조 및 후순위 재정렬 한정, 본문 생성·70ms 하드컷 금지.
- **HK-202612-RULE-SLIMMING-CONTEXT-PACK** (`IMMEDIATE_REUSE`): 상주 규칙 `3,077B → 1,176B`, `CONTEXT_PACK.md <= 12KB`.

### 5. 관계 기억 (클래스·파이프라인 연결)
- **HK-202612-CHAT-EVIDENCE-LINEAGE-PIPELINE**: `ChatApiController → ChatWorkflow → DynamicRetrievalHandlerChain → HybridRetriever → KnowledgeGraphHandler → PromptBuilder.build → AnswerExecutionTrace`.
- **HK-202612-GITHUB-3TIER-EXTERNAL-MEMORY**: `.ai-context/INDEX.md → docs/kb/GITHUB_MEMORY_HUB.ko.md → docs/kb/historical-dev-knowledge-catalog.json → dev_knowledge_catalog.py`.

### 6. 인계 기억 (완료·미완료·다음 실행 조건)
- **HK-202612-JOURNAL-COMMIT-LINK-GAP**: `verified 2,046건` 중 커밋 링크 `14건(0.68%)` 결함 해결(`--agent`/`Decision:`/`Report-Ref:`/`Metric-Delta:` 트레일러 전파).
- **HK-202612-TRACE-REUSE-618-DEDUPE**: `PENDING` / `DELIVERY_UNKNOWN`은 원 `runId` 유지·재관측, 중복 위임 금지.

### 7. 회귀 방지 기억 (오복원 위험·차단 기준)
- **HK-OBSOLETE-GROQ-API-RETIRED** / **HK-OBSOLETE-DUCKDUCKGO-RETIRED** / **HK-OBSOLETE-INACTIVE-SOURCESETS** (`app/src/main/java_clean`, `project/src/main/java` 편집 금지).
- **HK-202607-CITATION-CONTINUITY-RESCUE** (`b80aca05`) & **HK-202607-NEGATED-QUERY-GUARD** (`fabe35af`): 사이드 브랜치 회귀 테스트 이식 복원 후보.

### 8. 학습 기억 (면접·포트폴리오 검증 자산)
- **HK-202612-PORTFOLIO-INTERVIEW-DEFENSE-PACK**: Self-Ask 3노드(긍정·부정·반례) 기반 기술 면접 방어 카드 및 공개 vs 후보 경계 분리.
