# D03 — 5-Way Failure, Cancel, Timeout & Transport-Drop Taxonomy

Date: 2026-12-06  
Scope: static read-only audit of `ChatApiController.java` (especially 2343-2550 and 3090-3620 plus directly connected terminal helpers), `ChatRunRegistry.java`, `FailureTagNormalizer.java`, and `chat.js` (especially 8040-8150 and 9220-9470 plus directly connected recovery/cancel/classification helpers). No product source was edited.

Machine-readable mapping: `var/codex-chat-poc/d03-failure-cancel-timeout-taxonomy/failure_taxonomy.json`.

## Executive verdict

The system has strong exact-run identity and useful recovery primitives, but it does **not** yet have a clean five-way terminal taxonomy. The largest defects are:

1. **Transport drop becomes user cancel** when the detached guard or servlet/client-abort exception path is used.
2. **Provider 401/403/429 identity is visible in the SSE error payload but is not preserved in registry `/state` terminal outcome** for the ordinary streaming failure path.
3. **Local deadline expiry has no stable streaming terminal code** and can degrade to generic `stream_failed`.
4. **Validation failure is not first-class** (`chat_body_invalid` is produced but not recognized by the browser whitelist).
5. **`FailureTagNormalizer` is not a five-way failure classifier** and is called with `errorOrNull=null` in the controller metadata paths.

## Current five-way mapping

| Category | Current authoritative signals | Current terminal/user-visible result | Separation verdict |
|---|---|---|---|
| Provider 401/403/429 | Provider statuses are classified as `AUTH_MISSING` for 401/403 and `RATE_LIMIT_COOLDOWN` for 429/quota in `LlmGatewayFailureClassifier.java:293-314`; `ModelSelectionException.java:98-124` maps those to `provider_unauthorized`, `rate_limited`, or `quota_exceeded`. | Streaming emits the public-safe code through `ChatStreamEvent.error(errMsg)` in `ChatApiController.java:4611-4633`; the browser recognizes those codes in `chat.js:365-386` and classifies them in `chat.js:494-503`. | **Partially separated in SSE payload; not separated in registry terminal state.** |
| Local ACK / deadline expiry | Server waits 3000 ms for ready ACK (`ChatApiController.java:118`, `3609-3618`); `/ack` routes ready/final/recovery phases (`ChatApiController.java:2392-2436`); registry ACK methods are `ChatRunRegistry.java:1136-1225`. Browser ready/final ACK timeout constants are `chat.js:291-293` and the ACK helper is `chat.js:8063-8098`. | Ready-ACK expiry logs `action=preserve_run` and generation continues. Browser client deadline is a transport detach/reconnect mechanism (`chat.js:9176-9197`, `9220-9229`) and exact-run recovery is attempted (`chat.js:8883-8888`, `2289-2401`). | **ACK expiry is intentionally nonterminal but weakly observable; execution deadline expiry is not stable.** |
| SSE disconnect / transport drop | `.doOnCancel` marks `clientDetached` and disconnects the interactive client (`ChatApiController.java:4819-4837`); `interactiveSource` treats CANCEL/ON_ERROR as disconnect (`ChatRunRegistry.java:823-832`). Browser treats pre-terminal abort/EOF as transport loss (`chat.js:9233-9238`, `9443-9450`). | Client first attempts exact-run state recovery/attach (`chat.js:2289-2401`). Post-final emit can distinguish `client_detached` and `delivery_pending_detached` (`ChatRunRegistry.java:1335-1355`). | **Partially separated after final emit; conflated with user cancel before final/ACK.** |
| User cancel | Browser exact-cancel flow is `chat.js:8043-8342`; server endpoint is `ChatApiController.java:2343-2366`; command handler exact-cancel logic is `ChatCancellationCommandHandler.java:27-59`. | Registry accepts ordinary cancellation only from RUNNING, transitions CANCELLING -> CANCELLED, emits `TASK_CANCELLED`/status cancelled, and sets `generationOutcome=cancelled`, `terminalReason=cancelled` (`ChatRunRegistry.java:1728-1843`). Commit won races are surfaced client-side as `cancel-rejected-commit-won` (`chat.js:8311-8318`). | **Explicit cancel is well formed, but other causes reuse the same terminal labels.** |
| Task / validation failure | Controller validation/admission handlers return machine reason codes (`ChatApiController.java:152-203`); stream-null request emits `bad_request` (`ChatApiController.java:2942-2944`); execution-event schema supports `TOOL_FAILED`, `VALIDATION_*`, and lifecycle `FAILED` (`ChatStreamEvent.java:351-371`). | `answer_persistence_failed` and `session_quota_exceeded` have explicit streaming paths (`ChatApiController.java:4540-4547`, `4563-4571`); generic task errors use terminalReason `error` plus an SSE error/final fallback (`ChatApiController.java:4606-4638`). | **Partially separated for a few codes; validation taxonomy is incomplete.** |

