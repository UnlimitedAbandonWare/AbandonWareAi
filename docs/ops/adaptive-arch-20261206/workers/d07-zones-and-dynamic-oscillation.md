# Group B-3 — zones / dynamic oscillation audit

## 결론 (3 lines)
1. `orchestration-zones.yaml`은 운영 도구 보호 선언으로는 유효하지만 Java 제품 런타임이 읽는 실제 경계는 아니다. fixed_core는 DECOUPLE, fluid/experimental은 REFINE이다.
2. 핵심 동적 RAG escalation은 LITE→WEB→HYBRID 단방향이고 이전 근거를 union/유지하며 401/403/429 terminal receipt에서 멈춘다. prior evidence 취소는 확인되지 않았다.
3. 남은 진동 위험은 evidence 삭제보다 strategy/order owner 재계산, last-writer-wins 순서 갱신, RouterPolicy의 사실상 죽은 hysteresis에 있다.

## 범위와 방법
- 분석 전용이다. 제품/스크립트 수정, Gradle, 서버 재시작, 유료 API 호출, `.env`/secret 접근, git write를 하지 않았다.
- 입력: `configs/orchestration-zones.yaml`, `StrategyConflictResolver.java`, `QueryComplexityGate.java`, `RouterPolicy.java`, `SearchDecisionService.java`와 직접 연결된 실행/테스트 경로.
- Java/resource zone 참조 없음: `rg -n "orchestration-zones|fixed_core|fluid_adaptive|experimental_sandbox" main\java main\resources -> exit 1`.
- script 참조는 `risk_tier_oracle.py` 문구/상수, `shared_vision_arbiter.py` 분류, randomness 문구뿐이다: `rg -n "orchestration-zones\.yaml" scripts -> exit 0`.

## 1. Zone이 실제 runtime boundary인가

| 영역 | 판정 | 검증된 사실 |
|---|---|---|
| `fixed_core` | **DECOUPLE** | YAML은 mutability, 보호 경로 15개, invariant를 선언한다(`configs/orchestration-zones.yaml:7`-`38`). 그러나 Java/resource 직접 참조가 없고, Python 집행은 별도 하드코딩 prefix/basename을 쓴다(`scripts/risk_tier_oracle.py:28`-`48`, `178`-`188`). selfimprove도 YAML을 파싱하지 않고 target prefix로 fixed를 deny한다(`scripts/selfimprove/signals.py:35`, `100`-`111`; `scripts/selfimprove/run.py:391`-`395`). 즉 운영 쓰기 보호와 제품 실행 경계를 분리해야 한다. |
| `fluid_adaptive` | **REFINE** | YAML은 registryFiles와 세 튜닝 파라미터를 둔다(`configs/orchestration-zones.yaml:40`-`64`). Python 검증은 실제로 `readyBatchLimit`, `briefProfile`, `contextWeights`만 허용하고 범위를 검사한다(`scripts/selfimprove/prescribe.py:164`-`192`). CAS도 `fluid_strategy`와 allowlisted trial path만 받는다(`scripts/selfimprove/run.py:391`-`401`, `848`-`878`). 반면 제품 검색 경로는 Java의 `SearchDecisionService`/`DynamicRagRoutePolicy`가 독립 결정한다(`SearchDecisionService.java:486`-`499`; `DynamicRagRoutePolicy.java:52`-`84`). registry 소속과 runtime 권한을 따로 명시해야 한다. |
| `experimental_sandbox` | **REFINE** | YAML은 sandbox store, 7 signals, promotion gates를 선언한다(`configs/orchestration-zones.yaml:66`-`97`). 실제 selfimprove 설정은 `llm_enabled=false`, `auto_source_apply=false`, `promotionEnabled=false`다(`configs/selfimprove.yaml:5`-`11`). rollback 및 조건부 CAS 활성화는 있다(`scripts/selfimprove/run.py:813`-`878`). 그러나 Java `DualGearPolicy`의 Gacha variant는 plan override를 거쳐 제품 검색 후보에 들어간다(`DualGearPolicy.java:34`-`43`; `ExecutionPlanApplier.java:123`-`138`; `ExtremeZBurstAspect.java:509`-`524`). selfimprove 승격물과 제품 탐색을 명시적으로 분리해야 한다. |

## 2. 감사 대상 메커니즘 분류

