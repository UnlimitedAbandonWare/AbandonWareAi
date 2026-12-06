# AbandonWareAi 레거시 전면 재평가 및 진보적 적응형 아키텍처 고도화 최종 보고서

`실호출 0(유료 외부 API 0 · 무료/승인 OAuth·로컬 하네스만 사용), 비밀 열람 0, 보호 인증/모델/DB 스키마 파괴 0, 종료 시 보유 리스 0`

- **작성 일시**: `2026-12-06 KST`
- **저장소 및 브랜치**: `UnlimitedAbandonWare/AbandonWareAi` · `codex/owned-runtime-browser-restart`
- **기준점(Baseline) 고정**: 지시서 작성 시점 커밋 `fec34fa862a0dd3451d91be8acd33d43d9994488` 대비 실행 시점 라이브 `HEAD` **`d325a1e2d00e7c45226ed7c455a543ad4feda6a7`** (`+447` 커밋 전진, 기존 검증된 작업 트리 변경분 보존)
- **캠페인·실행 식별자**:
  - Antigravity 대화 ID: `fe14f1b3-f621-4872-a9a2-de51be02b5c7`
  - 관리형 실행 ID: `5455ddf803b739a9b8687c6b607ca3a87ddeadfc25fcd1670c76c5c76c5c78294a03f` (`agy-adaptive-arch-20261206`)
  - Devin 20역할 매니페스트: `data/agent-handoff/devin-fleet/agy-5455ddf803b739a9b8687c6b.fleet-progress.json`
  - 소스/문서 리스 기록(전량 해제 완료): `adaptive-arch-20261206-3a63eac3` · `adaptive-arch-uaw-20261206-23910535`

---

## 1. 시기별(2026년 5~12월) 세션·커밋 종합 분석 요약

커밋 이력(`var/adaptive-arch-20261206/baseline/history_and_session_baseline.json`), Codex 세션 마찰 계측(`var/adaptive-arch-20261206/session-audit/codex_friction_7d.json`), Antigravity 전사 패턴(`var/adaptive-arch-20261206/session-audit/agy_patterns_30d.json`), Grok 세션 인덱스(`114`개 세션), 그리고 `SOL-02` 및 Devin `d01`~`d04` 산출물을 교차 대조한 결과는 다음과 같다.

| 시기 | 커밋 수 | 당시 핵심 설계 의도 및 원형 메커니즘 | 실제 구현 상태 및 레거시·부작용 발생 구조 |
| --- | ---: | --- | --- |
| **2026년 5~7월** | `16` | 초기 Spring Boot + LangChain4j `1.0.1` 기반 학습/채팅 통합, 하이브리드(Vector+BM25) 검색 원형, `PromptBuilder`(`DATA_ONLY`) 프롬프트 경계, `FactVerifierService` 1차 환각 방어선 수립 (`d01`) | 원형 책임 자체는 명확했으나 이후 모든 제어 흐름이 `ChatWorkflow.continueChat` 단일 진입점에 직접 추가되는 구조적 씨앗이 형성됨 |
| **2026년 8~10월** | `509` | 동적 실행을 목표로 `ExtremeZ`, `Overdrive`, `Hypernova`, `CFVM`, `Boltzmann`, `Zero100`, `ContextOrchestrator`, `AnchorNarrower`, 다중 `CitationGate` 등을 집중 결합 (`d02`, `SOL-02`) | 종료 조건·우선순위·상태 복원 계약 없이 분기가 누적됨: ① `ExecutionPlanApplier`의 `routing.trigger.highRiskTail` 자기 래치(self-latch) 및 `extremeZ.skipWhen* = false` 서킷브레이커 강제 무력화, ② 동일 이름 `CitationGate` 4중 복제, ③ 증상별 방어 분기 누적으로 정상 질의의 근거 승격률 하락 |
| **2026년 11월** | `47` | P6 복원력 5대 원칙(`common_verifier.py`, 삼중 경계, 벡터 영수증 체크포인트, 1차 라우터 정합성, OAuth/API 분리), 3영역(`Fixed Core` / `Fluid Adaptive` / `Experimental Sandbox`), 리스·프리이미지 규약 도입 (`d03`) | 검증 정직성은 크게 향상되었으나, 일부 보수적 게이트(`QueryDomain.STUDY`의 다중 인용 강제, 상충 감지 시 답변 전체 폐기, GraphRAG 조기 `SEARCH_STARTED` 발행)가 남아 실질 답변 능력을 제약함 |
| **2026년 12월 이후** | `319` | 5계층 동적 RAG(`DIRECT_ANSWER`~`HYBRID_AGENTIC_RAG`), 실시간 토큰 스트리밍, 테서랙트 블록 UI 동기화, Antigravity 메인 오케스트레이터(`SOL×5 + Devin×20`) 체제 정착 (`d03`, `d04`) | `fec34fa8` 이후 `+447` 커밋에서 스트리밍·프리페치가 개선되었으나, ① 동일 URL 일반/그래프 후보 마커 혼동, ② Spread 압축 시 `REFUTE` 반례 탈락, ③ 부분 상충 시 확인된 사실까지 통째로 거절하는 과잉 차단, ④ `QueryRiskClassifier`의 `"옵션"` 금융 오분류 등 구조적 병목이 잔존함을 확인함 |

