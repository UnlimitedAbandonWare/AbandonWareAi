# W2-D07 Priority-Bounded Execution Ledger & Compaction

- Task: `devin-07-priority-bounded-execut-1a68c1`
- Base: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- Mode: **audit + design only**. Product Java/JS/HTML/CSS sources were read-only; no implementation is included.
- Machine-readable companion: [findings.json](../../../../var/codex-chat-poc/wave2/w2-d07-priority-event-retention/findings.json)

## 1. 결론 / Executive conclusion

현재 실행 이벤트 보존은 세 층에서 서로 다른 의미를 가진다. `ChatRunRegistry`의 512는 **SSE transport frame** 상한이고, 같은 클래스 내부 `executionEvents`의 64는 **논리 실행 원장** 상한이며, `AnswerExecutionTrace`의 16행/8192바이트와 `chat-progress-view.js`의 64는 각각 **영속 영수증**과 **브라우저 표시** 상한이다. 네 상한을 하나로 취급하면 안 된다. 근거: `chat.resume.replay-capacity:512`는 `main/java/com/example/lms/service/chat/ChatRunRegistry.java:360-362`, 실행 원장 64 eviction은 `ChatRunRegistry.java:1049-1055`, 영수증 16행은 `main/java/com/example/lms/dto/AnswerExecutionTrace.java:373`, 8192바이트는 `AnswerExecutionTrace.java:86`, UI 64 eviction은 `main/resources/static/js/chat-progress-view.js:125-128`에 있다.

핵심 결함은 네 가지다. 첫째, 서버와 UI의 64 eviction은 모두 첫 이벤트만 지키고 `index 1`을 지우는 type-agnostic 방식이라 `FILE_CHANGED`, `VALIDATION_COMPLETED`, `TOOL_FAILED`, `EVIDENCE_FOUND`가 사라질 수 있다(`ChatRunRegistry.java:1049-1055`, `chat-progress-view.js:125-128`). 둘째, 서버는 `totalExecutionEventCount`를 증가시키지만 이를 외부 계약에 노출하지 않고, 영수증은 이미 64로 압축된 스냅샷 크기를 total로 간주해 omitted count를 과소계산한다(`ChatRunRegistry.java:232`, `ChatRunRegistry.java:1049-1055`, `main/java/com/example/lms/api/ChatApiController.java:4382-4386`, `AnswerExecutionTrace.java:389-394`). 셋째, 8192바이트 압력 하의 trimming은 `subList(1, size)`를 사용해 첫 실행 이벤트를 버리고 최종적으로 모든 실행 행을 비울 수 있다(`AnswerExecutionTrace.java:401-428`). 넷째, UI는 evict된 이벤트의 dedupe key를 계속 보유하므로 나중에 authoritative snapshot/receipt로 같은 milestone이 와도 재수용되지 않을 수 있다(`chat-progress-view.js:119-128`, `chat-progress-view.js:605-633`).

**English.** The 512-frame replay window, 64-event logical ledger, 16-row/8192-byte answer receipt, and 64-event browser ledger are separate contracts. The current first-plus-recent eviction is not milestone-aware; authoritative totals are lost before receipt capture; byte-pressure trimming can drop the opening milestone; and browser dedupe keys can prevent reconciliation of evicted milestones. The recommended design is a shared post-sanitization priority compactor with explicit `totalExecutionEventCount` and `omittedExecutionEventCount`, plus an execution-ledger snapshot for replay gaps rather than changing the transport meaning of the 512-frame SSE replay buffer.

## 2. Evidence base

