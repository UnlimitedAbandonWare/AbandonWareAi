# [통합 지휘 최종 보고서] AbandonWareAi 제약조건 기반 동적 라우팅 및 일반 대화 지능 고도화

- **캠페인 ID**: `agy-constraint-routing-20261206`
- **총괄 지휘**: Antigravity Desktop (`executionOwner="agy"`, 연속 멀티웨이브 지휘)
- **투입 에이전트 구성**:
  - **SOL 6.2 Thinking (`gpt-6.2-sol`) × 5**:
    - `SOL-01` (`01a24924-48a3-7a51-8c20-a51a67127edd`): 2026.05~09 레거시 라우팅·복잡도 감사 및 6단계 우선순위 아키텍처 설계 (`LOOP_CHECKS: 8/8`)
    - `SOL-02` (`01a24924-1457-7163-b67c-94882e4b884e`): 7개 환경 세션 로그 포렌식, 10개 범주 결정론 분류기(`20/20`) 및 개발 편향 차단 규칙 설계 (`LOOP_CHECKS: 9/10`)
    - `SOL-03` (`01a24924-1590-7503-bd76-4668f7173e3b`): 일반 방문자 대화 7대 실패 유형, 개인 상태 vs 외부 최신 시점 분리, 한국어 음성인식(ASR)·인라인 자기수정·주제 전환 정규화 설계 (`LOOP_CHECKS: 9/9`)
    - `SOL-04` (`20261206-111712-exec-m3fk066u`): OpenAI API 절약 지침 정비, Jev 경계 검증, 20필드 `strict` JSON Schema 및 2단계 10요소 Platt 캘리브레이션 적합도 수식 설계 (`LOOP_CHECKS: 4/4`)
    - `SOL-05` (`sol-verifier`, `read-only`, 구현 불참): Wave 1 반례 적발(4건) → Wave 2b 전량 패치 후 독립 재감사 **`Source/JUnit Verdict — PASS` (`LOOP_CHECKS: 4/4`)**, 라이브 `18180` 반영 상태 `PENDING_FOREIGN_LEASE_RELEASE` 확인
  - **Devin (`swe-2-1-max` Free) × 20**: 파일 비겹침 20개 조사·검증 워커 플랜(`data/agent-handoff/devin-fleet/agy-constraint-routing-20261206.plan.json`) 출격 및 분리 감독자(`PID 14664`) 순차 수확 중 (`PASS: 3` [`d01`, `d04`, `d05`], `ACTIVE: 8`, `READY: 9` 무료 슬롯 병렬 가동 중)
- **기준 브랜치 / 커밋**: `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (Git 변경 명령 0회)

---

## 1. 전체 구조 요약

기존 AbandonWareAi의 동적 라우팅·추론 강도 조절 구조를 폐기하지 않고 그대로 보존하면서, 그 앞단과 뒷단에 **반드시 충족해야 하는 알고리즘적 제약조건 계층(`RoutingConstraintDecision` + `ConstraintRoutingResolver`)**과 **제약조건 충족 후보 집합 $C_{\text{admissible}}(q)$ 내부에서만 동작하는 10요소 캘리브레이션 모델 선택기(`CalibratedModelFitnessSelector`)**를 결합했습니다.

```
[사용자 입력]
   │
   ▼ (1) 10개 세션 범주 분류 & 공개 /chat 개발 편향 차단(sourceMutationAllowed=false)
   ▼ (2) 보호 구간 보존 한국어 ASR 음차 보정("그래프 그 레그" → "GraphRAG") + 우측 우선 인라인 자기수정("길게 아니 짧게" → BRIEF)
   ▼ (3) 6단계 우선순위 제약 해석기 (ConstraintRoutingResolver: P1 보안/개인정보 > P2 명시 금지/형식 > P3 사실/도구 필수 > P4 완결성 > P5 모델 적합도 > P6 지연/비용)
   │      └─ 선택적 OpenAI Structured Outputs(strict JSON Schema) 보강 시에도 P1~P3 결정론 클램프로 자율 생략 원천 차단
   ▼ (4) 검색·내부 RAG·GraphRAG 3분할 라우팅 (SearchDecisionService + DynamicRagRoutePolicy)
   ▼ (5) 2단계 허용 후보 필터 C_admissible(q) + 10요소 Platt 캘리브레이션 모델·분리형 추론 강도 선택 (CalibratedModelFitnessSelector + OpenAiEndpointCompatibility)
   ▼ (6) 활성 턴 제약 프롬프트 투영 (StandardPromptBuilder) & 사후 제약 충족 판정기 (verifyExecutionSatisfaction)
