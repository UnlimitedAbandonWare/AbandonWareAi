# D15 Self-Ask conditional gating 감사

## 결론 (3줄 이내)
1. Python `selfask_triad.py`는 AUTO/기본 경로에서 clear direct query를 `low_risk`로 우회하고, infer-trigger일 때만 모호성·충돌/반례·multi-hop에서 3축(positive/negative/counterexample)을 만든다.
2. Java runtime은 부분적으로만 조건부다. `needsExpansion` 게이트는 있으나 explicit `SELF_ASK`, plan/promptPose override, 길이/공백 휴리스틱이 clear query를 expansion으로 밀 수 있다.
3. `SelfAskRewriteRiskScorer`는 위험·모순·근거 부족을 계산하지만 실행 여부를 gate하지 않고 temperature/lane weight만 조절한다. 따라서 “strictly conditional” 요구는 현재 PARTIAL이다.

## 검증된 근거

### 1. Python triad — positive/negative/counterexample 조건부 생성
- 역할은 `definer=positive`, `aliaser=negative`, `challenger=counterexample`로 고정된다(`scripts/selfask_triad.py:53-58`, 실행 프로필은 `:368-369`).
- 조건부 추론은 모순/충돌/반례/회귀 → `unexpected_red`, 애매/불명확/비교 → `ambiguous_goal`, 다중 hop/교차 모듈 → `multi_hop`만 허용한다(`scripts/selfask_triad.py:454-463`).
- trigger가 없으면 AUTO는 `strong_evidence` 또는 `low_risk`로 우회하고, ON만 `force`로 돌린다(`scripts/selfask_triad.py:466-491`). `run`은 bypass가 있으면 역할 실행 전에 반환한다(`scripts/selfask_triad.py:566-570`).
- 실측 `python -B scripts/test_selfask_triad.py` → exit 0, `total=37 failed=0` (`data/agent-handoff/devin-sub/20261207-083051-devin-15-inspect-scripts-selfask-0daa0a/selfask_triad_test.log`).
- 실측 rewrite probe 9/9 exit 0: clear AUTO/default는 `rewritten=false,selfAskCount=0,bypass=low_risk`; ambiguous/counterexample/contradiction/multi-hop은 모두 `triggerSource=inferred_risk,selfAskCount=3`; `mode_on_clear`은 `force`로 3개가 나갔다(`data/agent-handoff/devin-sub/20261207-083051-devin-15-inspect-scripts-selfask-0daa0a/rewrite_probes.jsonl`).

### 2. Java 진입부 — handler gate는 사실상 metadata 의존이고 producer가 없다
- fixed chain은 `SELF_ASK → ANALYZE → WEB → VECTOR` 순서로 Self-Ask를 먼저 둔다(`main/java/com/example/lms/config/RetrieverChainConfig.java:72-77`).
- `SelfAskHandler`는 gate를 통과하면 무조건 retriever를 호출한다(`main/java/com/example/lms/service/rag/handler/SelfAskHandler.java:29-37`).
- gate는 `enableSelfAsk` 기본 true, `selfAskNeeded` 기본 true다(`main/java/com/example/lms/service/rag/handler/OrchestrationGate.java:32-41`). simple bypass는 `complexity`/`queryComplexity == SIMPLE`이 메타데이터에 있을 때만 동작한다(`:157-173`).
- 정적 실측(`static_counts.json`, exit 0): production `main/java`에서 `selfAskNeeded` 1건·`forceSelfAsk` 1건은 모두 gate 내부뿐이고, `metaHints.put("complexity"`/`metaHints.put("queryComplexity"` producer는 0건이다. 따라서 명시 테스트 외 실제 /chat 메타데이터에서 simple bypass가 항상 켜진다고 검증할 수 없다.

