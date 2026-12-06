# W2-D08 — Multi-Agent Race-Loser, Deadline & Non-Blocking Publication Audit

Date: 2026-12-06  
Mode: static read-only audit; no product source edited.  
Base: `codex/owned-runtime-browser-restart` @ `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (`git rev-parse HEAD` -> exit 0).  
Machine-readable findings: `var/codex-chat-poc/wave2/w2-d08-concurrency-deadline-fences/findings.json`.

## 결론 / Executive verdict

**전체 요구 미충족(FAIL).** 결과 수집기는 race loser를 버리지만, 실행 이벤트는 워커가 결과 수락 전에 직접 발행하고 race 취소가 그 발행 권한을 회수하지 못한다. roster 외곽 deadline은 단조 시계 기반으로 부모 잔여 예산을 상속하지만, Nova는 duration을 다시 절대 deadline으로 재구성하고 timeout 후에도 자식 작업이 계속될 수 있다. SSE offer는 `tryEmitNext`라 non-blocking primitive이지만, 실제 publication은 생산자 스레드에서 동기 실행되고 sequence/trace가 delivery 전에 커밋되며 offer 실패를 무시한다.

**English:** The required P6 Principle-2 boundary is not met. Result losers are discarded, but their terminal events are not fenced: workers publish before collector acceptance and race cancellation does not revoke publication authority. The roster boundary mostly inherits a monotonic parent deadline, while Nova re-bases duration-derived budgets and can leave shielded child work running after timeout. Event emission uses non-blocking sink offers, yet publication is still synchronous producer-thread work with no bounded telemetry queue, no atomic delivery/sequence commit, and no drop accounting.

This sharpens the Wave-1 risks already recorded in `docs/ops/codex-chat-engine-20261206/workers/d07-agent-tool-multiagent-hooks.md:14-17` and the P6 triple-boundary rule in `.agents/rules/subagent-resilience-and-common-verifier.md:31-47`.

## Requirement matrix / 요구사항 매트릭스

| Requirement | Verdict | Evidence-anchored judgment |
|---|---|---|
| Race-loser event suppression | **FAIL** | Workers emit terminal events inside `execute()` before collector acceptance (`MultiAgentRunService.java:125-156`). `collect()` can reject the completed result on cancellation/timeout (`210-218`), and `cancelPending()` records synthetic loser results after `Future.cancel(true)` (`228-234`). No attempt fence or loser-retirement token exists (`rg attemptFence/attemptId/raceLoser/retireRace/acceptedDisposition` -> observed `rg_exit=1`). |
| Inherited monotonic deadlines | **PARTIAL** | The roster clamps its local nano-deadline by the parent `TimeBudget` (`MultiAgentRunService.java:53-60`; `TimeBudget.java:57-63`) and passes remaining time to workers/collector/judge (`122-130`, `200-203`, `244-252`). Nova instead constructs a fresh deadline from `Duration` (`NovaCorePlanner.java:234-237`) and computes stage deadlines from a fresh share (`242`); cancellation is soft-shielded (`CancelShieldFuture.java:72-97`). |
| Non-blocking event emission | **PARTIAL_FAIL** | `tryEmitNext` is used (`ChatApiController.java:3517-3520`; `ChatRunRegistry.java:948-955`), but `reportExecution` synchronously invokes the observer (`ChatRunExecutionContext.java:157-164`) and there is no bounded telemetry queue/tryOffer/drop counter in this path. Sequence and trace are committed before the offer (`ChatRunRegistry.java:1005-1030`, `1043-1055`) and the offer result is ignored. |

## Confirmed findings / 확인된 발견

### D08-F1 — HIGH: race loser의 결과는 버려져도 terminal event는 펜스되지 않는다

`execute()`는 `agent.run` 직후 `TOOL_COMPLETED`/`TOOL_FAILED`를 워커 안에서 발행한다 (`MultiAgentRunService.java:125-156`). collector는 이후 취소/timeout을 다시 검사해 결과를 합성 실패로 대체할 수 있고 (`210-218`), race winner 수락 후에는 나머지 future를 취소하고 `race_cancelled` 결과를 기록한다 (`219`, `228-234`). 그러나 race 취소는 부모 chat run을 취소하지 않으므로, 인터럽트를 무시하거나 정상 반환하는 loser는 여전히 in-flight 부모의 emission gate를 통과한다 (`ChatRunExecutionContext.java:157-164`, `ChatRunRegistry.java:1573-1575`).

**English:** Result suppression exists, event suppression does not. The terminal event is emitted before the parent-owned acceptance decision and remains publishable after race retirement.

### D08-F2 — HIGH: Nova timeout은 soft-cancel이라 자식 작업이 deadline 후에도 계속될 수 있다

`NovaCorePlanner.await`는 timeout/성공/실패와 무관하게 `finally`에서 `future.cancel(true)`를 호출한다 (`NovaCorePlanner.java:183-205`). 그러나 `ragEndpointExecutor` submit은 `CancelShieldFuture`로 감싸지고 (`ContextAwareExecutorService.java:123-128`, `185-190`), 이 wrapper는 `cancel(true)`를 `delegate.cancel(false)`로 낮추며 실행 중 작업이 안 멈추면 wrapper만 soft-cancel한다 (`CancelShieldFuture.java:72-97`). wrapper의 `isDone/isCancelled`는 실제 worker 종료를 증명하지 않는다 (`123-147`).

**Impact:** retrieval/web/compose/verify/correction이 fallback 반환 후에도 executor/provider capacity를 소비할 수 있으며, 뒤 stage와 겹친다. P6의 “cancel ≠ termination” 구분을 API 상호작용이 흐린다.

### D08-F3 — MEDIUM: Nova는 절대 deadline 대신 duration을 재기반한다

`NovaCoreAgent`는 `request.budget()`으로 새 `Budget`를 만들고 (`NovaCoreAgent.java:154-158`), `Budget`은 생성 시점 `System.nanoTime()`에서 새 deadline을 잡는다 (`NovaCorePlanner.java:234-237`). `deadline(percent)` 역시 `now + share`를 계산한 뒤 총 deadline으로만 자른다 (`242`). 정상 roster 경로에서는 총량 cap이 있지만, handoff/queueing 지연이나 nested 호출에서는 절대 deadline이 아니라 duration이 재해석된다. compose는 실제 잔여 시간이 아니라 `budget.share(35)`를 provider timeout 계산에 사용한다 (`NovaCoreAgent.java:172-176`, `212-226`); D08-F2 때문에 이 overrun은 실제 리소스 소비가 될 수 있다.

### D08-F4 — MEDIUM: web.search는 web-budget admission 전에 start event를 만들 수 있고 SKIPPED terminal이 없다

`ToolPolicyEnforcer.beforeCall`의 pre-dispatch 예산 검사는 `TraceContext.current().remainingMillis()==0` 여부다 (`ToolPolicyEnforcer.java:34-40`). `AgentToolInvoker`는 이후 `TOOL_STARTED`를 먼저 발행하고 `tool.execute`를 호출한다 (`AgentToolInvoker.java:158-163`). Acme web deadline은 gateway 내부에서 초기화/검사되며 (`AcmeAICoreGateway.java:64-95`, `195-217`), 그 결과 `webExecutionStatus()`는 `SKIPPED`가 될 수 있다 (`AgentToolInvoker.java:280-287`). 그런데 terminal 발행은 `OK`와 `FAIL_SOFT`만 처리해 `SKIPPED`는 열린 작업으로 남는다 (`227-237`).

### D08-F5 — HIGH: publication은 isolated bounded telemetry lane가 아니라 생산자 스레드의 동기 작업이다

`reportExecution`은 caller thread에서 observer를 직접 호출한다 (`ChatRunExecutionContext.java:157-166`). controller observer는 stamp 후 `sink.tryEmitNext`를 호출하고 (`ChatApiController.java:3517-3520`), sink bridge subscriber는 registry로 다시 동기 전달한다 (`3535-3558`). registry는 `run.gate` 아래에서 replay sink에 offer한다 (`ChatRunRegistry.java:940-955`). 이 경로에는 bounded ingress queue, credit, serialized drain, drop counter가 없다. `AgentToolInvoker`는 telemetry exception도 격리하지 않아 `TOOL_STARTED` observer 실패가 `tool.execute`를 막거나 후속 observer 실패가 tool exception 경로로 들어갈 수 있다 (`AgentToolInvoker.java:158-163`, `249-277`).

### D08-F6 — HIGH: sequence/trace는 delivery 전에 커밋되고 offer 실패는 무시된다

controller observer는 `sse(runContext, ..., false)`로 먼저 stamping하고 그 다음 `tryEmitNext`를 호출한다 (`ChatApiController.java:3517-3520`, `5063-5069`). `stampFrameUnderGate`는 `nextFrameSeq`와 `lastEventSeq`를 증가시키고 execution event를 trace에 append한다 (`ChatRunRegistry.java:1005-1040`, `1043-1055`). 그러나 `tryEmitNext`의 성공/실패 결과는 observer에서 사용되지 않는다. 따라서 delivery 실패 시에도 replay cursor와 answer trace에는 event가 남을 수 있다.

### D08-F7 — MEDIUM: 한 시작 operation에 terminal이 0개 또는 2개가 될 수 있다

post-start `SKIPPED`는 terminal mapping이 없다 (`AgentToolInvoker.java:227-237`, `280-287`). 반대로 `FILE_CHANGED`와 evidence sink는 `TOOL_COMPLETED` 이후에도 같은 `try` 안에서 실행되고 (`224-247`), 이 콜백이 예외를 던지면 catch가 같은 operation에 `TOOL_FAILED`를 추가 발행할 수 있다 (`249-277`, `484-510`). 이는 하나의 admitted start에 하나의 accepted disposition이라는 감사 계약을 깬다.

### D08-F8 — MEDIUM: roster worker 내부 tool event는 ThreadLocal affinity에 의존해 사라질 수 있다

`AgentToolInvoker`는 static `ChatRunExecutionContext.reportExecutionEvent`를 사용하고, 이는 현재 ThreadLocal을 읽는다 (`AgentToolInvoker.java:158-163`; `ChatRunExecutionContext.java:169-174`, `961-971`). `MultiAgentRunService.execute`는 parentRun 객체를 roster event에만 사용하고 worker에서 TraceStore/MDC만 격리할 뿐 parentRun을 bind하지 않는다 (`MultiAgentRunService.java:109-130`). 따라서 product agent 내부에서 tool을 호출하면 tool-level event는 exact-run capability 없이 조용히 누락될 수 있다.

## Positive invariants to preserve / 유지해야 할 양호한 불변식

1. Roster executor는 bounded `ArrayBlockingQueue`와 `AbortPolicy`를 사용하며 `CallerRunsPolicy`가 없다 (`MultiAgentRunService.java:37-45`; `rg CallerRunsPolicy` -> observed `rg_exit=1`).
2. Worker slot은 `Future.cancel(true)`에서 직접 반환하지 않고 worker `finally`에서만 반환한다 (`MultiAgentRunService.java:168-175`, `228-234`).
3. Roster 외곽은 `System.nanoTime`과 parent `TimeBudget.remainingMillis`를 사용해 local deadline을 상한으로 clamp한다 (`MultiAgentRunService.java:53-60`; `TimeBudget.java:57-63`).
4. 명시적 pre-call web disallow는 `TOOL_STARTED` 이전에 반환된다 (`AgentToolInvoker.java:145-156`).
5. 전체 exact chat run cancellation 이후의 late `reportExecution`는 차단되며, 이 동작은 통합 테스트로 확인된다 (`ChatRunExecutionContext.java:157-159`; `CodexExecutionEngineIntegrationTest.java:115-135`). 다만 race cancellation은 이 gate를 만들지 않는다.

## Recommended contract / 권장 계약

1. **Attempt fence:** submission 전 opaque attempt ID/generation을 만들고, worker start만 admitted 상태에서 허용한다. collector/parent가 race win, timeout, cancel, supersession 시 attempt를 retire한 뒤에만 terminal event를 발행한다. retire 이후 worker의 output/terminal publication은 모두 거부한다.
2. **Deadline inheritance:** duration-only 재해석 대신 absolute nano deadline 또는 shared `TimeBudget`을 전달한다. 모든 child/provider wait는 `min(configured cap, absoluteDeadline - System.nanoTime())`이어야 하며 fallback/retry도 같은 잔여 예산만 소비한다.
3. **Real termination accounting:** soft-cancel abandonment와 실제 worker termination을 분리한다. timeout 후에도 실행 중인 작업은 actual exit까지 추적하고 provider/executor 반복문 내부에서 inherited cancellation/budget을 검사한다.
4. **Bounded non-blocking publication:** exact run에 묶인 metadata-only publisher를 두고 bounded ingress `tryOffer`, start+terminal credit, drop count, single serialized drain을 적용한다. tool/agent worker는 telemetry completion을 기다리지 않는다.
5. **Atomic projection:** sequence, replay cursor, answer-trace projection은 successful publication과 함께 커밋하거나, 실패한 offer는 visible replay state를 전진시키지 않고 terminal fence에서 drop으로 집계한다.
6. **Exactly-one disposition:** admitted start는 `COMPLETED/FAILED/SKIPPED/CANCELLED` 중 정확히 하나의 terminal을 가진다. telemetry/evidence callback exception은 business result를 바꾸지 않는다.

## Validation performed / 수행한 검증

- Read-only static audit of the files listed in `findings.json`; product Java/JS/HTML/CSS diff: **0**.
- `git rev-parse HEAD` -> exit 0, output `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`.
- `rg -n "CallerRunsPolicy" <three primary files>` wrapper -> exit 0, observed `rg_exit=1` (no matches).
- `rg -n "attemptFence|attemptId|raceLoser|race_loser|retireRace|acceptedDisposition" <three primary files>` wrapper -> exit 0, observed `rg_exit=1` (no matches).
- `rg -n "blockingQueue|BlockingQueue|tryOffer|telemetryQueue|drop" <event publication files>` wrapper -> exit 0; only roster `ArrayBlockingQueue` matched, no telemetry queue/drop counter matched.
- `python -B -c "import json; ... findings.json ..."` -> exit 0 (`json_ok findings=8 requirements=3 commands=4`).
- No Gradle test run: this dispatch is an audit-only documentation artifact and its acceptance checks require findings/report artifacts, not source compilation.
