# W2-D14 Completed vs In-Flight Subtasks & Commander Synthesis Cards

- Task: `devin-14-completed-vs-in-flight-dfb073`
- Base: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- Mode: **audit + design only**. Product Java/JS/HTML/CSS sources were read-only; no implementation is included.
- Machine-readable companion: [findings.json](../../../../var/codex-chat-poc/wave2/w2-d14-subtask-synthesis-cards/findings.json)

## 1. 결론 / Executive conclusion

현재 `/chat` 실행 UI는 redacted execution event를 안전하게 정제·정렬하고 `createElement`/`textContent`로 렌더링하는 좋은 기반을 갖고 있다(`chat-progress-view.js:87-113`, `120-174`, `927-940`). 그러나 **완료·진행 중·선택 재처리 하위 작업과 총괄 합성 결과를 사용자가 한눈에 구분하기 위한 상태 모델과 카드 계약은 아직 없다.** 특히 실제 서버 합성 actor는 `agent:judge-merge`이지만 라이브 UI는 `agent:synthesis`를 찾고(`MultiAgentRunService.java:273-275`, `chat-progress-view.js:421-427`), 스키마가 허용하는 `RUNNING`/`PARTIAL` 라벨과 스타일이 없으며(`ChatStreamEvent.java:370-371`, `chat-progress-view.js:65-69`, `chat-orchestration.css:826-838`), 재처리 카운트는 완료/진행 중과 상호배타적이지 않다(`chat-progress-view.js:269-287`).

**English.** The correct design is state-first, not retry-first: primary lanes must represent the latest lifecycle (`completed`, `running`, `attention`), while selective retry is orthogonal lineage shown by a persistent dashed treatment, a text chip and attempt metadata. One shared commander synthesis card must be driven by the production `agent:judge-merge`/`MERGED` contract. Zero layout shift should be measurable: no horizontal overflow and no x/width/outer-height movement during event-driven transitions at 390px and 1280px; user-initiated disclosure expansion is not background layout noise.

## 2. Evidence base

| Evidence | SHA-256 / anchor |
| --- | --- |
| `main/resources/static/js/chat-progress-view.js` | `5d4fb92a57884102e204089b6b2030d00ac04f08221988571e010204841c4b23`; event/order/digest/render anchors `60-69`, `87-174`, `198-289`, `323-433`, `769-855`, `927-940` |
| `main/resources/static/css/chat-orchestration.css` | `ab698fc5bed8e2a56f819aa2ef414a49fff80d91cb1fc885a0adc91bce9e9368`; responsive/execution anchors `634-729`, `769-880` |
| `main/resources/static/css/chat-workspace.css` | `69b121e34544e8b074226776b17d0e6e1a6c1969c5cb353943d381f98f3ed7c8`; theme/progress grid anchors `1-75`, `258-324` |
| `main/java/com/example/lms/dto/ChatStreamEvent.java` | `a35d8c032add8836a0c788d8dadf66abf1d59fbf51e5791778eeed5bed8548e0`; signal schema/lifecycle anchors `346-384` |
| `main/java/com/example/lms/agent/roster/MultiAgentRunService.java` | `296e0b81f815cfdb9193b691716d87484605a0688a5d711372b967509f59e962`; producer anchors `128-170`, `194-248`, `251-292` |
| Wave 1 reuse | D07 hook contract (`workers/d07-agent-tool-multiagent-hooks.md:21-31`); D08 UI mount/responsive audit (`workers/d08-frontend-progress-trace-ui-audit.md:18-26`); final implementation/verification summary (`FINAL_CAMPAIGN_REPORT.md:47-55`, `73-79`, `105-112`) |

## 3. Current implementation audit

### 3.1 Signal and digest model