### 3. Java retriever — direct evidence 기반 게이트는 있으나 우회 구멍이 있다
- retriever는 판단 전에 항상 direct first search를 한 번 수행하고(`main/java/com/example/lms/service/rag/SelfAskWebSearchRetriever.java:332-338`), 그 결과를 `directEvidence`로 만든다(`:363-365`).
- executionMode가 있으면 `STRIKE`가 아니면서 `SELF_ASK`이거나 `SelfAskSearchBudget.needsExpansion(...)`이 true일 때만 expansion을 켜고, 아니면 direct evidence를 반환한다(`:373-384`). 이것이 가장 강한 기존 conditional gate다.
- 그러나 같은 메서드에서 explicit `SELF_ASK`는 evidence 상태와 무관하게 expansion을 허용한다(`:374-376`). plan override는 clear query라도 `enableSelfAsk=true`로 만든다(`:357-359`, `:2101-2106`).
- executionMode가 없는 비표준 호출에서는 길이 25자 초과/공백 4개 초과/비교·차이·vs만으로 `enableSelfAsk`가 켜진다(`:350-356`). 이는 ambiguity/risk/contradiction이 아닌 surface heuristic이다.
- branch3 lane seed는 `allowed`일 때만 생성된다(`:405-409`, `:720-724`). 즉 positive/negative/counterexample fanout은 완전히 무조건은 아니지만, 위 override/heuristic 경로에서는 trigger 없이 허용될 수 있다.

### 4. needsExpansion/SearchBudget — evidence gap·conflict는 감지하지만 trigger 타입을 보존하지 않는다
- `needsExpansion`은 factual/relation/recency/evidence cue가 없으면 false, evidence가 없거나 query term coverage가 부족하면 true, 충분히 지원되면 false, local conflict가 있으면 true를 반환한다(`main/java/com/example/lms/service/rag/SelfAskSearchBudget.java:165-193`).
- conflict 비교는 최대 8개 passage에서 독립 citation 쌍만 비교하고 `selfAsk.conflict.*` trace를 남긴다(`:197-217`).
- budget은 expansion 허용/스킵 사유를 기록하고(`:60-76`), 논리 query 1→3, HTTP 6회 상한으로 제한한다(`:79-115`, `:136-148`). 그러나 이는 비용 envelope이지 ambiguity/risk/contradiction admission gate가 아니다.
- budget에 저장되는 실행 사유는 `user-self-ask`, `evidence-gap`, `simple-query`, `evidence-sufficient` 등이지 positive/negative/counterexample lane별 trigger가 아니다(`:60-76`, `:150-158`).

### 5. RiskScorer — 위험 계산은 풍부하지만 gate가 아니다
- scorer는 scarcity/provider failure/after-filter starvation/contradiction/latency를 evidence risk로 합성한다(`main/java/com/example/lms/service/rag/query/SelfAskRewriteRiskScorer.java:236-248`).
- 그 결과는 temperature와 BQ/ER/RC lane weight로 변환된다(`:258-262`, `:545-568`). contradiction trace 입력도 읽는다(`:735-741`).
- production call site는 `SelfAskWebSearchRetriever.java:796-806` 한 곳이고, 결과는 metadata/trace에 기록된다(`SelfAskWebSearchRetriever.java:824-883`). `SelfAskRewriteRiskScorer` 안에 `allowSelfAsk` gate는 없고(정적 실측 0건), retriever도 risk band로 `branch3Seeds`를 차단하지 않는다.
- 따라서 risk는 fanout 강도/형태를 조절하지만 “risk가 없으면 positive/negative/counterexample 실행 금지”라는 strict 조건을 보장하지 않는다.

