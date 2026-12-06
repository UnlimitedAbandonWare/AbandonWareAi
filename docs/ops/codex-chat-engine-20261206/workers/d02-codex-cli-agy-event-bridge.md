# D02 Codex CLI and Antigravity event protocol comparison

This inventory maps the concrete wire shapes that a future execution-event bridge can trust. The full structured matrix is [event_bridge_matrix.json](../../../../var/codex-chat-poc/d02-codex-cli-agy-event-bridge/event_bridge_matrix.json). The audited HEAD is `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`. This is a static protocol comparison, not a compile or live-server verdict.

## Scope and path correction

The brief names `main/java/com/example/lms/gptsearch/codex/`, but that package is absent in the live tree. The live classes are [CodexWebSearchService.java](../../../../main/java/com/example/lms/search/provider/CodexWebSearchService.java#L1) and [CodexResearchTask.java](../../../../main/java/com/example/lms/search/provider/CodexResearchTask.java#L1) under `main/java/com/example/lms/search/provider/`. The comparison therefore uses the live `search/provider` classes and records the mismatch rather than inventing the missing package.

No raw Antigravity transcript rows, prompts, tool arguments, command text, secrets, file contents, or private reasoning are reproduced. Antigravity statements are limited to the schema consumed by the local analyzers and aggregate metadata evidence.

## Wire surfaces

| Plane | Concrete wire and ownership boundary |
| --- | --- |
| Codex CLI exec JSONL | The agy bridge launches `codex exec`/`codex exec resume` with `--json`, reasoning configuration, model/profile/sandbox/output flags, prompt on stdin, and `-` as the exec target (`scripts/agy_codex_sol.py:224-275`). It stores redacted stdout lines in `events.jsonl`, stderr separately, final text in `last_message.md`, and run facts in `meta.json` (`scripts/agy_codex_sol.py:572-625`, `scripts/agy_codex_sol.py:862-948`). The backend native-search lane instead uses `codex -a never exec --json --ephemeral ... -s read-only` with a temporary workspace and strict feature flags (`main/java/com/example/lms/search/provider/CodexWebSearchService.java:458-477`). |
| Codex CLI account probe | Before native search, the backend runs a separate `codex app-server` stdio handshake: `initialize`, `initialized`, then `account/read`; the accepted account fact is `result.account.type == "chatgpt"` plus a textual email, with configured deployments comparing only a normalized-email SHA-256 (`main/java/com/example/lms/search/provider/CodexWebSearchService.java:399-456`). This probe is admission evidence, not a task lifecycle event. |
| Codex Desktop rollout projection | The audited Desktop projection consumes rollout records whose outer type is `event_msg` and whose payload type is `item_completed`; the payload carries `thread_id`, `turn_id`, `item`, `started_at_ms`, `completed_at_ms`, and sometimes `content_token_count` (`scripts/codex_session_friction.py:1607-1634`, `var/codex-chat-poc/d01-codex-session-lifecycle/lifecycle_metrics.json:267-289`). `task_started`, `task_complete` and `turn_aborted` are counted as lifecycle payload types by the local projection (`scripts/codex_session_friction.py:1648-1656`); the d01 analyzer extracts `task_started` attribution and `task_complete` duration/time-to-first-token fields (`var/codex-chat-poc/d01-codex-session-lifecycle/analyze_lifecycle.py:354-378`). |
| Antigravity transcript JSONL | Registration resolves `.gemini/antigravity/brain/<conversation-uuid>/.system_generated/logs/transcript.jsonl` using UUID-named registration marks; `.turn` files are tickets, not conversation marks (`scripts/agy_desktop_session_patterns.py:23-29`). Correlation is the conversation UUID plus positional `step_index`; the consumed subset has no operation ID, task ID, thread ID, turn ID, monotonic event sequence, or explicit asynchronous join (`scripts/agy_desktop_session_patterns.py:224-238`). |
| AWX target execution event | The target typed object is `ExecutionEventSignal`: event type, lifecycle state, actor, task/operation hashes, sequence, time, count, duration, verdict, target path, change kind and sanitized narration (`main/java/com/example/lms/dto/ChatStreamEvent.java:339-373`). Emission is exact-run scoped through `observeExecutionEvents`/`reportExecution`, and is dropped when emission is disallowed or cancellation is requested (`main/java/com/example/lms/service/chat/ChatRunExecutionContext.java:139-177`). |

## Exact protocol facts

### Codex CLI native-search stream

- `turn.started` must occur exactly once; a second start invalidates the stream (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:48-54`).
- `turn.completed` must carry usage; otherwise the strict parser reports `incomplete_turn` (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:52-53`, `main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:62-68`).
- `turn.failed` or `error` is provider failure evidence, not a retryable progress state (`main/java/com/example/lms/search/provider/CodexWebSearchService.java:479-492`).
- Evidence is accepted only from `item.completed` rows whose item type is `web_search`; `item.started` is not a result (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:54-61`, `src/test/java/com/example/lms/search/provider/CodexWebSearchTest.java:67-77`).
- A native search result row is a `text_result` with a public `http`/`https` URL on the default port, no userinfo, no local/internal/test/example host, a nonblank bounded snippet and an optional bounded title (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:104-155`).
- `agent_message` text is captured as a summary, but the parser states that the model's final text is never web evidence (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:22`, `main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:54-56`).
- `command_execution`, `file_change`, `mcp_tool_call`, `dynamic_tool_call`, `collab_tool_call` and `image_generation` are outside the admitted native-search lane and are rejected as unexpected tool items (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:27-29`, `main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:47-48`).
- A Codex CLI 0.163 compatibility workaround accepts only the pinned duplicated `web_search` string `id`; all other duplicate-key JSON objects are rejected (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:74-102`, `src/test/java/com/example/lms/search/provider/CodexWebSearchTest.java:79-90`).

The agy bridge is looser telemetry, not the strict search parser. It scans any event object for `thread_id` (`scripts/agy_codex_sol.py:278-290`), extracts observed model fields from selected response/message events while excluding config/session/turn-start containers (`scripts/agy_codex_sol.py:293-334`), treats `turn.failed` as unresolved unless a later `turn.completed` clears it (`scripts/agy_codex_sol.py:361-380`), and falls back to bounded rollout `turn_context.model` lookup (`scripts/agy_codex_sol.py:514-541`).

### Codex planning boundary

`CodexResearchTask` is a planning object with exactly two JSON fields, `query` and `reason`; valid reasons are `missing_evidence`, `freshness` and `conflicting_evidence` (`main/java/com/example/lms/search/provider/CodexResearchTask.java:69-114`). A planner response declaring sufficient research, extra fields, malformed JSON, trailing tokens, cross-scope leakage, impossible freshness claims or contradiction markers does not become a task (`main/java/com/example/lms/search/provider/CodexResearchTask.java:104-114`, `src/test/java/com/example/lms/search/provider/CodexWebSearchTest.java:181-229`). Even a valid plan is only PLANNED: budget, credential, isolation, claim and process-dispatch gates still precede execution (`main/java/com/example/lms/search/provider/CodexWebSearchService.java:288-318`).

### Antigravity transcript schema

| Record | Consumed shape and meaning |
| --- | --- |
| `USER_INPUT` | Source defaults to `USER_EXPLICIT`; content can be a string, object with `parts`, or a list of part objects, and an outer `<USER_REQUEST>` wrapper is stripped for classification (`scripts/agy_desktop_session_patterns.py:172-184`, `scripts/agy_desktop_session_patterns.py:255-264`). It is user input evidence, not a model plan or tool receipt. |
| `PLANNER_RESPONSE` | Model-source row with `step_index`, optional content, token usage and a `tool_calls` array. A tool call name can be `name`, `function_name` or `tool_name`; arguments can be `args` or `arguments` (`scripts/agy_desktop_session_patterns.py:187-221`, `scripts/agy_desktop_session_patterns.py:267-286`). This row is model/planner evidence; its declared calls are not execution receipts by themselves. |
| `GENERIC` | Model-source row with `step_index`, `status`, `content`, `created_at`, optional `error` and truncation metadata. Counted statuses are `DONE`, `ERROR` and `RUNNING`; other statuses are unknown (`scripts/agy_desktop_session_patterns.py:224-238`, `var/synergy-amp-poc/d04-agy-session-mark-gap/metadata-probe.json:35-71`). |

The binding rule is positional: a planner at `step_index` N with k calls expects contiguous model `GENERIC` rows at N+1 through N+k in declaration order (`scripts/agy_desktop_session_patterns.py:224-238`, `scripts/test_agy_desktop_session_patterns.py:87-131`). Unmatched declarations remain declarations without step evidence (`scripts/agy_desktop_session_patterns.py:367-373`). `RUNNING` is a censored asynchronous observation: not failure, not success, and not proof the OS process is still live. In the registered 13-file probe, first `run_command` `RUNNING` observations had zero same-step `RUNNING`-to-terminal joins even though later terminal rows existed at other step indexes (`docs/ops/synergy-amp-20261206/workers/d04-agy-session-mark-gap.md:19-24`, `var/synergy-amp-poc/d04-agy-session-mark-gap/metadata-probe.json:106-121`).

## Four boundary distinctions

### 1. PLANNED vs STARTED

**PLANNED** means a route, research task or tool call is declared but no owner has crossed the execution boundary. **STARTED** means the owning runtime admitted the task/tool/search/validation and began execution.

- Codex CLI: research planner output maps to PLANNED only; actual CLI execution start is represented by one `turn.started`. A completed item or turn is a receipt, not a start (`main/java/com/example/lms/search/provider/CodexResearchTask.java:69-114`, `main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:48-54`).
- Codex Desktop: `task_started` is a start fact; no explicit Plan item type was observed, so reasoning/commentary before action must not become PLANNED without an explicit planner receipt (`var/codex-chat-poc/d01-codex-session-lifecycle/analyze_lifecycle.py:354-370`, `docs/ops/codex-chat-engine-20261206/workers/d01-codex-session-lifecycle.md:140-148`).
- Antigravity: `PLANNER_RESPONSE.tool_calls` is PLANNED/declared. A first contiguous `GENERIC` row is execution evidence, but `DONE`/`ERROR` are already terminal and `RUNNING` is a wait/censored state rather than proof of active progress (`scripts/agy_desktop_session_patterns.py:187-238`, `scripts/test_agy_desktop_session_patterns.py:87-131`).
- AWX target: `PLAN_UPDATED` with `PLANNED` is the plan fact; `TASK_STARTED`, `SEARCH_STARTED`, `TOOL_STARTED` or `VALIDATION_STARTED` with `STARTED` is the execution-start fact (`main/java/com/example/lms/dto/ChatStreamEvent.java:366-381`).

Bridge rule: preserve two events. If the source has no explicit plan event, omit PLANNED instead of fabricating it from commentary or reasoning.

### 2. IN_PROGRESS vs WAITING_FOR_RESULT

The live AWX enum does **not** contain those exact literals. It contains separate `RUNNING` and `WAITING` states (`main/java/com/example/lms/dto/ChatStreamEvent.java:369-373`). Therefore a bridge must either map conceptual IN_PROGRESS to `RUNNING` and WAITING_FOR_RESULT to `WAITING`, or deliberately extend the enum.

- Codex CLI native search has no user-visible in-progress item contract: `item.started` is ignored for result accounting, and missing `turn.completed` usage is `incomplete_turn`, not success (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:52-71`, `src/test/java/com/example/lms/search/provider/CodexWebSearchTest.java:67-77`).
- Codex Desktop's inspected projection consumes completed items; absence of a completion row is censoring, not evidence of active execution (`var/codex-chat-poc/d01-codex-session-lifecycle/lifecycle_metrics.json:277-289`).
- Antigravity `RUNNING` is the strongest WAITING_FOR_RESULT analogue: an asynchronous request was written, but no same-step terminal join exists in the inspected evidence (`docs/ops/synergy-amp-20261206/workers/d04-agy-session-mark-gap.md:19-24`).

Bridge rule: use `RUNNING` only for owner-scoped active progress; use `WAITING` for unresolved asynchronous waits. Never treat missing terminal evidence, a missing tail, timeout or process uncertainty as completion, failure or liveness.

### 3. MODEL_EXPLANATION vs TOOL_RECEIPT

**MODEL_EXPLANATION** is model-authored commentary, final text, planner content, reasoning summary or narration. **TOOL_RECEIPT** is a runtime/tool-produced row carrying identity and outcome evidence.

- Codex CLI: `agent_message` is summary/explanation and explicitly never web evidence; a completed `web_search` item with valid `text_result` rows is the evidence receipt (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:22`, `main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:54-60`).
- Codex Desktop: `AgentMessage` carries `commentary`/`final_answer`; `CommandExecution`, `McpToolCall`, `FileChange` and `Extension` are mechanism receipts. `Reasoning` rows include `summary_text` and `raw_content` and must not be exposed as public commentary (`var/codex-chat-poc/d01-codex-session-lifecycle/lifecycle_metrics.json:310-389`, `docs/ops/codex-chat-engine-20261206/workers/d01-codex-session-lifecycle.md:156-165`).
- Antigravity: planner content and `tool_calls` are explanation/declaration; contiguous `GENERIC` rows are the receipt lane, subject to `DONE`/`ERROR`/`RUNNING` censorship semantics (`scripts/agy_desktop_session_patterns.py:187-238`, `scripts/test_agy_desktop_session_patterns.py:87-131`).
- AWX target: narration is sanitized public explanation, while typed fields such as event type, lifecycle state, count, duration, verdict, target path and change kind form the bounded receipt (`main/java/com/example/lms/dto/ChatStreamEvent.java:339-364`, `main/java/com/example/lms/dto/ChatStreamEvent.java:374-452`).

Bridge rule: never upgrade model text, planner content or a declared tool call into a tool receipt. A receipt requires a source-native tool/result row or an explicitly instrumented AWX producer.

### 4. FILE_MODIFIED vs RUNTIME_VERIFIED

The live AWX enum also does **not** contain `FILE_MODIFIED` or `RUNTIME_VERIFIED` verbatim. The closest file fact is `FILE_CHANGED`; the closest validation fact is `VALIDATION_COMPLETED` (`main/java/com/example/lms/dto/ChatStreamEvent.java:366-373`).

- Codex CLI native search rejects `file_change` as an unexpected tool item, so this lane supplies neither file mutation nor runtime verification evidence (`main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:27-29`, `main/java/com/example/lms/search/provider/CodexWebSearchEvents.java:47-48`).
- Codex Desktop `FileChange` rows are mutation receipts with `changes`, `status`, `stdout` and `stderr`; verification is not an explicit item type, and keyword tagging of later commands is inference (`var/codex-chat-poc/d01-codex-session-lifecycle/lifecycle_metrics.json:339-345`, `docs/ops/codex-chat-engine-20261206/workers/d01-codex-session-lifecycle.md:149-153`).
- Antigravity recognizes file tools such as `edit_file`, `write_file` and `replace_file_content`, but the analyzer counts only declarations and statuses; it does not expose content, diffs, hashes or validation outcomes (`scripts/agy_desktop_session_patterns.py:31-37`, `scripts/agy_desktop_session_patterns.py:187-238`).
- The backend's strongest current file fact is not a mere declaration: `FILE_CHANGED` is emitted only for non-read-only tools when changed-file rows carry a safe workspace path, allowed change kind and hash proof appropriate to `ADDED`, `MODIFIED` or `DELETED`; `MODIFIED` requires differing pre/post SHA-256 (`main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:224-236`, `main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:484-510`).

Bridge rule: keep mutation and validation causally separate. A file mutation receipt can support FILE_CHANGED, but RUNTIME_VERIFIED requires a distinct validation/build/test/health/runtime receipt with explicit verdict and operation identity. Never infer tests, compile, health or runtime pass from file modification.

## Normalization rules for a future bridge

1. Preserve unknowns: unknown, censored, missing, malformed or unjoined states stay absent/unknown.
2. Keep correlation owner-scoped: provider `thread_id`/`turn_id`, Antigravity `step_index`, chat trace IDs and AWX `taskIdHash`/`operationIdHash` are different scopes.
3. Do not expose private reasoning or raw tool payloads; user-facing commentary must be designed from verified stage/tool receipts.
4. Bind Antigravity declarations only through the exact contiguous positional `step_index` rule.
5. Require one CLI `turn.started` plus terminal `turn.completed` usage before treating a native-search turn as complete.
6. Until the AWX enum changes, normalize conceptual IN_PROGRESS to `RUNNING`, WAITING_FOR_RESULT to `WAITING`, FILE_MODIFIED to `FILE_CHANGED`, and RUNTIME_VERIFIED to `VALIDATION_COMPLETED` with explicit evidence.

## Open gaps

- Codex Desktop has no observed explicit Plan item type (`docs/ops/codex-chat-engine-20261206/workers/d01-codex-session-lifecycle.md:147`).
- Antigravity `RUNNING` rows are not joined to same-step terminal rows in the inspected evidence (`docs/ops/synergy-amp-20261206/workers/d04-agy-session-mark-gap.md:23-24`).
- The consumed Antigravity transcript subset has no operation/task/thread/turn envelope; a bridge must create owned correlation rather than overloading positional steps (`scripts/agy_desktop_session_patterns.py:224-238`).
- The exact names in the task vocabulary (`IN_PROGRESS`, `WAITING_FOR_RESULT`, `FILE_MODIFIED`, `RUNTIME_VERIFIED`) are conceptual labels, not current AWX wire literals (`main/java/com/example/lms/dto/ChatStreamEvent.java:366-373`).
