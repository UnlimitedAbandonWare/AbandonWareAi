<!-- SOL Role: sol-2 | Model: gpt-6.2-sol | Effort: high | Thread: 01a24e23-cace-7c90-a9b7-1d9ab4f41a0e -->

**수정안의 핵심은 부모 예산이 `0ms`일 때 신규 호출을 차단하고, `1–49ms`일 때는 고비용 단계만 피하는 것입니다.** 현재 `Signals`는 미관측과 소진을 모두 `0`으로 저장하고, 스케줄러는 부모 잔여와 무관하게 lane별 최소 `100ms`를 반환할 수 있습니다. [TimeBudgetGuard.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/timebudget/TimeBudgetGuard.java:262), [Zero100BranchScheduler.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/zero100/Zero100BranchScheduler.java:93)

### 잔여 예산과 timebox

- `TimeBudgetGuard.Signals`에 `public static final long UNOBSERVED = -1L`을 추가하고 builder의 초기값으로 사용합니다. setter는 입력값을 보존하고, record의 compact constructor에서 `Math.max(UNOBSERVED, remainingMs)`로 정규화해 직접 생성에도 같은 계약을 적용합니다. `evaluate`는 `r == 0L`이면 `PARENT_BUDGET_EXHAUSTED`를 반환하고 고비용 작업을 차단합니다. `0L < r && r < 50L`에서만 기존 `0.12d` 페널티와 고비용 단계 회피를 적용합니다. `-1L`과 `50L` 이상에서는 기존 점수 로직을 따릅니다. [TimeBudgetGuard.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/timebudget/TimeBudgetGuard.java:33)
- 기존 2인자 `adjustTimeboxes`는 `UNOBSERVED`를 넘기는 호환 오버로드로 둡니다. 3인자 버전은 차감과 `100ms` 바닥값을 먼저 계산한 뒤 **마지막에 부모 상한**을 적용합니다. `base`와 `debit`을 먼저 음이 아닌 값으로 제한하면 차감 언더플로도 피할 수 있습니다. [TimeBudgetGuard.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/timebudget/TimeBudgetGuard.java:103)

  ```java
  long preferred = Math.max(100L, Math.max(0L, base) - Math.max(0L, debit));
  out.put(lane, parentRemainingMs < 0L ? preferred : Math.min(preferred, parentRemainingMs));
  ```

- `Zero100BranchScheduler.schedule`이 3인자 버전을 호출하도록 연결합니다. `slice`가 있으면 `max(0L, slice.getDeadlineMs() - slice.getNowMs())`를 사용하고, 호출부가 실제 요청 `TimeBudget`도 가지고 있으면 관측된 두 잔여 시간 중 작은 값을 전달합니다. 둘 다 없을 때만 `-1L`입니다. 이 값은 lane별 상한이므로 순차 실행은 매 시작 직전에 부모 잔여를 다시 읽고, `0L`이면 실행을 건너뜁니다. [Zero100BranchScheduler.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/zero100/Zero100BranchScheduler.java:119), [TimeBudget.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/abandonware/ai/addons/budget/TimeBudget.java:57)

### `TimeBudgetGuard`와 `TimeBudgetPivotPolicy`의 판정 계약

| 사유 | 판정 근거와 동작 |
|---|---|
| `PARENT_BUDGET_EXHAUSTED` | 부모 잔여 `0ms`. 다음 작업의 실행 여부를 판단할 때 최우선으로 적용해 폴백과 대기를 모두 막습니다. 명시적 취소는 기존 취소 경로로 전파합니다. |
| `PROVIDER_RATE_LIMIT_429` | 현재 시도에서 확인한 HTTP 429. 시도 결과에 기록하고 자동 재시도를 막습니다. 동시에 부모가 소진됐다면 실행 중단 사유에는 부모 소진을 기록합니다. |
| `STAGE_TIMEOUT` | 부모 예산이 살아 있고 현재 단계의 타임아웃이 확인됨. 기존 정책에서 재생을 허용하는 경우에만 남은 부모 예산 안에서 폴백합니다. |
| `DIMINISHING_MARGINAL_UTILITY` | 정상 완료한 확장에서 새 유효 근거의 한계 기여가 정책 기준을 밑돎. 추가 확장을 멈추고 확보한 근거를 사용합니다. |

