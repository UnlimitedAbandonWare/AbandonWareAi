[CODEX SOL 6.2 RESUME SUCCESS] Thread: 01a24920-fe96-70c3-8913-2b124a395687 Session: C:\AbandonWare\demo-1\demo-1\src\data\agent-handoff\agy-codex\20261206-112255-exec-resume-73xggggw

--- Output ---
# [SOL-01] 총괄 아키텍처 재설계

**결론.** `ChatWorkflow`를 턴의 실행 순서 소유자로 유지하고, 검색 개시 이벤트·단계별 실행 계획·추가 검색 승인에 각각 단일 소유자를 둔다. `SEARCH_STARTED` 복수 발행과 그래프 조기 반환 전 발행은 소스에서 확인했다. 실행 진동은 계획 재적용 시 남는 오버라이드와 복수의 검색 보강 진입점에서 구조적 위험을 확인했다. 동일 턴의 반복 실행 횟수와 사용자 화면 영향은 미실측이다. `ChatApiController.java:5800–5812`, `ChatWorkflow.java:2446,2662,3492–3498,3776–3789,4754–4779`, `ChatRelationEvidenceStep.java:70–98`, `ExecutionPlanApplier.java:82–120`

분석 기준은 캠페인의 H4와 라이브 작업 트리다. 요청된 두 구간은 각각 **압축·근거 조립·프롬프트 확정**, **검증 결과 해석·공개 결정·후처리·저장 자격**의 경계로 읽었다. Gradle의 제품·테스트 소스 경로는 `main/java`, `src/test/java`다. [CAMPAIGN.md](/C:/AbandonWare/demo-1/demo-1/src/docs/ops/adaptive-arch-20261206/CAMPAIGN.md:23) · [build.gradle.kts](/C:/AbandonWare/demo-1/demo-1/src/build.gradle.kts:910) · [ChatWorkflow.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:3532) · [ChatWorkflow.java](/C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/ChatWorkflow.java:5852)

## 1. 여섯 가지 판정

| 판정 | 대상 | 판단과 설계 방향 |
|---|---|---|
| **KEEP** | `DynamicRagRoutePolicy.select()`, `StrategyConflictResolver.resolve()`의 우선순위 | 전자는 의도에 따라 5개 검색 경로를 고르고, 후자는 실행 신호가 충돌할 때 `EXTREMEZ > HYPERNOVA > OVERDRIVE`로 주 모드를 하나 정한다. 두 결정축을 유지한다. 위험도에 따른 검증 필요성은 검색 모드와 독립적으로 전달한다. `DynamicRagRoutePolicy.java:11–18,52–83`, `StrategyConflictResolver.java:48–77` |
| **REFINE** | `SearchDecisionService.decide*()`, `ExecutionPlanApplier.apply()` | 일반 AUTO와 공개 채팅의 경량 검색 기본값은 별도 정책이며, 워크플로가 적용 경로를 선택한다. 이 선택 결과를 후속 검색의 입력으로 고정한다. 계획 재적용에서는 그 계획이 소유한 값까지 일관되게 교체한다. `SearchDecisionService.java:361–450,475–495`, `ChatWorkflow.java:1710–1732`, `ExecutionPlanApplier.java:34–39,66–120` |
| **CONSOLIDATE** | `SEARCH_STARTED` 발행과 추가 검색 승인 | 웹·벡터·확장 상태와 그래프 직접 이벤트가 동일 턴에서 겹친다. 턴 개시는 `ChatRunExecutionContext`, 추가 논리 질의 승인은 기존 `SelfAskSearchBudget`을 재사용한다. `ChatInitialEvidencePipeline.java:52–65`, `ChatVectorRetrievalStep.java:82–84`, `ChatApiController.java:5800–5812`, `ChatWorkflow.java:3492–3498`, `SelfAskSearchBudget.java:83–115,136–147` |
| **DECOUPLE** | `ChatWorkflow.continueChatInRequestContext()`의 단계 경계 | 기존 검색·그래프·프롬프트·생성 컴포넌트를 유지한다. 먼저 근거 조립의 **근거 평가 → 검색 요청** 역방향 호출과, 최종 공개 구간에서 본문·인용·저장 자격을 반복 수정하는 결합을 줄인다. 컴포넌트 결과로 경계를 검증할 수 있어야 한다. `ChatWorkflow.java:1508,3096,3540–3549,3776–3789,4094–4099,4607–4615,6123–6196,6292–6320` |
| **REPLACE** | `ExecutionPlanApplier.deriveSignals()`의 계획 출력 재입력 | `routing.trigger.highRiskTail`은 resolver가 발행하고 다음 plan 적용이 읽는다. 이 키의 제어 입력 역할을 현재 요청의 명시적 위험 신호로 대체한다. 출력 trace는 관측용으로 유지한다. `ExecutionPlanApplier.java:43–63`, `StrategyConflictResolver.java:125–136` |
| **RETIRE_CANDIDATE** | `stageHints.*` 중 실행 소비자가 확인되지 않은 힌트 | resolver는 skip·deferred·parallel verify·fast emit·retry 힌트를 기록하고 applier는 override로 복사한다. 확인한 제품 소스에서는 선언·기록 외 직접 소비자를 찾지 못했다. 호환 소비자 확인 뒤 실행 계약에서 제외할 후보로 둔다. `ExecutionPlan.java:20–24`, `StrategyConflictResolver.java:79–103`, `ExecutionPlanApplier.java:71–77` |