---

## 2. 레거시 메커니즘 전체 인벤토리 및 6분류 판정표

지시서 §6 기준에 따라 활성 호출부(`main/java`, `scripts`, `configs`)와 실행 증거를 대조하여 전체 주요 메커니즘을 6가지 범주(`KEEP`, `REFINE`, `CONSOLIDATE`, `DECOUPLE`, `REPLACE`, `RETIRE_CANDIDATE`)로 판정했다.

| 메커니즘 / 컴포넌트 | 실제 경로 (`file`) | 활성 호출 여부 | 판정 | 핵심 근거 및 조치 결과 |
| --- | --- | --- | --- | --- |
| 5계층 동적 라우팅 (`DynamicRagRoutePolicy`, `SearchDecisionService`) | `main/java/com/example/lms/service/rag/DynamicRagRoutePolicy.java` | 활성 (`/chat` 주 경로) | **KEEP** | `DIRECT_ANSWER`~`HYBRID_AGENTIC_RAG` 단계 분리와 변동성(`SearchVolatilityClassifier`) 연동이 명확하고 실측 지연 단축 효과가 검증됨 |
| 실시간 안전 스트리밍 & `AnswerExecutionTrace` (8,192B) | `ChatRunExecutionContext.java`, `ChatApiController.java`, `AnswerExecutionTrace.java` | 활성 | **KEEP** | `FACT`/`STRICT`/`HIGH` 전량 검증 보류와 일반 스트리밍을 안전하게 양립하며 답변별 계보 추적의 정본 역할을 수행함 |
| 보호 표면·기기 어댑터 (`DeviceSurfaceRegistry`, H2 영속, OAuth 분리) | `main/java/com/example/lms/device/*`, `configs/*` | 활성 (`P0`~`P1`) | **KEEP** | MRBD, Even G2, Dabark 어댑터 및 인증/DB/LC4j `1.0.1` 호환 경계 정상 유지 (`d08` 감사 확인; MRBD 문서 엔드포인트 표기만 차기 정렬) |
| 실행 계획 적용기 (`ExecutionPlanApplier`) | `main/java/com/example/lms/orchestration/ExecutionPlanApplier.java` | 활성 | **REFINE** | **(이번 패치 완료)** `routing.trigger.highRiskTail` 자기 래치 제거, `extremeZ.skipWhen*` 안전 우회 제거, `__executionPlan.managedKeys` + `callerOriginals` 기반 `NORMAL` 원복 구현 |
| 런타임 RAG 단계 관측 (`ChatRunExecutionContext.reportRagStage`) | `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java` | 활성 | **REFINE** | **(이번 패치 완료)** `(stageCode, lane)` 단위 `claimRagStageOnce`로 동일 레인 중복 이벤트만 억제하고 `web`·`vector` 개별 레인 신호 보존 |
| 관계형 GraphRAG 확장 (`ChatRelationEvidenceStep`) | `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java` | 활성 (`GRAPH_RAG` 등) | **REFINE** | **(이번 패치 완료)** 비고위험 `STUDY` 개방, `executor.submit` 직후에만 `SEARCH_STARTED` 발행(`PLANNED != STARTED`), `locator + (#REFUTE \| #BASE)` 슬롯 분리로 동일 URL 반례 보존 |
| 문맥 압축기 (`DynamicContextCompressor` + `AnchorProbeHandler`) | `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java` | 활성 | **REFINE** | **(이번 패치 완료)** `selectBalanced` 및 6문서 이상 Spread(`AnchorProbeHandler.select`) 재선택 후에도 `ensureRefuteCandidateSurvived`로 `REFUTE` 반례 슬롯 강제 보존 (`d12` 반례 해결) |
| 근거 승격기 (`RagEvidenceAttributionService`) | `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java` | 활성 | **REFINE** | **(이번 패치 완료)** 비고위험 `QueryDomain.STUDY`에 `LOW` 동등 승격 기준 부여 및 비버전 명시 `WEB` 출처의 한-영 로마자 주제 변형 매칭 허용 (`d13`) |
| 사실 검증기 (`FactVerifierService`) | `main/java/com/example/lms/service/FactVerifierService.java` | 활성 | **REFINE** | **(이번 패치 완료)** 비고위험 부분 상충 시 신뢰 인용 문장만 선별해 상충 고지(`※ 주의:`/`※ 참고:`, `partial`, 메모리 저장 차단)로 복구하되, 미인용 공식 반박 존재 시 체리피킹 차단 (`d15`, `SOL-05`) |
| 위험도 분류기 (`QueryRiskClassifier`) | `main/java/com/example/lms/service/rag/QueryRiskClassifier.java:59` | 활성 | **REFINE (차기 1순위)** | **(이번 회귀 중 실증 발굴)** 단독 부분 문자열 `"옵션"`·`"선물"` 매칭으로 인해 `"Spring Boot 가상 스레드 설정 옵션"` 같은 일반 기술 질의가 금융 파생상품(`RiskBand.HIGH`)으로 오분류됨 -> 차기 웨이브에서 금융 문맥 복합 패턴으로 정제 필요 |
| 인용 게이트 4중 중복 (`CitationGate` ×4) | `service/guard/CitationGate.java`, `lms/guard/CitationGate.java`, `ai/gates/CitationGate.java`, `agent/integrations/guard/CitationGate.java` | 2개 활성 / 2개 미사용 | **CONSOLIDATE & RETIRE_CANDIDATE** | **(이번 패치 완료)** 정본 `service/guard/CitationGate`에 수치 일치 가드 포함 ALCE 정성 평가(`evaluateQualitative`) 탑재 및 `ChatWorkflow` 보조 트레이스 연결, 레거시 `lms/guard/CitationGate`의 트레이스 덮어쓰기 차단, 미사용 2종 `@Deprecated(forRemoval=true)` 및 레거시 레지스트리 등재 (`d06`) |
| 하이브리드 RRF 융합 가중치 (`WeightedReciprocalRankFuser`) | `main/java/com/example/lms/service/rag/WeightedReciprocalRankFuser.java` | 활성 | **DECOUPLE (차기)** | 가중치 필드명(`w_ce`/`w_bm25`/`w_sem`)과 실제 위치 기반 입력(`web`/`vector`/`kg`)의 의미 결합 불일치 확인 (`d10`) -> 레인 명시 맵 계약으로 분리 예정 |
| `ChatWorkflow` 거대 오케스트레이터 (~19.5k 줄) | `main/java/com/example/lms/service/ChatWorkflow.java` | 활성 | **DECOUPLE (단계적)** | 줄 수 자체가 아니라 `검색 준비-압축 폴백-승격 마커-최종 공개 판정` 간 지역 변수 결합이 핵심 병목임 (`d05`, `SOL-01`). 이번 웨이브에서 `computeGraphPromotedMarkers`·보조 정성 지표를 함수로 분리했으며, 전체 경로 계약 고정 후 단계적 Step 추출 권고 |
| 오프라인 자가개선·함대 브리지 (`prescribe.py`, `bridges.py`, `devin_fleet_supervisor_helper.py`) | `scripts/selfimprove/prescribe.py`, `scripts/orch/dyn/bridges.py`, `scripts/devin_fleet_supervisor_helper.py` | 활성 (오프라인/관리) | **DECOUPLE** | **(이번 패치 완료)** 실패한 함대 펄스의 라이브 전략 오염 차단(`refresh_strategy=bool(ok)`), 합성 `progress-*` 잡 취소 오작동 차단, 다중 타깃 처방의 개별 타깃 실측 의무화 |
| 명목상 모델 분류기 (`ModelBasedQueryComplexityClassifier`) | `main/java/com/example/lms/search/policy/ModelBasedQueryComplexityClassifier.java` | 조건부 | **REPLACE (차기)** | 이름과 달리 실제 추론 세션 없이 정규식 휴리스틱만 수행 (`d09`) -> 명시적 규칙 분류기(`RuleQueryComplexityClassifier`) 또는 경량 스코어러 계약으로 교체 대상 |
| Grok 세션 회상 브리지 스냅샷 (`sessions_index.json`) | `scripts/grok_to_agy_memory_bridge.py` | 보조 참조 | **REPLACE (차기)** | `114/114`개 세션이 현재 `HEAD` 대비 `332~882` 커밋 뒤처져 있고 프롬프트 발췌가 비어 있음 -> 최신 커밋 바인딩 영수증 인덱스로 교체 필요 |
| 구 `ContextOrchestrator` Overdrive/AnchorNarrower 체인 | `main/java/ai/abandonware/nova/orch/ContextOrchestrator.java` | `orchestrate()` 외부 호출 `0`건 | **RETIRE_CANDIDATE** | `allPromptDocsAlreadyCompressed` 정적 헬퍼 외 본체 체인은 메인 `/chat`에서 사문화됨 (`d06`, `UAW.txt` 일치) |