1. The wire schema permits `PLANNED`, `STARTED`, `RUNNING`, `WAITING`, `COMPLETED`, `PARTIAL`, `FAILED`, `CANCELLED`, `SKIPPED` (`ChatStreamEvent.java:370-371`). The browser label map omits `RUNNING` and `PARTIAL` (`chat-progress-view.js:65-69`).
2. The browser digest stores operation state, verdict, duration and evidence count, but no explicit attempt index, retry parent, adoption disposition or synthesis role (`chat-progress-view.js:227-247`). The wire schema likewise has no such fields (`ChatStreamEvent.java:351-365`).
3. Retry inference is historical and narrow: a new operation is marked retried only when an earlier operation for the same actor is `FAILED` or `SKIPPED` (`chat-progress-view.js:239-245`). `PARTIAL` preservation followed by a narrower retry is invisible.
4. Counting is not mutually exclusive. Retried actors increment `retried`, may also increment `inFlight`, and retried successes enter `adoptedActors` without incrementing `completed`; terminal `SKIPPED`/`CANCELLED` actors are not counted in `failed` (`chat-progress-view.js:269-287`).
5. Production emits successful worker states as `COMPLETED` or `PARTIAL`, failures/skips through `TOOL_FAILED`, and judge synthesis as `agent:judge-merge` with verdict `MERGED` (`MultiAgentRunService.java:213-221`, `241-248`, `273-289`).

### 3.2 Rendering and visual contract

1. Live rendering summarizes counts in one details summary, renders actor pills, and writes operation rows as plain text (`chat-progress-view.js:349-432`). Completed rendering uses a separate `.chat-codex-mechanism-ledger` with different synthesis visibility rules (`chat-progress-view.js:795-855`).
2. The live synthesis row appears when at least two adopted actors exist or `agent:synthesis` is present (`chat-progress-view.js:421-427`). Production uses `agent:judge-merge`, so the actual commander can be missed; the focused test uses synthetic `agent:synthesis` and does not catch this (`chat-codex-execution-ui.test.cjs:409-422`).
3. `detailRow` creates only `dt`, `dd` and `span` nodes (`chat-progress-view.js:927-940`). There is no machine-targetable `[data-codex-synthesis-card]`, `[data-codex-subtask-board]`, lane or row hook. CSS absence probes for those hooks exited 1.
4. Existing CSS styles only `STARTED`, `FAILED`/`CANCELLED`, and dashed retry. There is no visual state for `COMPLETED`, `PARTIAL`, `RUNNING`, `WAITING`, `PLANNED` or `SKIPPED` (`chat-orchestration.css:813-838`).
5. The generic execution `dl` styles are text-oriented and do not define cards, stable lanes, fixed order, internal overflow or synthesis geometry (`chat-orchestration.css:839-862`). The `390px` media block adjusts only padding/font size (`chat-orchestration.css:863-872`).
6. The workspace already provides useful constraints—light/dark variables, grid `minmax(0,1fr)`, min/max inline containment, wrapping pills and reduced-motion handling (`chat-workspace.css:1-75`, `262-324`; `chat-orchestration.css:634-644`, `702-723`)—but forced-colors rules do not cover actor pills or any future card components (`chat-orchestration.css:724-767`).

## 4. Findings / 발견

### W2D14-F1 — HIGH: production commander synthesis does not match the live trigger

The actual merge producer emits `agent:judge-merge` + `MERGED` (`MultiAgentRunService.java:273-275`), while the live browser checks `agent:synthesis` (`chat-progress-view.js:421-427`). The test's synthetic `agent:synthesis` event is a false positive (`chat-codex-execution-ui.test.cjs:409-422`). **Required:** detect `agent:judge-merge`/`MERGED` first, keep `agent:synthesis` only as an alias, and prefer an explicit future `operationRole=COMMANDER_SYNTHESIS` if the wire contract is extended.

### W2D14-F2 — HIGH: lifecycle taxonomy is incomplete

`RUNNING` and `PARTIAL` are valid wire states (`ChatStreamEvent.java:370-371`), and D07 requires preserving `PARTIAL` (`workers/d07-agent-tool-multiagent-hooks.md:25-27`). They have no Korean label and no CSS state (`chat-progress-view.js:65-69`; `chat-orchestration.css:826-838`). **Required:** complete labels, text chips and non-color visual coding for every allowed state.

### W2D14-F3 — HIGH: current buckets cannot reconcile completed/running/retried counts

