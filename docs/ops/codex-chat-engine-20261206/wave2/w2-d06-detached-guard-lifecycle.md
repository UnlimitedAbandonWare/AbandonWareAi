# W2-D06 — DetachedGuard Expiry vs User Stop Lifecycle Audit

Date: 2026-12-06  
Mode: static read-only audit; no product source edited.  
Machine-readable findings: `var/codex-chat-poc/wave2/w2-d06-detached-guard-lifecycle/findings.json`.

## 결론 / Executive verdict

**요구사항 미충족(확정).** 소켓 disconnect 자체는 즉시 user stop이 아니지만, **pre-ACK/pre-final 상태에서 detachedGuard가 만료되면** 현재 구현은 exact user `/cancel`과 같은 종료 기계를 그대로 사용해 `generationOutcome=cancelled`, `terminalReason=cancelled`, `TASK_CANCELLED`/`status=cancelled` 및 “사용자 중단 요청” 메시지를 기록한다. `transport_detached_expired`는 어디에도 없다.

**English:** The detach grace mechanism is deliberately cancellation-effective after expiry, but its terminal provenance is wrong for the required taxonomy. A detached-guard timeout is persisted and replayed with the same legacy `cancelled` semantics as an authorized user stop. The literal labels `transport_detached_expired` and `user_cancelled` are both absent from the audited product/test sources (`rg ... -> exit 1`); today’s user-stop semantic equivalent is `cancelled`.

This confirms the narrower Wave-1 follow-up already recorded in `docs/ops/codex-chat-engine-20261206/workers/d03-failure-cancel-timeout-taxonomy.md:30-38` and `docs/ops/codex-chat-engine-20261206/FINAL_CAMPAIGN_REPORT.md:145-146`, with current line-level evidence below.

## Lifecycle matrix / 생명주기 매트릭스

| Scenario | Current behavior | Correct classification |
|---|---|---|
| Authorized exact user `/cancel` | `/cancel` delegates to `ChatCancellationCommandHandler`, which calls `runRegistry.cancelExact` (`ChatApiController.java:2343-2366`, `ChatCancellationCommandHandler.java:27-59`). Registry transitions through `CANCELLING` to `CANCELLED` (`ChatRunRegistry.java:1773-1784`, `1810-1859`). | This is the only boundary that should produce `user_cancelled`. |
| Last SSE disconnect before ready ACK, guard window still open | Controller `.doOnCancel` only sets `clientDetached` and disconnects the interactive client; it does **not** directly cancel the worker (`ChatApiController.java:4876-4894`). Registry arms the guard only when subscribers are zero, status is `RUNNING`, ACK is absent, and no successful final emit exists (`ChatRunRegistry.java:889-895`). | Nonterminal transport-detached/pending recovery. Existing mobile test confirms commit/persist admission inside this window (`ChatApiMobileRestoreAndSearchFlagTest.java:123-142`). |
| detachedGuard expiry before ready ACK/final | Guard expiry calls `cancelRun(..., guard)` (`ChatRunRegistry.java:900-909`). That is the same terminal machinery used by exact user cancel, and finalization writes `cancelled` terminal evidence and `terminalReason=cancelled` (`ChatRunRegistry.java:1816-1856`). | Should remain cancellation-effective, but must record `transport_detached_expired`, not user-stop semantics. |
| Socket disconnect after ready ACK | `/ack` ready phase calls `acknowledgeExact` (`ChatApiController.java:2392-2436`), which sets `clientAcknowledged=true` (`ChatRunRegistry.java:1155-1169`). Because `release()` requires `!run.clientAcknowledged`, no guard is armed on later disconnect (`ChatRunRegistry.java:889-895`). Browser sends ready ACK when the session capability arrives (`chat.js:7675-7698`). | Nonterminal recoverable transport detach; active background work continues. |
| Socket disconnect after successful final emit | Controller passes `clientDetached` into final emit accounting (`ChatApiController.java:4533-4538`, `5496-5514`); registry can record `finalDeliveryFailureReason=client_detached` and `terminalReason=delivery_pending_detached` (`ChatRunRegistry.java:1361-1368`). | Existing correct post-final partial separation. |

## Confirmed findings / 확인된 발견

### D06-F1 — HIGH: detachedGuard expiry is persisted as user-stop semantics

`armDetachedGuard` schedules a timer that calls `cancelRun` (`ChatRunRegistry.java:901-909`). Public exact user cancel reaches the same overload family through `cancelExact` (`ChatRunRegistry.java:1080-1092`). Inside `cancelRun`, guard identity is only a fence; after acceptance the run becomes `CANCELLING`, the guard is cleared, and cancellation is logged as `boundary=application_cancellation` (`ChatRunRegistry.java:1765-1784`).

`finishCancellation` then emits default terminal evidence when no evidence is supplied: `cancelCode` is `cancelled` unless this is a deletion fence, the execution event is `TASK_CANCELLED`, the status signal is `cancelled`, and the message says the work ended because of a user stop request (`ChatRunRegistry.java:1816-1845`). It also sets `generationOutcome=cancelled` and unconditionally sets `terminalReason` to `session_deleted` or `cancelled` (`ChatRunRegistry.java:1852-1856`). `/state` exposes that terminal reason verbatim (`ChatApiController.java:2601-2624`).

Impact: `/api/chat/state`, replay terminal evidence, execution-event audit, and user-visible semantics cannot distinguish “socket/network disappeared until guard expiry” from “user pressed Stop.”

### D06-F2 — HIGH: cancellation cause is erased before terminalization