---

## 3. 과거 실패의 구조적 원인 분석 (지시서 §3.3 10대 질문 대조)

1. **당시 해결하려던 문제는 무엇이었는가?**  
   환각 억제, 저재현율 질의 구제(`ExtremeZ`), 토큰 한도 초과 방지(압축), 다단계 추론 보강(GraphRAG), 외부 공급자 장애 대응이었다.
2. **실제 실패 원인을 해결했는가, 실패 증상을 가렸는가?**  
   8~10월 패치 상당수는 근본 원인(예: 후보 마커-URL 혼동, 위험도 오분류)을 고치는 대신 상류/하류에 거절 분기를 덧대어 증상을 가렸다.
3. **기존 메커니즘과의 책임 중복을 고려했는가?**  
   4개의 `CitationGate`와 `ContextOrchestrator` vs `DynamicContextCompressor`처럼 기존 클래스를 정리하지 않고 새 패키지에 동명/유사 클래스를 추가해 트레이스 키 충돌(`gate.citation.*`)을 유발했다.
4. **하나의 실패를 해결하기 위해 지나치게 많은 가드레일을 추가했는가?**  
   그렇다. 고위험 질의용 다중 출처 요건이 일반 학습·기술 질문(`QueryDomain.STUDY`)과 `"설정 옵션"` 질의(`QueryRiskClassifier` 오탐)까지 전이되어 단일 공식 문서(`docs.oracle.com`, `docs.spring.io`) 기반 답변까지 승격 실패로 내몰았다.
