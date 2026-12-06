# W2-D03 — Cluster Peer SSE Incremental Cursor & Replay Protocol

- **상태 / Status:** 정적 감사 + 프로토콜 명세 완료 · static audit and specification only
- **기준 / Base:** `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- **기계 판독 산출물 / Machine-readable companion:** `var/codex-chat-poc/wave2/w2-d03-cluster-cursor-protocol/findings.json`
- **가드레일:** 실외부 API 0 · 비밀 열람 0 · 제품 소스 diff 0 · Gradle 0 · git write 0
- **미실행 / NOT_RUN:** 다중 노드 Spring 런타임, 인증 브라우저 재연결, Java/Gradle 테스트 — 제품 소스를 바꾸지 않았으므로 실행 범위 아님.

## 1. 결론 요약 (한국어)

단일 노드 경로는 이미 `afterSeq` 커서, `session` 프레임 보존, 범위 이탈 시 `resume_gap`의 초기 계약을 갖고 있다 (`ChatRunRegistry.java:805-836`). 그러나 클러스터 피어 경로는 커서를 버린다: 레지스트리가 `cluster.attach(sessionId, runToken)`를 커서 없이 호출하고 (`ChatRunRegistry.java:807-808`), 피어 명령은 `sessionId/runToken`만 가지며 (`ChatRunCluster.java:29`), 피어 컨트롤러는 zero-cursor overload를 호출한다 (`ChatRunClusterController.java:23-28`). 이는 Wave 1 `SSE-04`가 예고한 결함이며 (`d04-session-recovery-isolation-audit.md:29-33`), 최종 보고서의 남은 과제와 동일하다 (`FINAL_CAMPAIGN_REPORT.md:143-144`).

더 중요한 설계 결함은 두 가지다. 첫째, 현재 HMAC 입력은 `action/sessionId/runToken/time/nonce`뿐이라 (`ChatRunCluster.java:93-103`) 여기에 `afterSeq`를 그냥 추가하면 커서가 서명 보호를 받지 못한다. 둘째, `firstAvailableSeq`는 실제 보존 헤드가 아니라 `lastEventSeq - replayCapacity + 1`로 계산된다 (`ChatRunRegistry.java:1043-1047`). 직접 sink에 들어가는 unsequenced terminal evidence (`ChatRunRegistry.java:1817-1845`, `ChatApiController.java:5915-5919`)와 실패한 offer 가능성 (`ChatRunRegistry.java:944-949`) 때문에 이 값은 authoritative replay window가 아니다.

따라서 Wave 2 명세는 **cluster-sse-v2**를 요구한다. 커서는 HMAC canonical input에 포함하고, positive cursor는 v1 full replay로 조용히 강등하지 않으며, 피어 불가용은 무재시도·무인수인계로 고정하고, 생산자·릴레이·소비자 3계층의 중복/역순 방지와 `resume_gap` snapshot-reset 의미를 명시한다.

## 1E. Executive summary (English)

The local exact-run attach path already understands an incremental cursor, but the clustered peer path drops it and returns full retained replay. The existing peer HMAC cannot protect a cursor because neither `afterSeq` nor a target-instance/protocol audience is in its canonical input. The replay window exposed as `firstAvailableSeq` is currently arithmetic rather than proof of what is physically retained, so gap detection can be wrong when unsequenced frames occupy the buffer or an emission fails after stamping. This report specifies a versioned `cluster-sse-v2` protocol: signed cursor relay, fail-closed peer-unavailable handling without retries or takeover, byte-order-preserving relay, producer/consumer duplicate rules, and explicit snapshot semantics for out-of-window recovery.

## 2. 재사용한 Wave 1 근거 · Reused Wave 1 evidence

- `d04` confirmed local cursor filtering, missing browser dedupe/cursor use, the non-authoritative replay-window problem, and peer cursor loss (`d04-session-recovery-isolation-audit.md:11-33`).
- `d05` requires exact-run sink ownership and bounded task/event envelopes (`d05-backend-stream-signal-inventory.md:35-41`).
- `d07` warns that a failed producer offer can advance cursor/trace state without a delivered frame (`d07-agent-tool-multiagent-hooks.md:17`, `:27`).
- `d03` requires transport loss, cancellation and failure categories to remain distinct (`d03-failure-cancel-timeout-taxonomy.md:78-88`).
- The final campaign intentionally leaves clustered cursor forwarding as follow-up work (`FINAL_CAMPAIGN_REPORT.md:143-144`). This document therefore specifies that seam rather than duplicating completed single-node implementation work.

## 3. 현재 동작 감사 · Current behavior audit

### 3.1 Public/local cursor path

1. Public attach validates `Last-Event-ID` and `afterSeq`, rejects conflicting or malformed values, then calls `attachInteractiveExact(sessionId, token, attachAfterSeq)` (`ChatApiController.java:3037-3044`, `ChatApiController.java:5071-5097`).
2. The local registry preserves a retained `session` frame even when it is older than the cursor, filters in-window frames to `seq > afterSeq`, and prepends an unsequenced `resume_gap` in the gap branch (`ChatRunRegistry.java:813-834`).
3. The current integration test proves IDs 1..4, delta attach after 3 returning the session frame plus frame 4, and the existing compatibility expectation that cursor 999 receives `resume_gap` before replay (`CodexExecutionEngineIntegrationTest.java:78-112`).
4. Keepalive comments are merged around interactive output and must remain transport liveness only, not replay data (`ChatRunRegistry.java:842-849`).

### 3.2 Peer authentication and routing

1. `ChatRunCluster.Command` has only `sessionId` and `runToken` (`ChatRunCluster.java:29`); actions are fixed (`ChatRunCluster.java:31`).
2. Peer requests carry time, nonce and signature headers (`ChatRunCluster.java:32`). Validation enforces a 10-second clock window, UUID-shaped nonce, 64-hex signature, constant-time digest comparison and nonce replay rejection (`ChatRunCluster.java:106-124`).
3. Peer URIs are static, HTTPS except loopback HTTP, and the local instance must be configured (`ChatRunCluster.java:54-68`). There is no discovery, redirect following or credential forwarding (`ChatRunCluster.java:25`, `ChatRunCluster.java:76-80`).
4. `authorizePeer` additionally requires the owner row to be local to this instance/boot and available (`ChatRunCluster.java:123-124`). This is correct fail-closed routing, but it is not a user ACL; the public controller remains the user-authorization boundary (`ChatRunCluster.java:105`, `ChatApiController.java:3025-3042`).
5. The remote attach call uses the stream pool, non-2xx responses become unavailable, the flux has a 3-second item timeout, and errors are collapsed to `run_owner_unavailable` (`ChatRunCluster.java:136-147`).

### 3.3 Owner directory safety invariants

1. Owner rows are exact-run routing metadata only, never an execution queue (`ChatRunOwnerDirectory.java:17`). The DB schema keys owners by run token and keeps `lease_until`/`replay_until` (`V20260912_05__chat_run_owners.sql:8-16`).
2. A live conflicting ACTIVE owner rejects a new claim; if that owner is expired, the code throws unavailable instead of takeover (`ChatRunOwnerDirectory.java:54-57`).
3. `isLocal` requires both instance and boot identity (`ChatRunOwnerDirectory.java:85`), while terminal release/replay retention is atomic and only a still-leased owner may finish (`ChatRunOwnerDirectory.java:116-126`).
4. Expired ACTIVE rows are uncertainty tombstones, not garbage (`ChatRunOwnerDirectory.java:186-189`). This is the correct cluster-safety invariant and the protocol must not weaken it.

## 4. 확인된 결함 · Confirmed findings

| ID | Severity | Finding | Required correction |
|---|---|---|---|
| W2D03-F1 | HIGH | Peer attach drops cursor: registry delegates without `afterSeq` and the peer endpoint calls the zero-cursor overload (`ChatRunRegistry.java:805-809`, `ChatRunClusterController.java:23-28`). | Carry validated `afterSeq` end-to-end and call the 3-arg overload on the owner. |
| W2D03-F2 | HIGH | Current HMAC signs no cursor, target instance or protocol version (`ChatRunCluster.java:93-103`). | Introduce signed `cluster-sse-v2`; positive cursor never downgrades to unsigned/v1 full replay. |
| W2D03-F3 | HIGH | `firstAvailableSeq` is capacity arithmetic, not physical replay truth (`ChatRunRegistry.java:1043-1047`); unsequenced terminal evidence can occupy the replay buffer (`ChatRunRegistry.java:1819-1845`). | Maintain an authoritative sequenced replay journal and commit sequence/window only on successful admission. |
| W2D03-F4 | MEDIUM | `resume_gap` is only a boolean branch with no replay mode/reason/window metadata (`ChatRunRegistry.java:813-834`; `ChatStreamEvent.java:462-492`). | Define explicit FULL_REPLAY/DELTA/GAP_SNAPSHOT/CURSOR_INCOMPARABLE outcomes and metadata carriage. |
| W2D03-F5 | MEDIUM | Peer timeout, non-2xx, missing peer, expired owner and DB failure collapse into the same unavailable path (`ChatRunCluster.java:126-147`, `ChatRunOwnerDirectory.java:36-40`); browser failure whitelist does not name `run_owner_unavailable` (`chat.js:384-386`). | Keep externally fixed/redacted 503 semantics, retain internal subtype diagnostics, and specify public terminal mapping. |
| W2D03-F6 | MEDIUM | Monotonic stamping exists (`ChatRunRegistry.java:1021-1040`) and terminal duplication is fenced (`ChatRunRegistry.java:1817-1851`), but end-to-end duplicate/out-of-order consumer semantics are incomplete. | Specify producer immutability, relay ordering, consumer watermark and snapshot-reset behavior. |

## 5. cluster-sse-v2 protocol specification

### 5.1 Attach command and HMAC-signed cursor

Attach body:

```json
{"sessionId":123,"runToken":"<exact-run-token>","afterSeq":42}
```

Rules:

- `afterSeq` is optional on the wire only for migration, but normalized to decimal `0` before signing and validation. Valid range is `0..1000000000`, matching the existing public parser (`ChatApiController.java:5084-5097`). Negative, non-integral, overflowing or conflicting input is rejected; it is never coerced to full replay.
- Unknown JSON fields are rejected in v2. Control actions use normalized `afterSeq=0`; only `attach` may carry a positive value.
- Headers keep the existing names `X-Chat-Peer-Time`, `X-Chat-Peer-Nonce`, `X-Chat-Peer-Signature` and add `X-Chat-Peer-Protocol: cluster-sse-v2`.
- Canonical HMAC input is UTF-8, LF-joined, no trailing delimiter:

```text
v2\n<targetInstanceId>\n<action>\n<sessionId>\n<runToken>\n<afterSeqOr0>\n<epochMillis>\n<nonce>
```

- Verification remains constant-time with the existing 10-second skew and single-use nonce cache (`ChatRunCluster.java:106-124`). Target instance is an audience binding: the receiver must compare it with its configured instance before owner lookup.
- v1 signatures prove authority only for full replay. If normalized `afterSeq > 0` and the peer lacks v2, the outcome is `peer_protocol_incompatible`; silent full replay is forbidden because it violates delta semantics. During migration, `afterSeq=0` may use documented v1 full-replay compatibility but must be labeled full replay.
- Request HMAC authenticates the command and cursor. Response integrity currently relies on the direct HTTPS server authentication channel; loopback HTTP remains a development exception under the existing URI policy (`ChatRunCluster.java:60-65`). Do not claim end-to-end frame signatures unless a future frame-signing extension is added.

### 5.2 Owner resolution and relay rules

1. The public controller completes normal session ownership/ACL before relaying (`ChatApiController.java:3025-3042`). Peer HMAC is server-to-server authentication, not user authorization.
2. The requesting node resolves exact `(sessionId, runToken)` in the directory. Missing/local owner yields no peer call. Remote owner plus missing static peer, expired lease, expired replay retention, boot mismatch or DB failure is unavailable (`ChatRunCluster.java:126-135`, `ChatRunOwnerDirectory.java:73-103`).
3. The owning peer validates HMAC, confirms the exact owner is local and available, then invokes `attachInteractiveExact(sessionId, runToken, afterSeq)` rather than the zero-cursor overload.
4. The relay passes frames byte-for-byte in upstream order. It must not rewrite IDs, reorder, coalesce, retry upstream, concatenate two upstream subscriptions, or treat a partial stream as complete.
5. Downstream disconnect cancels upstream immediately and frees the bounded stream connection. Keepalive comments remain unsequenced and are not replay evidence.

### 5.3 Peer-unavailable handling

Externally fixed reason: HTTP 503 / `run_owner_unavailable`, consistent with the current fixed exception (`ChatRunOwnerDirectory.java:36`). Internally preserve redacted subtypes for operators: `owner_unknown`, `owner_expired_active_uncertain`, `replay_expired`, `peer_not_configured`, `peer_connect_timeout`, `peer_idle_timeout`, `peer_non_2xx`, `peer_protocol_incompatible`, `peer_auth_failed`.

Non-negotiables:

- **No retry** of 401/403/429-class authentication or quota failures, HMAC failures, or replayed nonces.
- **No failover and no expiry-based takeover.** Expired ACTIVE ownership is uncertainty (`ChatRunOwnerDirectory.java:186-189`).
- **No new generation admission** as a substitute for replay. Attach remains read-only (`ChatApiController.java:3032-3044`).
- Public exact attach must produce either a typed terminal SSE outcome or explicit neutral HTTP failure before generation. The browser may consult `/state` and start a new user-initiated attach, but the relay itself never loops.

### 5.4 Duplicate and out-of-order protection

**Producer:** sequence IDs are decimal, positive and run-scoped. They are assigned under the exact run gate and emitted in ascending order (`ChatRunRegistry.java:1005-1040`). A sequence is committed only when its frame is successfully admitted to the authoritative replay journal; otherwise the reservation is rolled back under the same gate or an explicit gap tombstone is recorded. `(runToken, seq)` is immutable. Re-stamping must not allocate a new sequence, and re-offering a successfully admitted frame is suppressed. Terminal evidence that enters the journal is sequenced or explicitly excluded from window accounting. The existing terminal fence remains first-terminal-wins (`ChatRunRegistry.java:1817-1851`).

**Relay:** one upstream attachment produces one downstream ordered stream. The relay does not dedupe semantic answer text, drop event types, or synthesize missing frames.

**Consumer:** maintain a watermark per exact run token and attach mode. In DELTA mode accept `seq == watermark + 1`; drop `seq <= watermark` as duplicate; treat `seq > watermark + 1` as a producer/transport gap and enter controlled snapshot recovery instead of silently applying it. A retained `session` capability frame may intentionally be older than the cursor; it is an idempotent control exception and never lowers the watermark or renders as answer content. Unsequenced keepalives and `resume_gap` never update `Last-Event-ID`. Duplicate `(runToken, seq)` with identical payload is first-wins; the same sequence with different payload is a protocol violation and fails closed.

### 5.5 Out-of-window `resume_gap` semantics

`firstAvailableSeq` must mean the first sequenced data frame actually retained; `lastEventSeq` means the highest sequenced data frame successfully admitted. Capacity arithmetic may be a bound, never the authority.

| Mode | Condition | Wire behavior | Consumer behavior |
|---|---|---|---|
| FULL_REPLAY | `afterSeq == 0` | Retained replay from physical head, then live frames; no gap notice. | Build/reset state because this is a full snapshot. |
| DELTA | `afterSeq > 0`, `afterSeq >= firstAvailableSeq - 1`, `afterSeq <= lastEventSeq` | Idempotent session control if retained, then exactly frames `seq > afterSeq` in ascending order. | Normal watermark dedupe; no render reset. |
| GAP_SNAPSHOT | `afterSeq > 0`, `afterSeq < firstAvailableSeq - 1`, `lastEventSeq > 0` | Exactly one unsequenced `status/resume_gap` first, then full retained replay head-to-tail and live frames. | Reset exact-run render/ledger checkpoint once, apply snapshot, then resume watermark dedupe. |
| CURSOR_INCOMPARABLE | `afterSeq > lastEventSeq`, or positive cursor while `lastEventSeq == 0` | Exactly one unsequenced `resume_gap`, then the compatibility snapshot rather than treating continuity as proven. Metadata should distinguish `cursor_ahead_of_owner` when available. | Same one-time snapshot reset. This preserves the current test compatibility for cursor 999 while making the loss of continuity explicit. |

The gap frame is per-attach, first, exactly once, unsequenced, fixed public text, and never persisted into the replay journal. Because `StatusSignal` currently has no window fields (`ChatStreamEvent.java:462-492`), v2 should carry `replayMode`, `firstAvailableSeq`, `lastEventSeq` and `terminalSeq` in bounded response headers or a future typed control payload. Malformed cursors remain input errors and are not converted into `resume_gap`.

## 6. Acceptance test matrix for the implementation lane

1. v2 HMAC accepts a positive cursor; mutation of any canonical field, target instance or cursor fails with fixed 403.
2. Positive cursor to a v1-only peer yields `peer_protocol_incompatible` and zero full replay.
3. In-window remote attach returns session control plus only `seq > afterSeq`.
4. Behind-window attach returns one `resume_gap` then retained head-to-tail snapshot.
5. Ahead-of-watermark and empty-stream positive cursors follow `CURSOR_INCOMPARABLE`.
6. Expired ACTIVE owner, expired `replay_until`, missing peer and peer timeout each produce one unavailable outcome, zero retries, zero takeover and zero new run admission.
7. Duplicate re-offer of the same stamped frame is suppressed; same sequence with different payload fails closed.
8. Consumer drops old duplicates in DELTA and resets exactly once before applying GAP_SNAPSHOT.
9. Downstream disconnect cancels upstream attach and returns the stream connection to the bounded pool.

## 7. Non-goals and boundaries

This Wave 2 artifact does not edit product Java/JS, does not implement DB migration, does not promote a cluster deployment, and does not claim live multi-node verification. It deliberately preserves the owner-directory invariant that uncertain ACTIVE ownership is never recovered by expiry-based takeover. Follow-up implementation must reuse the existing exact-run sink, typed `ChatStreamEvent` envelope, static peer list, no-redirect/no-discovery policy and public ACL boundary rather than adding a new orchestration framework.