| Evidence | SHA-256 / anchor |
| --- | --- |
| `main/java/com/example/lms/service/chat/ChatRunRegistry.java` | `567a3911e9ecf9998358d2d605aebddb329e14de3dbc818818c0b2e2633c83dd`; anchors `95-114`, `228-233`, `360-362`, `492-496`, `800-835`, `974-997`, `1021-1055`, `1818-1844`, `1933-1953` |
| `main/java/com/example/lms/dto/AnswerExecutionTrace.java` | `e76b427aca2c66c51a2a128af9f6ac933916dc4ce2bbef70b2d9ad9cbc1ce063`; anchors `20-29`, `86`, `269`, `343`, `373`, `389-428`, `433-480`, `943-964` |
| `main/java/com/example/lms/dto/ChatStreamEvent.java` | `a35d8c032add8836a0c788d8dadf66abf1d59fbf51e5791778eeed5bed8548e0`; anchors `346-376`, `378-415`, `431-452` |
| `main/resources/static/js/chat-progress-view.js` | `0b36c20c0aa4772abed8a655b57c4b838d34f07787fbc47b3a3f36b3f4185899`; anchors `60-64`, `86-143`, `145-199`, `586-633`, `844`, `1112-1126` |
| `main/java/com/example/lms/api/ChatApiController.java` | `4a06e85edb7e335fa544c4c881cd405812f929422e262bd76b7308177378cc80`; anchors `3517-3520`, `4373-4393`, `7124-7208` |
| `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java` | `5ee1ee2cfda465d4f8dbccb7405465763d33783da70f3431c220ecdcd2af9129`; anchors `146-177` |
| Wave 1 reuse | D05 signal inventory (`docs/ops/codex-chat-engine-20261206/workers/d05-backend-stream-signal-inventory.md:15`, `22-41`), D07 hook boundaries (`workers/d07-agent-tool-multiagent-hooks.md:17`, `21-31`, `47-51`), D08 UI mounts (`workers/d08-frontend-progress-trace-ui-audit.md:12-22`, `24-38`), final live evidence (`FINAL_CAMPAIGN_REPORT.md:112-117`, `127-134`) |

## 3. Current retention inventory

| Layer | Current limit | Exact behavior | Audit consequence |
| --- | ---: | --- | --- |
| SSE transport replay | 512 frames, configurable by `chat.resume.replay-capacity` | `Sinks.many().replay().limit(replayCapacity)` creates the replay sink (`ChatRunRegistry.java:492-496`); `firstAvailableSeq = seq - cap + 1` (`ChatRunRegistry.java:1043-1047`); cursor misses receive only `resume_gap` (`ChatRunRegistry.java:821-833`) | The cap is for all frame types, not execution milestones. Tokens/statuses can evict `execution_event` frames even when the logical ledger still knows them. |
| Server execution ledger | 64 events, hardcoded | `totalExecutionEventCount++`; if size is at least 64, remove index 1 and append (`ChatRunRegistry.java:1049-1055`) | Only the first entry plus recent entries survive. Important middle milestones have no protection. |
| Answer execution receipt | 16 rows and 8192 UTF-8 JSON bytes | `EXECUTION_EVENT_ROW_LIMIT = 16` (`AnswerExecutionTrace.java:373`); valid rows become first + latest 15 (`AnswerExecutionTrace.java:475-480`); JSON above 8192 bytes is rejected by `encode()` (`AnswerExecutionTrace.java:943-947`) | The receipt is already a second-stage projection. First+tail is not priority-aware, and byte pressure can further remove rows. |
| Browser UI ledger | 64 events per assistant | dedupe, push, then `splice(1, 1)` when over 64 (`chat-progress-view.js:119-128`); restored rows are sliced to 64 (`chat-progress-view.js:605-613`) | The browser duplicates server weaknesses and can additionally block re-admission because `seenKeys` is never evicted. |

## 4. Detailed findings

### F01 — 512-frame replay has no milestone backfill (MEDIUM)

`attachInteractiveExact` distinguishes in-window incremental replay from cursor gaps (`ChatRunRegistry.java:815-824`), but a gap only prepends a generic status frame (`ChatRunRegistry.java:824-833`). It does not restore compacted execution milestones. Since replay capacity applies to every SSE frame type (`ChatRunRegistry.java:360-362`, `492-496`), heavy token traffic can push old execution events out of transport replay. The final campaign proved incremental replay and `resume_gap` for the current contract, not milestone recovery (`docs/ops/codex-chat-engine-20261206/FINAL_CAMPAIGN_REPORT.md:114-117`, `131`).

