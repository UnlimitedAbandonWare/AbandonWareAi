실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# W2-D04 — Cluster Cross-Node Cancel, Restart & Late-Result Fence

- Date: 2026-12-06 KST
- Base: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7` (brief-supplied; not re-verified)
- Mode: static read-only audit. No product Java/JS/HTML/CSS file was edited, no external/provider call was made, and no multi-node runtime was started.
- Machine-readable findings: [findings.json](../../../../var/codex-chat-poc/wave2/w2-d04-cluster-cancel-late-fence/findings.json)
- Wave 1 reuse: D03 failure taxonomy and D04 recovery audit were used as context; their completed peer-cursor and transport-drop findings are not duplicated here.

## Executive verdict / 요약 판정

**English.** The exact-owner relay, HMAC peer boundary, ordinary cancel/commit race, cancellation terminal-event claim, and restart boot-fencing design are coherent in static source. The central safety shape is: **RUNNING cancel wins, COMMITTING commit wins, terminal runs are not recancellable, and a hard restart must not mint evidence**. However, the late-result fence is not complete for the primary live sink: when ownership/lease validation rejects exact-run stamping, the final path can fall back to an unstamped direct final frame. Nonterminal live frames are also outside one atomic emission gate. Separately, hard-restart safety is intentionally fail-closed but has no in-code recovery path, so a session can remain permanently unavailable without operator intervention.

**한국어.** exact-owner 릴레이, HMAC 피어 경계, 일반 Stop↔커밋 경쟁, 취소 종료 이벤트 단일화, 재기동 boot fence의 정적 구조는 일관됩니다. 핵심 불변식은 **RUNNING이면 취소가 이기고, COMMITTING이면 커밋이 이기며, terminal run은 재취소되지 않고, 하드 재기동은 예전 실행의 증거를 새로 만들 수 없다**입니다. 그러나 기본 라이브 sink의 late-result fence는 완전하지 않습니다. exact-run 스탬핑이 lease 불일치로 거부될 때 최종 프레임이 unstamped raw fallback으로 직접 방출될 수 있고, 비종료 라이브 프레임도 하나의 원자적 gate에 통합되어 있지 않습니다. 또한 하드 재기동의 fail-closed tombstone은 안전하지만 코드 내 복구 경로가 없어 세션 가용성이 영구 정지할 수 있습니다.

## Audited control path / 감사한 제어 경로

1. Public Stop enters `/api/chat/cancel`; the controller delegates to `ChatCancellationCommandHandler` with exact `(sessionId, runToken)` and session authorization. [ChatApiController.java:2343-2367](../../../../main/java/com/example/lms/api/ChatApiController.java#L2343) · [ChatCancellationCommandHandler.java:27-58](../../../../main/java/com/example/lms/api/ChatCancellationCommandHandler.java#L27)
2. On the receiving non-owner node, `cancelExact` first checks local exact memory; if absent, it forwards `cancel` through `ChatRunCluster.control`. [ChatRunRegistry.java:1090-1092](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1090)
3. Cluster routing resolves the exact owner row, rejects unavailable/nonlocal/unknown owners, and posts to `/api/chat/cluster/cancel` without redirects or retries. [ChatRunCluster.java:126-156](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L126)
4. The peer endpoint authenticates action/session/token/time/nonce with HMAC, checks replay, then requires the owner row to be local to the receiving `instanceId+bootId` and available. [ChatRunCluster.java:88-125](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L88)
5. Only after that peer authorization does `ChatRunClusterController` invoke local exact cancellation; `ready`, `final`, `recovery`, and `delete` are separate exact actions. [ChatRunClusterController.java:35-51](../../../../main/java/com/example/lms/api/ChatRunClusterController.java#L35)

## Exact invariant matrix / 정확 불변식 매트릭스

| ID | Invariant | Static verdict | Evidence |
|---|---|---|---|
| INV-PEER-01 | Peer control is bound to exact session+token, action, HMAC timestamp/nonce, local instance and boot. | CONFIRMED | [ChatRunCluster.java:88-125](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L88) · [ChatRunOwnerDirectory.java:73-85](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L73) |
| INV-ROUTE-02 | Cross-node relay has no redirect/retry and uses bounded connect/response waits. | CONFIRMED | [ChatRunCluster.java:76-80](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L76) · [ChatRunCluster.java:148-156](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L148) |
| INV-RACE-03 | Ordinary Stop and commit admission linearize on `run.gate`: RUNNING cancel wins; COMMITTING commit wins. | CONFIRMED | [ChatRunRegistry.java:1269-1305](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1269) · [ChatRunRegistry.java:1764-1774](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1764) · [ChatApiController.java:4340-4349](../../../../main/java/com/example/lms/api/ChatApiController.java#L4340) |
| INV-TERM-04 | Cancellation terminal evidence is claimed once, appended before replay completion, and duplicate terminal claims are suppressed. | CONFIRMED for replay/ledger | [ChatRunRegistry.java:1810-1860](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1810) · [CodexExecutionEngineIntegrationTest.java:116-134](../../../../src/test/java/com/example/lms/api/CodexExecutionEngineIntegrationTest.java#L116) |
| INV-LATE-05 | Registry replay and execution-ledger writes require in-flight status plus valid lease. | CONFIRMED, with live-sink exception F1/F2 | [ChatRunRegistry.java:930-989](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L930) · [ChatRunRegistry.java:1573-1576](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1573) · [ChatRunExecutionContext.java:157-166](../../../../main/java/com/example/lms/service/chat/ChatRunExecutionContext.java#L157) |
| INV-WORKER-06 | A cancelled run cannot be replaced while its entered worker is still running; a never-started worker has zero-work proof. | CONFIRMED | [ChatRunRegistry.java:492-524](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L492) · [ChatRunRegistry.java:543-585](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L543) · [ChatRunRegistry.java:1914-1916](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1914) |
| INV-RESTART-07 | A process restart cannot reuse the old boot identity or manufacture termination evidence. | CONFIRMED as safety design; availability cost in F3 | [ChatRunOwnerDirectory.java:20-25](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L20) · [ChatRunOwnerDirectory.java:148-188](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L148) |

## Scenario matrix / 시나리오별 판정

| Scenario | Exact static result |
|---|---|
| Stop reaches Node B while Node A is RUNNING | Forwarded exact cancel may be accepted. Cancellation changes RUNNING→CANCELLING under the gate, disposes the registered worker handle, runs the best-effort stopped marker, then emits exactly one terminal cancellation evidence before replay completion. [ChatRunRegistry.java:1764-1860](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1764) |
| Stop reaches Node B while Node A is COMMITTING/final-persisting | Ordinary cancel returns false because only RUNNING is cancellable. The browser reconciliation treats `committing`/`done` as commit-won. [ChatRunRegistry.java:1764-1771](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1764) · [chat.js:8356-8371](../../../../main/resources/static/js/chat.js#L8356) |
| Stop after DONE/CANCELLED | The exact terminal run remains token-addressable during retention, but cancel is false; terminal means DONE or CANCELLED only. [ChatRunRegistry.java:147-150](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L147) · [ChatRunRegistry.java:1693-1703](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1693) |
| Node A hard-restarts while old lease is live | Node B can still route to Node A from the directory, but the restarted receiver cannot be the old local owner because `bootId` differs. It must reject rather than mutate the old run; transport failure likewise remains unavailable/unknown, never success. [ChatRunOwnerDirectory.java:85-103](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L85) · [ChatRunCluster.java:123-125](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L123) |
| Old ACTIVE lease expires after hard restart | New admission and deletion freeze do not take over expired ACTIVE ownership. The row remains an uncertainty tombstone; see F3. [ChatRunOwnerDirectory.java:54-57](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L54) · [ChatRunOwnerDirectory.java:94-96](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L94) · [ChatRunOwnerDirectory.java:186-188](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L186) |
| Lease/ownership becomes uncertain while Node A finalizes | Registry stamping and ledger admission are fenced, but the direct final fallback can bypass that fence; see F1. [ChatRunRegistry.java:958-971](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L958) · [ChatApiController.java:4533-4538](../../../../main/java/com/example/lms/api/ChatApiController.java#L4533) |

## Findings / 발견 사항

### W2D04-F1 — HIGH: lease-loss final answer can bypass exact-run stamping on the primary live sink

`stampStreamFrame` is the lease-aware exact-run boundary: it returns `null` unless the owner context is valid, the run is RUNNING or allowed-COMMITTING, deletion is not fenced, and `leaseValid` holds. [ChatRunRegistry.java:958-971](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L958) `leaseValid` itself requires the worker not stopped and, in cluster mode, a confirmed unexpired owner lease. [ChatRunRegistry.java:303-305](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L303)

The normal final path nevertheless does this:

1. compute `stampedFinal = sse(committingRun, completedRequestEvent, true)`;
2. if the stamp is rejected, substitute raw `sse(completedRequestEvent)`;
3. emit that frame into `sink`, whose `sink.asFlux()` is the direct HTTP response stream. [ChatApiController.java:4533-4538](../../../../main/java/com/example/lms/api/ChatApiController.java#L4533) · [ChatApiController.java:4876-4900](../../../../main/java/com/example/lms/api/ChatApiController.java#L4876)

`claimTerminalEvent` and `recordFinalEmit` check owner/in-flight state but do not check `leaseValid`, so they do not close this bypass. [ChatRunRegistry.java:1338-1377](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1338) · [ChatApiController.java:5496-5508](../../../../main/java/com/example/lms/api/ChatApiController.java#L5496)

**Impact.** In a lease renewal failure, network partition, or graceful-restart edge, the original live client can receive a final answer after ownership is uncertain, while the exact replay stream lacks the stamped final frame and `/state` metadata can still record the final emit. This directly violates the late-result fence for the restart/uncertainty edge.

**Required invariant.** If exact-run stamping rejects a terminal final because ownership is uncertain, the answer must be fenced or surfaced as `owner_unavailable`/`delivery_fenced`; it must not fall back to an unstamped direct final.

### W2D04-F2 — MEDIUM: nonterminal live frames are not uniformly serialized with cancellation/lease transition

The exact emitter API (`emitToProducer`) emits under `run.gate` and therefore serializes with the cancellation status transition. [ChatRunRegistry.java:1620-1635](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1620) In contrast, the controller's main response consumes raw `sink.asFlux()`, and the common `emitStreamEvent`/`emitTokenStreamEvent` helpers are direct `tryEmitNext` passthroughs. [ChatApiController.java:4876-4900](../../../../main/java/com/example/lms/api/ChatApiController.java#L4876) · [ChatApiController.java:5484-5494](../../../../main/java/com/example/lms/api/ChatApiController.java#L5484)

Callers often check cancellation immediately before writing chunks, but that check and the write do not share the run gate. [ChatApiController.java:4062-4067](../../../../main/java/com/example/lms/api/ChatApiController.java#L4062) · [ChatApiController.java:4164-4170](../../../../main/java/com/example/lms/api/ChatApiController.java#L4164) Selection/trace helper emissions also write directly. [ChatApiController.java:5151-5156](../../../../main/java/com/example/lms/api/ChatApiController.java#L5151)

**Impact.** The exact replay/ledger is protected, but a narrow check-then-act race can still make late token/status/trace/understanding frames visible on the original live transport or to another attached consumer after cancellation or lease invalidation.

**Required invariant.** Every exact-run producer emission should pass through one gate-aware helper, or cancellation/lease invalidation should atomically complete/fence the producer sink.

### W2D04-F3 — HIGH availability risk: hard-restart tombstone is safe but has no in-code recovery path

The owner directory intentionally chooses correctness over availability. `claim` rejects an expired ACTIVE owner as unavailable instead of taking it over. [ChatRunOwnerDirectory.java:54-57](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L54) `freezeForDeletion` does the same before deletion. [ChatRunOwnerDirectory.java:94-96](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L94) `prune` deletes only expired TERMINAL rows and explicitly retains expired ACTIVE rows as uncertainty tombstones. [ChatRunOwnerDirectory.java:186-188](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L186)

The only recovery primitive requires original process-local `TerminationEvidence` plus completed worker/effects receipts. [ChatRunOwnerDirectory.java:148-165](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L148) A hard restart loses both the in-memory evidence object and the worker futures, and the new process has a different random `bootId`; `isLocal` therefore cannot match the old row. [ChatRunOwnerDirectory.java:20-25](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L20) · [ChatRunOwnerDirectory.java:85](../../../../main/java/com/example/lms/service/chat/ChatRunOwnerDirectory.java#L85)

**Impact.** This is the correct fail-closed safety behavior, but the affected session can remain unable to cancel, delete, or start a replacement run indefinitely unless an operator performs out-of-band database recovery.

**Required invariant.** Preserve no-automatic-takeover, but add an explicit audited operator recovery state (`uncertain_abandoned` or equivalent) that is visible in `/state` and permits replacement only after a deliberate recovery decision.

### W2D04-F4 — MEDIUM verification gap: no direct cluster/restart contract tests

Repository search found `ChatRunCluster` and `ChatRunOwnerDirectory` matches in `src/test/java` at zero. The inspected focused cancellation test covers only local registry cancellation and late execution-ledger suppression. [CodexExecutionEngineIntegrationTest.java:116-134](../../../../src/test/java/com/example/lms/api/CodexExecutionEngineIntegrationTest.java#L116) Wave 1 also left cluster cursor propagation and terminal-cause refinement as follow-up work. [FINAL_CAMPAIGN_REPORT.md:143-146](../../../../docs/ops/codex-chat-engine-20261206/FINAL_CAMPAIGN_REPORT.md#L143)

**Needed focused fixtures once product-source edits are in scope:** RUNNING cross-node cancel, COMMITTING commit-won reject, hard-restart boot mismatch, expired ACTIVE tombstone, lease-loss final-emission fence, and direct live-sink cancellation race.

## What is already strong / 이미 강한 부분

- Ordinary cancellation cannot enter COMMITTING because `cancellable` excludes it unless deletion explicitly passes `allowCommitting=true`; user Stop uses `false`. [ChatRunRegistry.java:1090-1092](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1090) · [ChatRunRegistry.java:1764-1771](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1764)
- Cancellation terminal evidence is generated inside the terminal transition under the same gate and the sink completes only afterward. [ChatRunRegistry.java:1810-1860](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L1810)
- Replacement of a cancelled run waits for the actual worker lifecycle; a merely scheduled worker cannot enter after terminal status. [ChatRunRegistry.java:543-585](../../../../main/java/com/example/lms/service/chat/ChatRunRegistry.java#L543) · [ChatApiController.java:3188-3197](../../../../main/java/com/example/lms/api/ChatApiController.java#L3188)
- Peer transport has fixed bounded timeouts, no redirects and no retries, matching the no-retry operational rule. [ChatRunCluster.java:76-80](../../../../main/java/com/example/lms/service/chat/ChatRunCluster.java#L76)

## Verification record / 검증 기록

| Check | Result | Evidence |
|---|---|---|
| Static read of `ChatRunCluster`, `ChatRunClusterController`, `ChatRunRegistry`, `ChatRunOwnerDirectory`, connected cancel/final paths | PASS | file:line anchors above |
| Machine-readable findings JSON written | PASS | [findings.json](../../../../var/codex-chat-poc/wave2/w2-d04-cluster-cancel-late-fence/findings.json) |
| Focused Gradle/JUnit execution | NOT_RUN | Audit-only brief; no product test edit and no runtime DB/cluster fixture. Existing tests were inspected but not executed. |
| Live multi-node restart/cancel runtime | NOT_RUN | Requires isolated clustered Spring nodes and shared DB; outside this static audit slice. |
| External/provider calls | 0 | No network-dependent verification was used. |