5. **동적 실행이라는 명분으로 불필요한 분기와 예외를 만들었는가?**  
   `ExecutionPlanApplier`가 `TraceStore`에 스스로 기록한 `routing.trigger.highRiskTail`을 다음 단계 입력으로 다시 읽어 한 번 켜진 고위험 모드가 풀리지 않는 자기 래치(self-latch)를 만들었고, `ExtremeZ` 진입 시 `skipWhenWebRateLimited=false`로 안전 브레이커를 우회했다.
6. **여러 메커니즘이 동일한 데이터를 반복적으로 검색·압축·검증하고 있는가?**  
   동일 런 안에서 중복 단계 이벤트가 재발행되거나, `ChatRelationEvidenceStep.merge()`가 URL 단일 키로 결과를 덮어써 막 탐색한 동일 문서 내 반례(`REFUTE`)를 스스로 버리는 손실이 있었다.
7. **일부 기능을 개선하는 과정에서 전체 답변 품질이 저하되었는가?**  
   루머 블로그 1건이 검색 풀에 섞였다는 이유만으로 공식 문서 인용 문장까지 통째로 `"제공하지 않습니다"`로 차단하여 사용자의 체감 답변 능력을 저하시켰다.
8. **과거 에이전트가 완료했다고 보고했지만 실제 활성 경로에서는 작동하지 않는 기능이 있는가?**  
   `ContextOrchestrator.orchestrate()`, 두 개의 `com.abandonware.ai..CitationGate`, 그리고 `AnchorProbeHandler.select` 재선택 경로에서 우회되던 `REFUTE` 보존 가드가 대표적 사례였다.
9. **이미 해결된 과거 문제를 오래된 기억에 의존하여 다시 수정하고 있는가?**  
   `fec34fa8` 대비 `+447` 커밋에서 이미 해결된 스트리밍·프리페치 이슈를 오래된 세션 요약만 보고 재패치할 위험이 확인되어, 라이브 트리와 커밋 해시 대조를 선행 게이트로 고정했다.
10. **유효한 성공 사례가 이후의 무분별한 패치로 훼손되었는가?**  
    5계층 동적 라우팅과 공식 단일 원문 채택 같은 유효한 메커니즘이 하위 단계의 과도한 압축 폴백·마커 집계 부정확성으로 효과를 잃고 있었으며, 이번 정제로 원형 강점을 복원했다.

---

## 4. 새로운 진보적 적응형 아키텍처 설계 (3-Zone & 6대 핵심 역량)

외부 공식 엔지니어링 기준(Anthropic *Building Effective Agents*의 워크플로/에이전트 경계 분리, ALCE 인용 정밀도·재현율 프레임워크, Corrective/Adaptive-RAG 및 Selective Prediction 원칙)을 반영하여 **3계층 책임 경계**를 재확립했다(`configs/orchestration-zones.yaml` `sha256:b155db5fe71c`).

1. **Fixed Safety Core (절대 불변 경계)**:
   - 인증·OAuth/API 과금 분리, 사용자 취소·데드라인 상속, 401/403/429 비재시도 서킷브레이커, H2 영속 스키마·벡터 차원 호환, 기기 어댑터(`DeviceSurfaceAdapter`) 계약, 미검증·부분 답변의 장기 메모리 적재 금지(`acceptedForMemory=false`), 복수 공식 출처 직접 충돌 및 `RiskBand.HIGH` 보류.
   - 어떠한 동적 플랜(`EXTREMEZ`, `HYPERNOVA`, `OVERDRIVE`)도 Fixed Safety Core 브레이커를 덮어쓸 수 없다.
2. **Fluid Adaptive Layer (질문·근거 상태 기반 동적 제어)**:
   - 질문 복잡도·위험도·도메인(`STUDY` 비고위험 개방)에 따른 5계층 검색 및 조건부 GraphRAG 확장, 예산·스레드 제출 확인 후 정직한 실행 이벤트 발행, 문맥 압축 시 지지 근거와 반례(`REFUTE`) 동시 보존, 비공식 노이즈 혼입 시 신뢰 인용 부분 답변 + 명시적 상충 고지(`※ 주의:`) 제공, 상태 전환 시 일시 오버라이드 자동 청소 및 호출자 원래 설정 복원.