### F02 — Server 64-event eviction is type-agnostic (HIGH)

`appendExecutionEventUnderGate` removes index 1 whenever the ledger is full (`ChatRunRegistry.java:1049-1055`). The only protected row is therefore the oldest row at index 0. A burst of routine tool progress can evict `FILE_CHANGED`, `VALIDATION_COMPLETED`, `EVIDENCE_FOUND`, `PLAN_UPDATED`, or `TOOL_FAILED`. Cancellation itself is appended through the same path (`ChatRunRegistry.java:1828-1835`), so terminal evidence is not conceptually separate from the bounded ledger.

### F03 — True totals and omitted counts are lost (HIGH)

`Run` stores `totalExecutionEventCount` (`ChatRunRegistry.java:232`) and increments it before eviction (`ChatRunRegistry.java:1049-1055`), but `RunOutcomeView` exposes only `executionEvents`, not the total or omitted count (`ChatRunRegistry.java:95-114`, `1933-1953`). The streaming controller copies `runContext.executionEventsTrace()` into `chat.execution.events.v1` and adds completion (`ChatApiController.java:4382-4386`). `AnswerExecutionTrace` then computes total and omitted counts from the size of that already compacted input (`AnswerExecutionTrace.java:389-394`). Therefore, with 100 accepted events, a 64-row server ledger and a 16-row receipt cannot represent the truthful `omitted=84` without a new authoritative counter path.

### F04 — Byte-budget trimming can drop the opening milestone (HIGH)

When encoded JSON exceeds the byte cap, capture first removes optional facts and stage rows, then uses `receipt.executionEvents().subList(1, receipt.executionEvents().size())` (`AnswerExecutionTrace.java:401-418`). Java `subList(1, size)` excludes index 0, so this path discards the opening row even though the row-limit compaction comment says the first event is preserved (`AnswerExecutionTrace.java:475-480`). If pressure remains, all searches/tools/model attempts/execution rows can be cleared (`AnswerExecutionTrace.java:419-428`). `encode()` enforces the 8192-byte bound before Base64 URL encoding (`AnswerExecutionTrace.java:943-947`).

### F05 — The 16-row receipt projection is first+tail, not priority-aware (MEDIUM)

Rows are sanitized against the existing allowed event enum and safe path/narration rules (`AnswerExecutionTrace.java:433-473`; `ChatStreamEvent.java:366-376`, `431-452`). After validation, however, the projection is just first row plus latest fifteen (`AnswerExecutionTrace.java:475-480`). This preserves recency but not semantic importance.

### F06 — Browser eviction and dedupe interact badly (HIGH)

The browser uses the same `splice(1, 1)` policy (`chat-progress-view.js:125-128`). Its dedupe key is inserted before eviction (`chat-progress-view.js:119-124`) and never removed. A locally evicted pinned milestone therefore cannot be re-admitted from a later restored receipt because `recordExecutionSignal` exits on the stale key. `restoreExecutionEvents` and `renderCompletedExecutionLedger` both merge rows through this same path (`chat-progress-view.js:605-633`).

### F07 — Trace-only rows can share SSE sequence numbers (MEDIUM)

Trace-only observations intentionally do not advance `nextFrameSeq` or `firstAvailableSeq`; they use `lastEventSeq` when present (`ChatRunRegistry.java:974-986`). Separately, normal SSE-carried execution events receive the frame sequence under the registry gate (`ChatRunRegistry.java:1021-1030`). Therefore `seq` is a transport frame sequence, not a unique execution ordinal. Compaction must use authoritative insertion order internally, or a future additive execution ordinal/event identity, not `seq` alone.

### F08 — Omitted execution volume is invisible in the public panel (LOW)

`execution.events.totalCount` and `execution.events.omittedCount` are already allowlisted fact keys (`AnswerExecutionTrace.java:269`, `343`), but the UI label table contains `execution.events.count`, not those exact keys (`chat-progress-view.js:844`). The completed panel summarizes operations/files (`chat-progress-view.js:1112-1126`) without an explicit “N earlier execution events omitted” line.