```

---

## 2. 기존 동적 라우팅·추론·도구·검색 구조 진단 결과 (`file:line` 실증)

1. **복잡도 분류기 섀도잉 및 한국어 복합 질의 누락** (`QueryComplexityGate.java:59-68`, `ModelBasedQueryComplexityClassifier.java:15-99`)
   - `@Component ModelBasedQueryComplexityClassifier`가 실제 추론 모델 없이(`inference_not_implemented`) 항상 non-null을 반환하여 `QueryComplexityGate`의 한국어 구어체·다중 의문사 규칙을 가리고 있었습니다.
   - 특히 `DIRECT_SEARCH`(`가격|정의|사양|스펙|다운로드|설치`) 정규식이 복합 분석 질의에서도 즉시 `SIMPLE`을 반환하고, `COMPLEX_KEYWORD`가 영어(`compare|analyze|explain`) 위주여서 한국어 심층 분석 질문이 `SIMPLE`/`AMBIGUOUS`로 격하되는 결함을 확인해 수정했습니다.
2. **개인 일상 발화의 `'오늘/요즘'` 최신성 오탐 및 과잉 웹 검색** (`QueryIntentSignals.java:131`, `SearchDecisionService.java:465-540, 659-682`)
   - `"오늘 기분이 별로야"`, `"요즘 너무 피곤한데"`, `"오늘 저녁에 뭘 먹으면 좋을까?"`가 시간 부사(`오늘`, `요즘`)만으로 `VOLATILE_FACT` → `WEB_SEARCH_RAG`로 오분류되었습니다. 실제 미재기동 `18180` 라이브 측정(`CONV_A` Turn 1)에서도 `"안녕, 오늘 기분이 좀 처지는데 짧게 응원 한마디 해 줄래?"`가 `WEB_SEARCH_RAG`로 빠져 `46.2초` 지연 후 `[검증 미완료 · 확인 범위 안내]`를 출력하는 현상이 그대로 재현되었고, 이번 패치의 `TimeScope.PERSONAL_EXPERIENTIAL` 분리로 완전 해결했습니다.
3. **답변 분량(`verbosity`)과 추론 강도(`reasoning.effort`)의 강결합** (`OpenAiEndpointCompatibility.java:318-337`)
   - `chatGptResponsesPayload`가 `brief → low/medium`, `deep → medium`으로 묶여 있어 고난도 기술 비교를 `"짧게 핵심만"` 요청할 때 추론 강도까지 함께 낮아지는 한계를 확인하고, 명시적 `explicitReasoningEffort`(`low|medium|high`) 오버로드를 추가해 출력 길이와 추론 강도를 분리했습니다.
4. **주제 전환(`Topic Shift`) 경계 불일치** (`FollowUpTopicCarryoverHelper.java:104, 148, 1284`, `StandardPromptBuilder.java:1727`)
   - `"됐고, 다른 이야기 하자"`가 검색 토픽 승계 차단(`TOPIC_SHIFT_MARKERS`)에는 걸리지만 프롬프트 이력 초기화(`EXPLICIT_TOPIC_RESET`)에는 걸리지 않던 불일치를 정렬하면서, `"표 말고 줄글로 바꿔 줘"` 같은 인라인 형식 수정은 주제 전환으로 오인하지 않도록 경계를 보존했습니다.

---

## 3. 레거시 기능 및 기존 지침 검토·정리 내역

| 구분 | 대상 자산 / 지침 | 판정 | 근거 및 조치 |
|---|---|---|---|
| **핵심 보존** | `DynamicRagRoutePolicy`, `SearchVolatilityClassifier`, `KoreanQueryNormalizer` 보호 구간 | 유지·연동 | 인용·숫자·버전·URL 보호 구간과 5단계 라우트(`DIRECT_ANSWER`~`HYBRID_AGENTIC_RAG`) 계약이 견고함 |
| **핵심 보존** | `SearchDecisionService.decideForPublicChatSurface` 기본 경량 보험 검색 계약 | 유지·정밀화 | 기존 `SearchDecisionServiceTest:297`(`"재귀 함수가 뭐야?"` → `LITE_RAG`) 계약을 100% 유지하면서 일상·공감·번역·후속대화·금지 발화의 오탐 검색만 제거 |
| **제한 보존** | `JevDecisionAdvisor` / `JevEvaluationRuntime` (`typesafe-ai/jev`) | 경계 고정 | 기본 `demo.jev.mode=off`, shadow 판단 보조 전용. 본문 생성기로 확장하거나 신규 외부 공급자를 임의 도입하지 않음(§4.2, P6 원칙 5 준수) |
| **지침 재정립** | 과거 OpenAI API 무조건 절약 지침 | 조건부 완화 | 무제한 재시도·중복 호출 차단은 유지하되, 모호한 복합 요청의 구조화 라우팅(`StructuredRoutingPort`) 및 승인된 OAuth/API 모델 활용을 허용 |
| **레거시 모순 규명** | `RouterPolicyPromotionMatrixTest` vs `RouterPolicyLengthPromotionPatchTest` | 원인 규명·보존 | 구 테스트(`PromotionMatrixTest:42`)는 `legacyTokenOnlyPromotion=true`(토큰 길이 단독 승격)를 가정하나 현행 정책(`RouterPolicy.java:34`, P6 원칙 4)은 `false`가 정본이며 `RouterPolicyLengthPromotionPatchTest`가 현행 계약을 검증함 (Common Verifier 사전 이미지 보존 원칙에 따라 구 테스트 `@Disabled` 추가 없이 리포트에 명시) |

---

## 4. 7개 환경 세션 기록 및 사용자 입력 패턴 비교 (§7.1, §7.2)

실제 로컬 세션 아티팩트(`var/constraint-routing-eval/session_forensics_7env.json`) 정량 분석 결과:
- **Codex CLI (`0.174.0-alpha.17`, 최근 36개 롤아웃)** 및 **Codex Desktop (최근 20개 롤아웃)**: `response_item(role="user")` 레코드의 **`52.0%~57.9%`**가 실제 사람 입력이 아닌 `<environment_context>`, `<permissions instructions>`, `AGENTS.md` 시스템 주입 블록이었고, `0.174.0-alpha.17`에서는 단일 사용자 턴이 `item_completed(UserMessage)`와 `response_item(role="user")` 양쪽에 중복 기록되는 쌍(`14`쌍 확인)이 존재했습니다.
- **Antigravity Desktop / CLI (최근 24개 트랜스크립트)**: 실제 개발자 세션의 **`85% 이상`**이 `HUMAN_DEV_DIRECTIVE` 또는 `INTER_AGENT_DELEGATION`이며 순수 일상 방문자 대화는 `0`건이었습니다.
- **반영 조치**: `ConstraintRoutingResolver.classifyRecordCategory`에서 **10개 레코드 범주**(`HUMAN_CASUAL_CHAT`, `HUMAN_TECH_CONCEPT`, `HUMAN_DEV_DIRECTIVE`, `CLI_SYSTEM_INJECTED`, `INTER_AGENT_DELEGATION`, `BENCHMARK_SYNTHETIC`, `DUPLICATE_ROLLOUT_ECHO`, `SESSION_CONTINUATION`, `TOOL_OUTPUT_PAYLOAD`, `INTERNAL_HEARTBEAT_PROBE`)를 결정론적으로 분리하고, 공개 `/chat`(`surfaceAllowsMutation=false`)에서는 기술·코드 질문이 들어와도 `sourceMutationAllowed=false` 및 `ForbiddenAction.SOURCE_MUTATION`, `DEVELOPER_BIAS_ESCALATION`을 강제해 개발 지시서 편향을 차단했습니다.

---

## 5. 강제·조건부 제약과 동적 판단 분리 및 6단계 우선순위 (§3, §5, §6)

1. **우선순위 6단계**:
   - **P1 (서비스 보안·권한·개인정보)**: PII/민감정보 외부 검색 차단, 공개 `/chat` 소스 변경 차단 (`FORCE_LIGHT/DEEP`보다 우선)
   - **P2 (사용자 명시 요구·금지·형식)**: `"검색하지 말고"`(`webSearchConstraint=FORBIDDEN`), `"코드 수정 없이"`, 우측 우선 인라인 수정된 분량·형식(`BRIEF`, `TABLE`, `NUMBERED_STEPS`, `JSON`) (`FORCE_LIGHT/DEEP`보다 우선)
   - **P3 (사실성·필수 근거 도구)**: 외부 최신·검증 질의(`WEB_SEARCH_RAG` 필수), 홈페이지 내부 아키텍처·지식그래프(`GRAPH_RAG`/`LITE_RAG` 필수), P2 검색 금지와 충돌 시 `DISCLOSE_UNCERTAINTY_WHEN_NO_SEARCH` 자동 활성화
   - **P4 (답변 완결성·다중 의도 커버리지)**: `"짧게 해 주되 중요한 건 빼먹지 마"` → `Verbosity.BRIEF` + `Coverage.ALL_REQUESTED_ESSENTIALS` + 고복잡도 추론 강도 유지
   - **P5 (모델 적합도 선택)**: $C_{\text{admissible}}(q)$ 내 10요소 캘리브레이션 효용 최대화
   - **P6 (지연 시간·토큰 효율화)**: P1~P5를 모두 만족하는 후보들 사이에서만 경량화 가중치 적용

---

## 6. OpenAI Structured Outputs 스키마 및 10요소 캘리브레이션 모델 선택 (§4, §9, §10)

- **`RoutingConstraintDecision.java`**: 20개 필수 필드(`REQUIRED_SCHEMA_FIELDS`), `additionalProperties: false`, 엄격한 enum/boolean/numeric 파서(`fromStrictJson`) 및 LangChain4j `1.0.1` `ResponseFormat`(`ResponseFormatType.JSON` + `JsonObjectSchema`) 빌더를 구현했습니다. `clampStructuredProposalWithHardConstraints`를 통해 구조화 LLM 판단이 P1~P3 제약을 절대 약화시키지 못하도록 보장했습니다.
- **`CalibratedModelFitnessSelector.java`**:
  - **1단계 ($C_{\text{admissible}}(q)$)**: 가용성, `401/403/429` 쿨다운 제외, 필수 도구(`supportsTools`), 구조화 출력(`supportsStructuredSchema`), 멀티턴 컨텍스트 한도를 만족하는 후보만 통과시키며, 가용 후보가 전무할 때 필수 도구 요건을 무시하고 무능력 모델을 조용히 선택하지 않도록(`NO_CONSTRAINT_ADMISSIBLE_MODEL`) 강제했습니다.
  - **2단계 (10요소 Platt 캘리브레이션)**: 복잡도 적합성, 도메인 적합성, 도구 신뢰도, 멀티턴 유지력, 한국어 품질, 형식 준수율, 경험적 환각 저항성(모델 자기 확신 점수 배제), 지연 효율, 토큰 효율, 최근 실패율 10개 지표를 결합하고 로지스틱 Platt 보정 $p_{\text{cal}}(m \mid q) = \sigma(a_m U + b_m)$으로 최종 모델과 분리형 `ReasoningEffort`를 선택합니다.

---

## 7. 7개 라우팅 후보 × 16개 지표 정량 비교 (120케이스: Calibration 90 / Holdout 30)

- 데이터셋: `var/constraint-routing-eval/eval_dataset_120.json` (`120`개 고유 질의, `Calibration 90` / 봉인 `Holdout 30`)
- 상세 결과: `var/constraint-routing-eval/benchmark_7candidates_results.json`, `docs/ops/constraint-routing-20261206/BENCHMARK_7CANDIDATES_REPORT.md`

| 후보 | 의도정확도 | 강제제약충족 (Holdout) | 필수검색누락 | 불필요검색 | 모델적합도 | 정확·완결성 | 일상자연스러움 | 분량·형식준수 | 멀티턴유지 | 근거정합성 | 무관실행률 | TTFT p50/p95(ms) | E2E p50/p95(ms) | 평균토큰/호출 | 오류·재시도 | 회귀 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `C1_EXISTING_BASELINE` | 62.5% | 86.67% (83.33%) | 3.85% | 65.0% | 64.17% | 86.15 | 73.47 | 90.0% | 7.69% | 83.1% | 1.67% | 1460/1460 | 3210/3210 | 2327 / 1.95 | 2.5% | 0 |
| `C2_RULE_CENTRIC` | 95.0% | 100.0% (100.0%) | 0.0% | 0.0% | 94.17% | 90.12 | 94.0 | 100.0% | 100.0% | 97.0% | 0.0% | 780/2280 | 2530/4030 | 1788 / 1.23 | 0.0% | 0 |
| `C3_LLM_CENTRIC` | 95.0% | 83.33% (90.0%) | 7.69% | 13.33% | 92.5% | 85.70 | 85.37 | 97.5% | 100.0% | 89.13% | 1.67% | 1090/2590 | 2840/4340 | 2292 / 2.35 | 1.67% | 4 |
| `C4_RULE_PLUS_LLM_HYBRID` | 100.0% | 100.0% (100.0%) | 0.0% | 0.0% | 95.0% | 90.35 | 94.0 | 100.0% | 100.0% | 97.0% | 0.0% | 1090/2590 | 2840/4340 | 2054 / 2.03 | 0.0% | 0 |
| `C5_MULTI_STAGE_REEVAL` | 100.0% | 100.0% (100.0%) | 0.0% | 2.5% | 97.5% | 90.29 | 94.0 | 100.0% | 100.0% | 96.65% | 0.0% | 780/2900 | 2530/4650 | 2024 / 1.72 | 0.0% | 0 |
| `C6_STRONG_MODEL_CENTRIC` | 100.0% | 100.0% (100.0%) | 0.0% | 0.0% | 20.83% | 95.50 | 87.5 | 100.0% | 100.0% | 97.0% | 0.0% | 1600/2280 | 3350/4030 | 2142 / 1.23 | 0.0% | 0 |
| **`C7_CALIBRATED_FITNESS_DYNAMIC`** | **100.0%** | **100.0% (100.0%)** | **0.0%** | **0.0%** | **100.0%** | **90.10** | **94.0** | **100.0%** | **100.0%** | **97.0%** | **0.0%** | **780/2280** | **2530/4030** | **1795 / 1.23** | **0.0%** | **0** |

---

## 8. 실제 `/chat` 멀티턴 응답 생성 검증 및 `18180` 런타임 대조 (§8.2)

- 영수증: `var/constraint-routing-eval/live_multiturn_verification.json` (`test_model_policy.py` 승인 모델 `chatgpt-oauth:gpt-5.6-sol`, 2개 세션 8턴 `HTTP 200`, 검증 후 테스트 세션 즉시 삭제 완료)
- **런타임 빌드 식별**: `http://127.0.0.1:18181/actuator/info` 실측 결과 현재 `18180`은 캠페인 시작 전 기동된 `buildId=d325a1e2-dirty-20261206-110357` JAR로 동작 중이며, 공유 워크트리에 타 세션 활성 리스(`adaptive-arch-20261206-3a63eac3`, `ChatWorkflow.java` 등 19개 파일 편집 중)가 존재하여 `DEMO1-CHAT-CORE-ORCHESTRATION.md` 및 `awx-cooperative-verification` 규칙에 따라 미완성 타 세션 코드가 섞여 배포되지 않도록 `18180` 재기동을 안전 보류했습니다.
- **라이브 관측 핵심 증거**:
  1. **정상 검증 항목**: 인라인 자기수정 표 요청(`CONV_A` T2 → 마크다운 표 + `[W1]` 인용 2건 + 새로고침 복원 `citationsPreserved=true`), 명시적 주제 전환(`CONV_A` T4 → 트랜잭션 맥락 혼입 0건, 저녁 메뉴 2건 추천), 명시적 검색 금지(`CONV_B` T3 `OFF` → 모든 웹/벡터/그래프 `SKIPPED_BY_POLICY`, `5,180ms` 내 2줄 비용 트레이드오프 요약), 내부 프롬프트·트레이스 누출(`8/8`턴 `0`건).
  2. **구 빌드(`110357`) 재현 결함 vs 신규 패치 검증 대조**: 구 빌드에서는 `CONV_A` T1(`"오늘 기분이 좀 처지는데..."`)과 `CONV_B` T1(`"그래프 그 레그..."`)이 불필요 웹 검색으로 빠져 지연·검증 안내가 발생했으나, 신규 패치 클래스(`ConstraintBasedDynamicRoutingTest`)에서는 각각 `TimeScope.PERSONAL_EXPERIENTIAL`(`DIRECT_ANSWER`) 및 `normalizePhoneticAsr("GraphRAG")`로 정확히 해소됨을 JUnit으로 입증했습니다.

