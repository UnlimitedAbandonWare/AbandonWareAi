# W2-D13 Interactive Direction Revision & Mid-Turn Steering UX

- Task: `devin-13-interactive-direction-r-c38b1b`
- Base: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- Mode: **audit + design only**. Product Java/JS/HTML/CSS sources were read-only; no implementation is included.
- Machine-readable companion: [findings.json](../../../../var/codex-chat-poc/wave2/w2-d13-interactive-steering-ux/findings.json)

## 1. 결론 / Executive conclusion

현재 `/chat`에는 exact-run 취소·attach·replay와 redacted execution event라는 강한 기반이 있다. 그러나 **증거 부족으로 실제 검색 계획이 확장될 때 사용자에게 보이는 계획은 갱신되지 않는다.** 최초 route는 `PLAN_UPDATED/PLANNED`로 나가지만(`ChatWorkflow.java:1733-1737`, `12035-12055`), lite/web escalation은 `rag.dynamic.*` TraceStore fact만 바꾸고 아무 execution event도 내지 않는다(`ChatWorkflow.java:9885-9902`, `9955-9959`). 유일한 mid-run 계획 보강 이벤트인 relation-graph revision도 `verdict=RELATION_GRAPH_REVISED`로 route와 revision kind를 혼합하며(`ChatWorkflow.java:3523-3527`), 브라우저는 모든 `PLAN_UPDATED` verdict를 route로 해석한다(`chat-progress-view.js:177-196`).

후속 질문은 서버 steering이 아니라 **브라우저 메모리의 숨은 single-slot deferral**이다. busy 중 입력은 한 번 저장되지만(`chat.js:8720-8734`) transcript chip, 순서, edit/cancel, payload scope preview, 서버 acknowledgement가 없다. drain은 active stream이 matching completed session을 반환한 뒤에만 발생하고(`chat.js:8739-8750`), 실패/불일치 시 composer로 복원된다. 서버 API는 cancel/ack/state/stream만 노출하고(`ChatApiController.java:2343-2367`, `2392-2395`, `2450-2453`, `2940-2951`), `ChatRequestDto`에 active-run steering 필드가 없으며(`ChatRequestDto.java:23-114`) `continuedWebQuery`는 `@JsonIgnore` server-bound 필드다(`ChatRequestDto.java:493-501`).

**English.** The safe direction is additive, not destructive. Make `PLAN_UPDATED` a machine-readable plan-revision ledger (initial route, route escalation, evidence expansion, user steering outcome) and add an exact-run follow-up control channel whose default is `QUEUE_AFTER_TURN`. `STEER_IF_SAFE` may affect only declared checkpoints before final-draft commitment; it must never silently cancel, rewrite the original user turn, or fabricate a server effect in the UI.

## 2. Evidence base

| Evidence | SHA-256 / anchor |
| --- | --- |
| `main/resources/static/js/chat.js` | `25a7426fb73fa83a39b893351b7a1e629755a5e918a3738d588734067ef7ce7b`; submission/busy/queue anchors `239-242`, `3402-3413`, `3449-3467`, `8696-8760`, `8843-8900`, `9016-9027` |
| `main/resources/static/js/chat-progress-view.js` | `5d4fb92a57884102e204089b6b2030d00ac04f08221988571e010204841c4b23`; sanitize/order/render anchors `60-143`, `177-196`, `716-809` |
| `main/java/com/example/lms/service/ChatWorkflow.java` | `9dee42d82b4c34373479c23f8a20984d8811497b63e6d4da759a2d31f4eb2c89`; plan anchors `1707-1737`, `3481-3536`, `9868-9959`, `12035-12055` |
| `main/java/com/example/lms/dto/ChatStreamEvent.java` | `a35d8c032add8836a0c788d8dadf66abf1d59fbf51e5791778eeed5bed8548e0`; envelope/redaction anchors `346-365`, `366-377`, `378-452` |
| `main/java/com/example/lms/api/ChatApiController.java` | `b86c70697e91e30c59aa65706f791f3c9a36c8123a13beec03f719b318c82bb2`; endpoint/admission anchors `2343-2367`, `2392-2453`, `2940-3085` |
| `main/java/com/example/lms/dto/ChatRequestDto.java` | `5c8d794504ce9624f93baafc1f9cec88b7e4c5357c8ac142c57f035e775b9ba4`; request schema anchors `23-114`, `493-501` |
| `main/java/com/example/lms/service/chat/ChatRunRegistry.java` | `e9939eb83b47ea48c599d454c8d07f8ce3d476a0045588a9eca5f0a326fefe7f`; exact-run/event anchors `540-580`, `849-859`, `1055-1083`, `1229-1242` |
| `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java` | `15b1346d3e0195a708b08f638f15550a1506631ac592007689b3ff0f1d4e5739`; cancellation/observation anchors `146-194`, `756-803` |
| Wave 1 reuse | D05 additive privacy contract (`workers/d05-backend-stream-signal-inventory.md:22-24`); D08 UI mounts (`workers/d08-frontend-progress-trace-ui-audit.md:18-22`); exact-run proof (`FINAL_CAMPAIGN_REPORT.md:47-55`) |

