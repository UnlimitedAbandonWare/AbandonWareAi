# D-2 GraphRAG 관계 근거 전달과 승격

## 결론

- 라이브 소스에서 범위 검증을 거친 KG 검색, 관계 후속 검색, 인용 승격, 프롬프트 구성, 최종 공개 검증의 연결을 확인했다.
- JDK 17 합성 검사에서 같은 URL의 지지·반증 문단 2개는 검색 병합을 통과했지만 관계 노드는 먼저 온 문단 1개만 남았다. 인용 출처 수는 1개였다.
- 관계 검색에서 문단 하나가 추가되면 최종 인용 결과를 확인하기 전에 경험 성공으로 집계된다. 경험 보상 시점과 문단 보존 기준을 각각 검증해야 한다.

## 확인한 전달 경로

- **KG 검색.** `/chat`의 초기 하이브리드 경로는 설정으로 선택한 검색 체인을 호출한다. 동적 체인은 요청이 허용한 경우에만 KG 슬롯을 실행하고 융합한다. 별도의 seeded hop은 하이브리드 융합 후 실행되며 경로의 모든 출처와 도착점의 권한을 확인한다. 직접 KG 조회는 비공개 출처 범위를 확인하고 명시적으로 공개된 Neo4j 경로를 조회한다. [초기 호출](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L3102) · [체인 선택](../../../../main/java/com/example/lms/config/RetrieverChainConfig.java#L62) · [KG 슬롯](../../../../main/java/com/example/lms/service/rag/handler/DynamicRetrievalHandlerChain.java#L420) · [seeded 호출](../../../../main/java/com/example/lms/service/rag/HybridRetriever.java#L2136) · [경로 권한](../../../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java#L152)
- **프롬프트.** 적격 요청에서 공개 근거의 공백이 발견되면 Brave 지지·반증을 한 쌍으로 실행할 수 있다. 후속 문단을 요청 범위로 재필터링한 뒤, 압축 결과에서 인용 가능 URL이 전부 사라지거나 서로 다른 URL이 2개 미만으로 줄거나 KG 벡터 문단이 전부 사라지면 압축 전 목록을 유지한다. 승격은 관련성·커버리지·인용 최소치에 따르고, 관계 맵은 승격된 메타데이터를 입력 목록에 다시 대조해 `DATA_ONLY`로 전달한다. 미승격 KG 벡터 문단은 인용 금지 배경으로 렌더링된다. [후속 검색](../../../../main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java#L107) · [재필터와 압축](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L3595) · [승격](../../../../main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java#L498) · [프롬프트 연결](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L4032) · [렌더링](../../../../main/java/com/example/lms/prompt/StandardPromptBuilder.java#L294)
- **최종 답변.** 워크플로는 공개할 근거로 관계 노드·간선을 필터링한다. 컨트롤러는 답변 보류·본문 변경·복원 불가 시 공개 근거를 비우고, 통과한 목록으로 SSE 근거를 만든다. 출처 부록은 본문에 등장한 마커만 골라 locator 단위로 중복 제거한다. [관계 공개 필터](../../../../main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationReasoning.java#L359) · [공개 확정](../../../../main/java/com/example/lms/api/ChatApiController.java#L7140) · [SSE](../../../../main/java/com/example/lms/api/ChatApiController.java#L4144) · [출처 부록](../../../../main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java#L590)

## 적용 지점과 검증 조건

1. **경험 보상.** 현재 `graphAdded > 0`은 압축·승격 전 `PASS`를 기록하고 평가기는 독립 성공을 1 증가시킨다. 추가 검색의 획득과 최종 채택을 각각 기록하고, 요청과 문단 식별 정보로 승격·최종 공개가 연결된 경우에만 검증된 성공을 적립한다. 합성 회귀는 검색 후보 1건과 최종 근거 0건일 때 성공 증가 0, 동일 문단 최종 공개 시 증가 1을 확인한다. [성공 기록](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L3542) · [평가 반영](../../../../main/java/com/example/lms/uaw/experience/ExecutionExperienceEvaluator.java#L330)
2. **문단과 출처 중복 제거.** 관계 맵은 URL의 host/path 또는 첨부 원본·revision으로 먼저 온 문단 하나를 택한다. 지지·반증을 검증할 때는 서로 다른 원문 문단을 보존하고 독립 출처는 기존 locator 규칙으로 집계한다. 관계 추적의 locator 그룹과 인용 최소치의 locator를 각각 비교해 페이지 쿼리나 첨부 구간 차이가 어디에서 합쳐지는지 검증한다. [보강 병합](../../../../main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java#L308) · [관계 노드 그룹](../../../../main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationReasoning.java#L186) · [인용 locator](../../../../main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java#L1495)
3. **최종 귀속.** 공개 전달 계수에는 그래프 표시 종류·신뢰도 출처·이전 승격 마커 대조가 쓰인다. 재승격으로 같은 `W#`가 다른 문단에 배정되는 입력을 회귀에 넣고, 기존 메타데이터 재대조를 활용해 현재 턴의 정확한 문단과 최종 공개가 일치할 때만 그래프 전달을 집계한다. 같은 URL의 마커 2개가 본문에 등장하면 부록은 1개로 유지하면서 마커별 주장 검증이 가능한지도 확인한다. [승격 마커 기록](../../../../main/java/com/example/lms/service/ChatWorkflow.java#L3856) · [최종 전달 집계](../../../../main/java/com/example/lms/api/ChatApiController.java#L7201) · [마커 재대조](../../../../main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java#L677)

## 재사용과 격리

- **재사용.** 요청·출처 권한 검증, 지지·반증 쌍에 대한 예산 제한, 승격 입력 재대조, 최종 공개 검증을 내부 전략 가드로 활용한다. 합성 검사 5건은 각각의 실패 조건에 맞는 회귀 입력으로 쓴다.
- **격리.** URL 개수 증가만으로 부여한 성공, 원본을 확인할 수 없는 근거, 보류·재귀속된 근거, 권한 범위가 없는 레거시 관계는 검증된 성공 경험과 공개 인용에서 제외한다. [레거시 제외](../../../../main/java/com/example/lms/service/rag/handler/KnowledgeGraphHandler.java#L298)

## 검증 범위

- **PASS** 라이브 Java에서 가져온 병합·노드 선별·locator 함수에 JDK 17 합성 입력 5건을 실행했다. 같은 URL의 두 문단은 순서를 바꾸면 보존되는 문단도 바뀌었다. 다른 URL의 동일 본문은 관계 노드 1개, URL 쿼리 변형과 같은 첨부 revision의 두 구간은 각각 locator 2개와 관계 노드 1개였다.
- **NOT_RUN** Gradle/JUnit, 실제 `/chat` 요청과 모델 생성, SSE 수신·복원, Brave·Neo4j 호출. 합성 검사는 출처 URL 검증과 문단 객체에 최소 대역을 사용했다.
