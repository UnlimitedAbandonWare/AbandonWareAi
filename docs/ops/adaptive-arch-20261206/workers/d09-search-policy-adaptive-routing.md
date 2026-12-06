# D09 Search Policy / Adaptive Routing 감사

## 결론 (3줄)
- 5단 `DynamicRagRoute` 비용 사다리와 `SearchPolicyEngine`의 route-aware 예산 적응은 KEEP할 만큼 명확하지만, complexity/freshness와 retrieval depth 연결은 아직 분리돼 있어 REFINE_FIRST다.
- trivial query의 조용한 `DIRECT_ANSWER`는 base AUTO와 workflow direct gate에서 확인되지만, public surface의 default light-insurance가 안정 개념을 `LITE_RAG`로 올려 원칙과 충돌한다.
- 복합·휘발성 질의는 WEB/GRAPH/HYBRID와 evidence-gap escalation으로 확장되나, HIGH complexity와 `PERIODIC_UPDATE`가 route 입력이 아니고 ChatWorkflow 연결부의 query/topK 상한이 불일치한다.

## 범위와 NOT_RUN

- 대상: `main/java/com/example/lms/search/policy/SearchPolicyEngine.java`, `main/java/com/example/lms/gptsearch/decision/DynamicRagRoutePolicy.java`, `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java`.
- 모드: 정적 소스/테스트 감사만 수행했다. 제품 소스, 스크립트, 설정은 수정하지 않았다.
- NOT_RUN: Gradle compile/test — 브리프의 `NO Gradle` 제한.
- NOT_RUN: 서버 재시작 및 live `/chat` 측정 — 브리프의 `NO server restart` 제한.
- NOT_RUN: paid/provider API 호출 — 브리프의 `NO live paid API calls` 제한.
- NOT_RUN: git write/secret read — 금지 사항.
- 실행한 검증: `python -B var/adaptive-arch-20261206/workers/d09-search-policy-adaptive-routing/evidence_scan.py` → exit 0, 결과 `var/adaptive-arch-20261206/workers/d09-search-policy-adaptive-routing/evidence_scan.json`.
- JSON 검증: `summary_validation.json` 기준 `jsonValid=true`, finding 13건, Directive §7 10-field 누락 0건, 6-way classification 전부 포함.

## 확인된 설계 계약

`DynamicRagRoutePolicy`는 다섯 단계 비용 사다리를 선언한다: `DIRECT_ANSWER(0,0)`, `LITE_RAG(4,1)`, `WEB_SEARCH_RAG(8,2)`, `GRAPH_RAG(10,3)`, `HYBRID_AGENTIC_RAG(12,4)` (`DynamicRagRoutePolicy.java:11-18`). 각 route는 agent roles, independent verify, early-stop, 401/403/429 무재시도 메타데이터를 노출한다 (`DynamicRagRoutePolicy.java:20-43`). 이는 적응형 RAG의 최소비용/점진확장 원칙에 맞는 핵심 자산이다.

`SearchPolicyEngine`은 route-aware 오버로드에서 planner fanout을 route cap 안으로 줄이고 (`SearchPolicyEngine.java:103-109`), primary query identity를 유지하면서 decomposition 여부를 제한한다 (`SearchPolicyEngine.java:185-200`). `adaptDecisionForRoute`는 slicing/expansion/maxFinalQueries를 route query cap에 맞춰 축소하고 staleness는 최대 2개 질의로 제한한다 (`SearchPolicyEngine.java:368-418`). 테스트는 LITE topK cap과 GRAPH/HYBRID query cap을 기대한다 (`SearchPolicyEngineDynamicTest.java:15-25`, `69-105`).

## 복잡도 vs 검색 깊이 비교