## 3. Submission, busy and follow-up audit

1. `sendMessage` refuses submission while history mutation, settings/catalog loading, access failure, unconfirmed fence, attachment upload, restored-run resume or unresolved stop is active (`chat.js:8696-8719`).
2. `sendMessageUnlocked` appends user/assistant rows, clears the composer, sets `followUpComposerOpen` only for non-image commands with no attachments, and otherwise disables input (`chat.js:8843-8887`).
3. `setComposerBusy(true, acceptsFollowUp)` keeps the send control visible as “후속 질문 대기열에 추가” only when follow-up is accepted; Stop remains the destructive cancel control (`chat.js:3449-3467`). Existing tests assert this affordance (`scripts/chat_ui_stream_contract_tests.js:6831-6849`).
4. If a run is in flight, the composer is open and `queuedFollowUp == null`, one object `{text,payload,queuedSessionId}` is stored. The input is cleared/disabled and only status-rail text “이전 응답 확인 후 전송” acknowledges it (`chat.js:8720-8734`).
5. The queue drains only after `streamChat` returns and completed/current/original sessions all agree; otherwise text is restored when the composer is empty (`chat.js:8739-8750`). Cleanup closes the follow-up composer and restores or clears the draft (`chat.js:9016-9027`).
6. A second direct stream for an active same-session run is rejected before dispatch (`ChatApiController.java:3068-3085`). `run_active_before_dispatch` retry is a same-payload admission race workaround, not steering (`chat.js:9139-9177`).

## 4. Plan-revision signal audit

1. Dynamic route is selected once after intent classification; TraceStore receives route/reason and `emitPlannedRouteSignal` emits initial `PLAN_UPDATED` (`ChatWorkflow.java:1707-1737`).
2. The initial event uses lifecycle `PLANNED`, actor `chat:planner` and `verdict=plannedRoute`; `DIRECT_ANSWER` narration is intentionally null while other routes use fixed Korean templates (`ChatWorkflow.java:12035-12055`).
3. Relation expansion is evidence-triggered: when `graphAdded > 0`, the branch emits `EVIDENCE_FOUND` and `PLAN_UPDATED/RUNNING` with count-based narration (`ChatWorkflow.java:3519-3527`). No revision is emitted when no graph evidence is added.
4. In contrast, evidence-gap escalation changes the effective route silently. Lite evidence can escalate to `WEB_SEARCH_RAG` and then `HYBRID_AGENTIC_RAG`; `recordDynamicEscalation` writes only `rag.dynamic.escalated`, `escalationReason` and `route` (`ChatWorkflow.java:9885-9902`, `9955-9959`).
5. Browser sanitization/order/dedupe is strong (`chat-progress-view.js:87-113`, `120-196`), but `recomputeOrderedLedgerState` uses any `PLAN_UPDATED` verdict as `ledger.route` and stores non-direct narration as `latestPlanRevision` (`chat-progress-view.js:177-196`). Thus `RELATION_GRAPH_REVISED` can overwrite the semantic route.
6. `ExecutionEventSignal` contains type/lifecycle/actor/hashes/seq/count/duration/verdict/path/kind/narration only (`ChatStreamEvent.java:351-365`). It has no revision id, from/to route, trigger, evidence reference, checkpoint or supersession field.

## 5. Findings / 발견

### W2D13-F1 — HIGH: dynamic route escalation is invisible

