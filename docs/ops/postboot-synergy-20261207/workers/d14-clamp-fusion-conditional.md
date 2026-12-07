# D14 — BodeClamp active sourceSet 및 conditional clamp 경계 감사

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

## 결론 (3줄 이내)
1. 활성 `main/java`에는 BodeClamp 3개가 컴파일 후보로 있지만 canonical boot scan/call path 기준 실질 owner는 `com.nova.protocol.fusion.BodeClamp`뿐이고 `com.example` 구현은 0개다.
2. 프로덕션 경로는 deadband가 있는 `applyConditional`이 아니라 무조건 감쇠하는 `applyTraced`를 호출하며, deadband/skew 설정 키가 없어 정상 소폭 delta도 항상 비선형 감쇠된다.
3. 다만 라이브 delta 분포를 측정하지 않았으므로 심각도는 미확정이며, deadband 경계에는 작은 불연속과 signed-input 주의점이 있어 측정 기반 설정과 focused 회귀 테스트가 필요하다.

## 검증된 근거

### 1. active sourceSet 및 boot ownership

- root active sourceSet은 `main/java`/`main/resources`, test는 `src/test/java`다: `build.gradle.kts:910-929`. `:app`은 intentionally empty module이며 java/resources sourceSet이 비어 있다: `app/build.gradle.kts:44-57`. `settings.gradle`는 root와 `:app`만 기본 포함하고 legacy module은 opt-in이다: `settings.gradle:15-39`.
- canonical boot main은 `com.example.lms.LmsApplication`이다: `build.gradle.kts:1085-1088`. scan base는 `com.example.lms`와 `com.nova.protocol`뿐이다: `main/java/com/example/lms/LmsApplication.java:20`.
- `NovaProtocolConfig`는 scan 대상이면서 auto-configuration에도 등록돼 있다: `main/java/com/nova/protocol/config/NovaProtocolConfig.java:26-28`, `main/resources/META-INF/spring.factories:3-4`, `main/resources/META-INF/spring/org.springframework.boot.autoconfigure.AutoConfiguration.imports:8`.
- 읽기 전용 정적 스캔(exit 0) 기준 `main/java` 2,198개 Java 파일 중 BodeClamp 구현은 3개, `com.example` 구현은 0개, FQCN은 3개 모두 distinct하다. test Java 280개 파일에서 BodeClamp 참조는 `ConditionalGuardAndSelfAskTest` 1개 파일뿐이다.

### 2. 후보별 소유권 판정 (awx-source-surgeon locator record)

- `com.nova.protocol.fusion.BodeClamp | sourceSet=ACTIVE_MAIN | callPath=POSITIVE | config=nova.next.enabled conditional | test=conditional helper source-only` — canonical owner(단, feature activation은 조건부).
  - static utility는 `apply`/`applyTraced`/`applyConditional`을 제공한다: `main/java/com/nova/protocol/fusion/BodeClamp.java:5-62`.
  - production consumer는 `deltaMagnitude`에 대해 `BodeClamp.applyTraced(...)`를 호출하고 sign을 다시 적용한다: `main/java/com/nova/protocol/fusion/NovaNextFusionService.java:225-236`.
  - service bean은 `nova.next.enabled=true` 조건이다: `main/java/com/nova/protocol/config/NovaProtocolConfig.java:83-97`. profile `novanext`만 해당 property와 `bodeC: 1.6`을 설정한다: `main/resources/application-nova-next.yml:1-18`.
  - 소비 경로는 `WeightedReciprocalRankFuser`(component)의 post-process와 orchestrator bridge 두 갈래다: `main/java/com/example/lms/service/rag/fusion/WeightedReciprocalRankFuser.java:41-42`, `:77-78`, `:179`, `:217-250`; `main/java/com/example/lms/service/rag/orchestrator/UnifiedRagOrchestrator.java:270`, `:3260`; `main/java/com/example/lms/service/rag/orchestrator/OrchestratorHypernovaFusionBridge.java:18-31`, `:73-110`.
- `com.abandonware.ai.service.rag.fusion.BodeClamp | sourceSet=ACTIVE_MAIN | callPath=NONE_PROVEN | config=unscanned/in-repo import 없음 | test=NONE` — compile-active지만 runtime owner 아님.
  - 구현은 generic list identity/pass-through다: `main/java/com/abandonware/ai/service/rag/fusion/BodeClamp.java:1-3`.
  - `FusionPipelineConfig`가 bean을 선언하지만 canonical scan base 밖 패키지이고, repo 전역에서 해당 config import/auto-config 등록은 발견되지 않았다: `main/java/com/abandonware/ai/service/rag/fusion/FusionPipelineConfig.java:6-12`, `main/java/com/example/lms/LmsApplication.java:20`.
  - agent-side fusion wrapper는 `WeightedRRF`와 calibrators만 사용하고 BodeClamp는 사용하지 않는다: `main/java/com/abandonware/ai/agent/service/rag/fusion/FusionService.java:21-48`.
- `com.abandonware.ai.agent.integrations.math.BodeClamp | sourceSet=ACTIVE_MAIN | callPath=LOCAL_UNUSED_ONLY | config=NONE | test=NONE` — runtime owner 아님.
  - 수학식이 `x/(1+|x|/k)`인 별도 placeholder다: `main/java/com/abandonware/ai/agent/integrations/math/BodeClamp.java:7-11`.
  - 유일한 사용처는 같은 integrations 패키지의 `GrandasFusion` 내부뿐이고, 해당 `GrandasFusion`의 외부 consumer/test 참조는 0개였다: `main/java/com/abandonware/ai/agent/integrations/fusion/GrandasFusion.java:8-18`.

