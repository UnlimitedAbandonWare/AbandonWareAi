# D13 — Conditional OverdriveGuard 감사

실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 서버/Caddy 재시작 0

## 결론 (3줄 이내)
1. 현재 작업트리는 무조건 `pairwiseContradictionMean`을 이미 조건부 `pairwiseContradictionStats`로 바꾼 로컬 변경(+74/-7)이며, trusted-local 보호와 contradiction skip 테스트가 있다.
2. 그러나 empty candidates는 `orElse(0.25d)` lowAuthority와 sparse가 중복 합산돼 정적 baseScore 0.6636으로 기본 임계 0.55를 넘고, memory compression 경로가 명시적으로 빈 리스트를 넣는다.
3. 최소 안전 수정은 empty lowAuthority 제거, guard-context/blackbox 조기 short-circuit, trusted-local의 body-URL 오탐 방지, empty/aggressive 회귀 테스트다.

## 검증된 근거

### 1. 현재 상태: contradiction은 이미 조건부
- 읽기 전용 `git diff -U4 -- ...OverdriveGuard.java ...ConditionalGuardAndSelfAskTest.java` → exit 0. diff는 기존 `pairwiseContradictionMean(safeCandidates,3)` 무조건 호출을 `pairwiseContradictionStats` 조건부 호출로 바꾼다. 현재 파일에는 `pairwiseContradictionMean` occurrence 0, `pairwiseContradictionStats` occurrence 2다(stdin-python static scan → exit 0).
- skip 조건은 후보 2개 미만, threshold 도달 불가, 이미 activation이다: `main/java/com/example/lms/service/rag/overdrive/OverdriveGuard.java:115-133`.
- pairwise는 최대 3쌍이고 finite/[0,1] clamp가 있다: `OverdriveGuard.java:233-248`. test는 1.5 clamp와 skip reason을 검증한다: `src/test/java/com/example/lms/service/rag/ConditionalGuardAndSelfAskTest.java:122-148`.
- trusted local은 `max(0.25,minAuthorityAvg)`로 lowAuthority를 중화한다: `OverdriveGuard.java:192-194`; 4개 trusted-local pool은 비활성·lowAuth=false가 test로 고정돼 있다: `ConditionalGuardAndSelfAskTest.java:66-79`.

### 2. 남은 false activation: empty 입력이 가장 크다
- scoring은 sparse(`OverdriveGuard.java:69-71`)와 avg/lowAuthority(`:73-83`)를 먼저 합산한다. 빈 입력에서는 `average().orElse(0.25d)` 때문에 없는 증거가 저품질 증거처럼 처리된다: `OverdriveGuard.java:73-81`.
- 정적 수식(stdin-python static score matrix → exit 0): empty는 sparse=1.0, lowAuthority=0.5455, baseScore=0.6636, threshold=0.55라 무조건 activation이다. contradiction pair는 0개라 이 비용과 무관하다.
- memory compression은 명시적으로 `shouldActivate(query, List.of())`를 호출한다: `main/java/com/example/lms/service/rag/ContextOrchestrator.java:477-499`, 특히 `:487`. prompt compression도 null이면 empty로 바꿔 호출한다: `:502-519`, 특히 `:510`.
- query는 scoring에 사용되지 않고 hash만 trace에 남는다: `OverdriveGuard.java:144-146`, `:413`. 따라서 casual/direct query 자체를 배제하는 조건은 현재 guard에 없다.
- 기본 config import는 `application-llm.yaml`을 포함하고(`main/resources/application.yml:8-9`), static default로 `nova.orch.overdrive enabled/auto-activate-compression/mark-compression-mode`가 true다: `main/resources/application-llm.yaml:373-376`, `main/java/ai/abandonware/nova/config/NovaOrchestrationProperties.java:386-389`. runtime 적용 여부는 NOT_RUN.

### 3. URL-less/local/casual 정적 행렬
- `untrusted_url_less_1`: baseScore 0.5386 — default는 false지만 aggressive threshold(0.33)에서는 true.
- `untrusted_url_less_2`: baseScore 0.4136 — conditional contradiction 최대치 +0.2면 0.6136으로 true.
- `untrusted_url_less_3/4`: 각각 0.2886/0.1636이라 contradiction이 unreachable로 skip된다.
- `trusted_local_1`: baseScore 0.375 — default false지만 aggressive에서는 true. `trusted_local_4`는 0.0으로 false다.
- 위 수치는 runtime 관측이 아니라 `OverdriveProperties` default(`minPool=4,minAuthority=0.55,scoreTh=0.55`)의 정적 재계산이다: `main/java/com/example/lms/service/rag/overdrive/OverdriveProperties.java:64-73`.