| 축 | 현재 구현 | Adaptive-RAG 원칙과의 차이 | 판정 |
| --- | --- | --- | --- |
| 복잡도 계산 | `ConstraintRoutingResolver`가 comparison/multi-intent/길이/technical 여부로 LOW·MEDIUM·HIGH를 계산한다 (`ConstraintRoutingResolver.java:558`, `791-806`). complexity는 trace에도 기록된다 (`SearchDecisionService.java:585-599`). | 그러나 route selection 호출 인자는 intent/freshness/definition/explicitLookup/verification/namedSubject/local/session/inferFacts뿐이며 complexity가 없다 (`SearchDecisionService.java:498-511`, `DynamicRagRoutePolicy.java:50-54`). HIGH complexity가 retrieval depth를 올리는 canonical 계약이 없다. | CONSOLIDATE |
| freshness | `SearchVolatilityClassifier`는 STABLE/PERIODIC/VOLATILE 3종을 분류한다 (`SearchVolatilityClassifier.java:19-23`, `90-117`). | route policy의 `Freshness`는 UNSPECIFIED/STABLE/VOLATILE만 있다 (`DynamicRagRoutePolicy.java:46-49`). `PERIODIC_UPDATE`는 스트리밍·캐시 관측에는 남지만 route freshness 선택에는 표현되지 않는다. | CONSOLIDATE |
| trivial quiet | 산술·인사·텍스트 변환·세션 후속은 self-contained/session 게이트로 `DIRECT_ANSWER`가 되고 (`SearchDecisionService.java:255-270`, `296-335`, `478-511`), workflow의 `dynamicDirectAnswer`는 web/RAG를 끈다 (`ChatWorkflow.java:11599-11603`, `2417-2420`). | public surface는 base가 `DIRECT_ANSWER`여도 broad exclusion을 통과하면 `default_public_auto_light_search`로 `LITE_RAG`를 켠다 (`SearchDecisionService.java:521-525`, `571-582`, `612-645`). 테스트는 `재귀 함수가 뭐야?`가 public surface에서 LITE가 되기를 명시적으로 기대한다 (`SearchDecisionServiceTest.java:297-315`). | REFINE |
| complex/volatile scaling | volatile fact는 WEB route로 가고 (`DynamicRagRoutePolicy.java:72-76`), multi-hop relation은 GRAPH 또는 HYBRID로 간다 (`DynamicRagRoutePolicy.java:67-70`). LITE evidence gap은 WEB 후 HYBRID로만 단방향 확장되며 evidence를 union하고 terminal receipt에서 멈춘다 (`ChatWorkflow.java:9895-9950`, `9967-9976`). | 초기 route는 complexity를 보지 않고, forced REQUIRED constraint도 WEB은 LIGHT depth로 고정된다 (`SearchDecisionService.java:374-386`). HIGH complexity volatile/verification 조합과 evidence-gap 후속 escalation이 같은 depth vocabulary를 공유하지 않는다. | REFINE/CONSOLIDATE |
| 실행 상한 | 테스트는 LITE vec topK가 4 이하이고 HYBRID planner가 4 query까지 가능하다고 고정한다 (`SearchPolicyEngineDynamicTest.java:23-24`, `76-84`). | ChatWorkflow는 vec topK 호출에만 route-aware overload를 빼고 (`ChatWorkflow.java:2715-2723`), planned list를 최종 3개로 자른다 (`ChatWorkflow.java:2646-2655`). 따라서 HYBRID `maxQueries=4` 선언과 실제 연결이 어긋난다. | REFINE |

## 메커니즘별 판정 요약