### 3. conditional clamp 경계

- positive: `applyConditional`은 `c<=0` 또는 finite `|x| <= deadband`에서 bypass하고 trace flag를 남긴다: `main/java/com/nova/protocol/fusion/BodeClamp.java:41-62`.
- positive: test source는 `x=0.02, c=4, deadband=0.05`에서 exact passthrough와 `x=0.80` outlier 감쇠를 요구한다: `src/test/java/com/example/lms/service/rag/ConditionalGuardAndSelfAskTest.java:118-130`.
- negative: main에서는 `applyConditional`이 정의 1회뿐이고 production 호출은 0회다. 실제 호출은 `NovaNextFusionService`의 `applyTraced` 1회다: `main/java/com/nova/protocol/fusion/NovaNextFusionService.java:229`.
- negative: `NovaNextProperties.Grandas`에는 `maxAdjustment`, `pMax`, `bodeC`만 있고 deadband/skew property가 없다: `main/java/com/nova/protocol/properties/NovaNextProperties.java:44-55`. `application-nova-next.yml`도 같은 3개만 설정한다: `main/resources/application-nova-next.yml:15-18`.
- counterexample(정적 수식 계산, runtime 아님, exit 0): production 기본 `c=1.6`에서 `x=0.05`는 `0.049900299`로 0.199402% 감쇠, `x=0.2`는 `0.193891684`로 3.054158% 감쇠, `x=0.8`은 `0.562321557`로 29.709805% 감쇠다. 합성 소delta 밴드(0.001..0.05) 평균 감쇠는 0.068554%로 작지만 0은 아니다.
- counterexample: deadband `0.05`를 그대로 쓰면 `x=0.05`는 exact passthrough지만 `x=0.0500001`은 `0.0499003984`로 내려가 약 `9.97e-5`의 downward jump가 생긴다. 경계 연속성/히스테리시스 정책이 필요하다.
- counterexample/contract: `clampUnit`은 음수를 0으로 자르므로 signed delta를 직접 넣으면 안 되고, 현재 production처럼 magnitude를 넣고 `signum`을 다시 적용하는 계약을 유지해야 한다: `main/java/com/nova/protocol/fusion/BodeClamp.java:67-72`, `main/java/com/nova/protocol/fusion/NovaNextFusionService.java:229-230`.
- observability negative: `applyTraced`는 같은 key(`nova.next.bodeClamp.*`)를 쓰고 루프에서 후보마다 덮어쓰므로 마지막 후보만 남을 수 있다: `main/java/com/nova/protocol/fusion/BodeClamp.java:31-37`, `main/java/com/nova/protocol/fusion/NovaNextFusionService.java:199-242`, `main/java/com/example/lms/search/TraceStore.java:174-186`. 집계는 boolean `hypernova.clampApplied`뿐이다: `main/java/com/nova/protocol/fusion/NovaNextFusionService.java:247`.

## 권고

1. **P1 patch owner 고정:** runtime clamp 수정은 `com.nova.protocol.fusion.BodeClamp`/`NovaNextFusionService`에만 한정한다. 두 `com.abandonware` placeholder를 먼저 고치거나 삭제하지 않는다.
2. **P1 deadband+분포 게이트:** `nova.next.grandas.bodeDeadband`(후보 초기값은 test와 같은 0.05이나 실측 후 확정)와 skew/heavy-tail 게이트를 추가한다. `deltaMagnitude`를 먼저 수집해 p50/p90/max 또는 IQR 기준으로 outlier일 때만 clamp하고, 정상 분포에서는 bypass한다.
3. **P1 경계 계약:** signed `deltaNorm`을 직접 넣지 말고 magnitude-only 계약을 유지한다. deadband 경계의 downward jump를 없앨지(연속 보정/잔여분 clamp) 또는 허용할지 테스트로 고정한다.
4. **P1 observability:** per-candidate overwrite 대신 `clampInputCount`, `clampBypassedCount`, `clampAppliedCount`, `maxInput`, `p90Input`, `gateReason` aggregate를 남긴다.
5. **P2 duplicate hygiene:** ownership 회귀 테스트를 추가한 뒤 unscanned/pass-through `com.abandonware` 구현 2개의 유지·deprecation·quarantine를 결정한다. 향후 scan 범위가 넓어져도 bean/name 충돌이 없는지 확인한다.
6. **P2 ops:** 실제 runtime에 `nova.next.enabled=true`가 활성인지 확인하기 전에는 production flattening severity를 확정하지 않는다. 활성이라면 live trace에서 delta magnitude 분포를 count/percentile로만 측정한다.

## NOT_RUN

- Gradle compile/test: brief가 명시적으로 금지해 NOT_RUN. 따라서 test는 source assertion만 확인했고 실행 PASS가 아니다.
- live `/chat`/18180/runtime bean 조회: 분석 전용 brief라 NOT_RUN. `nova.next.enabled`의 실제 runtime activation은 확인 필요.
- production delta 분포 측정: live trace 미수집으로 NOT_RUN. 수치 감쇠는 정적 수식 재계산이며 runtime 관측이 아니다.
- 제품 소스/설정 변경: strict write boundary로 NOT_RUN.

상세 machine-readable 근거와 권고는 `var/postboot-synergy-20261207/workers/d14-clamp-fusion-conditional/summary.json`에 있다.