3. **Experimental Sandbox (오프라인 격리 검증)**:
   - `selfimprove/prescribe.py` 및 `orch/dyn/bridges.py`는 라이브 요청 설정을 직접 변이시키지 못하며, 다중 타깃 처방은 모든 대상 타깃의 개별 실측(`measuredTargets`/`targetVerdicts`) 통과 시에만 `activationReady=true`가 된다.

| 6대 핵심 역량 | 이번 아키텍처 고도화에서의 구체적 구현 메커니즘 |
| --- | --- |
| **1. 진보성** | 단순 출처 개수 세기에서 ALCE 정밀도·재현율·수치 정합성 기반 정성 진단(`CitationGate.evaluateQualitative`)으로 진화, 동명 레거시 4중 게이트 정리 |
| **2. 답변 능력** | 비고위험 `STUDY` 도메인의 단일 권위 출처 승격 허용 및 GraphRAG 개방, 비공식 루머 혼입 시에도 공식 인용 사실은 부분 답변(`partial`)으로 실질 제공 |
| **3. 적응성** | `ExecutionPlanApplier` 자기 래치 제거 및 `EXTREMEZ -> HYPERNOVA -> NORMAL` 무잔류 전환·동일 키 호출자 원복(`callerOriginals`)으로 상황에 맞는 가역 전환 달성 |
| **4. 개선성** | `SOL-05` 1·2차 반례 감사 루프를 통해 6문서 Spread 반례 누락·동일 키 원복·레인별 단계 신호·미인용 공식 반박 체리피킹 사각지대를 즉시 계측·교정하고 오프라인 처방 오염 차단 |
| **5. 예외 처리성** | `ChatRelationEvidenceStep`의 스레드 풀 거절(`RejectedExecutionException`) fail-soft 복구, 압축 시 고유 웹 locator `<2`건 붕괴 방어 및 원본 복원 |
| **6. 근거 신뢰성** | `PLANNED != STARTED` 이벤트 정직성 확립, 후보 순번 `W<n>` 정확 매칭(`0/1/1/0`), 동일 URL `REFUTE` 보존, 미인용 공식 반박 존재 시 체리피킹 차단 및 부분 답변 고지 |

---

## 5. 변경된 파일·모듈별 상세 구현 내역 (`postimageSha256` 귀속)

모든 수정 파일은 `var/adaptive-arch-20261206/verify/postimage_digests.json`에 preimage/postimage SHA-256이 기록되었다.

| 작업 묶음 | 파일 경로 | 주요 변경 위치 및 핵심 내용 | 최종 `postimageSha256` (앞 12자) |
| --- | --- | --- | --- |
| **WP1** | `main/java/com/example/lms/orchestration/ExecutionPlanApplier.java` | `:60-185` `routing.trigger.highRiskTail` 자기 래치 제거, `extremeZ.skipWhen*` 우회 삭제, `MANAGED_KEYS_SLOT` + `CALLER_ORIGINALS_SLOT` 원복 | `3e1aa2b16b95` |
| **WP1** | `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java` | `:153-206` `(stageCode, lane)` 기반 `claimRagStageOnce` 및 스택/메시지 레인 추론으로 동일 레인 중복만 억제하고 웹·벡터 개별 신호 보존 | `a754a49edeab` |
| **WP2** | `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java` | `:75-145, :245-285` 미실행 사유(`expandSkipReason`) 기록, `submit` 직후 `SEARCH_STARTED` 발행 및 `RejectedExecutionException` 방어, `locator + (#REFUTE \| #BASE)` 병합 | `6129c64f0d53` |
| **WP2/3** | `main/java/com/example/lms/service/ChatWorkflow.java` | `:3460-3565, :3802, :6380, :11950-12020` 비고위험 `STUDY` GraphRAG 개방, 조기 `SEARCH_STARTED` 제거, `<2` 고유 locator 압축 폴백 방어, `computeGraphPromotedMarkers` 추출, 보조 ALCE 트레이스 기록 | `392fb0f2bc53` |
| **WP2** | `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java` | `:245-365` `selectBalanced` 및 `AnchorProbeHandler.select`(Spread 모드) 이후 `ensureRefuteCandidateSurvived` 반례 보존 | `bf143e22fdf0` |
| **WP3** | `main/java/com/example/lms/service/guard/CitationGate.java` | `:295-455` ALCE 정성 평가(`QualitativeAssessment`), 수치 토큰 일치 가드(`NUMERIC_TOKEN`), `guard.citation.qualitative.*` 기록 | `9f0b5713b2ec` |
| **WP3** | `main/java/com/example/lms/guard/CitationGate.java` | `:75-95` 레거시 게이트의 정본 `gate.citation.*` 덮어쓰기 방지 | `8936f7694cd5` |
| **WP3** | `main/java/com/abandonware/ai/gates/CitationGate.java` | `@Deprecated(since = "2026-12", forRemoval = true)` 명시 | `9fd154389431` |
| **WP3** | `main/java/com/abandonware/ai/agent/integrations/guard/CitationGate.java` | `@Deprecated(since = "2026-12", forRemoval = true)` 명시 | `528a8df34acb` |
| **WP4** | `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java` | `:440-470, :1120-1155, :1340-1375` `isLowOrStudyNonHighRisk` 동등성 및 명시 `WEB` 출처 한-영 로마자 주제 변형 매칭 | `4e82657bcd7c` |
| **WP4** | `main/java/com/example/lms/dto/AnswerExecutionTrace.java` | `:265-290` 신규 `guard.citation.qualitative.*`, `factVerifier.partialConflictDisclosed`, `relationReasoning.expandSkipReason` 허용 등록 | `046cd70353ee` |
| **WP5** | `main/java/com/example/lms/service/FactVerifierService.java` | `:810-820, :893-903, :2681-2765` 부분 상충 복구(`canRescueTrustedSubsetOnConflict`), 미인용 신뢰 출처 반박 방어(`hasUncitedTrustedSourceInPool`), 상충 고지(`appendConflictDisclosure`) | `b2a61e25d7db` |
| **WP6** | `configs/orchestration-zones.yaml` | 3계층 경계 불변식(`no_safety_breaker_override`, `per_target_measurement_required`) 명시 | `b155db5fe71c` |
| **WP6** | `configs/orchestration-legacy-registry.json` | 중복 `CitationGate`, `ContextOrchestrator` 등 6분류 판정 등재 | `1d457a44085e` |
| **WP6** | `scripts/devin_fleet_supervisor_helper.py` | `:745-760` `refresh_strategy=bool(ok)` 가드로 실패 사이클의 라이브 전략 오염 차단 | `dbcef7e88fc6` |
| **WP6** | `scripts/orch/dyn/bridges.py` | `:450-465` 실 `run_id` 없는 합성 `progress-*` 잡 취소 호출 차단 | `34c95efbebe0` |
| **WP6** | `scripts/selfimprove/prescribe.py` | `:255-285` 다중 타깃 처방의 타깃별 실측(`measuredTargets`/`targetVerdicts`) 검증 강제 | `cea04626adad` |
| **검증** | `src/test/java/com/example/lms/service/AdaptiveArchitectureUpgradeRegressionTest.java` | WP1~WP5 및 `SOL-05` Round-2 반례 전체를 검증하는 JUnit 회귀 스위트 | `2e4084fab70b` |
| **검증** | `scripts/test_adaptive_policy_isolation.py` | WP6 자가개선·함대 브리지 격리 회귀 테스트 (`unittest`/Pytest 호환) | `2541c2e15543` |