Retried successes are adopted but not counted as completed, retried running actors count in both retry and in-flight buckets, and terminal `SKIPPED`/`CANCELLED` actors are absent from failure/unadopted counts (`chat-progress-view.js:269-287`; `MultiAgentRunService.java:241-248`). **Required:** state-first primary lanes plus exact secondary lineage counts.

### W2D14-F4 — HIGH: selective retry preservation is not machine-provable

Current inference sees only prior `FAILED`/`SKIPPED` followed by another operation (`chat-progress-view.js:239-245`). It cannot prove that valid partial results were preserved or that the second operation is a true retry rather than independent work. **Required:** additive `attemptIndex`, `retryOfOperationIdHash`, `preservedEvidenceCount` and `disposition`; until then use the honest label `재처리 관측`.

### W2D14-F5 — MEDIUM: synthesis is plain text, not a card

The live and completed renderers use different conditions and content (`chat-progress-view.js:421-427`, `810-826`), and generic `detailRow` spans provide no targetable card contract (`chat-progress-view.js:927-940`). **Required:** one shared `[data-codex-synthesis-card]` component with explicit `data-synthesis-state`.

### W2D14-F6 — MEDIUM: no zero-layout-shift contract exists

The dock appears only after activity, summary text can wrap at 390px, and no stable lane geometry exists (`chat-progress-view.js:338-348`, `367-381`; `chat-orchestration.css:783-838`, `863-872`). **Required:** fixed lane order, viewport-dependent lane heights, internal overflow and in-place updates. Measure `scrollWidth<=clientWidth`, `delta x=0`, `delta width=0`, and stable outer height during event-driven transitions at 390px/1280px.

### W2D14-F7 — MEDIUM: accessibility coding is incomplete

Retry is currently only a dashed border, completion has no success treatment, and forced-colors mode omits actor pills/future cards (`chat-orchestration.css:724-767`, `813-838`). **Required:** text chip + border style + color together, forced-colors coverage, reduced-motion static rendering.

### W2D14-F8 — MEDIUM: verification does not cover the actual risk

Current tests assert text and idempotence (`chat-codex-execution-ui.test.cjs:389-434`) but not production actor matching, lane membership, lifecycle coverage or layout stability. The responsive fixture loads answer/evidence/trace scripts rather than this progress view (`directive-t07-t10-ui-contract.test.cjs:77-103`, `202-230`). **Required:** a focused browser fixture for this component at `390x844` and `1280x800`.

## 5. Recommended design / 권장 설계

### 5.1 Taxonomy: lifecycle primary, retry orthogonal

Retry is not a lifecycle. A retried subtask can be running, completed, partial or failed. Therefore use three primary lanes:

| Lane | Included states | Required presentation |
| --- | --- | --- |
| `completed` / 완료 | `COMPLETED`, `PARTIAL` | success border + explicit `완료` or `부분 완료` chip; partial never masquerades as full completion |
| `running` / 진행 중 | `PLANNED`, `STARTED`, `RUNNING`, `WAITING` | accent border + exact `계획됨/실행 중/대기` chip |
| `attention` / 확인 필요 | `FAILED`, `CANCELLED`, `SKIPPED` | attention border + exact `실패/중단/생략` chip and safe reason |

Selective retry is orthogonal lineage: dashed border + amber inline stripe + `선택 재처리` text chip + attempt number. Secondary counts must be exact: `cleanCompleted`, `partialCompleted`, `activeFirstRun`, `retryObserved`, `retryRunning`, `retryCompleted`, `failed`, `cancelled`, `skipped`, `unadopted`. This preserves the user's requested visual separation without hiding current state.

### 5.2 Shared DOM components

```text
[data-codex-subtask-board] role="group" aria-live="off"
  [data-subtask-lane="completed"]
    [data-subtask-row data-actor-id data-lifecycle data-retry data-attempt-index]
  [data-subtask-lane="running"]
  [data-subtask-lane="attention"]
[data-codex-synthesis-card data-synthesis-state="pending|ready|degraded|empty"]
```

Rules:

1. Use one component pair in both the live disclosure and the completed mechanism panel; do not fork the visual language.
2. Detect synthesis by `actorId === 'agent:judge-merge'` or `verdict === 'MERGED'`; retain `agent:synthesis` as a compatibility alias only.
3. Create skeleton lanes once, then update rows in place keyed by `actorId + operationIdHash`. Include row state/duration/evidence/reason in the render signature; do not use length-only signatures.
4. Keep `createElement`/`textContent`; no `innerHTML`, raw prompt/query/tool payload, absolute path or secret material.
5. Keep the existing single status announcer. Cards use `aria-live="off"` so every row update does not become a screen-reader interruption.
6. Preserve the existing zero-DOM-write idempotence requirement proven for identical restores (`chat-codex-execution-ui.test.cjs:425-434`).

### 5.3 Synthesis card content

The commander card is deterministic and compact:

- `총괄 합성 상태`: `대기/완료/부분 완료/건너뜀/실패` plus duration/evidence count when observed.
- `채택된 결과`: clean completed count and actor labels; use `채택` only when the producer/disposition proves adoption.
- `보존된 부분 결과`: partial count and preserved evidence count when explicit; otherwise `미관측`.
- `선택 재처리`: retried actors with current substatus (`재처리 실행 중`, `재처리 후 완료`, `재처리 실패`).
- `미채택/확인 필요`: failed/cancelled/skipped counts and safe reason codes.
- `기록 압축`: existing omitted-event count remains visible (`chat-progress-view.js:429-431`).

### 5.4 CSS and zero-layout-shift contract

1. At 1280px the board uses `repeat(3,minmax(0,1fr))`; at 390px it uses one `minmax(0,1fr)` column. Lane order never changes: completed → running → attention.
2. Lane outer height is viewport-dependent and stable; long rows use internal `overflow:auto` rather than pushing siblings. No horizontal page scrolling is allowed.
3. The closed details summary keeps its existing 44px minimum (`chat-orchestration.css:793-802`) and uses one-line metered text with the full breakdown available inside the details.
4. Cards/rows use `min-inline-size:0`, `max-inline-size:100%`, `box-sizing:border-box` and `overflow-wrap:anywhere`, extending the existing containment pattern (`chat-orchestration.css:634-644`).
5. Success/running/attention/retry are encoded by text chip, border style and color together. `prefers-reduced-motion` disables all animation; `forced-colors` covers board, lanes, rows, pills and synthesis card.
6. Measurable browser acceptance at `390x844` and `1280x800`: `scrollWidth <= clientWidth`; card `x`/`width` delta is zero; outer card height does not change during `STARTED→RUNNING→COMPLETED/PARTIAL` or `FAILED→selective retry` transitions. User-initiated details expansion is outside this event-driven metric.

## 6. Implementation slices and verification contract

1. **S1 frontend model:** extend operation records with ordering metadata, complete lifecycle labels and deterministic per-actor presentation records.
2. **S2 DOM:** add the shared subtask board and synthesis card to live/completed renderers; cover production `agent:judge-merge`.
3. **S3 CSS:** add lanes/cards, state/retry visual coding, stable geometry, 390px/1280px behavior, reduced-motion and forced-colors rules.
4. **S4 additive data contract:** if implementation authority allows, add `attemptIndex`, `retryOfOperationIdHash`, `preservedEvidenceCount`, `disposition` and explicit synthesis role. Without it, retry is labelled as inferred/observed only.
5. **S5 focused tests:** Node DOM tests for lane assignment, production actor matching, synthesis states and zero-write restore; Chromium layout tests at both viewports. No full suite is implied by this design.

## 7. Non-goals and risks

- Do not weaken `DIRECT_ANSWER` quiet mode, exact-run fencing, redaction, progressive disclosure or the no-fake-progress rule established in Wave 1 (`FINAL_CAMPAIGN_REPORT.md:47-55`).
- Do not expose raw prompts, queries, URLs, tool arguments/outputs, private reasoning, absolute paths or secrets.
- Do not hide failed/cancelled/skipped work merely because the requested headline categories are completed/running/retried.
- No product implementation, live server restart or browser verification was performed in this audit; those are implementation-phase acceptance steps.