## Conflation defects

### F1 — HIGH: transport drop is persisted as user cancellation

The detached guard is armed when the last interactive subscriber disconnects while the run is still RUNNING, unacknowledged, and without a successful final emit (`ChatRunRegistry.java:871-877`). After `detachedGuardMillis` it calls `cancelRun` (`ChatRunRegistry.java:883-891`). That is the same terminal machinery used for exact user cancellation: it logs `boundary=application_cancellation` (`ChatRunRegistry.java:1755-1759`) and finally writes `generationOutcome=cancelled`, `terminalReason=cancelled` (`ChatRunRegistry.java:1834-1838`).

The exception path has the same problem: `AsyncRequestNotUsableException`, broken pipe, connection reset, and client disconnected messages are classified as cancellation (`ChatApiController.java:5816-5827`), then recorded/emitted as `cancelled` (`ChatApiController.java:4573-4580`).

**Impact:** `/state`, replay terminal evidence, and user-visible stop semantics cannot distinguish “network/socket dropped” from “user pressed Stop.”

**Recommended invariant:** only the authorized exact `/cancel` path may produce user-cancel terminal semantics. Detached transport needs a separate `transport_detached`/`client_disconnected` terminal cause.

### F2 — HIGH: provider failure identity is lost in exact-run state

`ModelSelectionException.streamFailureCode` can preserve typed provider public-safe codes (`ModelSelectionException.java:71-83`), but the generic streaming catch records the terminal as plain `error` before computing that code (`ChatApiController.java:4606-4611`). The browser may receive `provider_unauthorized` or `rate_limited` in the SSE error payload, yet `RunOutcomeView.terminalReason` remains `error` (`ChatRunRegistry.java:1362-1373`) and `/state` exposes that value (`ChatApiController.java:2601-2620`).

**Impact:** exact-run recovery, audits, and post-mortems cannot distinguish provider auth/quota failure from generic application failure without consuming the SSE stream.

**Recommended invariant:** compute the terminal failure code once, record exactly that code in the registry, and emit the same code to SSE.

### F3 — HIGH: local deadline expiry is not a stable category

`ChatRunExecutionContext.throwIfCancelled` throws `CancellationException("focus_deadline_exhausted")` for deadline expiry (`ChatRunExecutionContext.java:797-807`), while `capRequestWait` may instead throw `TIMEOUT_SOFT`/`request_budget_exhausted` (`ChatRunExecutionContext.java:816-824`). The controller treats `CancellationException` as cancellation only when the exact registry run is already cancelled (`ChatApiController.java:5811-5815`); deadline expiry is not registry cancellation. It therefore falls into the generic error path and usually becomes `stream_failed` because `streamFailureCode` handles only typed/known exceptions (`ModelSelectionException.java:71-83`).

The browser whitelist and classifier already contain `request_deadline_exhausted` / `public_request_deadline_exhausted` (`chat.js:373-375`) and map them to timeout (`chat.js:505-507`), but this streaming terminal path does not reliably emit those codes.