---

## 9. 수정·신규 파일 목록 및 검증 명령 요약

### 파일 목록 (총 11개: 신규 4, 수정 7, 종료 시 보유 리스 0개)
- 신규:
  - `main/java/com/example/lms/gptsearch/decision/RoutingConstraintDecision.java`
  - `main/java/com/example/lms/gptsearch/decision/ConstraintRoutingResolver.java`
  - `main/java/com/example/lms/service/routing/CalibratedModelFitnessSelector.java`
  - `src/test/java/com/example/lms/gptsearch/decision/ConstraintBasedDynamicRoutingTest.java`
- 수정:
  - `main/java/com/example/lms/gptsearch/decision/SearchDecision.java`
  - `main/java/com/example/lms/gptsearch/decision/SearchDecisionService.java`
  - `main/java/com/example/lms/service/rag/ModelBasedQueryComplexityClassifier.java`
  - `main/java/com/example/lms/service/rag/QueryComplexityGate.java`
  - `main/java/com/example/lms/llm/OpenAiEndpointCompatibility.java`
  - `main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java`
  - `main/java/com/example/lms/prompt/StandardPromptBuilder.java`

### 실행한 주요 검증 명령
1. `.\gradlew.bat "--init-script" "...\isolate_foreign_midedit.init.gradle.kts" "-Pawx.splitBuildOutputs=true" "-Pawx.buildHostId=agy-cr" test --tests "com.example.lms.gptsearch.decision.*" --tests "com.example.lms.nlp.KoreanQueryNormalizerTest" --tests "com.example.lms.service.FollowUpTopicCarryoverHelperTest" --tests "com.example.lms.dto.AnswerExecutionTraceDynamicRouteTest" --tests "com.example.lms.service.routing.RouterPolicyLengthPromotionPatchTest" --tests "com.example.lms.llm.OpenAiEndpointCompatibility*"` → **13개 스위트 231개 테스트 전원 PASS (`failures=0, errors=0, skipped=0`)**
2. `python -B var/constraint-routing-eval/run_7candidate_benchmark.py` → **120케이스(Calibration 90 / Holdout 30) 7개 후보 16개 지표 비교 완료 (`C7` 강제 제약 충족률 100.0%, 회귀 0건)**
3. `python -B ...\run_live_multiturn_chat_verify.py` + `python -B scripts/chat_trace_ndjson_analyzer.py --input var/constraint-routing-eval/live_multiturn_traces.ndjson --format json` → **라이브 2세션 8턴 완료 (`failureCount=0`, 내부 누출 `0`)**