| 메커니즘 | 분류 | 근거와 판정 |
|---|---|---|
| `StrategyConflictResolver` + `ExecutionPlanApplier` | **REFINE** | 단일 primary mode 우선순위 `EXTREMEZ>HYPERNOVA>OVERDRIVE`로 동시 모드 경쟁을 접는다(`StrategyConflictResolver.java:48`-`61`, `68`-`94`). trace도 남는다(`125`-`162`). applier는 이전 managed key를 제거하고 새 override를 넣어 NORMAL 전이의 잔여 상태를 정리한다(`ExecutionPlanApplier.java:75`-`120`; 회귀 테스트 `AdaptiveArchitectureUpgradeRegressionTest.java:93`-`105`). 그러나 `ChatWorkflow`가 planner 전후 두 번 signal을 recompute하므로(`ChatWorkflow.java:2446`, `2662`) transient signal 전이 계약이 필요하다. |
| `QueryComplexityGate` | **CONSOLIDATE** | 활성 복잡도 gate는 `HybridRetriever`와 dynamic chain이 쓴다(`HybridRetriever.java:740`-`745`; `DynamicRetrievalHandlerChain.java:666`-`713`). 그러나 gate의 3단계 외에 addons 태그 모델, integrations LOW/MEDIUM/HIGH, JEV observation이 공존한다(`QueryComplexityGate.java:21`-`115`; `com/abandonware/ai/addons/complexity/QueryComplexityClassifier.java:8`-`47`; `com/abandonware/ai/agent/integrations/service/route/QueryComplexityClassifier.java:6`-`22`; `JevComplexityClassifier.java:6`-`23`). canonical level contract가 필요하다. |
| `ModelBasedQueryComplexityClassifier` | **REPLACE** | `@Component`지만 inference session이 없다고 스스로 기록하고 regex/score 규칙으로 분류한다(`ModelBasedQueryComplexityClassifier.java:15`-`16`, `48`-`53`, `84`-`107`). gate는 classifier를 우선 반환하므로 문서화된 fallback 규칙이 사실상 뒤로 밀린다(`QueryComplexityGate.java:58`-`68`). |
| `RouterPolicy` | **REFINE** | token-only 기본 억제와 quality/uncertainty/theta 승격은 있다(`RouterPolicy.java:117`-`149`; 테스트 `RouterPolicyLengthPromotionPatchTest.java:41`-`61`). 그러나 theta는 `webEvidenceThreshold` 0.55에서 이미 promote되고(`RouterPolicy.java:135`-`137`), `upgradeThreshold+margin`은 0.70이라(`84`-`94`, `142`-`144`) margin이 진동 억제 밴드로 작동하지 않는다. 테스트도 theta 0.60 promote와 complexity 무시를 고정한다(`RouterPolicyPromotionMatrixTest.java:50`-`58`). |
| `legacyTokenOnlyPromotion` | **RETIRE_CANDIDATE** | 기본 false이고 legacy opt-in일 때만 maxTokens 단독 승격을 복원한다(`RouterPolicy.java:33`-`34`, `126`-`130`; `RouterPolicyLengthPromotionPatchTest.java:41`-`53`). 새 예산 계약에서는 퇴역 후보다. |
| `SearchDecisionService` + `DynamicRagRoutePolicy` | **REFINE** | least-cost route 계약은 명확하다(`DynamicRagRoutePolicy.java:7`-`18`, `52`-`84`). hard REQUIRED/FORBIDDEN은 structured proposal clamp가 보호한다(`ConstraintRoutingResolver.java:638`-`660`). 그러나 public AUTO surface는 base가 DIRECT_ANSWER여도 broad exclusion을 통과하면 `default_public_auto_light_search`로 LITE_RAG를 켠다(`SearchDecisionService.java:514`-`550`, `580`-`613`). 비용 상승형 상향이므로 admission 조건과 관측을 더 작은 정책 단위로 정제해야 한다. |

## 3. Dynamic routing은 진동하거나 prior evidence를 취소하는가

