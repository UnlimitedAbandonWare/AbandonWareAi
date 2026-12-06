# D04 session reload, replay and isolation audit

The server has run-scoped SSE IDs and exact-token local replay. The browser's reload and transport-loss paths request full retained replay, and the optional peer path discards a supplied cursor. Mid-run reload leaves the execution ledger from `/state` unused. Cross-session token binding is explicit. The attach path has two conditional owner-policy gaps involving an absent session record and shared guest fallback identities.

- Fallback task `fc-c519bca07b58ea87-d04-session-recovery-isolation-audit` replaced Devin run `20261206-080140-devin-04-session-reload-recovery-8b7a42` under the supplied `rate_limit_no_replay` handoff.
- Workspace HEAD matched the supplied base `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`. All anchors refer to the files read from the current working tree. The [JSON matrix](../../../../var/codex-chat-poc/d04-session-recovery-isolation-audit/recovery_gaps.json) records the exact anchor text and source SHA-256 values.
- Evidence covers live source and offline fixtures. Spring, authenticated browser and cluster behavior remain unobserved.

## SSE attach and deduplication

### SSE-01 · Local cursor filtering

The attach controller parses Last-Event-ID and afterSeq, rejects invalid or conflicting values, then calls the exact registry attach before generation admission. Local attach filters for IDs above the cursor and preserves any session frame still in the buffer. Keepalive comments and pre-admission error/final frames are unsequenced. [ChatApiController.java:3037](../../../../main/java/com/example/lms/api/ChatApiController.java#L3037) · [ChatApiController.java:5066](../../../../main/java/com/example/lms/api/ChatApiController.java#L5066) · [ChatRunRegistry.java:815](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L815) · [ChatRunRegistry.java:828](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L828) · [ChatRunRegistry.java:1018](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1018)

Verify exact same-run suffix behavior, the retained session-frame exception and no second generation.

### SSE-02 · Browser cursor and replay deduplication

The fetch path supports a caller-supplied afterSeq and the parser copies IDs into the active bubble dataset. Neither reload nor transport-loss attach supplies afterSeq. The parser renders active-target frames without comparing IDs. Ledger-specific deduplication by task hash and sequence covers typed execution events only. Transport-loss recovery clears the partial DOM before whole retained replay. [chat.js:2266](../../../../main/resources/static/js/chat.js#L2266) · [chat.js:2423](../../../../main/resources/static/js/chat.js#L2423) · [chat.js:9294](../../../../main/resources/static/js/chat.js#L9294) · [chat.js:9424](../../../../main/resources/static/js/chat.js#L9424) · [chat.js:9427](../../../../main/resources/static/js/chat.js#L9427) · [chat-progress-view.js:120](../../../../main/resources/static/js/chat-progress-view.js#L120)

Tie any future incremental cursor to the exact run and a retained render checkpoint. Verify identical visible answer text and one execution row per event across repeated delivery.

### SSE-03 · Bounded replay and cursor-window semantics

The exact sink retains a configurable number of frames (default 512). Local attach applies a numeric filter without checking cursor coverage or returning a gap outcome. firstAvailableSeq is derived from the numerical high-water mark and configured capacity. Ledger-only events also advance that counter without emitting an SSE frame. The number therefore does not identify the physical head of the retained buffer. The session frame itself can age out of the buffer. [ChatRunRegistry.java:495](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L495) · [ChatRunRegistry.java:966](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L966) · [ChatRunRegistry.java:968](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L968) · [ChatRunRegistry.java:1028](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1028) · [ChatApiController.java:2620](../../../../main/java/com/example/lms/api/ChatApiController.java#L2620)

Verify an explicit recovery outcome when the client position is outside an authoritative replay window and verify that ledger-only observations cannot change that window's meaning.

### SSE-04 · Peer attach loses cursor

With clustering enabled and the run owned by another node, the registry calls cluster.attach without the cursor. The peer command carries the exact session/token pair and the authenticated peer endpoint invokes the zero-cursor overload. The remote path returns full retained replay for a request that would return a suffix locally. [ChatRunRegistry.java:808](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L808) · [ChatRunCluster.java:29](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L29) · [ChatRunCluster.java:141](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L141) · [ChatRunClusterController.java:25](../../../../main/java/com/example/lms/api/ChatRunClusterController.java#L25) · [ChatRunClusterController.java:26](../../../../main/java/com/example/lms/api/ChatRunClusterController.java#L26)

Require identical cursor semantics on local and peer paths in an isolated cluster contract before making a runtime claim.

## Reload and terminal recovery

### RELOAD-01 · Mid-run reload ignores the ledger snapshot

With a saved exact identity, the browser validates restored history, requests exact state and opens an attach bubble. The reload branch leaves executionEvents and sequence-window fields unused. The transport-loss branch preloads executionEvents. Reload reconstructs progress from retained replay, so observations outside that replay or recorded only in the ledger cannot reappear through this branch. [chat.js:2018](../../../../main/resources/static/js/chat.js#L2018) · [chat.js:2217](../../../../main/resources/static/js/chat.js#L2217) · [chat.js:2270](../../../../main/resources/static/js/chat.js#L2270) · [chat.js:2418](../../../../main/resources/static/js/chat.js#L2418) · [ChatApiController.java:2623](../../../../main/java/com/example/lms/api/ChatApiController.java#L2623)

Verify reload during an active fixture restores the exact run ledger once and that overlapping replay adds only new observations.

### RELOAD-02 · Recovery before a run identity is stored

Session storage carries session ID, run token and the understanding preference after the session event is rendered. A missing saved identity exits before the state request. Session detail has a current-run status summary without a token. Exact receipt-key recovery exists in /state and the pending-stop path, while the request receipt is held on the in-memory stream controller. Reload in that window may restore history without reconnecting the in-flight run. [chat.js:969](../../../../main/resources/static/js/chat.js#L969) · [chat.js:2207](../../../../main/resources/static/js/chat.js#L2207) · [chat.js:8287](../../../../main/resources/static/js/chat.js#L8287) · [chat.js:9192](../../../../main/resources/static/js/chat.js#L9192) · [ChatApiController.java:2473](../../../../main/java/com/example/lms/api/ChatApiController.java#L2473) · [ChatApiController.java:7914](../../../../main/java/com/example/lms/api/ChatApiController.java#L7914)

Verify owner-bound recovery between admission and capability receipt, and verify a deterministic unavailable outcome when there is no valid correlation.

### RELOAD-03 · Persisted terminal restore and retention

Exact state restores persisted answer data only for a current persisted run and uses the saved assistant message ID when an answer receipt exists. The browser restores the answer before the recovery ACK. Ready, final and recovery ACKs are separate run-level transitions, without an event watermark. Terminal eviction removes the exact replay and receipt after the configured retention boundary (default 300 seconds, with cluster finalization/deletion conditions). The history probe remains a separate persisted transcript path. [ChatApiController.java:2501](../../../../main/java/com/example/lms/api/ChatApiController.java#L2501) · [ChatApiController.java:2509](../../../../main/java/com/example/lms/api/ChatApiController.java#L2509) · [chat.js:2228](../../../../main/resources/static/js/chat.js#L2228) · [chat.js:2231](../../../../main/resources/static/js/chat.js#L2231) · [ChatRunRegistry.java:1147](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1147) · [ChatRunRegistry.java:1162](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1162) · [ChatRunRegistry.java:1181](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1181) · [ChatRunRegistry.java:1966](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1966)

Verify terminal restore and ACK once within retention, and verify history-only behavior after replay eviction.

## Owner, session and turn isolation

### ISO-01 · Distinct owners and cross-session run binding

For an existing session, attach checks the principal against the owner username or the resolved guest key. /state and /ack check session authority before exact registry lookup; missing or foreign requests take neutral response paths subject to the real-admin read policy. Local and peer routing bind the supplied token to the requested session. Browser detail validation, active-run generation checks and render-target checks independently fence stale UI work. [ChatSessionAccessGuard.java:45](../../../../main/java/com/example/lms/api/ChatSessionAccessGuard.java#L45) · [ChatApiController.java:2408](../../../../main/java/com/example/lms/api/ChatApiController.java#L2408) · [ChatApiController.java:2461](../../../../main/java/com/example/lms/api/ChatApiController.java#L2461) · [ChatRunRegistry.java:1885](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1885) · [ChatRunOwnerDirectory.java:67](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L67) · [chat.js:1014](../../../../main/resources/static/js/chat.js#L1014) · [chat.js:1396](../../../../main/resources/static/js/chat.js#L1396) · [chat.js:9018](../../../../main/resources/static/js/chat.js#L9018)

Keep the two-session and two-owner rejection cases in the isolated acceptance suite, including inert acknowledgements and stale UI callbacks.

### ISO-02 · Missing session record on attach

ChatSessionAccessGuard.authorize is shared with creation and treats an absent row as permission to continue. Exact attach reuses that result and then relies on the exact registry pair. By comparison, state and ACK require a session row and restore probe resets when the row is absent. This is a fail-closed consistency gap if an exact replay remains while ownership cannot be resolved. Normal deletion fences the run before deleting the row, and runtime reachability was not established. [ChatSessionAccessGuard.java:28](../../../../main/java/com/example/lms/api/ChatSessionAccessGuard.java#L28) · [ChatApiController.java:3025](../../../../main/java/com/example/lms/api/ChatApiController.java#L3025) · [ChatApiController.java:3042](../../../../main/java/com/example/lms/api/ChatApiController.java#L3042) · [ChatApiController.java:2408](../../../../main/java/com/example/lms/api/ChatApiController.java#L2408) · [ChatApiController.java:7820](../../../../main/java/com/example/lms/api/ChatApiController.java#L7820) · [ChatApiController.java:7829](../../../../main/java/com/example/lms/api/ChatApiController.java#L7829)

Require affirmative ownership for replay and verify the missing-row invariant with a controlled owner lookup fixture.

### ISO-03 · Guest fallback identity policy differs by endpoint

State and ACK reject shared fallback guest identities through canAccessSession. Attach and session detail compare the resolved guest key directly. The normal bootstrap filter supplies a per-browser value. Exposure requires a path that reaches the fallback resolver and a stored guest owner key matching a shared fallback. Source inspection alone does not establish those production conditions. [ChatApiController.java:4974](../../../../main/java/com/example/lms/api/ChatApiController.java#L4974) · [ChatSessionAccessGuard.java:54](../../../../main/java/com/example/lms/api/ChatSessionAccessGuard.java#L54) · [ChatApiController.java:7885](../../../../main/java/com/example/lms/api/ChatApiController.java#L7885) · [ClientOwnerKeyResolver.java:67](../../../../main/java/com/example/lms/web/ClientOwnerKeyResolver.java#L67) · [OwnerKeyBootstrapFilter.java:73](../../../../main/java/com/example/lms/web/OwnerKeyBootstrapFilter.java#L73)

Use one guest-owner predicate for all recovery endpoints and verify the deny rule for shared fallback identities with a policy unit test.

### ISO-04 · Real-admin read policy versus run control

State and session detail accept the real-admin read exception. The session detail projection gates owner trace and latest run state on traceOwner. Attach and ACK apply owner checks without a real-admin bypass. Restore probe gives missing and unauthorized non-admin callers the same reset shape. [ChatApiController.java:2461](../../../../main/java/com/example/lms/api/ChatApiController.java#L2461) · [ChatApiController.java:5038](../../../../main/java/com/example/lms/api/ChatApiController.java#L5038) · [ChatApiController.java:7887](../../../../main/java/com/example/lms/api/ChatApiController.java#L7887) · [ChatApiController.java:7901](../../../../main/java/com/example/lms/api/ChatApiController.java#L7901) · [ChatApiController.java:7874](../../../../main/java/com/example/lms/api/ChatApiController.java#L7874) · [ChatApiController.java:7889](../../../../main/java/com/example/lms/api/ChatApiController.java#L7889) · [ChatApiController.java:8009](../../../../main/java/com/example/lms/api/ChatApiController.java#L8009)

Carry the existing privileged read policy explicitly in the expected authorization matrix, including the owner-only projections and write-equivalent controls.

### ISO-05 · Superseded exact run versus current turn

The registry deliberately retains previous terminal runs by token. State labels an exact run current or superseded, but attachable depends on exact presence and persistence. The browser requires currentRun for persisted answer restoration, while nonpersisted replay paths accept attachable status without that check. A retained superseded run from the same session can be rendered in the current transcript as old output or a stopped marker. This is a same-session attribution gap. [ChatRunRegistry.java:493](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L493) · [ChatRunRegistry.java:1681](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1681) · [ChatApiController.java:2564](../../../../main/java/com/example/lms/api/ChatApiController.java#L2564) · [ChatApiController.java:2566](../../../../main/java/com/example/lms/api/ChatApiController.java#L2566) · [chat.js:2227](../../../../main/resources/static/js/chat.js#L2227) · [chat.js:2242](../../../../main/resources/static/js/chat.js#L2242) · [chat.js:2403](../../../../main/resources/static/js/chat.js#L2403)

Verify that current-turn restore refuses superseded nonpersisted runs, while any explicitly requested historical replay remains separately attributed.

## Verification against current files

| Check | Result | Evidence |
| --- | --- | --- |
| Reload function in a Node VM with stubbed I/O | PASS | Three cases. Active reload requested attach without a cursor or ledger preload. With no saved run identity, it issued no state request. A current persisted answer restored before the recovery ACK. |
| `node --test scripts/chat_ui_recovery_operator_contract_tests.cjs scripts/chat_ui_stream_reader_cleanup_tests.cjs` | PASS | 35 passed and 0 failed, including exact-recovery timeout and reader cleanup coverage. |
| `node scripts/chat_ui_stream_contract_tests.js` | FAIL | The command stopped at the stored control settings assertion before reaching the reload/attach checks. [First failure](../../../../scripts/chat_ui_stream_contract_tests.js#L3120) · [Later reload assertion](../../../../scripts/chat_ui_stream_contract_tests.js#L6154) |
| Spring HTTP/SSE, browser reload and multi-node runtime | NOT_RUN | The findings stay scoped to source and offline JavaScript evidence. |
