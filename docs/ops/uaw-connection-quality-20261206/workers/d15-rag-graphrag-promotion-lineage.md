# D15 retrieval → GraphRAG relation expansion → promotion lineage

## 결론(3줄)
1. `prompt.webCount>0`인데 `prompt.citableEvidenceCount=0`이 되는 코드상 최초 조건은 promotion 입력 변환에서 `Content` 본문이 비었거나 지시문만 남아 candidate가 아예 만들어지지 않는 경우다; 일반적인 비어 있지 않은 웹 스니펫 기준 최초 조건은 공개 인용 locator 결손/거부다.
2. locator가 있는 동적 경로에서는 `filterByAnchor`/coverage gate의 주제 불일치가 첫 콘텐츠 기반 단절이며, STUDY는 `isLowRisk=false`라 일반 AUTO에서 `dynamicRoute=null`이 되어 이 dynamic anchor 필터는 보통 비활성화된다.
3. STUDY는 non-HIGH일 때 relation expansion과 1-인용 완화를 받지만, dynamic route가 없으므로 `ExecutionExperienceEvaluator.selectRelationHint`는 REM gate에서 skip되어 GraphRAG 확장은 원칙적으로 힌트 없이 실행된다.

## 1. 관측 지표와 전체 lineage
- `prompt.webCount`는 `ctx.web().size()`, `prompt.citableEvidenceCount`는 `ctx.evidence().size()`로 기록된다: `main/java/com/example/lms/service/ChatWorkflow.java:4046-4055`.
- promotion 내부 `recordPromotion`도 같은 키에 promoted count를 쓰지만, 이후 prompt assembly가 post-filtered `ctx.evidence().size()`로 다시 기록한다: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:971-993`, `main/java/com/example/lms/service/ChatWorkflow.java:4048-4055`.
- controller lineage는 `promotionGap`을 `retrievedCount>0 && promptEvidenceCount>0 && promotedCitableCount==0 && finalCount==0`으로 정의한다: `main/java/com/example/lms/api/ChatApiController.java:7178-7268`, 특히 `:7207-7209`.
- 초기 웹 검색은 `ChatInitialEvidencePipeline`이 `ChatWebRetrievalStep`을 실행해 만든다: `main/java/com/example/lms/service/ChatWorkflow.java:3095-3112`, `main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:54-57`, `main/java/com/example/lms/service/ChatWebRetrievalStep.java:153-223`.
- rerank된 `topDocs`가 `promptWebDocs`가 되고 초기 retrieved count는 `topDocs+vectorDocs`다: `main/java/com/example/lms/service/ChatInitialEvidencePipeline.java:80-85`, `main/java/com/example/lms/service/ChatWorkflow.java:3305-3307`, `:3407-3428`.
- `filterPromptEligibleSelfAsk`는 Self-Ask 관리 후보만 걸러 공개 locator를 요구하지 않으므로 locatorless 문서도 `prompt.webCount`에 남는다: `main/java/com/example/lms/service/ChatWorkflow.java:12983-13013`.
- locator 복구 경로도 citable 추가 문서를 merge할 뿐 원래 locatorless 문서를 제거하지 않는다: `main/java/com/example/lms/service/ChatWorkflow.java:9917-9938`.

## 2. GraphRAG relation expansion과 promotion 연결
- relation expansion은 정상 citation promotion 이전의 optional public-evidence 1회 확장이다: `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:41-45`.
- workflow 게이트는 step bean, web 사용, self-ask, 추가검색 금지 아님, FORCE_LIGHT면 dynamic graph만 허용, AUTO 또는 비고위험 STUDY를 요구한다: `main/java/com/example/lms/service/ChatWorkflow.java:3491-3499`.
- 입력 2건 미만, privacy/rate-limit, Brave 미가용, terminal provider receipt, budget 부족이면 원본을 그대로 반환한다: `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:83-110`.
- 통과 시 현재 input에서 citable locator가 있는 근거를 먼저 계산하고 exact passage로 재바인딩한 뒤 relation graph를 만든다: `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:111-125`, `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:677-691`.
- public evidence gap은 WEB-WEB 사이 `OPEN_LINK/TWO_HOP/POTENTIAL_CONFLICT`다: `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationReasoning.java:353-357`; gap이 없으면 검색하지 않는다: `ChatRelationEvidenceStep.java:114-117`.
- 추가 검색 결과는 `relation_graph=true`, `relation_direction`, `graphPath`, `retrieval_source=relation_graph` 메타데이터를 받아 dedupe merge된다: `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:289-333`.
- 이 문서들은 promotion에서는 WEB lane/W marker로 유지되며, 그래프 기여는 나중에 exact W rank와 메타데이터로 계산된다: `main/java/com/example/lms/service/ChatWorkflow.java:12021-12026`, `:12068-12096`.
- 확장 후 공식-source filter와 dedupe를 지나 최종 `promptWebDocs`가 `promoteForPromptDetailed`로 들어간다: `main/java/com/example/lms/service/ChatWorkflow.java:3534-3578`, `:3762-3795`; promotion 결과는 strict-official post-filter를 거쳐 `ctx.evidence`가 된다: `:3815-3819`.
- 프롬프트 관계맵은 별도 후행 산출물로, promotion 통과 evidence만 다시 passage로 바인딩한다: `main/java/com/example/lms/service/ChatWorkflow.java:4023-4026`, `:13328-13346`.

## 3. `webCount>0 -> citable=0`의 첫 조건과 drop taxonomy
- **최초(코드 순서상 절대 조건): `EMPTY_OR_DIRECTIVE_ONLY_CONTENT_SKIPPED`**. `fromContents`는 rank를 먼저 증가시키지만 text가 null/blank이거나 `stripEvidenceDirectives` 후 blank면 candidate를 만들지 않는다. `ctx.web()`에는 그 객체가 남을 수 있으므로 `webCount>0`과 candidate/evidence 0이 공존한다: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:737-750`, `:1385-1389`.
- **일반적인 비어 있지 않은 웹 스니펫의 첫 조건: `NO_ADMISSIBLE_CITABLE_LOCATOR`**. WEB candidate는 source가 null이어도 생성되지만, `citableCandidates`는 `locatorKey`가 있는 후보만 남긴다: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:764-781`, `:1220-1226`, `:1491-1512`.
- 명시 URL이 있어도 unsupported scheme/host/query/routed fragment/과도한 길이/invalid URI면 reject되고, 명시 web locator reject 시 본문 URL fallback도 막힌다: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:796-812`, `:1838-1895`.
- locator가 있는 경우 첫 콘텐츠 기반 단절은 dynamic anchor/coverage다. dynamic route가 있으면 explicit WEB source와 query anchor 공유를 요구하고, coverage는 token 정확 일치와 threshold를 본다: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:359-383`, `:1346-1378`, `main/java/com/example/lms/service/rag/guard/EvidenceGate.java:105-150`.
- 이후 단절 순서는 source-specific filter(`RagEvidenceAttributionService.java:1454-1488`) → anchor/coverage(`:368-443`) → exact-version/alias veto(`:446-461`, `:1428-1451`) → citationMin/corroboration(`:498-531`, `:1130-1170`) → strict official post-filter(`ChatWorkflow.java:13190-13219`) → 예외 fail-soft(`RagEvidenceAttributionService.java:532-550`)다.
- 테스트 소스 정적 반례: `webCitableLocatorCount=2`인 wrong-entity 입력도 `EVIDENCE_GATE_BLOCKED`와 empty evidence가 된다: `src/test/java/com/example/lms/service/rag/AttributionNaturalQueryTest.java:367-388` (실행 NOT_RUN).

## 4. `ExecutionExperienceEvaluator.selectRelationHint` 상호작용
- workflow는 expansion 내부의 `hintSupplier`에서만 evaluator를 호출한다. supplier는 public evidence gap 확인 후에 호출되므로 no-gap 턴에서는 lookup 자체가 없다: `main/java/com/example/lms/service/ChatWorkflow.java:3486-3533`, `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:120-125`.
- REM gate는 null/DIRECT route, `default_public_auto_light_search`, explicit no-search, explicit correction, no evidence gap을 skip한다: `main/java/com/example/lms/uaw/experience/ExecutionExperienceEvaluator.java:173-182`, `:275-281`.
- 게이트 통과 후에만 positive candidate lookup/정렬/selectionId 발급이 일어난다: `main/java/com/example/lms/uaw/experience/ExecutionExperienceEvaluator.java:183-220`.
- 힌트는 retrieval 권한이나 citation authority를 바꾸지 않고 `queries()`의 anchor 선택만 바꾼다: `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java:203-218`.
- 피드백은 최종 답변 후 PASS/FAIL/INVALID 한 번만 observe된다: `main/java/com/example/lms/service/ChatWorkflow.java:6540-6565`.
- 정적 테스트 반례: 기본/금지 조건은 empty이고 valid graph context는 hint가 선택되며, corroborated hint는 query anchor를 실제로 바꾼다: `src/test/java/com/example/lms/uaw/experience/ExecutionExperienceEvaluatorTest.java:64-88`, `src/test/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStepTest.java:123-137` (실행 NOT_RUN).

## 5. `QueryDomain.STUDY` 효과
- 학습/코딩/시험성 키워드는 STUDY로 분류되고, STUDY는 `isLowRisk()`에 포함되지 않는다: `main/java/com/example/lms/nlp/QueryDomainClassifier.java:39-56`, `main/java/com/example/lms/rag/model/QueryDomain.java:25-27`.
- `dynamicAutoText`는 `queryDomain.isLowRisk()`를 요구하므로 일반 STUDY AUTO에서 `dynamicRoute`는 null이며 `rag.dynamic.route` trace도 null로 고정된다: `main/java/com/example/lms/service/ChatWorkflow.java:1695-1734`.
- 따라서 STUDY에서는 `RecallContext(base=null,effective=null)`가 되어 evaluator REM gate가 skip한다. 즉 expansion은 실행될 수 있어도 experience-guided anchor 선택은 기본적으로 적용되지 않는다.
- 그러나 expansion/후행 relation reasoning은 non-HIGH STUDY를 명시적으로 허용한다: `main/java/com/example/lms/service/ChatWorkflow.java:3491-3499`, `:13333-13337`.
- promotion 내부 citation floor도 non-high-risk STUDY에서 1로 완화된다: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:1124-1140`. 반대로 `EvidenceGate`는 domain 인자를 받아도 coverage 판정에서는 사용하지 않는다: `main/java/com/example/lms/service/rag/guard/EvidenceGate.java:75-85`.
- 정적 테스트 반례: ordinary+graph 문서가 STUDY에서 둘 다 PROMOTED되고, non-high STUDY의 단일 Oracle 문서는 PROMOTED지만 high-risk STUDY는 아니다: `src/test/java/com/example/lms/service/AdaptiveArchitectureUpgradeRegressionTest.java:220-288` (실행 NOT_RUN).
- 정적 테스트 반례: non-high STUDY relation graph는 생성되고 high-risk/guarded STUDY는 null이다: `src/test/java/com/example/lms/service/FollowUpTopicCarryoverHelperTest.java:370-390` (실행 NOT_RUN).

## 6. 실행 상태
- Gradle/test execution: **NOT_RUN** — brief가 read-only 정적 분석과 Gradle 금지를 명시.
- live server/browser/paid API verification: **NOT_RUN** — brief가 server restart/live paid API calls 금지.
- runtime trace sampling: **NOT_RUN** — 실행 트레이스가 아니라 소스 정적 lineage만 검증.
- 상세 machine-readable taxonomy는 `var/uaw-connection-quality-20261206/workers/d15-rag-graphrag-promotion-lineage/summary.json`에 있다.