**Impact:** local deadline expiry can be misreported as generic stream failure; it is not distinguishable from provider timeout or task failure.

### F4 — MEDIUM: provider and admission rate limiting share UI failureKind

Provider `rate_limited` and admission `chat_rate_limited` both map to failureKind `rate_limited` (`chat.js:494-495`), and bare HTTP 429 also maps to `rate_limited` (`chat.js:514`). Local admission emits `chat_rate_limited` (`ChatGenerationAdmissionFilter.java:467-470`), while provider 429 becomes `rate_limited` through `LlmGatewayFailureClassifier.java:302-314` and `ModelSelectionException.java:122-124`.

`serverCode` still disambiguates the two paths, so this is not a total loss, but the primary `failureKind` taxonomy conflates them.

### F5 — MEDIUM: validation failure is not first-class

The controller emits `reasonCode=chat_body_invalid` for unreadable JSON (`ChatApiController.java:195-203`), but the browser whitelist omits that code (`chat.js:365-386`). It therefore falls through to generic `stream_failed` (`chat.js:556-557`). `bad_request` is recognized but mapped only to `admission_unknown` (`chat.js:491-493`). The execution schema has validation lifecycle states but no `TASK_FAILED` event type (`ChatStreamEvent.java:366-371`).

### F6 — MEDIUM: commit/lease rejection is labelled as cancellation

If `tryBeginTranscriptCommit` fails, the controller sets `cancelledBeforePersist` and emits the cancelled stream path (`ChatApiController.java:4319-4338`). The same happens when `runTerminalSideEffect` rejects persistence (`ChatApiController.java:4424-4434`). Those rejections can represent lease invalidation, deletion fencing, duplicate commit claim, or a non-in-flight state (`ChatRunRegistry.java:1270-1286`, `1381-1417`), not necessarily user cancellation.

### F7 — MEDIUM: `FailureTagNormalizer` is not a five-way classifier

`FailureTagNormalizer` mostly emits retrieval/orchestration/answer-mode tags (`FailureTagNormalizer.java:28-98`). Its only provider-ish terminal rule is `PROVIDER_MODEL_REQUIRED` for a literal `model is required` message (`FailureTagNormalizer.java:82-86`). It has no provider-status, ACK/deadline, transport-drop, user-cancel, or validation categories. Both controller call sites pass `errorOrNull=null` (`ChatApiController.java:4208-4215`, `6702-6709`), so even that Throwable rule cannot fire there.

### F8 — LOW: ACK wait expiry is nonterminal but not exact-run state

Ready-ACK expiry is intentionally soft: `TraceStore.put("chat.sse.ackWaitExpired", true)` plus a log with `action=preserve_run` (`ChatApiController.java:3609-3618`). `RunOutcomeView` has no corresponding field (`ChatRunRegistry.java:94-139`). This is not a terminal failure, but exact-run diagnostics cannot observe it without logs.

## Recommended canonical contract

Introduce one explicit terminal cause, propagated unchanged through registry outcome, SSE error/final metadata, and browser classification:

1. `provider_auth_or_rate_limit` — exact serverCode remains `provider_unauthorized`, `rate_limited`, or `quota_exceeded`.
2. `local_ack_or_deadline_expired` — nonterminal ACK substates remain observability; terminal deadline uses `request_deadline_exhausted` or `backend_timeout`.
3. `transport_disconnected` — socket loss/EOF/client abort, with recovery uncertainty preserved.
4. `user_cancelled` — authorized exact `/cancel` only; deletion remains `session_deleted`.
5. `task_or_validation_failed` — validation/admission/task/application failure with exact public-safe serverCode.

That contract should be data-driven, not inferred by parsing raw exception text. User cancellation must be proven by the exact cancel command; transport drop must remain recoverable uncertainty until state/attach resolution.
