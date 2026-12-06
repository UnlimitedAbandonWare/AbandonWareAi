# Group C-3 — GraphRAG hop / lineage audit

## 결론 (3 lines)
1. `graphRetrievedCount=0`은 GraphRAG 미실행을 뜻하지 않는다. 현재 값은 KG retrieval이 아니라 `ChatRelationEvidenceStep`의 웹 후속 검색 순증분이며, fixed/seeded KG 카운트는 별도 키에만 남는다.
2. `graphDeliveredCount`는 lane 추정 대신 exact join을 쓰도록 개선됐지만, join key가 positional marker라 같은 URL 다중 구절·중복 row·부분 필터를 안정적으로 세지 못한다.
3. seeded-hop의 authority/deadline 계약은 KEEP, 관계 그래프 준비와 lineage metric은 REFINE, 죽은 legacy/unscoped 및 정적 probe KG는 RETIRE_CANDIDATE다. passage-ID lineage binding이 필요하다.

## 범위와 방법
- 분석 전용이다. 제품/스크립트 수정, Gradle, 서버 재시작, 유료 API 호출, `.env`/secret 접근, git write를 하지 않았다.
- 입력: `KnowledgeGraphHandler.java` 2종, `ChatRelationEvidenceStep.java`, `ChatRelationReasoning.java`, `ChatApiController.java` L7190-L7280 주변, retrieval/promotion 연결부와 기존 회귀 테스트.
- 기계 판독용 상세 결과: `var/adaptive-arch-20261206/workers/d11-graphrag-hop-and-lineage/summary.json`.

## 1. graphRetrievedCount=0 진단

| 원인 | 판정 | 검증 근거 |
|---|---|---|
| metric 의미 불일치 | **REFINE** | `graphAdded`는 relation step 전후 `promptWebDocs.size()` 차이다(`ChatWorkflow.java:3492-3502`). controller는 이 값을 `graphRetrievedCount`로 읽는다(`ChatApiController.java:7167-7180`, `7246-7251`). |
| 명시적 0 overwrite | **REFINE** | relation step이 새 문서를 못 넣으면 0이 기록된다(`ChatWorkflow.java:3500-3502`). `intMetric`은 Number 0을 그대로 반환해 `graph_prepared` fallback이 막힌다(`ChatApiController.java:7310-7315`). |
| 실제 KG 수집 카운트 분리 | **REFINE** | fixed chain은 `returnedCount/addedCount`(`KnowledgeGraphRetrievalHandler.java:86-91`), seeded-hop은 `authorizedCount`(`KnowledgeGraphHandler.java:139-140`; `HybridRetriever.java:2148-2157`), public/private lane은 `returnedCount`(`KnowledgeGraphHandler.java:301-315`)에만 기록한다. |
| relation step admission gate | **REFINE** | 입력 `<2`, 예산 부족, Brave unavailable, search budget 없음, public evidence gap 없음, pair budget 없음이면 검색 전 반환이다(`ChatRelationEvidenceStep.java:70-109`; gap 판정 `ChatRelationReasoning.java:353-357`). |
| route 정책이 KG 제외 | **REFINE** | LITE/WEB route나 명시 false는 KG를 끈다(`RetrievalOrderService.java:84-96`; `ChatWorkflow.java:9855-9858`; `DynamicRetrievalHandlerChain.java:763-817`). |

따라서 관계형 턴의 `0`은 (a) KG가 실제로 비활성, (b) 실행됐지만 empty, (c) 실행됐지만 lineage 미연결, (d) relation follow-up이 skip/empty, (e) dedupe로 순증분 0 중 무엇인지 구분하지 못한다.

## 2. same-URL graphDeliveredCount 오집계 진단

현재 controller는 final evidence row를 돌며 `kind=KG/GRAPH`, `confidenceSource`의 `graph` 포함, 또는 `graphPromotedMarkers` 포함 여부를 센다(`ChatApiController.java:7201-7215`). `graphPromotedMarkers`는 prompt list의 positional `W<n>` marker에서 만든다(`ChatWorkflow.java:3802-3826`). `RagEvidenceMetadata`는 marker/kind/source/rank 등만 있고 passageId가 없다(`RagEvidenceMetadata.java:13-25`).

이 구조의 한계는 다음과 같다.
- 같은 URL의 ordinary W1과 graph REFUTE W2는 현재 테스트에서 구분되지만(`AdaptiveArchitectureUpgradeRegressionTest.java:211-245`), 그것은 위치 marker가 그대로 유지된 단일 경우다.
- final count는 distinct passage도 distinct locator도 아니라 row 수다. 반면 citation/appendix는 URL locator로 dedupe한다(`RagEvidenceAttributionService.java:498-514`, `612-620`, `1495-1518`). 같은 URL SUPPORT/REFUTE가 여러 row면 row 기준 과대집계와 URL 기준 과소집계가 동시에 생긴다.
- `ChatRelationReasoning`도 sourceKey를 host+path로 만들어 같은 URL의 첫 구절만 노드로 남긴다(`ChatRelationReasoning.java:186-221`).

