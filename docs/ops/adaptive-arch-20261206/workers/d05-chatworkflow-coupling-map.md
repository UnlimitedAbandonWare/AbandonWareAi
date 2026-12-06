# d05 ChatWorkflow coupling map

## 결론

1. `continueChatInRequestContext`(L1507-L6580, 5,074라인)가 routing→retrieval→promotion→prompt→model→verification→public release를 한 메서드에서 소유하는 것이 최대 결합 병목이다.
2. H1은 promotion gate와 prompt/verification 입력 lineage가 여러 mutable 단계에 분산된 구조와 정합하고, H4는 stage emission owner가 여러 클래스에 있고 dedupe가 일부 code에만 적용된 구조와 정합한다.
3. 안전한 첫 seam은 stage context/DTO + canonical observability publisher이며, 대규모 재작성보다 기존 `ChatInitialEvidencePipeline`·`ChatLlmGenerationStep` boundary를 확장하는 방식이 적합하다.

## 범위와 방법

- 대상: `main/java/com/example/lms/service/ChatWorkflow.java`
- 실제 관측: 19,465라인, sha256 `e808188e9b2a2bf0ae4dda782768c8375688df5cfebd2a213ef99be12044d614`; 브리프의 19,448라인보다 17라인 많다.
- 집중 구간: L3500-L4300(prompt assembly), L5800-L6500(verification/public release). 두 구간 모두 같은 giant method 내부다.
- 모드: static source audit only. 제품 코드 수정, Gradle, server restart, live paid API 호출 없음.
- machine-readable 결과: `var/adaptive-arch-20261206/workers/d05-chatworkflow-coupling-map/summary.json`
- 생성 보조 산출물: `chatworkflow-method-index.json`, `static-facts.json`

실행 명령:

| command | exit | 의미 |
|---|---:|---|
| `python -B var/adaptive-arch-20261206/workers/d05-chatworkflow-coupling-map/analyze_chatworkflow.py` | 0 | 라인 수/hash/method inventory |
| `python -B var/adaptive-arch-20261206/workers/d05-chatworkflow-coupling-map/extract_static_facts.py` | 0 | 범위별 trace/event/verification/release 호출 카운트 |
| `python -B -c "import json; ... summary.json"` | 0 | summary.json 유효 JSON 확인(15 findings) |

## 검증된 정적 사실

`extract_static_facts.py` 기준 `continueChatInRequestContext` 전체에서 다음이 확인됐다.

- `TraceStore.put` 422회, `throwIfCancelled` 29회, verifier 호출 11회, model 호출 5회
- `FinalVerificationReleaseDecision` 생성 9회, release helper 적용 5회
- 집중 구간 L3500-L4300: `TraceStore.put` 98회, RAG pipeline event 1회, debug event 2회
- 집중 구간 L5800-L6500: `TraceStore.put` 40회, release decision 생성 8회, release helper 5회

이 숫자는 정적 occurrence count이며 실행 횟수가 아니다.

## stage 결합도 분석

### 1. monolithic orchestration — DECOUPLE

`continueChatInRequestContext`는 L1507에서 시작해 L6580까지 이어진다. 한 메서드가 request 준비, routing, 계획, 검색, evidence filtering, prompt build, LLM 호출, guard, verification, public release와 memory write까지 연결한다. 문제는 길이 자체보다 stage 간 상태 계약이 없다는 점이다.

- anchor: `main/java/com/example/lms/service/ChatWorkflow.java:1507-6580`
- artifact: `var/adaptive-arch-20261206/workers/d05-chatworkflow-coupling-map/chatworkflow-method-index.json`

### 2. routing/retrieval 계획 결합 — DECOUPLE

route는 L1707-L1737에서 결정되지만 이후 plan selection(L1827-L1901), `useWeb/useRag` flag(L2377-L2441), query fanout과 policy(L2501-L2656), hint/budget 축소(L2690-L2921)가 서로를 다시 쓴다. route enum은 있어도 실행 계획은 mutable flags와 `metaHints`에 분산된다.