## 2. H4 원인과 최소 수정안

### P0. 턴당 `SEARCH_STARTED` 한 건

- **확정된 경로.** 초기 웹 또는 RAG 전용 분기가 `source_search_started`를 보고한다. 별도 벡터 단계도 실행 조건을 통과하면 같은 코드를 보고한다. 컨트롤러는 인스펙터 관측 시 두 검색 상태 코드를 모두 `SEARCH_STARTED`로 바꾸며, 그래프 경로는 실행 이벤트 관측기에 직접 전달된다. UI는 수신한 `SEARCH_STARTED`마다 검색 수를 증가시킨다. `ChatInitialEvidencePipeline.java:52–65`, `ChatVectorRetrievalStep.java:31–59,82–84`, `ChatApiController.java:2964,3523–3529,5800–5812`, `ChatWorkflow.java:3492–3498`, `chat-progress-view.js:220–226`
- **수정안.** `ChatRunExecutionContext.reportRagStage()/reportExecution()`에 턴별 검색 개시 경로를 한 곳으로 둔다. 유효한 첫 검색 개시만 원자적으로 선점해 `SEARCH_STARTED`를 발행한다. 기존 상태 코드는 그대로 전달하고 `ChatApiController.emitObservedRagStage()`의 별도 실행 이벤트 생성은 제거한다. 그래프 알림은 `ChatWorkflow`의 `expand()` 호출 전에서 `ChatRelationEvidenceStep.expand()`의 사전 조건·질의 쌍 승인 후, 첫 작업 제출 성공 지점으로 옮긴다. 후속 구간의 상태·결과와 기존 `EVIDENCE_FOUND`·`PLAN_UPDATED`는 계속 기록한다. `ChatRunExecutionContext.java:138–173`, `ChatApiController.java:5800–5841`, `ChatWorkflow.java:3492–3526`, `ChatRelationEvidenceStep.java:70–104`
- **수락 조건.** 직답과 사전 조건에서 반환된 단독 그래프 경로는 0건. 웹→벡터→그래프·확장과 그래프 단독 승인 경로는 각각 1건. 등록부·SSE·재생에서 동일한 실행 이벤트를 관측하고 취소 후 늦은 발행은 0건이어야 한다. 기존 실행 이벤트·취소 테스트와 그래프 쌍 승인 테스트를 확장한다. `ChatRunExecutionContext.java:157–189`, `CodexExecutionEngineIntegrationTest.java:49–65,117–128`, `ChatRelationEvidenceStepTest.java:60–73`

### P1. 계획의 단계별 재평가와 현재 값의 일치