### F09 — Existing event types are sufficient (INFO)

All twelve types needed for the requested pin set already exist in the backend wire enum (`ChatStreamEvent.java:366-369`) and the browser enum (`chat-progress-view.js:60-64`). Backend construction sanitizes actor/code/path/narration and rejects forbidden path shapes (`ChatStreamEvent.java:378-415`, `431-452`). Compaction can therefore be implemented as a post-sanitization retention concern without relaxing the security contract.

### F10 — Logical facts and delivered frames are distinct (MEDIUM)

D07 already identified that the controller stamps before `sink.tryEmitNext` and discards the offer result, so a failed offer can leave trace/cursor effects without delivered frames (`docs/ops/codex-chat-engine-20261206/workers/d07-agent-tool-multiagent-hooks.md:17`, `27`; `ChatApiController.java:3517-3520`). The registry is thus the authoritative logical journal, while the replay sink is transport evidence. Compaction design must reconcile them explicitly rather than treating them as equivalent.

## 5. Design: milestone-preserving priority-bounded compaction

### 5.1 Pin set / 고정 대상

Exactly these event types are pinned:

`TASK_STARTED`, `PLAN_UPDATED`, `EVIDENCE_FOUND`, `FILE_CHANGED`, `VALIDATION_COMPLETED`, `TASK_COMPLETED`, `TASK_CANCELLED`, `TOOL_FAILED`

The remaining current types are nonpinned operational detail: `SEARCH_STARTED`, `TOOL_STARTED`, `TOOL_COMPLETED`, `VALIDATION_STARTED`. This split covers the existing twelve-type enum (`ChatStreamEvent.java:366-369`).

“Pinning” cannot mean unlimited retention inside a finite cap. It means pinned types are always preferred over nonpinned types, anchors are never sacrificed while rows exist, repeated pinned groups are compressed deterministically, and any unavoidable pinned loss is visible through `omittedExecutionEventCount`.

### 5.2 Counters

| Field | Meaning |
| --- | --- |
| `totalExecutionEventCount` | Valid execution events accepted by the authoritative server ledger before retention. |
| `retainedExecutionEventCount` | Rows present in the current projection. |
| `omittedExecutionEventCount` | `totalExecutionEventCount - retainedExecutionEventCount`; monotonic for one run. |

Recommended outward mapping:

- `RunOutcomeView`: additive `totalExecutionEventCount` and `omittedExecutionEventCount` beside `executionEvents` (`current shape: ChatRunRegistry.java:95-114`).
- Trace input: pass authoritative `chat.execution.events.totalCount` and `.omittedCount` beside `chat.execution.events.v1` (`current input creation: ChatApiController.java:4382-4386`).
- Encoded receipt facts: continue using `execution.events.totalCount` / `execution.events.omittedCount` because they are already allowlisted typed facts (`AnswerExecutionTrace.java:269`, `343`).
- Live snapshot/backfill and browser state: use camelCase `totalExecutionEventCount` / `omittedExecutionEventCount`.
- Browser display count: `serverOmittedExecutionEventCount + localOmittedExecutionEventCount`, avoiding double-counting rows already represented upstream.

### 5.3 Priority model

| Rank | Class | Retention rule |
| --- | --- | --- |
| P0 | Anchors | First `TASK_STARTED` and latest terminal `TASK_COMPLETED`/`TASK_CANCELLED`. Never evict while any rows are retained. |
| P1 | Outcome-critical | `TOOL_FAILED`, `VALIDATION_COMPLETED`; latest per `operationIdHash`/actor. |
| P2 | Mutation | `FILE_CHANGED`; latest per `targetPath`, while preferring distinct-file coverage. |
| P3 | Plan/evidence | `PLAN_UPDATED`, `EVIDENCE_FOUND`; first+latest plan update and latest evidence per actor/operation. |
| P4 | Nonpinned detail | `SEARCH_STARTED`, `TOOL_STARTED`, `TOOL_COMPLETED`, `VALIDATION_STARTED`; use only spare capacity. |