- anchor: `main/java/com/example/lms/service/ChatWorkflow.java:1707-1737`
- anchor: `main/java/com/example/lms/service/ChatWorkflow.java:2377-2441`
- anchor: `main/java/com/example/lms/service/ChatWorkflow.java:2501-2656`
- safe seam: route, lanes, queryBranches, lane budget, escalation policy를 담는 `RetrievalPlan` value object

### 3. retrieval step 분리 — KEEP + post-processing DECOUPLE

초기 retrieval은 이미 `ChatInitialEvidencePipeline.run`으로 일부 분리돼 있다(L3092-L3114 호출, helper 구현 `ChatInitialEvidencePipeline.java:43-84`). `ChatVectorRetrievalStep`도 vector skip/실행 결과를 명시적으로 반환한다(`ChatVectorRetrievalStep.java:31-90`). 이 방향은 KEEP이다.

반면 needle 2-pass rerank(L3130-L3256), vector gap recovery(L3274-L3286), lineage trace(L3292-L3337)는 다시 ChatWorkflow 안에서 `topDocs/fused`를 바꾼다. retrieval “완료”가 두 번 이상 존재하므로 post-processing은 `RetrievalResultProcessor`로 DECOUPLE 대상이다.

### 4. promotion과 H1 evidence gap — CONSOLIDATE

promotion은 workflow의 attachment/alias/web 분기(L3717-L3759)에서 detailed API를 호출하고, null이면 legacy fallback(L3751-L3758)으로 내려간다. 서비스 내부는 relevance filter, evidence gate, citation gate, exception fail-soft, TraceStore/OrchEvent/DebugEvent emission을 한 메서드에 묶고 있다.