---

## 6. RAG · GraphRAG · 검색 · 문맥 압축 · 추론 개선 결과

1. **비고위험 학습/기술 질문(`QueryDomain.STUDY`)의 검색·승격·GraphRAG 병목 해소**:
   - 기존에는 `STUDY` 도메인이 `LOW` 위험이 아니라는 이유로 다중 출처(최소 3건) 기준에 묶여 단일 공식 레퍼런스 문서(`docs.oracle.com`, `docs.spring.io`)가 확보되어도 승격이 좌절되거나 GraphRAG 관계 확장이 차단되었다.
   - `isLowOrStudyNonHighRisk` 계약으로 비고위험 `STUDY`를 개방하되, `GuardContext.isHighRiskQuery()`가 켜진 고위험 질의는 기존 다중 출처 기준을 그대로 유지함을 단위 회귀로 입증했다.
2. **동일 URL 일반 근거(`W1`)와 관계 그래프 반례(`W2`)의 보존 및 `0/1/1/0` 정확 계보**:
   - `ChatRelationEvidenceStep.merge()`가 동일 공식 페이지에서 추출된 `REFUTE`(제약·한계) 구절을 일반 `SUPPORT` 구절로 덮어쓰지 않도록 슬롯 키를 분리했다.
   - `ChatWorkflow.computeGraphPromotedMarkers`를 통해 URL 단위가 아닌 실제 프롬프트 후보 순번(`W2`) 기준으로 그래프 승격 마커를 산출하여 `[W1] -> 0`, `[W2] -> 1`, `[W1, W2] -> 1`, `[] -> 0` 4분기가 정확히 일치함을 검증했다.
3. **압축기(`DynamicContextCompressor`)의 Spread 모드 반례 탈락 차단**:
   - Devin `d12`가 발견한 6문서 이상 `AnchorProbeHandler.select`(Spread 모드) 우회 경로까지 `ensureRefuteCandidateSurvived`를 적용하여 강한 압축 예산(`maxDocs=2`)에서도 `relation_direction=REFUTE` 문서가 반드시 생존함을 검증했다.

---

## 7. Citation Gate 정성 평가 및 사실 검증·부분 복구 개선 결과