`escalateLiteEvidence` is called inside the evidence pipeline (`ChatWorkflow.java:3436-3439`) and can commit route escalation (`ChatWorkflow.java:9885-9902`), yet `recordDynamicEscalation` is trace-only (`ChatWorkflow.java:9955-9959`). The initial user-visible plan can therefore become stale. **Required:** emit a sanitized ordered `PLAN_UPDATED` revision exactly when escalation is admitted, never when blocked or never entered.

### W2D13-F2 — HIGH: route and revision kind are conflated

`RELATION_GRAPH_REVISED` is a revision kind, not a `DynamicRagRoute`, but it is placed in `verdict` (`ChatWorkflow.java:3523-3527`) and then interpreted as route (`chat-progress-view.js:183-196`). **Required:** separate `revisionKind` from `toRoute`; keep `verdict` only as a backward-compatible display token.

### W2D13-F3 — MEDIUM: the wire schema cannot express evidence-driven direction changes

The Java record has no machine-readable trigger/causal evidence/revision identity (`ChatStreamEvent.java:351-365`), although the browser sanitizer already tolerates safe `stage`/`reasonCode` fields (`chat-progress-view.js:95-111`). **Required:** additive NON_NULL metadata plus matching receipt/UI allowlists; no raw user text, query, URL or private reasoning.

### W2D13-F4 — HIGH: the current queue is hidden and single-slot

State is module-local (`sendMessageInFlight`, `followUpComposerOpen`, `queuedFollowUp`) (`chat.js:239-242`). Once queued, input is disabled and no dedicated chip/edit/cancel/order/preview affordance exists (`chat.js:8720-8734`). Additional or mistimed submissions are silent no-ops. **Required:** visible bounded queue entries with stable client IDs and explicit outcomes.

### W2D13-F5 — HIGH: no server-side mid-run steering channel exists

The public endpoints are cancellation/ack/state/stream (`ChatApiController.java:2343-2367`, `2392-2395`, `2450-2453`, `2940-2951`); the DTO has no steering input (`ChatRequestDto.java:23-114`). Existing exact-run cancellation is terminal and must remain distinct (`chat.js:8330-8410`; `ChatRunRegistry.java:1229-1242`). **Required:** exact-token mailbox endpoint with typed adoption/rejection receipts; never implicit cancel/restart.

### W2D13-F6 — MEDIUM: race windows and regression coverage are insufficient

`followUpComposerOpen` closes at start/finally and reopens only later in stream setup (`chat.js:8820-8830`, `8883-8887`, `9016-9027`). Existing tests cover busy labels and preflight preservation (`scripts/chat_ui_stream_contract_tests.js:6831-6849`; `scripts/chat_send_preflight_contract_tests.cjs:217-249`), but not occupied-slot, drain, edit/cancel, session mismatch or steering rejection. **Required:** deterministic queue acceptance and focused tests before implementation.

## 6. Design A — evidence-driven `PLAN_UPDATED` revision ledger

Additive payload on `PLAN_UPDATED` (no thirteenth event type):

```json
{
  "revision": 2,
  "revisionKind": "ROUTE_ESCALATION",
  "fromRoute": "LITE_RAG",
  "toRoute": "WEB_SEARCH_RAG",
  "trigger": "lite_evidence_insufficient",
  "evidenceDeltaCount": 0,
  "supersedesRevision": 1,
  "checkpoint": "lite_evidence_gap"
}
```

Rules / 규칙:

- Initial route: `revision=1`, `revisionKind=INITIAL_ROUTE`; keep direct answers quiet but preserve machine metadata (`ChatWorkflow.java:12035-12055`).
- Lite gap: after budget/cancellation/privacy admission and before widened retrieval, emit one revision to `WEB_SEARCH_RAG`; if the deeper gap is admitted, emit a separate revision to `HYBRID_AGENTIC_RAG` (`ChatWorkflow.java:9885-9902`).
- Relation merge: keep `toRoute` unchanged and emit `EVIDENCE_EXPANSION` with `evidenceDeltaCount=graphAdded`; do not use `RELATION_GRAPH_REVISED` as a route (`ChatWorkflow.java:3519-3527`).
- User steering: emit `USER_STEERING_APPLIED` only when a checkpoint actually incorporates the instruction; otherwise use `USER_FOLLOWUP_QUEUED` or no public event for rejection.
- Narration remains Korean, sanitized, short and count/reason based. It must never include raw follow-up text, raw search queries, URLs, absolute paths or secrets (`ChatStreamEvent.java:378-452`).
- Browser ordering uses transport `seq` first, then logical `revision`; replay cannot erase a newer logical revision. Completed cards show initial plan plus ordered revisions, not only the latest narration (`chat-progress-view.js:177-196`, `769-809`).