### 4. unconditional work와 provenance 위험
- `overdrive.enabled=false`/strike/compression bypass가 sparse·authority scoring 이후에 있다: `OverdriveGuard.java:69-93`. 따라서 금지된 경로도 URL 추출·AuthorityScorer 비용을 치른다.
- `blackboxContribution()`은 무조건 호출된다: `OverdriveGuard.java:109-110`. 그 내부는 `currentOrRefresh`를 호출하고(`OverdriveGuard.java:310`), blackbox service는 trace snapshot/analyze를 수행할 수 있다: `main/java/com/example/lms/resilience/RagFailureBlackboxService.java:121-130`, `:139-190`.
- `candidateAuthority`는 metadata URL 다음으로 body의 첫 `http`를 provenance처럼 보고, 그 다음에야 trusted-local을 본다: `OverdriveGuard.java:184-196`. trusted local 본문이 링크를 언급만 해도 web authority로 오분류될 수 있다.
- `ExecutionPlanApplier`는 overdrive plan이면 `overdrive.aggressive=true`를 넣는다: `main/java/com/example/lms/orchestration/ExecutionPlanApplier.java:128-130`. aggressive는 threshold를 60%로 낮춘다: `OverdriveGuard.java:84-87`.
- guard는 `overdrive.authorityMean`/`overdrive.trigger.contradictionScore`를 쓰지만(`OverdriveGuard.java:398-404`), plan/risk consumer는 `overdrive.authority.avg`/`overdrive.contradiction.mean`을 읽는다: `ExecutionPlanApplier.java:54-59`. feedback key 정렬이 필요하다.

### 5. OverdriveProperties / AngerOverdriveNarrower / test coverage
- `OverdriveProperties`는 enabled와 numeric trigger만 있다: `OverdriveProperties.java:9-10`, `:64-73`. `minPool`만 하한 clamp이고 다른 threshold/weight는 검증이 없다: `:79-145`. empty/local/blackbox/aggressive 조건부 knob도 없다.
- `AngerOverdriveNarrower`는 empty/missing reranker/empty result/exception에서 원본 또는 empty로 fail-soft한다: `main/java/com/example/lms/service/rag/overdrive/AngerOverdriveNarrower.java:32-56`.
- narrow 호출은 plan `overdrive.narrow.enabled`와 docs.size>1 gate가 있다: `main/java/ai/abandonware/nova/orch/aop/RagCompressionAspect.java:191-205`. 다만 already-compression 경로는 fresh `OverdriveGuard` activation 없이 narrow를 적용한다: `:149-153`.
- 정적 scan(exit 0): direct `OverdriveGuard` behavior test file 1개/메서드 2개, indirect overdrive token test file 2개, `AngerOverdriveNarrower` test file 0개, `OverdriveProperties` test file 0개, empty-list test 0줄, aggressive test 0줄. production `overdriveGuard.shouldActivate` call site는 3개다.

## positive / negative / counterexample 요약
- positive: contradiction short-circuit, max-3 bound, clamp, metadata URL 우선, trusted-local 중화, narrower fail-soft가 이미 있다.
- negative: empty false activation, guard bypass 전 authority scoring, unconditional blackbox, trusted-local body-URL 오탐, casual query 미반영, aggressive sparse-only activation, properties 검증/테스트 부재가 남아 있다.
- counterexample: `indexName=external-cache`만으로는 trusted로 인정하지 않고 lowAuth=true/authorityMean=0.25를 유지하는 기존 테스트를 약화하면 안 된다: `ConditionalGuardAndSelfAskTest.java:80-88`.

## 최소 안전 권고
1. P1: `lowAuthority`를 non-empty candidates에서만 계산해 empty double-count를 없앤다. empty+starvation/error처럼 독립 retrieval signal이 있을 때의 정책은 테스트로 명시한다.
2. P1: GuardContext disable/strike/compression/`overdrive.enabled=false` bypass를 sparse/authority 계산보다 앞으로 이동한다.
3. P1: blackbox는 `score >= threshold`이거나 `score + retrievalFailureWeight < threshold`면 호출하지 말고 `overdrive.blackboxSkipped`를 남긴다.
4. P1: metadata URL → trusted local → body URL fallback 순으로 provenance를 정리해 trusted local의 incidental link 오탐을 막는다. untrusted index-only counterexample은 유지한다.
5. P1: focused test에 empty clean TraceStore, empty+signal, aggressive, blackbox 조건부, guard_context_skip 시 AuthorityScorer 0회, trusted-local body URL을 추가한다.
6. P2: 현재 contradiction short-circuit을 유지하되, LLM contradiction scoring이 켜진 경우 local/URL-less 후보는 `scoreLocalOnly` 또는 independent retrieval-risk signal을 요구한다.
7. P2: properties numeric clamp와 trace key 정합성(`authorityMean` vs `authority.avg`, `trigger.contradictionScore` vs `contradiction.mean`)을 맞춘다.
8. Ops: 패치 전후 `inputClass`, `authorityEvidenceCount`, `blackboxSkipped`, `contradictionSkipped`, `effectiveThreshold`, caller/reason만 count-only로 관측한다. raw query/content는 남기지 않는다.

## NOT_RUN
- Gradle/JUnit: brief가 명시적으로 금지해 NOT_RUN. test는 source inspection만.
- live `/chat`/18180/runtime bean 조회와 server/Caddy restart: 분석 전용 brief라 NOT_RUN. runtime activation은 확인 필요.
- provider/paid API 호출: 없음.
- product source patch: strict write boundary로 NOT_RUN. 위 권고는 미구현이다.

상세 machine-readable 근거와 권고는 `var/postboot-synergy-20261207/workers/d13-overdrive-guard-conditional/summary.json`에 있다.