1. **ALCE 정성 평가 보조 지표화 (`CitationGate.evaluateQualitative`)**:
   - 출처 불필요 질의(계산·번역 등)는 `NOT_APPLICABLE`로 분리해 허수 `1.0` 합산을 막고, 근거가 필요한 질의에 빈 답변·회피 답변을 내면 `EMPTY_OR_UNGROUNDED`(`citationRecall = 0.0`)로 기록하여 "답변 회피를 통한 점수 부풀리기(Goodhart 현상)"를 차단했다.
   - 무관 출처 끼워넣기(`[W1][W2][W3]` 중 2개 무관)는 `LOW_PRECISION`(`1/3`), 본문 수치 왜곡(`10ms` 원문을 `100ms`로 서술)은 수치 토큰 가드로 즉시 미지지 처리한다.
   - `SOL-05` 감사 지적을 반영해 이 지표는 기존 `FactVerifierService` 공개 게이트를 대체하지 않고 `ChatWorkflow` 후처리 진단 트레이스(`guard.citation.qualitative.*`)로만 안전하게 기록한다.
2. **상충 시 신뢰 부분 답변 복구 및 체리피킹 차단 (`FactVerifierService`)**:
   - 비고위험 일반 사실 질의에서 공식 출처(`[W1]`)로 입증된 문장과 비공식 루머 출처(`[W2]`)가 함께 검색되어 `CONFLICTING`이 발생했을 때, 전면 차단 대신 검증된 `[W1]` 문장만 공개(`status="partial"`, `acceptedForMemory=false`)하고 하단에 상충·미확정 고지(`※ 주의:`)를 부착한다.
   - 동시에 `SOL-05` Round-2 핵심 반례였던 **"초안이 공식 `[W1]`만 인용하고, 검색 풀에 있는 또 다른 공식 출처 `[W2]`(반박 근거)를 인용하지 않은 경우"**를 `hasUncitedTrustedSourceInPool`로 차단하여 공식 출처 간 상충 시 편향된 체리피킹 공개가 절대 일어나지 않도록 보강했다(`earlyHeld.status() == "rejected"` 확인).

---

## 8. 테스트 · 빌드 · 격리 런타임 · 공개 `/chat` 브라우저 검증 영수증

| 검증 계층 | 실행 명령 / 대상 | 결과 및 정량 계수 | 증빙 영수증 경로 |
| --- | --- | --- | --- |
| **집중 JUnit (1차 17개 스위트)** | `AdaptiveArchitectureUpgradeRegressionTest` 외 RAG/압축/검증/라우팅/스트리밍 17개 스위트 (`-Pawx.splitBuildOutputs=true -Pawx.buildHostId=agy-adaptive-20261206`) | **PASS** (`473 tests, 0 failures, 0 errors, 0 skipped`) | `var/adaptive-arch-20261206/verify/junit_17suites_receipt.json` |
| **집중 JUnit + `:bootJar` (Round-2B 보완 후 재검증)** | `AdaptiveArchitectureUpgradeRegressionTest`, `RagEvidenceAttributionLineageTest`, `ChatRelationReasoningTest`, `FactVerifierServiceTest`, `StrategyConflictResolverTest` + `:bootJar` | **PASS** (`BUILD SUCCESSFUL`, `awx.build.id=d325a1e2-dirty-20261206-124357`, `jarSha256=01dbf7880b6ead14...`) | `var/adaptive-arch-20261206/verify/round2b_delta_receipt.json` |
| **Python 격리·자가개선 회귀** | `pytest scripts/test_adaptive_policy_isolation.py scripts/test_selfimprove.py scripts/orch/dyn/test_bench_bridges.py` | **PASS** (`82 passed, 32 subtests passed in 9.73s`, `exitCode=0`) | `var/adaptive-arch-20261206/verify/pytest_receipt.json`, `var/adaptive-arch-20261206/verify/pytest_results.xml` |
| **격리 후보 런타임 + Playwright 브라우저 검증** | 에페메랄 포트(`25007`) 후보 JVM 기동(`actuator/health=UP`) + `chat_public_browser_verify.mjs` 실행 후 포트·프로세스 즉시 정리 | **PASS** (`exitCode=0`, `verdict="PASS"`, `freshness=true`, `heartbeatMatch=true`, `syntheticDisclosure="PASS"`, `errors=[]`) | `var/adaptive-arch-20261206/live-verify/live_candidate_verify_receipt.json`, `var/chat-browser-verify/adaptive-arch-20261206/report.json` |
| **공개 `https://abandonwareai.kro.kr/chat` 헬스 스모크** | Playwright 공개 도메인 기동·에셋·콘솔 무결성 확인 (`caddy.exe` 무재시작) | **PASS** (`exitCode=0`, `verdict="PASS"`, `consoleErrors=0`, `assetFailures=0`) | `var/chat-browser-verify/adaptive-arch-public-health/report.json` |
| **공개 웹 리서치 5회 교차검증** | `devin_search_plugin.py`(`FALLBACK_REQUIRED`, `20261206-110709-public-web-research-b0ac21`, 429 무재시도 준수) → 호스트 `search_web` 5회 수행 | **완료** (T1 공식 2건, T2 학술 원문 3건 확보) | 본 보고서 및 최종 응답 출처 절 참조 |

---

## 9. SOL 5개 세션 및 Devin 20개 역할 실제 배치·운용 요약