### 5.4 Deterministic algorithm

1. Sanitize first. Compaction operates only on valid `ExecutionEventSignal`/projected rows and never widened payload allowlists (`ChatStreamEvent.java:378-415`).
2. Append in authoritative arrival order and increment `totalExecutionEventCount` before retention. Do not use SSE `seq` as unique identity because trace-only rows can share it (`ChatRunRegistry.java:974-986`).
3. If the layer is within cap, retain everything.
4. When over cap, preserve pinned rows ahead of nonpinned rows. Evict oldest nonpinned rows in this order: started rows with a retained terminal counterpart, routine successful `TOOL_COMPLETED`, then unpaired started rows.
5. Compress repeated pinned groups deterministically: latest `EVIDENCE_FOUND` per actor/operation; first plus latest `PLAN_UPDATED`; latest `FILE_CHANGED` per target path; latest `VALIDATION_COMPLETED` per operation/actor; latest `TOOL_FAILED` per operation/actor.
6. If compressed pinned rows still exceed the cap, protect P0 anchors and prefer type diversity. Drop oldest instances from the most numerous lower-priority pinned class in P3→P2→P1 order, retaining at least one representative of each present type when capacity permits.
7. Fill remaining capacity with the newest nonpinned rows that explain retained outcomes, then restore original relative order for display.
8. Recompute `omittedExecutionEventCount` after every pass as authoritative total minus final retained rows. It must never decrease or reset during restore/replay.

## 6. Layer-specific contract

### 6.1 `ChatRunRegistry` logical ledger (64)

- Replace hardcoded `remove(1)` with the shared compactor (`current code: ChatRunRegistry.java:1049-1055`).
- Recommended config: `chat.execution.ledger-capacity`, default 64, minimum 8, maximum 256. This is additive; it does not alter `chat.resume.replay-capacity`.
- Expose total/omitted counters in `RunOutcomeView` and in the trace projection consumed by the controller (`current projection: ChatRunRegistry.java:1933-1953`).

### 6.2 SSE replay (512 frames)

Do **not** make the Reactor replay buffer itself milestone-aware. Its job is transport continuity for tokens, statuses, terminal frames, and execution frames. Replacing it with type-aware eviction could damage partial answer recovery. Instead:

1. Keep `chat.resume.replay-capacity:512` semantics unchanged (`ChatRunRegistry.java:360-362`).
2. On full attach or `cursorGap`, after the mandatory session capability frame and before live continuation, emit a bounded execution-ledger snapshot containing compacted rows, `totalExecutionEventCount`, and `omittedExecutionEventCount`.
3. Keep `resume_gap` as the signal for missing transport frames (`ChatRunRegistry.java:824-833`). The snapshot must not claim missing tokens/statuses were recovered; it only restores logical execution milestones.

### 6.3 `AnswerExecutionTrace` (16 rows, 8192 bytes)

- Use authoritative registry total/omitted inputs instead of deriving totals from compacted input rows (`current defect: AnswerExecutionTrace.java:389-394`).
- Apply the same priority compactor to the 16-row receipt before encoding.
- Fix the byte-pressure ordering conceptually: never remove index 0 through `subList(1, size)` (`current defect: AnswerExecutionTrace.java:410-418`).
- Byte-pressure degradation ladder:
  1. remove optional phase facts;
  2. remove optional stage rows;
  3. strip optional narration from nonterminal rows;
  4. compact nonpinned execution rows;
  5. compress pinned groups;
  6. reduce to P0/P1 milestones if necessary;
  7. as a last resort clear rows but preserve truthful total/omitted counters.
- Keep the existing 8192-byte UTF-8 JSON limit and 10,923-character encoded reject guard (`AnswerExecutionTrace.java:943-956`).

### 6.4 `chat-progress-view.js` browser ledger (64)

