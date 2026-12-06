# W2-D05 — `/api/chat/state` Terminal & Failure Cause Taxonomy

Date: 2026-12-06 · Base: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7` · Mode: read-only product audit; writes are limited to this report and `var/codex-chat-poc/wave2/w2-d05-state-failure-taxonomy/findings.json`.

Machine-readable matrix: `var/codex-chat-poc/wave2/w2-d05-state-failure-taxonomy/findings.json`.

## Executive verdict / 요약 판정

EN: The current `/state` response has precise run-lifecycle and delivery facts, but no orthogonal failure taxonomy. `terminalReason` is doing three incompatible jobs: delivery state (`delivered`, `delivery_pending`), control outcome (`cancelled`, `session_deleted`), and sometimes a failure code (`provider_unauthorized`, `request_deadline_exhausted`). Add immutable `terminalCause` plus coarse `failureCategory`; keep the legacy field for compatibility.

KR: 현재 `/state`는 실행 수명주기와 전달 상태는 정밀하지만 독립적인 실패 분류가 없다. `terminalReason` 하나가 전달 상태, 제어 결과, 실패 코드라는 세 가지 역할을 동시에 하고 있다. 불변의 `terminalCause`와 거시 분류 `failureCategory`를 추가하고 기존 필드는 호환용으로만 유지해야 한다.

## Current evidence / 현재 근거

1. `/state` resolves an authorized exact run and emits lifecycle fields at `main/java/com/example/lms/api/ChatApiController.java:2450-2569`; `putRunOutcome` emits no `failureCategory`, `terminalCause`, `answerHeld`, or `presentationReason` at `ChatApiController.java:2601-2624`.
2. `RunOutcomeView` is a redacted projection with generation, commit, persistence, delivery, terminal reason, sequence, and execution-event fields, but no failure taxonomy (`main/java/com/example/lms/service/chat/ChatRunRegistry.java:94-139`). The mutable backing state starts as `generationOutcome=pending`, `terminalReason=pending` (`ChatRunRegistry.java:208-223`).
3. Registry terminal meaning is overwritten by several writers: delivery ACK writes `delivered`/`recovered` (`ChatRunRegistry.java:1172-1207`), final emit writes delivery-pending/failure labels (`ChatRunRegistry.java:1353-1377`), arbitrary terminal recording writes any reason (`ChatRunRegistry.java:1380-1391`), and cancellation finalization writes `cancelled`/`session_deleted` (`ChatRunRegistry.java:1810-1861`).
4. Streaming catch taxonomy is now better than the Wave 1 baseline: response-terminal reasons are recorded exactly (`ChatApiController.java:4636-4658`), and the generic path computes `request_deadline_exhausted` or `ModelSelectionException.streamFailureCode` before recording the run (`ChatApiController.java:4660-4666`). Direct transport exceptions also record `transport_disconnected` (`ChatApiController.java:4627-4634`).
5. Provider classification is typed-first: structured quota codes are detected at `main/java/com/example/lms/llm/gateway/LlmGatewayFailureClassifier.java:149-170`; HTTP 401/403 → `AUTH_MISSING`, 429 → `RATE_LIMIT_COOLDOWN` at `LlmGatewayFailureClassifier.java:302-314`; `ModelSelectionException` maps these to `provider_unauthorized`, `rate_limited`, or `quota_exceeded` at `main/java/com/example/lms/llm/ModelSelectionException.java:98-124`.
6. `ModelSelectionException` already has a canonical four-way model-failure grouping (`AUTH_ERROR`, `PROVIDER_RATE_LIMIT`, `MODEL_UNSUPPORTED`, `LOCAL_EXECUTION_ERROR`) at `ModelSelectionException.java:39-55`. `/state` needs a superset because transport, cancellation, deadline, late writes, validation, and evidence holds are not model-selection failures.

## Canonical contract / 표준 계약

EN: Add two fields to `RunOutcomeView` and mirror them in `putRunOutcome`:

- `terminalCause`: exact immutable snake_case cause. `pending` while active, `not_observed` for neutral/missing exact state.
- `failureCategory`: coarse uppercase enum. `NONE` means no failure category applies yet or the outcome is an ordinary success.

KR: `RunOutcomeView`와 `putRunOutcome`에 두 필드를 추가한다.

- `terminalCause`: 첫 종료 원인을 정확히 담는 불변 snake_case 값. 활성 실행은 `pending`, 중립/누락 상태는 `not_observed`.
- `failureCategory`: 거시 uppercase 분류. 아직 실패가 없거나 정상 성공이면 `NONE`.

Recommended categories: `NONE`, `AUTH_ERROR`, `PROVIDER_RATE_LIMIT`, `PROVIDER_ERROR`, `MODEL_UNSUPPORTED`, `LOCAL_EXECUTION_ERROR`, `LOCAL_TIMEOUT`, `TRANSPORT_DISCONNECT`, `USER_CANCEL`, `LATE_RESULT`, `VALIDATION_ERROR`, `EVIDENCE_HOLD`, `APPLICATION_ERROR`.

`terminalReason` remains wire-compatible legacy data. New clients must read `terminalCause` for cause and `finalDelivery*` for delivery. Generation, persistence, and delivery remain independent facts: an evidence-hold notice can be generated and persisted while still being classified as `EVIDENCE_HOLD`.

## Scenario matrix / 시나리오 행렬

| Scenario | Exact `terminalCause` | `failureCategory` | Key evidence and rule |
|---|---|---|---|
| Provider 401 | typed `chatgpt_oauth_http_401`/`responses_http_401` when available, else `provider_unauthorized` | `AUTH_ERROR` | 401→`AUTH_MISSING` (`LlmGatewayFailureClassifier.java:302-308`); generic mapping (`ModelSelectionException.java:101-104`); response-terminal exact recording (`ChatApiController.java:4636-4658`). No same-run retry. |
| Provider 403 | typed `chatgpt_oauth_http_403`/`responses_http_403` when available, else `provider_unauthorized` | `AUTH_ERROR` | Generic classification intentionally combines 401/403; preserve exact typed route reason when it already exists rather than parsing bodies. |
| Provider 429 | `rate_limited`, exact structured `quota_exceeded`, or typed `*_http_429` | `PROVIDER_RATE_LIMIT` | 429→cooldown (`LlmGatewayFailureClassifier.java:312-314`); exact quota body detection (`LlmGatewayFailureClassifier.java:149-170`); public mapping (`ModelSelectionException.java:98-124`). |
| Local wait expiry | `request_deadline_exhausted` or exact `chatgpt_oauth_deadline_exhausted` | `LOCAL_TIMEOUT` | deadline sources (`ChatRunExecutionContext.java:797-824`), stream detector (`ChatApiController.java:5965-5987`), current normalization (`ChatApiController.java:4660-4666`). Ready-ACK expiry is observability only, not terminal. |
| Transport disconnect | `transport_disconnected` when it is the terminal generation cause | `TRANSPORT_DISCONNECT` | direct detector/branch (`ChatApiController.java:5943-5963`, `4627-4634`). Post-final detach is not a generation failure: keep `terminalCause=completed` and use `finalDeliveryFailureReason=client_detached` (`ChatRunRegistry.java:1353-1377`). |
| User cancel | `user_cancelled` | `USER_CANCEL` | only the authorized exact `/cancel` path proves user intent (`ChatApiController.java:2343-2366`, `ChatCancellationCommandHandler.java:27-59`). Worker `CancellationException` alone is not proof because `isCancellationRequested` also becomes true for missing/non-in-flight runs (`ChatRunRegistry.java:1437-1440`). |
| Late post-deadline | `late_post_deadline` if it is the first terminal boundary; otherwise keep the earlier deadline/cancel/transport cause | `LATE_RESULT` | `recordTerminalWithoutFinal` currently overwrites (`ChatRunRegistry.java:1380-1391`); commit rejection is mislabeled as cancellation (`ChatApiController.java:4345-4363`, `4462-4472`). First terminal cause must win. |
| Validation / evidence hold | validation: `chat_body_invalid`, `bad_request`, `model_request_invalid`; evidence hold: exact release reason such as `verification_outcome_unknown` or `existing_release_guard_hold` | `VALIDATION_ERROR` or `EVIDENCE_HOLD` | validation handlers (`ChatApiController.java:152-203`); evidence-required HOLD (`ChatWorkflow.java:4696-4703`); hold recording (`ChatWorkflow.java:12602-12611`); hard evidence guard (`RagControlRuntimeAdapter.java:243-254`); evidence withdrawal (`ChatApiController.java:7108-7121`). |

## Main defects / 주요 결함

### F1 HIGH — No orthogonal taxonomy in `/state`
`putRunOutcome` exposes neither `failureCategory` nor `terminalCause` (`ChatApiController.java:2601-2624`). Consumers must infer meaning from overloaded state.

### F2 HIGH — `terminalReason` is mutable and semantically overloaded
Delivery ACK, final emit, arbitrary terminal recording, and cancellation all write the same field (`ChatRunRegistry.java:1172-1207`, `1338-1391`, `1810-1861`). A later ACK can erase the semantic needed for postmortem analysis.

### F3 HIGH — Detached-guard expiry still becomes user cancellation
The detached guard calls the same `cancelRun` machinery as explicit cancellation (`ChatRunRegistry.java:889-914`), and `finishCancellation` overwrites the final label (`ChatRunRegistry.java:1810-1861`). Direct exception transport detection is fixed, but guard expiry is not.

### F4 MEDIUM — Commit/lease rejection is narrated as cancellation
`tryBeginTranscriptCommit` or `runTerminalSideEffect` rejection enters the cancelled presentation (`ChatApiController.java:4345-4363`, `4462-4472`) even though registry gates can represent lease loss, deletion fencing, duplicate claims, replacement, or late post-deadline writes (`ChatRunRegistry.java:1399-1427`).

### F5 MEDIUM — Some exact SSE codes still degrade in registry state
Selection replay and session quota paths record generic `error` while emitting exact SSE codes (`ChatApiController.java:4594-4616`). The synchronous catch collapses nonterminal runtime failures to `error` (`ChatApiController.java:7022-7056`).

### F6 MEDIUM — Evidence/validation hold is invisible after the transient response
The workflow can produce and persist a policy hold (`ChatWorkflow.java:4696-4703`, `12602-12611`), but `/state` cannot distinguish that outcome from an ordinary completed answer. `answerHeld` exists only in sync DTO metadata (`ChatApiController.java:6981-6984`) and streaming has no equivalent explicit field.

### F7 LOW — Generic 401/403 exact identity is collapsed
Both statuses intentionally become `provider_unauthorized` in the generic model-selection path (`LlmGatewayFailureClassifier.java:302-308`, `ModelSelectionException.java:101-104`). Preserve exact typed `*_http_401/403` reason codes where they already exist; do not parse raw upstream bodies.

## Implementation invariants / 구현 불변식

1. **First cause wins.** Once final, `terminalCause` is immutable; late completions or delivery ACKs only update counters/delivery facts.
2. **Cause ≠ delivery ≠ persistence.** `terminalCause`, `finalDeliveryFailureReason`, and `persisted` answer different questions and must never overwrite one another.
3. **Explicit proof for user cancel.** Only authorized exact `/cancel` writes `USER_CANCEL`. Deadline, detach, replacement, lease rejection, and deletion need their own causes.
4. **Typed data only.** Use `LlmResponseTerminalException.reasonCode`, `LlmGatewayException.reasonCode`, `ModelSelectionException.code`, or controller-owned lifecycle facts. Never parse raw provider text in `/state`.
5. **Evidence hold is an outcome, not a socket failure.** It may have `generationOutcome=success` and `persisted=true` while `failureCategory=EVIDENCE_HOLD`; public evidence remains withdrawn.
6. **Neutral state stays neutral.** Missing, foreign, replaced, or unauthorized exact runs return `terminalCause=not_observed` without leaking whether a run exists.

## Focused acceptance plan / 검증 계획

1. Active run: `terminalCause=pending`, `failureCategory=NONE`.
2. Typed 401/403 fixtures: category `AUTH_ERROR`; exact typed route cause preserved when present.
3. Bare 429 versus structured quota: both `PROVIDER_RATE_LIMIT`, causes `rate_limited` and `quota_exceeded`.
4. `focus_deadline_exhausted`/`request_budget_exhausted`: `LOCAL_TIMEOUT`, never `USER_CANCEL`.
5. Detached-guard expiry versus explicit `/cancel`: `transport_disconnected` versus `user_cancelled`.
6. Post-final detach: `terminalCause=completed`, `finalDeliveryFailureReason=client_detached`, persisted recovery remains possible.
7. Deadline first, late worker completion second: original deadline cause survives and no late answer is promoted without durable commit proof.
8. Required-evidence HOLD: exact release/presentation cause plus `EVIDENCE_HOLD`, with evidence withdrawn and generation/persistence facts reported independently.

## Reuse note / 재사용 메모

This wave-2 design supersedes the Wave 1 five-way recommendation in `docs/ops/codex-chat-engine-20261206/workers/d03-failure-cancel-timeout-taxonomy.md:78-88` by splitting exact cause from category and by adding late-result and evidence-hold semantics. It also incorporates the Wave 1 recovery constraint that transport loss is uncertain and recoverable, not proof of user cancellation (`workers/d03-failure-cancel-timeout-taxonomy.md:30-38`, `workers/d04-session-recovery-isolation-audit.md:49-53`).