`timeoutCount`, `rateLimitCount`, 쿨다운과 breaker는 기존 점수 입력으로 유지합니다. 과거 429 카운트가 양수이거나 잔여 시간이 `49ms`라는 사실만으로 현재 시도의 실패 사유를 부여하면 오분류가 생깁니다. `TimeBudgetPivotPolicy` 본문은 지정 범위 밖이므로 표는 적용할 판정 계약입니다. [TimeBudgetGuard.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/timebudget/TimeBudgetGuard.java:35)

### LLM 호출과 Self-Ask 연결

- **`FallbackAwareChatModel`**의 primary 슬라이스를 `initialBudget.cappedTo(sliceMs)`로 교체하고 기존 `finally`에서 부모를 복원합니다. `cappedTo`를 적용하면 `primaryBudget.expired()`가 부모 만료·취소에도 참이 됩니다. 따라서 catch에서 부모 취소·소진을 먼저 차단하고, 부모가 살아 있을 때 확인한 단계 타임아웃에만 기존 재생 조건을 적용합니다. 백오프나 라우트 선택으로 시간이 흐를 수 있으므로 실제 재호출 직전에도 부모를 확인합니다. `cappedTo`의 취소는 후속 작업 시작을 막는 협력적 취소입니다. [FallbackAwareChatModel.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java:198), [TimeBudget.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/abandonware/ai/addons/budget/TimeBudget.java:41)
- **`LlmRouterAspect`**의 비승인 실행 분기에서 `prior`가 있으면 `prior.cappedTo(allowed)`를 설치합니다. 현재 `allowed`는 `prior.remainingMillis()`이므로 `timeoutMs`를 새 상한으로 적용하면 기존 동작이 달라집니다. 부모가 없을 때는 기존 `timeoutMs` 기반 deadline 생성을 사용하고, 승인 실행은 현재 컨텍스트를 그대로 사용합니다. 게이트웨이 선택 전에 현재 예산의 취소·소진을 확인하고, `finally`에서 기존 `set`/`clear`로 복원합니다. [LlmRouterAspect.java](C:/AbandonWare/demo-1/demo-1/src/main/java/ai/abandonware/nova/orch/aop/LlmRouterAspect.java:640)
- **`SelfAskWebSearchRetriever`**는 확장이 허용된 뒤 시드 생성 직전에 `firstSnippets`에서 얻은 직접 근거를 기준으로 잡습니다. 실제 확장이 완료되면 중복 제거와 최종 선별을 통과한 근거의 추가 기여를 `NeedleContributionEvaluator`로 평가하고, 그 결과를 `NeedleOutcomeRewarder`에 확장당 한 번 전달합니다. 정상 완료한 중복 전용 확장은 기여 `0`을 관측할 수 있습니다. STRIKE, cheap-search, 근거 충분에 따른 조기 반환, 취소·오류 경로에서는 보상을 발행하지 않습니다. 기존 반환 순서와 top-K 계약을 보존합니다. 평가기·보상기의 시그니처와 최종 결과 확정 지점은 지정 범위 밖이라 호출 형태는 미확정입니다. [SelfAskWebSearchRetriever.java](C:/AbandonWare/demo-1/demo-1/src/main/java/com/example/lms/service/rag/SelfAskWebSearchRetriever.java:341)

**반례 검증.** 제안 수식에 `-1, 0, 1, 49, 50, 99, 100, 101ms` 경계와 `250ms → 101ms` 상한 사례를 대입해 9건을 확인했습니다. Java 회귀는 미실행입니다. 핵심 수락 사례는 부모 취소 후 신규 호출 0회, 자식만 만료된 경우 기존 폴백 허용 조건 유지, 429와 부모 동시 소진 시 재시도 0회, Self-Ask 조기 반환 시 보상 0회입니다.

LOOP_CHECKS: 9/10