- **확정된 경로.** 초기 계획과 플래너 이후 계획이 각각 적용된다. 주 모드와 enable 플래그는 매번 덮어쓰지만 ExtremeZ의 skip 해제·상향 값, Hypernova의 strict 값, 일부 Gacha 별칭은 해당 분기에 들어갈 때만 쓰인다. 두 번째 계획이 다른 모드이면 같은 컨텍스트에 이전 계획 값이 남을 수 있다. ExtremeZ AOP는 해당 skip 값과 별칭을 실제로 읽는다. `ChatWorkflow.java:2446–2454,2658–2670`, `OrchestrationSignals.java:217–237`, `ExecutionPlanApplier.java:71–127`, `ExtremeZBurstAspect.java:174–191,509–524`
- **수정안.** `ExecutionPlanApplier.applyOverrides()/applyDualGear()`에서 이전 적용이 쓴 키의 기저값을 복원한 뒤 현재 계획을 적용한다. 명시적 요청·상위 정책의 값을 복원 대상으로 구분한다. Strike·웹 제한·aux 장애의 허용 여부는 상위 제약으로 전달하고, 부스터 활성화가 그 제약을 덮어쓰는 세 override를 제거한다. `deriveSignals()`에서 resolver 출력 키의 재입력도 끊는다. 플래너 이후 상태는 다시 읽되, 첫 검색이 승인된 뒤에는 예산·허용 범위를 줄이거나 정지할 수 있게 하고 부스터 확대는 종료한다. `ExecutionPlanApplier.java:34–63,66–127`, `ChatWorkflow.java:2658–2670`, `StrategyConflictResolver.java:133–136`
- **수락 조건.** 동일 `GuardContext`에서 ExtremeZ→Normal, Hypernova→Normal 및 burst→baseline 전이를 검사한다. 활성 플래그, skip, strict, 별칭이 모두 두 번째 결정과 일치하고 명시 override는 보존돼야 한다. 기존 테스트는 적용당 한 번 resolve와 다음 단계 재평가를 기대한다. `ExecutionPlanSingleResolutionTest.java:13–22`

### P2. 검색 보강과 검증 수리의 승인 분리

- **관측된 경계.** Needle 2차 검색, 벡터 공백 복구, 그래프, 조립 중 검색 구제·별칭 회수, 초안 공백 복구는 각각 진입 조건을 가진다. 그래프 쌍과 별칭은 이미 같은 예산 객체를 사용한다. 해당 객체는 기본 논리 질의 1개, 확장 시 최대 3개, HTTP 최대 6개를 관리한다. 동일 질의 재사용을 허용하므로 질의 수 제한만으로 보강 단계의 중복 진입을 판별할 수 없다. `ChatWorkflow.java:3130–3152,3274–3287,3481–3498,3601–3615,3776–3789,4754–4779,10949–10970`, `SelfAskSearchBudget.java:83–115,136–147`
- **수정안.** `SelfAskSearchBudget`에 신규 보강 라운드의 승인·종료 사유를 요청 단위로 추가하고, `ChatWorkflow`의 각 보강 호출 직전과 `ChatRelationEvidenceStep.expand()`의 질의 쌍 승인에서 공통으로 소비한다. 초기 계획에 승인된 질의와 증거 공백으로 추가된 라운드를 구분한다. 그래프 지지·반증 쌍은 논리 질의 두 슬롯을 쓰는 라운드 한 건으로 처리한다. 압축 전 근거가 충분했다면 원본 보존을 우선하고, 신규 근거가 없거나 401/403/429·취소·시간 부족이면 외부 보강을 닫는다. 초안 이후 외부 검색은 앞선 보강이 시작되지 않았고 공개 본문이 아직 없는 경우로 제한한다. `ChatWorkflow.java:3532–3549,4751–4769,9724–9729,11094–11101`, `ChatRelationEvidenceStep.java:88–108`, `SelfAskSearchBudget.java:83–115`
- **수락 조건.** 복합 관계형 요청에서 초기 검색과 승인된 보강 한 라운드가 가능해야 한다. 압축 손실만 발생하면 원본으로 복귀한다. 보강 결과가 비어도 별칭·초안 단계가 다시 검색하지 않아야 한다. 동일 스냅숏의 검증·인용 수리는 verifier 내부 예산으로 처리한다. `ChatRelationEvidenceStepTest.java:60–73`, `ChatWorkflow.java:3540–3549,9761–9785`, `FactVerifierService.java:3077–3126`

## 3. YAML과 실제 집행