**취소하지 않는다고 확인된 부분**
- escalation은 evidence 부족 시에만 `WEB_SEARCH_RAG`, 이후에도 부족하면 `HYBRID_AGENTIC_RAG`로 기록한다(`ChatWorkflow.java:9895`-`9927`). 실패 시 current evidence를 반환한다(`9908`-`9910`, `9933`-`9938`).
- 병합은 retained와 additions의 union이다(`ChatWorkflow.java:9876`-`9882`).
- terminal web/auth/quota receipt가 있으면 중단한다(`ChatWorkflow.java:9967`-`9970`).
- 테스트는 LITE→WEB→HYBRID 순서와 `searchCalls=2`를 확인하고(`DynamicRagEndToEndMatrixTest.java:105`-`142`), terminal 401/403/429 receipt에서 retained evidence 유지를 확인한다(`204`-`237`).

**중복/진동을 줄이는 부분**
- prefetch identity가 맞으면 hybrid/web 재호출을 억제하고 `duplicateSearchSuppressed`/`dedupedCount`를 남긴다(`ChatWebRetrievalStep.java:153`-`169`, `195`-`212`).
- run-local `SEARCH_STARTED` 류 stage는 첫 occurrence만 방출한다(`ChatRunExecutionContext.java:153`-`171`; `AdaptiveArchitectureUpgradeRegressionTest.java:108`-`129`).

**남은 진동 위험**
- retrieval order는 dynamic route에서 deterministic하게 매핑되지만(`RetrievalOrderService.java:60`-`69`), route가 없거나 여러 owner가 연속 publish하면 conflict는 trace만 남고 last writer가 이긴다(`RetrievalOrderService.java:360`-`372`).
- `SearchPolicyEngine`은 route cap을 planner/topK에 적용해 비용 상한은 있다(`SearchPolicyEngine.java:103`-`109`, `368`-`418`). 그러나 order owner arbitration이 없어 진단상 “마지막 writer 승리”가 전이 이력으로 충분하지 않다.

## 4. 설계 비교

| 축 | 현재 설계 | 목표 설계 |
|---|---|---|
| zone | YAML 선언과 Python 하드코딩 집행이 나뉘고 Java runtime은 YAML을 읽지 않는다. | 운영 write-protection registry와 product runtime invariant를 분리하고, 각 집행자가 어떤 필드를 읽는지 명시한다. |
| complexity | 여러 level/tag/observation 체계가 seam별로 공존하고 ModelBased라는 이름의 heuristic이 우선이다. | SIMPLE/AMBIGUOUS/COMPLEX canonical contract 하나와 seam별 변환표를 둔다. classifier 이름과 실제 구현을 일치시킨다. |
| model routing | promote 규칙은 중앙화됐지만 hysteresis margin이 lower threshold 뒤에 있어 실효성이 없다. | promote/demotion 상태와 임계 band를 명확히 하고 complexity/evidence/token contribution을 분리 기록한다. |
| dynamic retrieval | escalation은 단방향이고 evidence union/terminal stop은 강하다. owner/order 전이는 last-writer-wins다. | route transition contract에 reason, max transitions, evidence snapshot id, owner precedence를 기록한다. |
| sandbox | selfimprove CAS는 억제돼 있지만 product Gacha는 별도 실행계획 경로로 들어간다. | 실험 후보와 제품 탐색 variant의 승격 receipt를 분리하고 상한/rollback key를 공통 관측한다. |

## 5. NOT_RUN
- Gradle compile/test: NOT_RUN — 브리프의 `NO Gradle` 제한.
- 서버 재시작 및 live `/chat` 품질 측정: NOT_RUN — 분석/증거 모드.
- 유료 API 호출: NOT_RUN — 브리프 범위 밖.
- git write/secret read: NOT_RUN — 금지.
- 실제 런타임 oscillation 재현: NOT_RUN — 라이브 실행 없이 정적 소스와 기존 테스트만 감사.

## 6. 6-way 분류 요약
- **KEEP**: dynamic evidence escalation, duplicate search/event suppression.
- **REFINE**: fluid_adaptive, experimental_sandbox, StrategyConflictResolver/ExecutionPlanApplier, RouterPolicy, SearchDecisionService/DynamicRagRoutePolicy, retrieval order routing.
- **CONSOLIDATE**: QueryComplexityGate.
- **DECOUPLE**: fixed_core.
- **REPLACE**: ModelBasedQueryComplexityClassifier.
- **RETIRE_CANDIDATE**: RouterPolicy legacyTokenOnlyPromotion.

기계 판독용 상세 결과는 `var/adaptive-arch-20261206/workers/d07-zones-and-dynamic-oscillation/summary.json`에 있다.