`DetachedGuard` contains only `detachedAtEpochMs` (`ChatRunRegistry.java:153`). The guard parameter is used to invalidate stale timers (`ChatRunRegistry.java:1767-1771`), but no cause enum/string is stored in `Run` or passed into `finishCancellation`. The only causal difference is outside the machine-readable outcome: exact user cancel supplies a best-effort `"Response stopped"` marker callback (`ChatApiController.java:2351-2362`, `ChatRunClusterController.java:40-45`), while guard expiry supplies only a log callback (`ChatRunRegistry.java:905-908`).

Impact: after `CANCELLING` begins there is no durable provenance to recover. A correct fix must propagate cause as data, not infer it later from logs or exception text.

### D06-F3 — MEDIUM: the detach invariant is narrower than “socket disconnect means cancel”

The current design does **not** treat every socket disconnect as cancellation. `InteractiveClient.release` arms the guard only if all interactive subscribers are gone, the run is `RUNNING`, the client never acknowledged the run capability, and final emit was not successful (`ChatRunRegistry.java:889-895`). After ACK, active background work survives transport loss. This matches the mobile persistence contract test (`ChatApiMobileRestoreAndSearchFlagTest.java:123-142`).

Therefore the required contract should be phrased precisely:

- pre-ACK/pre-final detached-guard expiry → terminal `transport_detached_expired`;
- post-ACK detach → nonterminal recoverable transport detach;
- post-final detach → `delivery_pending_detached` unless final/recovery ACK arrives.

### D06-F4 — LOW: ready ACK neutralizes but does not directly clear a pending guard

The attach comment says the session capability allows ready ACK to disarm detachedGuard (`ChatRunRegistry.java:799-804`), and `bind()` does clear the guard on interactive reattach (`ChatRunRegistry.java:858-874`). However `acknowledgeExact` itself only sets `clientAcknowledged` and counts down the latch (`ChatRunRegistry.java:1155-1169`). If a guard was already scheduled, it remains stored; expiry later returns false because `requireUnacknowledged` fails (`ChatRunRegistry.java:1765-1771`).

This is mostly a lifecycle hygiene issue rather than the primary misclassification, but either `acknowledgeExact` should call `clearDetachedGuard(run)` or the documentation/tests should say ACK disables expiry by predicate rather than directly disarming the timer.

### D06-F5 — MEDIUM: `transport_disconnected` exception classification cannot fix guard provenance

The controller now has a transport-disconnect exception branch (`ChatApiController.java:4627-4634`) using `isStreamTransportDisconnect` (`ChatApiController.java:5943-5963`). But it is checked after cancellation (`ChatApiController.java:4618-4626`), and `isStreamCancellation` becomes true whenever exact registry cancellation is requested (`ChatApiController.java:5926-5941`). After guard expiry, worker `CancellationException` fallout therefore remains in the cancellation branch.

Also, `recordTerminalWithoutFinal` writes only while the run is in-flight (`ChatRunRegistry.java:1380-1390`), and `CANCELLING` is not in-flight (`ChatRunRegistry.java:1906-1908`). Even a correctly recognized transport exception cannot overwrite the guard cancellation once cancellation has started.

### D06-F6 — INFO: post-final detach separation already exists and is the pattern to extend

`emitFinalStreamEvent` passes `clientDetached` into `recordFinalEmit` (`ChatApiController.java:5496-5514`). On successful final emit without delivery ACK, registry records `client_detached` and `delivery_pending_detached` (`ChatRunRegistry.java:1361-1368`). This proves the codebase already has an explicit-cause pattern; it simply has not been extended backward into cancellation acceptance/finalization.

### D06-F7 — MEDIUM: tests verify cancellation effect, not terminal-cause separation

Existing detached-guard tests prove important positive invariants: grace timer arming/expiry (`ChatRunDetachedGuardTest.java:310-321`), reconnect fencing (`323-338`), final-emission suppression (`340-360`), active provider connection teardown for both detach and explicit stop (`373-429`), and Tomcat idle socket detection (`431-458`). They do not assert `terminalReason`, `generationOutcome`, execution-event `cancelCode`, or terminal user text for detached expiry versus explicit user stop. The exact cancellation test asserts terminal cancellation evidence only for explicit cancel (`CodexExecutionEngineIntegrationTest.java:116-135`).

## Recommended contract / 권장 계약

1. Introduce a machine-readable cancellation cause at acceptance time, e.g. `user_cancelled`, `transport_detached_expired`, `session_deleted`, plus existing non-cancel terminal causes where applicable.
2. Only the authorized exact `/cancel` path may produce `user_cancelled` (`ChatApiController.java:2343-2366`, `ChatCancellationCommandHandler.java:27-59`).
3. Detached-guard expiry may continue tearing down active provider work — preserving the behavior proven by `ChatRunDetachedGuardTest.java:373-429` — but must write `terminalReason=transport_detached_expired` and matching execution/SSE metadata rather than the user-stop message.
4. Post-ACK socket detach must remain nonterminal and recoverable; do not broaden guard cancellation beyond the current pre-ACK/pre-final boundary (`ChatRunRegistry.java:889-895`).
5. Post-final detach should continue using `delivery_pending_detached` until final/recovery ACK (`ChatRunRegistry.java:1172-1208`, `1353-1377`).
6. Controller cancellation rendering should consume registry cancellation cause instead of inferring user stop solely from `isCancellationRequested` (`ChatApiController.java:5926-5941`).

## Validation performed / 수행한 검증

- Read-only static audit of the files listed in `findings.json`; no product Java/JS/HTML/CSS edited.
- `python -B -c "import json; ... findings.json ..."` -> exit 0 (`json_ok findings=7 matrix=5`).
- `rg -n "transport_detached_expired|user_cancelled" main\java main\resources\static\js src\test\java` -> exit 1 (no matches).
- No Gradle test run: this dispatch is an audit-only documentation artifact and acceptance does not require executing the suite.