- workflow anchor: `main/java/com/example/lms/service/ChatWorkflow.java:3717-3797`
- promotion decision anchor: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:322-579`
- observability anchor: `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java:970-1039`

H1(`retrievedCount/promptEvidenceCount`는 있으나 `promptCitableCount=0`)의 정적 고위험 지점은 이 결합이다. 단, 라이브 실행이 금지된 이번 감사에서 H1의 실제 런타임 원인을 증명하지는 않았다.

### 5. L3500-L4300 prompt assembly — REFINE/CONSOLIDATE

이 구간에서는 graph expansion이 `promptWebDocs`를 직접 바꾸고 사용자 이벤트를 발생시키며(L3481-L3524), dynamic compression이 evidence를 제거하거나 compressor를 우회한다(L3534-L3575). learning/attachment/debug context도 같은 builder 입력으로 합쳐진다(L3591-L3715).

prompt build observability도 중복이다. TraceStore mirror/`prompt.events`(L4015-L4096), prompt builder(L4102-L4104), RAG pipeline event(L4145-L4162), faithfulness publisher(L4164-L4174), debug event(L4178-L4240), `reportInitialPromptPrepared`(L8694-L8704)가 하나의 prompt 생명주기를 서로 다른 스키마로 기록한다.

- classification: evidence preparation은 REFINE, observability는 CONSOLIDATE
- safe seam: `PromptEvidencePreparationResult` + `PromptObservationPublisher`

### 6. model invocation — KEEP + REFINE

`ChatLlmGenerationStep.generate`는 streaming publication permit과 `answer_generation_started`, latency 기록을 한 곳에 모은다(`ChatLlmGenerationStep.java:58-83`). 이 boundary는 KEEP이다.

그러나 `modelRouter.routeMain`은 본격 message 생성 전인 L3624-L3629에 실행되고, 이후 output policy와 loadout이 instructions/max token budget을 다시 계산한다(L4270-L4375). prompt가 model에 의존하고 model 선택이 prompt 특성에 의존하는 양방향 결합이다. `ModelInvocationPlan`에 model decision, context limit, output budget, prompt fingerprint를 담아 REFINE해야 한다.

### 7. L5800-L6500 verification/public release — DECOUPLE/REPLACE

verification route는 L5902 부근에서 non-DIRECT route를 `HYBRID_AGENTIC_RAG`로 override하고, 최종 단계는 verification outcome, memory acceptance, promotion, unverified release, insufficient excerpt, provisional guidance가 같은 cascade에서 decision을 계속 새로 만든다. final answer emission과 ledger는 L6495-L6512에 있다.

`applyFinalVerificationReleaseGate`는 상태별 분기를 제공하지만 overload가 많고 release helper가 여러 곳에서 decision을 만든다(L12270-L12310, L12493-L12609). `publicUnverifiedReleaseAllowed`는 9개 이상의 boolean term으로 계산되고(L5224-L5262), expansion suppression은 문자열 reason cascade다(L5270-L5296).

- verification/release boundary: DECOUPLE
- release 정책 boolean/string cascade: REPLACE
- `FinalVerificationReleaseDecision` value object 자체: KEEP

## duplicate trace/event emission — H4 정합 증거

`ChatRunExecutionContext.java:141-173`의 dedupe 대상은 `source_search_started`, `search_expansion_started` 두 code뿐이다.

| event code | emission sites | dedupe 여부 |
|---|---|---|
| `source_search_started` | `ChatInitialEvidencePipeline.java:53`, `ChatInitialEvidencePipeline.java:61`, `ChatVectorRetrievalStep.java:82` | yes |
| `search_expansion_started` | `ChatWebRetrievalStep.java:319`, `ChatWorkflow.java:9979` | yes |
| `prompt_complete` | `ChatWorkflow.java:8700`, `ChatWorkflow.java:9799` | no |
| `answer_generation_started` | `ChatLlmGenerationStep.java:72`, `ChatWorkflow.java:9801` | no |

따라서 H4는 단순 logging 버그라기보다 stage emission owner 규칙 부재의 증상이다. dedupe는 migration용 안전장치로 남기고, emission은 stage runner hook으로 CONSOLIDATE하는 것이 안전하다.

## 설계 비교

| 설계 | 장점 | 단점 | 판정 |
|---|---|---|---|
| 현재 monolith 유지 + trace key 추가 | 최소 diff | owner 없는 mutable state와 중복 emission이 계속 증가 | 단기 진단용만 |
| stage context/DTO 우선 분리 + 기존 helper 확장 | 기존 seam 재사용, regression 경계 생성 가능 | 초기 wrapper 증가 | 권장 |
| 대규모 즉시 재작성 | 장기 구조 단순화 | 5,074라인 흐름과 release 정책의 behavioral drift 위험 | 비권장 |

## 6-way 분류 요약

- KEEP: `ChatInitialEvidencePipeline`/`ChatVectorRetrievalStep`, `ChatLlmGenerationStep`, `FinalVerificationReleaseDecision` value object
- REFINE: prompt evidence enrichment/compression, model invocation plan, guard detour retry lineage
- CONSOLIDATE: promotion decision/observability, prompt observability, stage emission owner
- DECOUPLE: giant orchestration method, retrieval plan/post-processing, prompt assembly, verification/release authority
- REPLACE: `publicUnverifiedReleaseAllowed` boolean/string release policy cascade를 structured policy decision 또는 small state machine으로 교체
- RETIRE_CANDIDATE: `legacyPromotionResult` fallback(`ChatWorkflow.java:3751-3758`, `11153-11158`)

## 권한 밖 실행(NOT_RUN)

- Gradle compile/test: NOT_RUN — 브리프의 analysis/evidence mode에서 Gradle 금지
- server restart 및 live `/chat` 확인: NOT_RUN — server restart/live paid API 금지
- `promptCitableCount`/`finalPublicCount`의 런타임 재현: NOT_RUN — live 실행 없이 정적 감사만 수행
- 제품 코드 patch: NOT_RUN — 수정 허용 범위가 보고서와 `var/.../d05-chatworkflow-coupling-map/`로 제한됨

## 우선 적용 순서

1. `RetrievalPlan`, `PromptEvidencePreparationResult`, `VerificationResult`, `PublicReleaseDecision` DTO와 canonical lineage schema 정의
2. stage emission owner 통합 및 `PromptObservationPublisher` 도입
3. SECTION 2 prompt assembly boundary extraction
4. verification/release cascade를 단일 `ReleaseGate` authority로 이동
5. detailed promotion non-null contract 확보 후 legacy promotion fallback 제거