### 9.1. SOL 6.2 (`gpt-6.2-sol` high) 5개 세션
- **`SOL-01` (`01a24920-fe96-70c3-8913-2b124a395687`)**: 총괄 아키텍처 재설계 및 3-Zone 경계 수립 → `docs/ops/adaptive-arch-20261206/sol/sol-01-report.md`
- **`SOL-02` (`01a24920-fe33-77b1-aabc-d0bb9ecd6c33`)**: 5~12월 세션·커밋 구조적 실패 원인 및 원형 발굴 → `docs/ops/adaptive-arch-20261206/sol/sol-02-report.md`
- **`SOL-03` (`01a24920-fe34-73f2-a7ab-8012653bba47`)**: RAG·GraphRAG·문맥 압축·계보 설계 → `docs/ops/adaptive-arch-20261206/sol/sol-03-report.md`
- **`SOL-04` (`01a24920-fe4d-7b43-ab3e-1ac490556a47`)**: ALCE 인용 진단 및 `FactVerifierService` 선택적 복구 설계 → `docs/ops/adaptive-arch-20261206/sol/sol-04-report.md`
- **`SOL-05` (`01a24920-fe15-70c0-8155-ff4897dc000f`, `sol-verifier`, `read-only`, 구현 불참)**:
  - Round 1 사전 설계 반박 감사(`docs/ops/adaptive-arch-20261206/sol/sol-05-round1-audit.md`)
  - Round 2 사후 독립 수락 감사(`docs/ops/adaptive-arch-20261206/sol/sol-05-round2-verdict.md`): 파일/JAR 해시 일치 및 473건 JUnit 확인과 함께 운영 미교체 기준 최종 운영 수락 **`HOLD`** 판정 및 4건의 정밀 코드 반례(동일 키 `callerOriginals`, 레인별 단계 dedup, 미인용 공식 반박 체리피킹 차단, `computeGraphPromotedMarkers` 제품 메서드 직접 검증)를 제기 → **Round-2B 패치 및 회귀 테스트로 4건 전량 즉시 보완 완료**.

### 9.2. Devin (`swe-2-1-max` Free) 20개 역할 매니페스트 정직 계수
- 매니페스트: `data/agent-handoff/devin-fleet/agy-5455ddf803b739a9b8687c6b.fleet-progress.json`
- **정확 계수**: `planned = 20`, `registered = 17`, `completed_reports_on_disk = 14` (`DONE = 11`, `NEEDS_CONFIRM = 3`: `d01`~`d13`, `d15` `docs/ops/adaptive-arch-20261206/workers/*.md`), `pending_in_host_queue = 3` (`d16`, `d17`, `d18`), `unqueued_slot_cap = 3` (`d14`, `d19`, `d20` — 호스트 무료 동시성 한도 내 미출격 슬롯은 유료/클라우드 우회 없이 보존 규약을 준수하고 해당 검증 범위를 `SOL-04`, `SOL-05`, `AdaptiveArchitectureUpgradeRegressionTest`에서 직접 수행).

---

## 10. 남은 한계(`NOT_RUN`) · 보류 사유 및 차기 웨이브 로드맵

1. **공유 운영 포트(`18180`/`18190`) 직접 교체 및 라이브 질의 단정률 비교 (`NOT_RUN — 외래 활성 리스 보호`)**:
   - 실행 시점에 타 에이전트의 유효 리스(`agy-constraint-routing-20261206-ad57ec71`, `ConstraintRoutingResolver.java`)가 활성 상태였으므로 규칙(`DEMO1-CHAT-CORE-ORCHESTRATION.md` 및 외래 리스 불가침)에 따라 공유 운영 포트 강제 재기동을 수행하지 않고 **격리 후보 포트(`25007`) + Playwright 브라우저 검증(`PASS`)**까지 완료한 뒤 중앙 검증 큐 티켓 **`vq-1796527825687869-41092`**에 정식 등록했다.
   - 따라서 `SOL-05` Round-2가 명시한 운영 배포 후 라이브 질의군(W2/UAW) 단정률·인용 정밀도 전후 실측 비교는 티켓 승격 시점의 후속 수락 단계(`HOLD` 해제 조건)로 남긴다.
2. **차기 웨이브 우선순위 로드맵**:
   - **Wave 2-1 (`QueryRiskClassifier.java:59` 정제)**: `"옵션"`·`"선물"` 단독 매칭을 금융/파생상품 복합 문맥(`"선물 옵션"`, `"콜옵션"`, `"풋옵션"`, `"증거금"` 등)으로 좁혀 일반 소프트웨어 `"설정 옵션"` 질의의 `RiskBand.HIGH` 오분류를 제거.
   - **Wave 2-2 (`ChatApiController` 최종 공개 구절 리비전 일치 및 `WeightedReciprocalRankFuser` 가중치 분리)**: 동일 마커·URL의 구절 교체 검출 가드 및 RRF 레인별 명시 가중치 맵 분리.
   - **Wave 2-3 (`ModelBasedQueryComplexityClassifier` 명칭·계약 교체 및 `ContextOrchestrator` 사문화 코드 정리)**: 전체 회귀 계약 아래 단계적 감축 진행.
