# W2-D15 — Browser Reload Incremental Cursor & /state Failure Rendering Audit

- **상태 / Status:** 정적 감사 완료 / static audit complete — product source diff 0
- **기준 / Base:** `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- **기계 판독 companion:** `var/codex-chat-poc/wave2/w2-d15-reload-cursor-resume-ui/findings.json`
- **보조 스캔:** `data/agent-handoff/devin-sub/20261206-100152-devin-15-browser-reload-incremen-bf6c0d/static_scan.json`
- **NOT_RUN:** 브라우저 실행, Gradle, lens visual verify, MRBD visual gate — 제품 소스/UI 파일을 변경하지 않은 읽기 전용 감사이므로 해당 검증 범위가 아니다.

## 1. 결론 요약 (한국어)

`/state`는 이제 `firstAvailableSeq`, `lastEventSeq`, `terminalSeq`, `terminalCategory`, `terminalCause`, `failureCategory`, `totalExecutionEventCount`, `omittedExecutionEventCount`를 노출한다(`ChatApiController.java:2622-2630`). 서버 attach도 `Last-Event-ID`/`afterSeq`를 검증하고 registry delta/gap replay를 지원한다(`ChatApiController.java:3044-3049`, `ChatRunRegistry.java:871-894`). 그러나 `chat.js`의 reload/transport-loss 복구 경로(특히 `chat.js:2206-2464`)는 이 계약을 아직 소비하지 않는다.

핵심 결론은 세 가지다.

1. **transport-loss 복구는 증분 커서를 전혀 보내지 않는다.** 복구 직전 부분 DOM을 지우고(`chat.js:2433-2438`), attach payload에 `afterSeq`가 없으며(`chat.js:2452-2458`), 실제 `Last-Event-ID` 헤더는 `payload.afterSeq`가 양수일 때만 생성된다(`chat.js:9350-9354`).
2. **F5 reload에서 `lastEventSeq`만 저장해 증분 재개하는 것은 안전하지 않다.** 현재 sessionStorage에는 `sessionId`, `runToken`, `understandingRequested`만 있다(`chat.js:977-980`). reload는 DOM과 `assistant.dataset.lastEventSeq`를 파괴하므로, 커서만 있으면 생략된 token prefix를 복원할 수 없다. 따라서 현재 reload의 full replay는 naive incremental보다 안전하지만, 명시적 replay-mode 계약으로 정리되지 않았다.
3. **`/state` 실패 메타데이터는 사용자-facing 실패 렌더링에 사용되지 않는다.** `terminalCategory`/`terminalCause`는 progress ledger restore 인자로만 전달되고(`chat.js:2274-2278`, `2407-2411`, `2443-2447`), `failureCategory`는 `chat.js`에 한 번도 나타나지 않는다(static scan, `chatJsWholeFileOccurrences.failureCategory=[]`). terminal SSE frame이 evicted/absent이면 EOF는 여전히 `exact_run_transport_eof`로 분류된다(`chat.js:9562-9567`).

## 1E. Executive summary (English)

The server-side replay and state contract is mostly present: `/state` exposes the replay window, terminal facts, failure metadata, and execution ledger counts (`ChatApiController.java:2622-2630`), while exact attach accepts a validated cursor (`ChatApiController.java:3044-3049`, `ChatRunRegistry.java:871-894`). The browser recovery paths do not consume that contract cleanly. Transport-loss recovery always uses full retained replay after clearing the partial DOM. Browser reload has no persisted render checkpoint, so a cursor-only optimization would be unsafe. The client stores only a highest seen SSE id, not a contiguous watermark. Finally, terminal failure metadata from `/state` does not drive the authoritative failure UI when terminal SSE evidence is absent or evicted.

## 2. 재사용한 Wave evidence

- Wave 1 `SSE-02`는 reload/transport-loss attach가 `afterSeq`를 공급하지 않고 typed execution event 외 replay dedupe가 없다는 결함을 이미 식별했다(`workers/d04-session-recovery-isolation-audit.md`, “SSE-02”). 본 감사는 현재 코드 기준으로 남은 browser seam만 갱신한다.
- W2-D03은 consumer 모드를 `FULL_REPLAY`, `DELTA`, `GAP_SNAPSHOT`, `CURSOR_INCOMPARABLE`로 구분하라고 명세했다(`wave2/w2-d03-cluster-cursor-protocol.md:122-125`). `chat.js`에는 아직 이 상태기계가 없다.
- W2-D07은 transport replay gap과 execution-ledger compaction을 혼동하지 말라고 요구했다(`wave2/w2-d07-priority-event-retention.md:14`). 현재 UI는 omitted execution count를 표시하지만 server/client omission reconciliation은 아직 정확하지 않다.

## 3. 현재 서버 계약 / Current server contract

| Field or behavior | Current evidence | Audit meaning |
|---|---|---|
| `firstAvailableSeq` | `ChatApiController.java:2622`; physical retained-head update at `ChatRunRegistry.java:1213-1224` | replay window의 하한. client cursor 검증에 필요하다. |
| `lastEventSeq` | `ChatApiController.java:2623`; commit-on-emit high-water at `ChatRunRegistry.java:1196-1202` | owner high-water mark. client가 아직 받지 않은 프레임의 상한이다. |
| `terminalSeq` / `terminalEventCount` | `ChatApiController.java:2624`, `2620` | terminal frame이 window에 남아 있는지 판별하는 데 필요하다. |
| `terminalCategory` / `terminalCause` | `ChatApiController.java:2626-2627` | coarse category + exact cause의 authoritative pair로 사용해야 한다. |
| `failureCategory` | `ChatApiController.java:2628` | 현재는 `terminalCause`의 alias이며 coarse category가 아니다. |
| `totalExecutionEventCount` / `omittedExecutionEventCount` | `ChatApiController.java:2629-2630` | execution-ledger compaction facts이며 SSE transport frame loss와 다르다. |
| cursor attach | `ChatApiController.java:3044-3049`, `5108-5118`; `ChatRunRegistry.java:871-894` | server는 delta/gap을 지원한다. 통합 테스트는 seq 3 이후 frame 4와 cursor 999의 `resume_gap`을 확인한다(`CodexExecutionEngineIntegrationTest.java:84-113`). |

## 4. 확인된 결함 / Confirmed findings

| ID | Severity | Finding | Required correction |
|---|---|---|---|
| W2D15-F1 | HIGH | Transport-loss recovery does not send `afterSeq`: partial DOM is cleared (`chat.js:2433-2438`), attach omits the cursor (`chat.js:2452-2458`), and the header exists only when `payload.afterSeq` is positive (`chat.js:9350-9354`). | Build a contiguous exact-run watermark, validate it against `/state` window fields, preserve DOM for DELTA, and reset exactly once for FULL/GAP snapshot. |
| W2D15-F2 | HIGH | Reload cannot safely become incremental with current persistence: sessionStorage lacks cursor/render checkpoint (`chat.js:977-980`), and reload attach has no cursor (`chat.js:2285-2291`). | Treat reload as explicit FULL_SNAPSHOT unless a bounded render checkpoint or server aggregate snapshot exists. Never persist `lastEventSeq` alone as a reload cursor. |
| W2D15-F3 | HIGH | Browser sequence tracking is only a high-water mark: positive ids are accepted when `incomingSeq >= prevSeq` (`chat.js:9482-9487`) and rendering does not enforce contiguity or duplicates (`chat.js:9489-9490`). | Implement per-run `contiguousSeq`, `highestSeenSeq`, `replayMode`, duplicate drop, session-control exception, and gap transition. |
| W2D15-F4 | HIGH | `/state` terminal failure metadata is not authoritative in UI recovery: terminal metadata is only passed to progress restore (`chat.js:2274-2278`, `2407-2411`, `2443-2447`); EOF becomes `exact_run_transport_eof` (`chat.js:9562-9567`); resume catch classifies the local error (`chat.js:2297-2301`). | If terminal SSE evidence is absent/evicted but `/state` has terminal cause data, render the exact mapped failure instead of a fresh generic transport failure. |
| W2D15-F5 | MEDIUM | `failureCategory` is an alias of `terminalCause` (`ChatApiController.java:2628`), not a coarse category; `chat.js` and focused tests do not consume it (`rg failureCategory ... -> exit 1`). | Either implement the documented coarse enum or declare it a legacy alias and use `terminalCategory`+`terminalCause` as authoritative. |
| W2D15-F6 | MEDIUM | `omittedExecutionEventCount` is displayed, but server/browser omission reconciliation is unproven: local evictions are separate (`chat-progress-view.js:151-165`) while display uses `max(server,local)` (`chat-progress-view.js:214`); `totalExecutionEventCount` is unused in the client (`rg totalExecutionEventCount ... -> exit 1`). | Carry total/window/snapshot identity and reconcile row identity. Keep copy explicit that this is execution-ledger compaction, not SSE frame loss. |

## 5. 상세 감사 / Detailed audit

### 5.1 Reload path (`chat.js:2206-2326`)

1. `/state`는 exact run identity로 조회된다(`chat.js:2226-2230`).
2. persisted current run이면 final answer를 복원하고 recovery ACK를 보낸다(`chat.js:2232-2244`). 이 분기는 cursor가 필요 없다.
3. 비영속 running/committing/cancelling/done/cancelled run은 attach 대상으로 본다(`chat.js:2248-2254`).
4. execution ledger는 preload된다(`chat.js:2271-2279`). 이것은 Wave 1 `RELOAD-01`의 일부 개선이다.
5. 그러나 `firstAvailableSeq`, `lastEventSeq`, `terminalSeq`, `failureCategory`는 읽지 않고, attach도 cursor 없이 연다(`chat.js:2285-2291`). 정적 스캔에서 `chat.js` 전체의 `firstAvailableSeq`와 `failureCategory` occurrence는 0건이다(`static_scan.json:22-41`).

**판정:** 현재 reload에서는 full retained replay가 유일한 안전한 answer reconstruction이다. 다만 그것이 명시적 FULL_SNAPSHOT으로 표시되지 않고, retained window가 잘렸을 때 사용자-facing gap 신호도 없다.

### 5.2 Transport-loss path (`chat.js:2328-2464`)

1. 복구는 `/state`를 5초 제한으로 조회한다(`chat.js:2360-2377`).
2. persisted final이면 answer와 ledger를 복원하고 ACK한다(`chat.js:2379-2422`).
3. 비영속 attach에서는 snapshot을 저장한 뒤 bubble을 비운다(`chat.js:2431-2438`). 이는 full replay 중복을 피하기 위한 conservative reset이다.
4. 그러나 attach는 cursor 없이 열린다(`chat.js:2452-2458`). 실제 네트워크 헤더는 `payload.afterSeq`가 있어야만 만들어진다(`chat.js:9350-9354`).
5. 실패 시 저장한 partial snapshot을 복원한다(`chat.js:2459-2462`). 이는 full-replay fallback으로는 유효하지만 delta recovery는 아니다.

**판정:** 서버 delta 능력은 존재하지만 browser consumer는 이를 사용하지 않는다. 부분 DOM 보존형 `afterSeq` 연결은 여전히 미구현이다.

### 5.3 Failure rendering and terminal EOF

1. `/state` failure metadata는 progress restore의 meta 인자로만 전달된다(`chat.js:2274-2278`, `2407-2411`, `2443-2447`).
2. progress view는 `terminalCause`와 `terminalCategory`를 ledger 필드에 저장하지만(`chat-progress-view.js:753-756`), visible digest의 cancelled/detached flags는 execution event 내용에서 유도된다(`chat-progress-view.js:209-214`, `265-266`, `343-366`).
3. attach EOF에 terminal event가 없으면 exact run은 `exact_run_transport_eof`가 된다(`chat.js:9562-9567`).
4. resume catch는 `/state` terminal cause를 다시 읽지 않고 local error를 분류해 실패 UI를 만든다(`chat.js:2297-2301`).

**판정:** terminal frame이 replay window 밖이거나 생성되지 않은 경우, 서버가 이미 알고 있는 실패 원인과 다른 generic transport/resume failure가 표시될 수 있다. `terminalSeq >= firstAvailableSeq && terminalSeq <= lastEventSeq` 및 `terminalEventCount`를 사용해 terminal wire evidence 유무를 판별해야 한다.

### 5.4 `failureCategory` wire semantics

`/state`는 `terminalCategory`와 `terminalCause`를 각각 노출하면서(`ChatApiController.java:2626-2627`), `failureCategory`에는 `terminalCause`를 그대로 넣는다(`ChatApiController.java:2628`). 따라서 이름만 보고 coarse enum으로 소비하면 안 된다. 클라이언트 구현 전에 서버 계약을 coarse enum으로 정정하거나, legacy alias라고 명시하고 `terminalCategory`+`terminalCause`를 authoritative pair로 삼아야 한다.

### 5.5 Execution omission count

긍정적으로, 세 복구 경로 모두 `executionEvents`와 `omittedExecutionEventCount`를 preload한다(`chat.js:2271-2279`, `2404-2412`, `2440-2448`). 그러나 UI는 server omission과 browser-local omission을 `max()`로 합성한다(`chat-progress-view.js:214`). 두 집합은 overlap할 수도 disjoint할 수도 있으므로 이 값은 authoritative total이 아니다. `totalExecutionEventCount`는 `/state`에 있지만 client는 사용하지 않는다.

## 6. 권장 client replay state machine

| Mode | Condition | Wire behavior | Render behavior |
|---|---|---|---|
| FULL_SNAPSHOT | usable local render checkpoint가 없음, 일반 F5 reload, integrity reset | `afterSeq` 생략 또는 normalized 0 | assistant/ledger를 한 번만 clear 또는 새로 만들고 retained replay를 snapshot으로 적용 |
| DELTA | contiguous local watermark `w`가 있고 `firstAvailableSeq - 1 <= w <= lastEventSeq` | `Last-Event-ID: w` / `afterSeq=w` | partial DOM 보존, `seq > w`만 적용, session frame은 idempotent control로 처리 |
| GAP_SNAPSHOT | `w < firstAvailableSeq - 1` 또는 owner high-water와 비교 불가 | `resume_gap` 처리 또는 preclassified full snapshot | answer/ledger checkpoint를 정확히 한 번 reset한 후 snapshot 적용 |
| CURSOR_INCOMPARABLE | `w > lastEventSeq` 또는 positive cursor인데 `lastEventSeq == 0` | gap으로 fail closed | continuity가 증명되지 않았으므로 delta 적용 금지 |
| TERMINAL_FAILURE_SNAPSHOT | terminal wire evidence absent/evicted + `/state` terminal cause present | EOF를 신규 transport failure로 재분류하지 않음 | exact failure notice 렌더, partial output 보존 여부는 terminal contract대로 처리 |

Consumer watermark 규칙: duplicate `seq`는 first-wins drop, 정상 DELTA는 `seq == contiguousSeq + 1`만 contiguous로 인정, unsequenced keepalive/`resume_gap`은 watermark를 바꾸지 않음, session frame은 control exception으로 본다.

## 7. Focused acceptance plan for the future implementation

1. Node/VM fixture: transport detach after seq 3, `/state first=1,last=4` → attach header `Last-Event-ID: 3`, partial text preserved, only seq 4 applied.
2. Node/VM fixture: cursor older than `firstAvailableSeq - 1` → exactly one snapshot reset, no duplicated tokens, `resume_gap` recorded as control not content.
3. Browser reload without render checkpoint → full snapshot; no attempt to use server `lastEventSeq` as a cursor; if `firstAvailableSeq > 1`, visible replay-window notice is honest.
4. Terminal frame evicted fixture (`terminalSeq < firstAvailableSeq` or `terminalEventCount=0`) → `/state` cause-driven exact failure UI, no generic `exact_run_transport_eof` misclassification.
5. Ledger fixture with server omitted rows plus browser-local eviction → reconciled count backed by total/window identity; UI copy says execution-ledger compaction.
6. Contract test: `failureCategory` is either true coarse enum or documented legacy alias; no ambiguous middle state.

## 8. Verification performed in this audit

| Check | Result | Evidence |
|---|---|---|
| Static source scan | PASS | `python -B - <inline scanner> -> exit 0`; artifact `data/agent-handoff/devin-sub/20261206-100152-devin-15-browser-reload-incremen-bf6c0d/static_scan.json` |
| findings JSON syntax | PASS | `python -B -m json.tool var/codex-chat-poc/wave2/w2-d15-reload-cursor-resume-ui/findings.json -> exit 0` |
| `failureCategory` client/test use probe | PASS absence confirmed | `rg -n "failureCategory" main/resources/static/js src/test/js src/test/java/com/example/lms/api/CodexExecutionEngineIntegrationTest.java -> exit 1` |
| `totalExecutionEventCount` client use probe | PASS absence confirmed | `rg -n "totalExecutionEventCount" main/resources/static/js/chat.js main/resources/static/js/chat-progress-view.js -> exit 1` |
| Product runtime/browser/Gradle | NOT_RUN | 제품 소스 변경이 없는 정적 감사 |
| Lens visual / MRBD visual gate | NOT_RUN | 해당 UI 파일 변경 없음 |
