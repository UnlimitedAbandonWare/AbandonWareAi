# D01 — Codex Desktop Session & Conversation Lifecycle Analysis

Run: `devin-sub/20261206-071805-devin-01-codex-desktop-session-c-21df2f`  
Primary machine-readable output: `var/codex-chat-poc/d01-codex-session-lifecycle/lifecycle_metrics.json`

## 1. Bounded evidence collected

Read-only commands completed:

```text
python -B scripts/codex_session_friction.py --tool-summary --days 3 --max-files 24 --tail-kib 1024 --incremental --json --json-out var/codex-chat-poc/d01-codex-session-lifecycle/friction.json
exit 0; schema awx.codex-tool-summary.v1; generated 2026-12-05T22:20:05Z

python -B scripts/codex_efficiency_audit.py --days 3 --max-files 24 --json --out var/codex-chat-poc/d01-codex-session-lifecycle/efficiency.json
exit 0; schema awx.codex-efficiency-audit.v1; generated 2026-12-05T22:20:07Z

python -B var/codex-chat-poc/d01-codex-session-lifecycle/analyze_lifecycle.py
exit 0; schema awx.codex-desktop-lifecycle-cadence.v1; generated 2026-12-05T22:34:58Z
```

Coverage and comparability limits:

- The lifecycle scan selected 24 newest `rollout-*.jsonl` files out of 631 filename-date-eligible files in the 3-day window, reading at most 1 MiB per file: 15,972,345 bytes, 2,266 JSON lines, 0 invalid JSON lines, 4 tail-clipped files, 0 unreadable files, 0 files changed during the read.
- The friction and efficiency baselines ran about 15 minutes earlier against a live mutable corpus. Their absolute command counts are lower than the later lifecycle scan; do not reconcile them as one snapshot. Failure-rate comparisons are still useful: friction 43/380 decided tool outcomes = 11.32%, efficiency 44/387 commands = 11.37%, lifecycle scan 46/485 command executions = 9.48%.
- Tail clipping drops the beginning of long turns. Consequently first-item distributions can undercount user requests and early planning. Some turns also lack a visible `task_started` event in the bounded tail and are grouped as trigger `unknown`.
- Raw prompts, message text, command text, cwd values, rollout paths, session IDs, thread IDs, and file-change paths were kept out of both reports. The lifecycle analyzer emits only counts, key/type shapes, state transitions, ratios, durations, enum labels, and hashes.

## 2. Public event structures — observed facts

Two related but distinct event planes must not be conflated.

| Plane | Observed structure | Evidence anchor |
|---|---|---|
| Desktop rollout projection | `event_msg` / `item_completed` records carry `thread_id`, `turn_id`, `item`, `started_at_ms`, `completed_at_ms`; `content_token_count` appeared only on agent-message items in this sample. All 704 observed `item_completed` envelopes had the first six key types. | `scripts/codex_session_friction.py:1607-1634` |
| Desktop item types | The projection mapping names `CommandExecution`, `McpToolCall`, `ContextCompaction`, `AgentMessage`, `UserMessage`, and `FileChange`. | `scripts/codex_session_friction.py:1595-1599` |
| CLI stdout consumed by the agy bridge | `_extract_observed_model` treats `response.completed`, `turn.completed`, `response.created`, `response.output_text.done`, `agent_message`, and `message` as model-evidence events. | `scripts/agy_codex_sol.py:297-334` |
| CLI terminal state | `_extract_unresolved_turn_failed` tracks only `turn.failed` versus `turn.completed` as terminal state. | `scripts/agy_codex_sol.py:361-380` |
| CLI artifact capture | The bridge streams sanitized stdout lines into `events.jsonl` and later extracts thread/model/failure metadata; it does not itself decode the PascalCase desktop item projection into a turn state machine. | `scripts/agy_codex_sol.py:575-610`, `scripts/agy_codex_sol.py:862-921` |

Observed desktop item schemas in the lifecycle sample:

- `AgentMessage`: `type`, `id`, `content`, `phase`; phases were exactly `commentary` (36) and `final_answer` (35). Content entries were type `Text`.
- `UserMessage`: `type`, `id`, `content`; 22 items, content entries were type `text`.
- `CommandExecution`: `type`, `id`, `process_id`, `command`, `cwd`, `parsed_cmd`, `source`, `status`, `aggregated_output`, `exit_code`, `duration`; 439 completed, 46 failed.
- `FileChange`: `type`, `id`, `changes`, `status`, `stdout`, `stderr`; 1 completed item.
- `McpToolCall`: the public type is mapped by the projection and the earlier friction/efficiency baselines each observed 3 completed `node_repl.js` calls; the later lifecycle tail observed 0.
- `Reasoning`: `type`, `id`, `summary_text`, `raw_content`; 116 items.
- `Extension`: 9 items, all kind `web.search` in this sample.

## 3. Corpus composition — important representativeness fact

The 41 observed `task_started` events were all root turns (`root_turn_id == turn_id`) with no parent turn or initiating agent path. Their recorded `turn_trigger` values were:

| Trigger value as recorded | `task_started` events | Turns in cadence grouping | User-request-first turns | Commentary | Action items | Notes |
|---|---:|---:|---:|---:|---:|---|
| `exec` | 21 | 21 | 21/21 | 31 | 275 | Closest user-request-like subset in this sample; 14/21 completed. |
| `automation_heartbeat_scheduled` | 18 | 18 | 0/18 | 0 | 18 | Exactly 1 action and 1 final answer per turn; no user message or commentary. |
| `automation_heartbeat_run_now` | 1 | 1 | 0/1 | 0 | 12 | 12 commands, 3 reasoning items, 1 final answer. |
| `scheduled_task_setup` | 1 | 1 | 1/1 | 0 | 0 | Two-item completed turn. |
| `unknown` | 0 observed starts in tail | 3 | 0/3 | 5 | 181 | Large command-heavy turns whose starts were not present in the bounded tail or were otherwise unattributed. |

These labels are reported exactly as recorded. The inspected source anchors do not define their product semantics, so this report does not claim that `exec` is or is not interactive Desktop UI. The key factual caution is that the newest-24 corpus is not a clean sample of interactive desktop-user turns: it mixes exec-like, scheduled automation, setup, and unattributed command-heavy turns.

## 4. Empirical cadence — facts

The lifecycle scan deduplicated completed items by `(turn, type, id)` and grouped them by `turn_id`. It observed 44 turns with events, 41 `task_started` events, and 35 `task_complete` events. The task-event completion ratio was 0.8537, but this is not a user-success rate because clipped, still-open, and unattributed turns remain in the window.

### 4.1 Commentary versus action items

| Measure | Count / ratio |
|---|---:|
| `AgentMessage` commentary | 36 |
| `AgentMessage` final answer | 35 |
| Total agent messages | 71 |
| Commentary share of agent messages | 50.70% |
| `CommandExecution` | 485 |
| `McpToolCall` | 0 in this tail; 3 in each earlier baseline |
| `FileChange` | 1 |
| Action items (`command + mcp + file`) | 486 |
| Commentary per action item | 0.0741 — about 1 per 13.50 actions |
| Commentary per command execution | 0.0742 — about 1 per 13.47 commands |
| Commentary per turn | 0.8182 |
| Action items per turn | 11.0455 |
| Turns containing any action | 35/44 = 79.55% |
| Turns containing any commentary | 17/44 = 38.64% |

Trigger-specific cadence is more informative than the aggregate. In the `exec` subset, commentary per action was 0.1127 (about 1 per 8.87 actions), actions per turn were 13.0952, and commentary per turn was 1.4762. Scheduled heartbeat turns had zero commentary by observation. The three unattributed `unknown` turns carried 181 actions and only 5 commentary items, strongly pulling the aggregate ratio downward.

### 4.2 Transition cadence

Highest-value observed adjacent-pair counts:

| Transition | Count |
|---|---:|
| `command_execution -> command_execution` | 374 |
| `command_execution -> reasoning` | 87 |
| `reasoning -> command_execution` | 62 |
| `agent_commentary -> command_execution` | 26 |
| `reasoning -> agent_commentary` | 22 |
| `command_execution -> final_answer` | 17 |
| `user_request -> agent_commentary` | 14 |
| `reasoning -> final_answer` | 13 |
| `user_request -> reasoning` | 4 |
| `command_execution -> agent_commentary` | 0 |
| `command_execution -> file_change` | 1 |
| `file_change -> command_execution` | 0 |

Most common compressed turn patterns (consecutive duplicate classes collapsed):

| Pattern | Turns |
|---|---:|
| `C>Af` | 15 |
| `U>Af` | 4 |
| `U>R>Af` | 4 |
| `U>Ac>C>R>Ac>X>C>R>C>R>C>R>C>R>Af` | 2 |
| `U>Ac>C` | 2 |

Legend: `U` user request, `R` reasoning, `Ac` commentary, `Af` final answer, `C` command execution, `X` extension. `C>Af` does not prove that no user request existed; it is also the natural compressed shape of heartbeat turns and tail-clipped command chains.

### 4.3 Timing cadence

Observed envelope timing, not model-generation accounting:

- Completed-turn duration: count 35, p50 34.392 s, mean 80.799 s, p90 248.613 s.
- Time to first token: count 35, p50 2.596 s, mean 2.929 s, p90 4.144 s.
- `CommandExecution` item duration: count 485, p50 0.213 s, mean 1.062 s, p90 0.575 s, max 32.779 s.
- `Reasoning` item duration: count 116, p50 1.666 s, mean 3.684 s.
- `AgentMessage` commentary duration: count 36, p50 1.701 s.
- `final_answer` duration: count 35, p50 4.354 s, mean 15.570 s, p90 65.608 s.

### 4.4 Failure and recovery cadence

- 46/485 command executions failed, all observed nonzero exits were code 1; 439 exited 0.
- Next observed event after failure: another command 35 times, reasoning 10 times, end of observed turn once.
- 10/46 failures (21.74%) had commentary or reasoning before the next action.
- 44/46 failures (95.65%) had a later successful command in the same observed turn.
- Exact same-command retry after failure occurred 0 times in this tail snapshot.
- Friction classified the earlier baseline failures mainly as `other`, with smaller permission-denied, timeout, encoding, secret-guard, and io-missing buckets. No 401/403/429 provider authentication failure was encountered by these local read-only analysis commands.

## 5. Nine-stage decomposition: fact versus hypothesis

The observed stream is cyclic, not a strict one-pass pipeline. The following is the best evidence-aligned decomposition. `FACT` means the event type or transition is directly present. `MIXED` means part is directly observed but the semantic stage boundary is inferred. `HYPOTHESIS` means the stage is a design interpretation rather than an explicit product label.