### 6. 3축 lane 의미와 override 경로
- Java lane은 `BQ/ER/RC`이고(`main/java/com/example/lms/service/rag/SelfAskPlanner.java:109-111`), prompt는 각각 factual/definition(BQ), entity/alias/relation(ER), correction/negation/counterexample(RC)이다(`:130-137`). Python의 positive/negative/counterexample과 기능적으로 대응한다.
- `generateThreeLanes`는 선택된 lane을 모두 생성하고 fallback까지 채운다(`:180-279`, `:391-424`). lane 개별 admission은 없다.
- PromptPose application이 켜지면 general 기본값조차 `selfAskCount=2`이고(`main/java/com/example/lms/prompt/pose/PromptPoseApplicationJudge.java:163-176`), 이 값이 `expand.selfAsk.count`, `selfask.enabled`, override reason으로 주입된다(`main/java/com/example/lms/prompt/pose/PromptPoseApplicationAspect.java:91-106`). 현재 기본은 `prompt-pose.enabled=false`지만(`main/java/com/example/lms/config/PromptPoseProperties.java:8`, `main/resources/application-llm.yaml:673-675`), 활성화 시 strict trigger가 아닌 general intent도 expansion을 강제할 수 있다.

### 7. 테스트 커버리지
- Java test는 explicit metadata가 있는 simple query gate만 확인한다(`src/test/java/com/example/lms/service/rag/ConditionalGuardAndSelfAskTest.java:97-115`). metadata가 없는 일반 /chat query에 대한 회귀 테스트는 확인되지 않았다.
- conflict test는 conflict가 있으면 expansion을 유지하고, conflict가 없으면 추가 비교/확장을 하지 않는다는 것을 보여준다(`src/test/java/com/example/lms/service/rag/SelfAskEvidenceConflictTest.java:23-46`).
- `src/test/java`에서 `*SelfAsk*Test.java`는 2개뿐이고, 실제 `SelfAskWebSearchRetriever`가 clear direct query에서 planner를 호출하지 않음을 검증하는 테스트는 찾지 못했다.

## 권고(상세는 summary.json)
- P1: `SelfAskTriggerDecision`(trigger enum, source, lane mask, bypassReason)를 direct first search 직후 한 번 계산해 handler/retriever/planner가 공유하게 한다. LOW risk + sufficient evidence + no ambiguity/contradiction이면 planner와 lane seed를 만들지 않는다.
- P1: risk band/contradiction/scarcity를 lane admission으로 연결한다. evidence-gap/zero-hit은 BQ/positive, ambiguity/alias는 ER/negative, contradiction/counterexample은 RC/counterexample을 기본 매핑으로 하고, 전체 3축이 필요한 정책도 trigger 존재 후에만 허용한다.
- P1: `ExecutionMode.SELF_ASK`와 plan/promptPose override는 `triggerSource=user_force`로 분리 기록하고, strict 모드에서는 trigger 없이 lane fanout을 못 하게 한다. PromptPose general 기본 `selfAskCount`는 0 또는 conditional로 낮춘다.
- P2: `OrchestrationGate`의 dead metadata 의존을 실제 producer와 연결하거나 제거한다. `ambiguous/multiHop/contradiction/complexity`를 routing/SearchDecision/QueryIntentSignals에서 metadata로 전파하고 기본 allow=true 경로를 없앤다.
- P2: 길이/공백 heuristic은 lane admission이 아니라 weak risk feature로만 사용한다. executionMode가 없는 보조 호출도 동일한 trigger decision을 거치게 한다.
- P2: 회귀 테스트 추가: clear direct+강한 citation 1개 → planner 0회, empty/zero-hit → positive/BQ만 또는 policy lane, ambiguous → ER 포함, conflicting evidence → RC 포함, user force/plan override → trace는 남되 strict 정책대로 차단/허용.
- P3: 운영 trace에 `selfask.trigger`, `triggerSource`, `bypassReason`, lane별 `planned/executed/skipped`를 추가하고 direct search count 대비 3way fanout 비율을 dashboard로 감시한다.

## NOT_RUN
- Gradle/JUnit 실행: 브리프가 Gradle 금지. Java 동작은 소스·기존 테스트 파일·정적 실측으로만 검증.
- server/Caddy restart 및 live /chat 호출: 브리프가 금지.
- paid/provider API 호출: 없음. Python 테스트는 fake OAuth adapter만 사용.
- source patch: 본 브리프는 분석/증거 모드라 Java/Python production 파일을 수정하지 않음.