## 3. 메커니즘별 6-way 분류

| 메커니즘 | 분류 | 판정 |
|---|---|---|
| seeded-hop expansion | **KEEP** | opt-in, authority fence, partial deadline, context budget가 있다(`KnowledgeGraphHandler.java:57-90`, `127-188`; `HybridRetriever.java:2120-2157`). lineage 연결만 분리 정제한다. |
| active fixed/dynamic KG retrieval | **REFINE** | 실행 여부/returned/added는 관측되지만 empty여도 `kgActivated=true`가 될 수 있고 lineage와 분리된다(`KnowledgeGraphRetrievalHandler.java:52-63`; `DynamicRetrievalHandlerChain.java:420-427`). |
| Neo4j/JPA breadcrumb public KG content | **REFINE** | `source=knowledge_graph`는 공개 URL이 아니어서 citation provenance가 약하다(`KnowledgeGraphHandler.java:635-659`; `RagEvidenceAttributionService.java:1838-1851`). |
| retrieveLegacyUnscoped/JPA/BrainState fallback | **RETIRE_CANDIDATE** | active path는 unscoped legacy를 배제하고(`KnowledgeGraphHandler.java:298-300`), private legacy method는 선언만 발견된다(`324-363`). |
| com.abandonware static KG/probe chain | **RETIRE_CANDIDATE** | 정적 사전형 probe이며 실제 owner authority/edge/passage lineage가 없다(`com.abandonware/.../KnowledgeGraphHandler.java:19-30`, `143-191`; probe import `SearchProbeController.java:1-4`). |
| ChatRelationEvidenceStep | **REFINE** | privacy/budget/host/동시성 제어는 유효하지만 실제 graph traversal이 아니라 Brave follow-up web expansion이다(`ChatRelationEvidenceStep.java:70-140`, `181-213`). |
| ChatRelationReasoning | **REFINE** | data-only bounded map은 유용하나 URL 단위 노드 축소로 passage 손실이 있다(`ChatRelationReasoning.java:186-221`, `333-375`). |
| ChatApiController lineage capture | **REFINE** | exact join 방향은 맞지만 positional marker/heuristic 잔재와 retrieved/delivered 단위 불일치가 남는다(`ChatApiController.java:7199-7215`, `7285-7308`). |

## 4. passage-ID lineage binding 설계 비교

| 축 | 현재 설계 | 제안 설계 |
|---|---|---|
| identity | URL, source, positional `W<n>`, `kg:relation:<hash>`가 혼재한다. | retrieval 시점 `passageId` 하나를 canonical key로 사용한다. |
| retrieved | relation web expansion 순증분만 `graphRetrievedCount`다. | fixed/seeded/relation 하위 count와 distinct passageId union을 분리 기록한다. |
| delivered | final row에서 kind/confidence/marker 휴리스틱을 센다. | `graphPromotedPassageIds ∩ finalPassageIds`의 distinct 수만 센다. |
| same URL | URL locator와 positional marker가 충돌한다. | canonical URL + chunk/locator + normalized text hash + lane/direction facet으로 구분한다. |
| marker 역할 | marker가 citation label이자 lineage key다. | marker는 사용자 표시용 alias로만 쓰고 lineage는 passageId가 맡는다. |

제안 계약: `passageId = hash(lane + canonical public URL 또는 attachment sourceId@revision#locator + chunk/locator + normalized passage text hash)`로 발급하고 Content metadata에 넣는다. promotion은 이를 `RagEvidenceMetadata`까지 전파하고, relation graph 노드/엣지 receipt는 marker와 별도로 passageId 해시를 남긴다. `graphRetrievedCount`는 lane별 실측과 union을 분리하고, `graphDeliveredCount`는 distinct passageId exact join으로 바꾼다. 같은 URL의 다른 chunk는 2개, 동일 passage 중복 row는 1개로 센다.

## 5. NOT_RUN
- Gradle compile/test: NOT_RUN — 브리프의 `NO Gradle` 제한.
- 서버 재시작 및 live `/chat` 관계형 질문 재현: NOT_RUN — 분석/증거 모드.
- Neo4j/Brave/유료 provider 실호출: NOT_RUN — 브리프 범위 밖.
- git write/secret read: NOT_RUN — 금지.
- passage-ID 구현 패치: NOT_RUN — 이번 브리프는 audit/proposal 전용.

## 6. 최종 분류 요약
- **KEEP**: seeded-hop authority/deadline/context-budget 실행 코어.
- **REFINE**: active fixed/dynamic KG retrieval, public KG breadcrumb provenance, ChatRelationEvidenceStep, ChatRelationReasoning, graphRetrieved/Delivered lineage metric, ChatApiController capture.
- **CONSOLIDATE**: passageId identity/lineage contract.
- **RETIRE_CANDIDATE**: retrieveLegacyUnscoped/JPA/BrainState dead fallback, com.abandonware 정적 probe KG.
- **DECOUPLE/REPLACE**: 해당 없음.