| # | Stage | Evidence in this sample | Fact vs hypothesis |
|---:|---|---|---|
| 1 | User request | 22 `UserMessage` items; 41 `task_started` events; 22/44 observed turns began with a user request. Every `exec`-triggered turn with events was user-request-first (21/21). `task_started` had `turn_id`, `root_turn_id`, timing, context-window, collaboration-mode, and turn-attribution fields. | `FACT` for user-message/task-start events. A universal claim that every turn begins with a user request is not supported for automation heartbeat triggers, which had no user-message item in this sample. |
| 2 | Plan | No explicit `Plan` item type was observed. `user_request -> agent_commentary` occurred 14 times and `user_request -> reasoning` 4 times; 15/44 turns contained the position-based plan proxy. | `HYPOTHESIS`: pre-first-action reasoning/commentary can be interpreted as planning, but the stream does not label it as such. |
| 3 | Discovery | 9 `web.search` extensions; 218/485 commands were in the `rg` family. The overlapping keyword heuristic tagged 444 command executions as discovery-like; 17/44 turns contained the discovery proxy. | `MIXED`: search/read mechanisms are observed, but semantic discovery versus implementation or verification is inferred. The keyword heuristic intentionally overcounts broad reads and git inspection. |
| 4 | Tool execution | 485 command executions, 9 extensions, and 1 file change in the lifecycle tail; the two earlier baselines also observed 3 MCP calls each. There were 374 adjacent `command -> command` transitions and a mean 11.05 action items per turn. | `FACT` for tool execution as a mechanism. It is cross-cutting rather than a single linear stage. |
| 5 | Judgment | 116 reasoning items; `command -> reasoning` 87. `command -> commentary` was 0 while `commentary -> command` was 26. | `HYPOTHESIS`: reasoning immediately after tool output is interpreted as evaluation/judgment. The data supports the ordering but not the semantic label. Commentary appears primarily pre-action in this sample, not post-action. |
| 6 | Source edit | 1 structured `FileChange` item, completed, in one turn; that turn had commands before the file change but no later command in the observed tail. The keyword heuristic tagged 8 command executions as possible edit operations. | `MIXED`: structured file changes are factual, but total edit activity cannot be measured reliably because shell commands can also write files and their content is intentionally redacted from reports. |
| 7 | Verification | The keyword heuristic tagged 72 command executions as verification-like; 13/44 turns contained the verification proxy. The independent friction spring-dev-cycle stage counters were all zero in the earlier baseline. | `HYPOTHESIS`: verification is not an explicit item type. Keyword matching cannot prove intent, and many Python/PowerShell/other commands are ambiguous. |
| 8 | Recalibration | 46 failed commands; failure was usually followed directly by another command (35) or reasoning (10). 10/46 failures had commentary/reasoning before the next action; 44/46 later saw a successful command in the same turn. Exact same-command retry was 0. | `MIXED`: failure and subsequent events are factual; calling the sequence recalibration is inferred. The zero exact-retry count suggests changed follow-up commands more than blind retry in this snapshot, but command text was not reported. |
| 9 | Final answer | 35 `AgentMessage` items with phase `final_answer`; all 35 completed turns ended with `final_answer`; 35 `task_complete` events. | `FACT` for completed turns in this sample. A `task_complete` event still does not by itself prove user acceptance or task correctness. |

## 6. Design hypotheses to carry forward

These are not observed facts; they are candidate interpretations for a future chat-engine model:

1. Model the turn as a loop rather than a linear pipeline: request → plan → discovery/tool execution → judgment → optional edit → verification → recalibration as needed → final answer.
2. Treat `CommandExecution`, `McpToolCall`, and `FileChange` as mechanisms, while discovery/verification/edit are semantic overlays requiring additional classifiers or explicit instrumentation.
3. Preserve separate lanes for user-visible commentary and internal reasoning. In this sample, commentary commonly precedes action (`commentary -> command` 26) while post-action evaluation is predominantly represented by reasoning (`command -> reasoning` 87), not commentary (`command -> commentary` 0).
4. Separate trigger classes before comparing cadence. Aggregate commentary/action was 0.0741, but the user-request-like `exec` subset was 0.1127 and scheduled heartbeats were 0.0; the unattributed long-running turns were command-dense.
5. Add explicit stage annotations if exact lifecycle analytics are needed. Current rollout events can support aggregate cadence but cannot reliably distinguish discovery, implementation, verification, and recalibration intent without heuristic inference.
6. Measure structured file edits and shell-mediated writes separately. `FileChange` underrepresents all possible source mutation paths.
7. For a stable empirical baseline, snapshot or copy immutable rollout windows before analysis. The live newest-mtime window changed materially between the 22:20 baseline scans and the 22:34 lifecycle scan.

## 7. Artifact index

- `var/codex-chat-poc/d01-codex-session-lifecycle/lifecycle_metrics.json` — acceptance artifact: lifecycle transitions, event schemas, cadence, trigger breakdowns, stage-proxy evidence, failure/recovery metrics.
- `var/codex-chat-poc/d01-codex-session-lifecycle/friction.json` — friction tool-summary baseline, exit 0.
- `var/codex-chat-poc/d01-codex-session-lifecycle/efficiency.json` — efficiency audit baseline, exit 0.
- `var/codex-chat-poc/d01-codex-session-lifecycle/analyze_lifecycle.py` — aggregate-only local analyzer used to produce the lifecycle JSON.