- Mirror the server compactor as a defensive browser-side bound.
- Maintain separate server and local omitted counters; an authoritative snapshot/receipt replaces the server baseline.
- Bound dedupe/tombstone state. Do not keep every `seenKeys` entry forever (`current behavior: chat-progress-view.js:119-128`). A bounded tombstone cache can suppress immediate duplicates without permanently blocking reconciliation.
- Render the omitted line in live and completed sections, e.g. `이전 실행 이벤트 37건 생략` / `37 earlier execution events omitted`.
- Continue rendering only bounded text and existing allowlisted fields (`chat-progress-view.js:86-111`).

## 7. Invariants

1. `omittedExecutionEventCount >= 0` and monotonic per run.
2. If any execution rows survive, first `TASK_STARTED` and terminal `TASK_COMPLETED`/`TASK_CANCELLED` survive when they existed.
3. No compactor fabricates events, delivery, validation verdicts, counts, or file mutations.
4. Compaction is post-redaction and never reintroduces raw prompts, tool payloads, absolute paths, secrets, or private reasoning (`security contract: ChatStreamEvent.java:346-349`).
5. The 512-frame transport replay bound and the 64-event logical ledger bound remain separate.
6. The 16-row receipt is a projection of the authoritative server ledger, not the source of truth for total volume.
7. `seq` remains an SSE frame sequence; it is not a unique execution identity (`ChatRunRegistry.java:974-986`, `1021-1030`).

## 8. Required test matrix for implementation

| Test | Input | Required result |
| --- | --- | --- |
| T01 registry routine overflow | 1 `TASK_STARTED` + 32 tool start/complete pairs + `FILE_CHANGED` + `VALIDATION_COMPLETED` + `TASK_COMPLETED` = 68, cap 64 | all pinned milestones retained; `omittedExecutionEventCount=4`; omitted rows nonpinned |
| T02 pinned overflow | `TASK_STARTED` + 70 distinct `FILE_CHANGED` + `TASK_COMPLETED`, cap 64 | anchors retained; deterministic file subset; counter equals total minus retained |
| T03 total propagation | 100 valid server events, 64 server rows, 16 receipt rows | receipt facts report total 100 and omitted 84, not values inferred from 64 |
| T04 byte-pressure pinning | oversized receipt with start, middle milestones, completion | if any rows survive, start+terminal survive; if cleared, omitted equals total |
| T05 replay gap backfill | >512 mostly token frames, old `Last-Event-ID` | `resume_gap` plus ledger snapshot with pinned milestones and omitted count |
| T06 UI restore reconciliation | local eviction followed by authoritative receipt/snapshot | pinned row can be reconciled without duplicate render; count is server+local without double count |

Implementation verification should be focused only: Java compactor unit tests, browser VM tests, and one integration test proving counter propagation. No product tests were run for this audit because no product source was changed.

## 9. Adoption notes / 채택 시 결정

- **Decision 1:** transport replay and logical execution retention stay separate. This avoids weakening token recovery while fixing milestone recovery.
- **Decision 2:** `omittedExecutionEventCount` is the canonical live/runtime field name; encoded receipt facts retain the existing dotted names for compatibility.
- **Decision 3:** pinning is priority, not unlimited retention. Finite caps require deterministic pinned-group compression and truthful omitted counts.
- **Decision 4:** compaction belongs after sanitization. It must not become a reason to widen the public event schema.
- **Decision 5:** trace-only ordering needs insertion order or a future additive execution ordinal. Do not overload SSE frame `seq`.

## 10. Audit verdict

현재 구현은 Wave 1의 기본 실행 이벤트 파이프라인을 갖추고 있고 라이브 증거도 존재하지만(`FINAL_CAMPAIGN_REPORT.md:112-117`, `127-134`), long-running 또는 tool-heavy run에서는 milestone 손실과 omitted count 부정확이 구조적으로 발생할 수 있다. 이 문서와 `findings.json`은 구현 없이 후속 wave가 적용할 수 있는 계약, 우선순위, 테스트 벡터를 제공한다.

**English verdict.** The current implementation is functional for ordinary runs, but its retention semantics are not priority-bounded. The recommended contract preserves milestones deterministically, separates transport replay from logical execution history, and makes omission volume explicit instead of silently losing audit evidence.