## 7. Design B — non-destructive queueing and exact-run steering

### 7.1 Modes

| Mode | Default | Semantics |
| --- | --- | --- |
| `QUEUE_AFTER_TURN` | yes | Never interrupt or rewrite active generation. Entry is visible/editable/cancellable until terminal boundary, then auto-dispatches once or is restored with an explicit reason. |
| `STEER_IF_SAFE` | no | Exact run may incorporate the instruction only at declared checkpoints before final-draft commitment. If no checkpoint remains, degrade to queue. Never implicitly cancel. |

### 7.2 Client design

- Replace the hidden singleton with a bounded array, recommended maximum 3, keyed by `clientSubmissionId` (`chat.js:239-242`, `8720-8734`).
- Render a queue chip/list near the pending assistant progress mount identified by D08 (`workers/d08-frontend-progress-trace-ui-audit.md:18-22`): order, bounded text preview, model/RAG/execution-mode snapshot, state, edit and cancel actions. Use `textContent` only.
- Keep composer enabled after enqueue where safe; preserve user text on rejection, occupied queue, stop, transport loss and session mismatch (`chat.js:8739-8750`, `9023-9027`).
- One idempotency key per queue entry across auto-drain/manual retry. No retry after 401/403/429.

### 7.3 Server design

- Add `POST /api/chat/follow-up` (or `/steer`) requiring `sessionId`, exact `runToken`, `clientSubmissionId`, mode, bounded text and payload hash.
- Authorize exactly like cancel/state. Store volatile control state in a run-scoped mailbox owned by `ChatRunRegistry`/`ChatRunExecutionContext`; stale token or terminal run fails closed (`ChatRunRegistry.java:540-580`, `1229-1242`; `ChatRunExecutionContext.java:146-194`).
- Persist no chat-history message until the entry is applied or after-turn dispatch is admitted. If a crash occurs before commitment, the client retains/restores the entry instead of fabricating server state.
- `ChatWorkflow` polls only at declared checkpoints: pre-retrieval plan finalization, evidence-gap expansion and pre-final assembly. After final draft/token publication starts, degrade to `QUEUE_AFTER_TURN`.
- Applied steering supplements the original user direction; it never rewrites the original turn. Public events contain hashes/counts/outcomes only.

### 7.4 Typed outcomes

`STEERING_PENDING`, `APPLIED`, `QUEUE_AFTER_TURN`, or `REJECTED` with reason `terminal_run`, `stale_run_token`, `queue_full`, `attachments_unsupported`, `image_job_unsupported`, `unsafe_checkpoint_passed`, `auth_forbidden`, or `rate_limited`. Stop remains explicit destructive cancellation and is never a hidden side effect (`chat.js:8110-8128`, `8330-8410`).

## 8. Implementation slices and verification contract

1. S1: additive `ExecutionEventSignal` metadata + `AnswerExecutionTrace` allowlist + serialization/redaction tests.
2. S2: `ChatWorkflow` initial/escalation/relation producers; prove blocked escalation emits zero revision events.
3. S3: browser renderer for initial plan + ordered revisions; test out-of-order replay, direct quieting and dedupe.
4. S4: visible client queue model; test enqueue/edit/cancel/drain/restore/session mismatch/stop.
5. S5: exact-run mailbox endpoint; test authorization, stale token, idempotency, checkpoint adoption/rejection and terminal fencing.
6. S6: isolated-port end-to-end proof before any 18180 promotion. No product implementation was performed in this audit.

## 9. Non-goals and risks

- Do not weaken exact-run cancellation, admission, resume or secret/redaction fences proven in Wave 1 (`FINAL_CAMPAIGN_REPORT.md:47-55`).
- Do not put raw user steering text in SSE, receipts, logs or browser public labels.
- Do not auto-cancel or restart a run to simulate steering.
- Treat logical event retention as a separate W2-D07 concern; new revisions are important milestones and should use the priority compactor rather than type-agnostic eviction.