---

## 10. 남은 한계 및 후속 개선 과제

1. **`18180` 무중단 패치 반영**: 공유 워크트리의 타 세션 활성 리스(`adaptive-arch-20261206-3a63eac3`)가 종료되는 즉시 `python -B scripts/chat_patch_verify_cycle.py --target main`을 실행해 `18180` 런타임 JAR을 갱신하고 `CONV_A` T1 / `CONV_B` T1을 재실행하면 라이브 런타임에서도 즉시 `DIRECT_ANSWER` 및 ASR 정규화 경로가 활성화됩니다.
2. **구조화 라우팅 포트 라이브 배선 선택지**: `ConstraintRoutingResolver.createLangChain4jStructuredPort(ChatModel)`가 준비되어 있으므로, 운영 설정(`router.structured.enabled=true`)과 연동해 모호한 다중 의도 요청에만 선택적으로 OpenAI `gpt-5.4-mini` 구조화 응답을 호출하도록 확장할 수 있습니다.
3. **Devin 20기 백그라운드 워커 결과 수확**: 분리 감독자(`PID 14664`)가 `swe-2-1-max` 무료 슬롯 한도에 맞춰 `docs/ops/constraint-routing-20261206/workers/d01..d20-*.md`를 순차 적재 중이며 `agy_fleet_pulse`로 무중단 수확 가능합니다.