| 영역 | 확인된 집행과 경계 차이 |
|---|---|
| **`fixed_core`** | YAML은 운영 도구 경로와 변경 조건을 열거한다. Python `risk_tier_oracle.py`는 별도 상수·basename·prefix로 위험을 판정하고 YAML 자체도 보호 경로로 분류한다. `shared_vision_arbiter.py`의 참조는 변경 영향 분류에 쓰인다. 조사한 Java 제품 경로에서 이 YAML을 로드해 검색·공개 불변식을 집행하는 연결은 확인되지 않았다. `orchestration-zones.yaml:7–38`, `risk_tier_oracle.py:25–56,131–140,178–188`, `shared_vision_arbiter.py:202–212`, `ChatWorkflow.java:6123–6141`, `RagControlPresentationBoundary.java:104–138` |
| **`fluid_adaptive`** | YAML 레지스트리의 `AGENTS.md`·`GEMINI.md`는 Python oracle에서 고위험 basename이다. Python 처방이 검증하는 세 노브는 `readyBatchLimit`, `briefProfile`, `contextWeights`이며, CAS 쓰기는 지정 샌드박스 경로로 제한된다. Java의 검색 경로와 부스터 override는 별도 코드에서 결정된다. 따라서 레지스트리 소속·쓰기 권한·제품 실행 권한을 독립적으로 명시해야 한다. `orchestration-zones.yaml:40–64`, `risk_tier_oracle.py:50–56,131–140`, `prescribe.py:169–192`, `run.py:198–199,390–407`, `DynamicRagRoutePolicy.java:11–18`, `ExecutionPlanApplier.java:82–120` |
| **`experimental_sandbox`** | Python은 `configs/selfimprove.yaml`을 읽고 별도 설정으로 승격 경로를 통제한다. 확인한 설정의 `promotionEnabled`는 `false`다. 쌍 수·부트스트랩은 Python 기본값이며, 처방의 명시적 교정은 증거 3건·세션 2개 조건의 예외다. YAML의 SOL2 카나리·롤백 필드가 이 경로에 자동 연결된 근거는 확인되지 않았다. Java에서는 `DualGearPolicy`의 Gacha 변형이 plan override를 거쳐 실제 검색 후보에 들어간다. 이는 Python 실험 산출물의 유입이 아니라, 제품 탐색의 별도 승인·상한을 명시해야 하는 경계다. `orchestration-zones.yaml:66–97`, `selfimprove.yaml:5–11`, `run.py:803–805,852–878,993–996`, `measure.py:268–270`, `prescribe.py:220–227`, `DualGearPolicy.java:34–43`, `ExecutionPlanApplier.java:109–120`, `ExtremeZBurstAspect.java:509–524` |

**최소 config 변경안.** `orchestration-zones.yaml:6,40,66,86`에 적용 범위와 실제 집행 지점을 명시한다. 운영 도구의 보호·처방·샌드박스 참조는 각각 oracle·처방 검증·CAS 경계를 가리키고, 제품 제어는 Java의 요청 제약·검색 예산·공개 경계를 가리키도록 한다. Python 정책 일치 검사는 변경된 YAML 필드와 기존 검증값을 비교하는 집중 검사로 시작한다. 제품 Gacha는 기존 계획 안에서 상한을 적용하고, `selfimprove` 후보는 기존 샌드박스 승인 경로에 둔다. `risk_tier_oracle.py:131–140`, `prescribe.py:169–192`, `run.py:390–407,622–647`, `ExecutionPlanApplier.java:109–120`, `SelfAskSearchBudget.java:107–147`

## 4. 동적 실행의 10필드 계약 제안

아래는 **제안 계약**이다. 전이는 `Intent → Strategy → Retrieval/Graph → Evidence Assembly → Draft → Claim Verification → Targeted Repair → Final Release → Telemetry`로 진행한다. 수리는 새 후보의 한정된 재검증을 허용한다. 최종 공개의 의미 결정은 `ChatWorkflow`, 사용자에게 보이는 투영과 저장 가능 본문은 기존 `RagControlPresentationBoundary`를 활용한다. 실행 계획·공개 투영을 연결할 새 중앙 실행기는 필요하지 않다. `ChatWorkflow.java:4094–4099,4607–4615,5756–5771,6123–6141,6512–6525`, `RagControlPresentationBoundary.java:104–138`, `ChatApiController.java:4138–4145,6775–6782`