1. **KEEP — route ladder**: 다섯 route의 maxTopK/maxQueries/agentRoles/verify/early-stop 선언은 유지해야 한다 (`DynamicRagRoutePolicy.java:11-43`).
2. **KEEP — self-contained direct gate**: trivial/세션 질의의 조용한 직접 답변은 유지하되 작은 classifier로 분리한다 (`SearchDecisionService.java:255-270`, `ChatWorkflow.java:2417-2420`).
3. **KEEP — evidence-gap escalation**: LITE 공백 시 WEB, 부족하면 HYBRID로 가고 기존 evidence를 보존한다 (`ChatWorkflow.java:9895-9950`; 테스트 `DynamicRagEndToEndMatrixTest.java:105-142`, `204-237`).
4. **KEEP — route-aware SearchPolicy budget**: route cap에 맞춘 slicing/expansion/topK 축소는 유지한다 (`SearchPolicyEngine.java:368-418`).
5. **REFINE — public light-insurance**: 안정 개념의 DIRECT 경로를 다시 검색으로 올리는 조건을 uncertainty/evidence-gap으로 좁힌다 (`SearchDecisionService.java:571-582`, `612-645`).
6. **REFINE — stable-first selector**: `STABLE_KNOWLEDGE` early return이 explicit lookup/verification보다 먼저 평가된다 (`DynamicRagRoutePolicy.java:55-64`). 사용자 명시 검색·검증 의도를 hard input으로 우선해야 한다.
7. **REFINE — integration caps**: vec topK route-aware overload 누락과 `limit(3)` hard cap을 route 계약과 일치시켜야 한다 (`ChatWorkflow.java:2646-2655`, `2709-2723`).
8. **CONSOLIDATE — complexity/freshness contract**: complexity LOW/MEDIUM/HIGH와 freshness 3종을 route budget 입력으로 통합한다.
9. **DECOUPLE — SearchDecisionService 책임 집중**: 896행 서비스가 self-contained, provider, volatility, session memory, citation intent, local intent, definition 분류를 함께 소유한다 (`SearchDecisionService.java:26-253`, `255-349`, `403-512`, `602-857`). deterministic core는 유지하되 classifier/provider resolver를 분리한다.
10. **DECOUPLE — creative generation profile**: SearchPolicyEngine이 candidate/final/selfAsk generation temperature와 topP까지 검증한다 (`SearchPolicyEngine.java:492-583`; wiring `ChatWorkflow.java:2528-2548`). retrieval 정책과 generation 정책을 분리한다.
11. **REPLACE — binary Depth**: `LIGHT/DEEP`는 5개 route를 손실 압축하고 legacy 생성자는 DEEP을 무조건 HYBRID로 매핑한다 (`SearchDecision.java:23-33`). route-native budget/depth로 교체한다.
12. **RETIRE_CANDIDATE — depth-only/Jev legacy path**: depth-only 생성자는 route를 잃고 (`SearchDecision.java:25-28`), Jev gate의 heuristic reason 문자열은 현재 SearchDecisionService reason들과 맞지 않는다 (`JevSearchNeedAdvisor.java:14-18`, `42-48`; `SearchDecisionService.java:371-511`).

## 설계 비교: 현재 계약 vs 목표 계약

| 항목 | 현재 | 목표 |
| --- | --- | --- |
| route 입력 | intent/freshness 휴리스틱 중심, complexity 미포함 | complexity × freshness × relation/verification × evidence state의 canonical routing budget |
| trivial 처리 | base는 direct이나 public light-insurance가 일부 안정 개념을 검색으로 승격 | 사용자가 검색을 요구하거나 uncertainty/evidence gap이 없으면 `DIRECT_ANSWER` quiet |
| 복합 처리 | relation/verification cue와 evidence gap escalation에 의존 | HIGH complexity는 초기 route와 maxQueries/topK/verification 예산을 명시적으로 승격 |
| freshness | volatile boolean 중심, PERIODIC_UPDATE는 route에 없음 | STABLE/PERIODIC/VOLATILE을 route freshness enum과 cache/verification 정책에 일관 반영 |
| 깊이 표현 | route 외에 LIGHT/DEEP 이중 표현 | route-native depth/budget 하나로 파생 |
| 실행 상한 | 선언 상한과 ChatWorkflow hard cap 불일치 | 선언 상한, planner fanout, web/vec topK가 같은 budget object에서 파생 |

## 권고 순서

1. `RoutingBudgetContract`를 도입해 complexity/freshness/relation/verification/evidence state를 한 객체로 묶고 `DynamicRagRoutePolicy.select`와 `SearchPolicyEngine`이 같은 입력을 보게 한다.
2. public surface의 default light-insurance는 uncertainty 또는 evidence-gap 신호가 있을 때만 켜고, `FOUNDATIONAL_DIRECT_CONCEPTS`/안정 개념의 quiet direct 기본값을 복원한다.
3. `tuneVecTopK(..., dynamicRoute)` 누락과 `limit(3)` 상한을 정정해 route 선언과 실행 상한을 일치시킨다.
4. `STABLE_KNOWLEDGE` early return보다 explicit lookup/verification을 우선 평가하는 회귀 테스트를 추가한다.
5. `SearchDecision.Depth`와 depth-only 생성자는 route-native 계약으로 대체하고, SearchDecisionService의 regex 분류 책임과 creative generation profile 검증을 각각 독립 포트로 분리한다.

## 산출물

- Machine-readable summary: `var/adaptive-arch-20261206/workers/d09-search-policy-adaptive-routing/summary.json`
- 정적 패턴 스캔: `var/adaptive-arch-20261206/workers/d09-search-policy-adaptive-routing/evidence_scan.json`
- JSON/10-field 검증: `var/adaptive-arch-20261206/workers/d09-search-policy-adaptive-routing/summary_validation.json`
