# DEMO1-NO-RESEND-AFTER-DISPATCH-20261103

2026-11-03 user-ratified rule (USER APPROVED 2026-11-03 08:14 KST, devin-v3apply-0825-261103n).
First introduced 2026-10-04 (commit 770b5072); re-dated 2026-11-03 as a user-ratified decision.

## Rule

After a request has been dispatched to a provider and the outcome is uncertain
(delivered 5xx/503, ambiguous timeout, stream started, partial output), the chain
MUST NOT resend the request to the next cloud/provider. Uncertain execution is
non-replayable.

## Rationale

- Double billing: a dispatched request may have been processed; resending bills it twice.
- Unknown processing: an uncertain failure cannot prove the model did not run, so replay
  can duplicate side effects, tokens and tool calls.

## Allowed continuation (provably-not-sent failures only)

A next-hop continuation is allowed only when non-execution is proven:

- Connect-level failure: `HEALTH_DOWN` with no HTTP response (`httpStatus < 0`).
- Gate refusal: `AUTH_MISSING` with HTTP 401 or 403.
- Confirmed rate refusal: `RATE_LIMIT_COOLDOWN` with HTTP 429.

Delivered 5xx, timeouts after dispatch, streaming/partial output and any
`provider_execution_uncertain` reason stay terminal.

## Pinned tests

- `src/test/java/ai/abandonware/nova/orch/aop/LlmRouterRuntimeDeviceFailoverTest.java:145-166`
  (`firstCloudUncertainFailureDoesNotReplayOntoNextCloud`): first cloud 503 -> throw,
  `hasNonReplayableReason`, `cloudB.calls()==0`.
- `src/test/java/com/example/lms/llm/DirectLocalFactoryFailoverTest.java` (`verify`):
  local GPU loss -> first cloud 503 -> non-replayable throw, `last.calls==0`,
  `payloads.size()==2`.
- `src/test/java/com/example/lms/llm/DirectLocalFactoryFailoverTest.java`
  (`verifyDefiniteHop`): first cloud 401 (provably not sent) -> hop allowed,
  `last.calls==1`.

## Implementation anchors

- `main/java/com/example/lms/llm/gateway/FallbackAwareChatModel.java`
  `sameRequestFallbackAllowed` (non-apiFirst strict set) +
  `localOriginDefiniteContinuation` (definite non-execution hop set).
- Architecture statement: `docs/architecture/adaptive-model-benefit-routing.md`
  ("Terminal and transition contract").