| 단계 | 목적 · 활성화 · 비활성화 | I/O · 결정 권한 | 예산/타임아웃 · 폴백 · 루프 종료 | 검증 · 충돌 방지 |
|---|---|---|---|---|
| Intent | 요구·범위 판정 · 유효 턴 · 취소 시 종료 | 질문·명시 모드·세션 사실 → 검색 결정과 제약 · `SearchDecisionService` | 로컬 판정 · 모호성은 결정 사유에 기록 · 한 번 확정 | OFF·직답·최신성 회귀 · 사용자 제약 우선. `SearchDecisionService.java:361–450,475–495` |
| Strategy | 모드 충돌 해결 · 검색/검증 계획 필요 · 요청 제약으로 제외 | 의도·현 단계 신호 → 주 모드와 실행 상한 · resolver/applier | 요청 잔여시간 · 허용된 기본 계획 · 초기와 플래너 이후 평가 후 검색 확대 잠금 | 모드 전이 검사 · 이전 계획의 출력과 임시 값 제거. `ChatWorkflow.java:2446,2662`, `StrategyConflictResolver.java:48–77`, `ExecutionPlanApplier.java:34–63` |
| Retrieval/Graph | 승인 근거 확보 · 허용된 검색 또는 관계 공백 · 충분/금지/종료 상태 | 질의·남은 예산 → 근거·경로 결과 · 기존 retrieval step과 `SelfAskSearchBudget` | 공통 질의·HTTP 상한과 종료 시각 · 승인된 기존 근거 · 보강 한 라운드 종료 | 최초 이벤트·실제 작업·근거를 대조 · 그래프 쌍 원자 승인. `SelfAskSearchBudget.java:92–115,136–147`, `ChatRelationEvidenceStep.java:70–108` |
| Evidence Assembly | 출처 결합·프롬프트 동결 · 수집 결과 준비 · 후보 확정 시 종료 | 원본·압축본 → `PromptContext`와 출처 연결 · `ChatWorkflow`/`PromptBuilder` | 컨텍스트 예산 · 출처 손실 시 원본 복귀 · 검색 필요 시 공통 승인 경로 사용 | 원본·압축본의 인용 가능 근거 비교 · 빈 압축 결과가 새 검색 권한을 만들지 않음. `ChatWorkflow.java:3532–3549,3776–3789,4094–4099` |
| Draft | 스냅숏 기반 초안 생성 · 프롬프트 준비 · 취소/종료 | 확정 모델·메시지 → 초안과 호출 관측 · 기존 생성 단계 | 생성 시간과 출력 한도 · 허용된 부분 응답 또는 실패 안내 · 생성 결과 인계 | 모델 호출 귀속 및 공개 접두부 일치 · 공개 후 본문 교체 금지. `ChatWorkflow.java:3617–3623,4607–4621,4751–4769,6304` |
| Claim Verification | 주장·출처 판정 · 검증 필요 · 검증 생략이 허용된 턴 | 초안·고정 근거 → 지원/부분/미확인 판정 · `FactVerifierService` | 검증 잔여시간 · unknown 또는 확인된 부분 · 결과 반환 | 수리 후보는 자체 판정 필요 · unknown은 성공·저장 승인으로 승격 금지. `ChatWorkflow.java:5756–5836,5926–5946`, `FactVerifierService.java:3077–3085` |
| Targeted Repair | 실패한 주장만 수리 · 유형·예산 충족 · 취소/공개 완료/진전 없음 | 실패 주장·해당 출처 → 후보와 재검증 결과 · verifier 내부 수리, 신규 검색은 기존 공통 승인 | 기존 수리 횟수·시간 제한 · 확인된 부분 또는 보류 · 같은 입력으로 재진입 종료 | 후보별 판정·종료 사유 검증 · 동일 검색 재개와 단순 재생성 방지. `FactVerifierService.java:116,3087–3126`, `ChatWorkflow.java:4751–4769` |
| Final Release | 공개·저장 자격 확정 · 후보와 판정 준비 · 취소 후 커밋 차단 | 본문·인용·판정 → 공개 투영과 저장 자격 · 워크플로 및 기존 투영 경계 | 남은 시간 내 최종 처리 · 확인된 부분 또는 근거 부족 안내 · 결과 한 번 확정 | 후처리 본문·인용 결속과 공개/저장 일치 · 강제 보류를 후속 단계가 완화하지 못함. `ChatWorkflow.java:6123–6196,6292–6320,6408–6424`, `RagControlPresentationBoundary.java:104–138` |
| Telemetry | 결정·실행·결과 관측 · 승인/완료/취소 · 종료 후 늦은 이벤트 차단 | 실제 이벤트·카운트·사유 → 턴별 원장 · 기존 run context/registry | 유한 이벤트 원장 · 진단 실패 시 응답 경로 유지 · 종료 상태에서 발행 완료 | 이벤트·실행 수·최종 공개 사유 대조 · 관측 결과는 현 턴의 실행 권한을 새로 부여하지 않음. `ChatRunExecutionContext.java:150–189`, `ChatWorkflow.java:6370–6398`, `ChatRunRegistry.java:1083–1095,1158–1182` |

**검증 상태.** 요청된 다섯 분석 항목을 라이브 소스 근거로 확인했다. 수정안의 수락 테스트와 제품 런타임 검증은 미실행이며, 발행 중복 제거와 실행 진동 해소는 구현 후 검증할 항목이다. `CodexExecutionEngineIntegrationTest.java:49–65,117–128`, `ExecutionPlanSingleResolutionTest.java:13–22`, `ChatRelationEvidenceStepTest.java:60–73`

LOOP_CHECKS: 5/5
