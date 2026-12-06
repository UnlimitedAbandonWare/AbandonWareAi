# D03 — Antigravity Desktop conversation & dynamic effort mechanism

Run: `devin-sub/20261206-112801-devin-03-antigravity-desktop-con-87cd5b`  
Primary machine-readable artifact: `var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json`

SOL 6.2 fallback review `fc-4d822e005f367586-d03-agy-desktop-dynamic-exec` checked the current source and saved aggregates. The original Devin rate-limit stop was carried forward without replay. The collector exit and corpus figures below come from the saved artifact. The fallback exercised the local analyzer and resume contracts with synthetic fixtures.

## 1. Evidence boundary

- Bounded collector: `python -B scripts/agy_desktop_session_patterns.py --days 7 --max-files 24 --max-bytes-per-file 1048576 --incremental` -> exit 0; summary artifact records the same command and exit at `var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json:2-4`.
- The analyzer reads only locally registered transcript tails, rejects link/reparse paths, and emits aggregate counts rather than raw prompts, tool arguments, transcript IDs, or private paths (`scripts/agy_desktop_session_patterns.py:65-80`, `:108-114`, `:289-318`; caution restated at `var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json:184-188`).
- This is telemetry about the local Antigravity integration, not official Antigravity UI source. `RUNNING` is an observation with unknown terminal outcome, and 14/24 selected files were tail-clipped, so early user inputs and the true planner/user ratio are undercounted (`var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json:10-16`, `:52-54`, `:184-187`).

## 2. Quantitative shape of the selected developer corpus

| Measure | Observed value | Interpretation boundary |
|---|---:|---|
| Explicit user steps | 13 | Undercounted by tail clipping; not a clean casual-user sample (`var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json:14`, `:184-185`). |
| Planner turns | 2,723 | Shows large internal expansion around few explicit inputs, but `observedTurnsPerUserStep=209.46` is not a UX ratio because automation and clipping dominate (`:28-31`, `:48-54`). |
| Multi-tool planner turns | 1,254 / 2,723 = 46.05% | Batching is common in this corpus (`:28-31`, `:48-51`). |
| Max declarations in one planner turn | 141 | Internal fan-out can be far larger than anything appropriate for a user-facing answer (`:28-32`). |
| Tool outcomes | 4,867 declarations, 4,407 confirmed done, 39 errors, 421 unresolved | Success was 99.12% among 4,446 decided outcomes. Confirmed done was 90.55% of all declarations. The aggregate uses declarations as its `observed` denominator (`:18-27`, `:48-54`; `scripts/agy_desktop_session_patterns.py:367-385`; `scripts/session_evidence_cache.py:72-77`). |
| Planner cache share | 97.01% of input+cache tokens | Directional evidence of heavy context reuse; cache tokens do not by themselves prove correct semantic carryover (`:33-54`). |
| Request categories | source/test 10, docs/design 10, account/continuation 10, fresh-web 5, other 3 | Categories overlap and describe developer operations, not public casual chat (`:56-62`; compare the prior 7-environment caution that Antigravity sessions were >85% development/delegation and had zero pure casual visitor conversations at `docs/ops/constraint-routing-20261206/FINAL_CAMPAIGN_REPORT.md:61-66`). |

## 3. Extraction: how the machinery keeps the user surface clean

### 3.1 Short input stays short because expansion happens in a separate control plane

`agy_desktop_session_patterns.py` classifies `USER_INPUT` records whose source is `USER_EXPLICIT` or absent. It extracts the body inside `<USER_REQUEST>` when present and otherwise classifies the extracted text. Planner and tool records feed separate counters. The emitted telemetry contains aggregate categories and counts, so the collector itself exposes no request prose. The collected fields cannot establish the distribution of user input lengths or how the official client renders answers (`scripts/agy_desktop_session_patterns.py:172-184`, `:255-286`, `:383-395`, `:483-485`).

The local Antigravity handoff layer then expands a terse request outside the visible conversational answer:

- The repository's `agy_fanout.py` illustrates how one `--text` request expands into file-disjoint Devin/Codex briefs through the existing dispatchers. The Devin brief adds scope, acceptance and constraints, and the SOL brief specifies read-only design or verification. For Antigravity/Codex continuation, the current project procedure has the user open the brief in the official client and Codex take ownership after verifying the handoff (`scripts/agy_fanout.py:13-19`, `:145-207`; `docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md:19-30`).
- `orchestra_paste.py` creates a separate brief and a short `말로:` line for the user. The amplification branch applies only to `idea` signals. It evaluates the combined summary and notes for vague markers, fewer than 60 characters after trimming, or a missing file scope (`scripts/orchestra_paste.py:1-10`; `scripts/orchestra_route.py:399-406`, `:453-464`).

**Reusable rule:** short user input should be a seed for internal classification and scoped orchestration, not a reason to expose the scaffold or ask the user to restate machine-checkable details.

### 3.2 Context carryover is checkpointed, fingerprinted, and loss-aware

Heavy cache reuse is visible in the planner telemetry (`cache_read_tokens=734,211,228` versus `input_tokens=22,649,368`; cache share 97.01%), but the stronger design evidence is explicit continuation state rather than transcript reuse alone (`var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json:33-54`).

- Orchestra signals carry `fromTask`, `toTask`, `lastCheckpoint`, `ownedChanges`, `openItems`, and `findings` as schema fields (`scripts/orchestra_signal.py:55-60`). Continuations are content-addressed and validated (`scripts/orchestra_signal.py:94-108`, `:123-132`, `:135-180`).
- A continuation brief includes the task and scope linkage, resume notes, and the next check. `orchestra_resume.py` checks the checkpoint digest against its expected SHA-256, validates the parent and child signals for the same task and destination, and verifies HEAD and the bound source and tool identities. A changed signal or source preimage invalidates that checkpoint (`scripts/orchestra_paste.py:199-232`; `scripts/orchestra_resume.py:86-146`).
- `AWX_RESUME` is accepted only when task, instruction, revision, and SHA-256 match a live checkpoint; the injected context says to reuse run IDs, observations, failed approaches, and the recorded next check (`scripts/task_completion_gate.py:277-303`). Resume/compact handling carries evidence forward while requiring independent hypothesis tests (`scripts/task_completion_gate.py:306-326`), and pre/post-compaction receipts bind task ID, revision, hash, and remaining count (`scripts/task_completion_gate.py:340-375`).

For `/chat`, the analogous boundary already exists in topic carryover: explicit reset phrases and topic-shift markers are distinct, while inline format changes are not treated as topic abandonment (`main/java/com/example/lms/service/FollowUpTopicCarryoverHelper.java:103-108`, `:150-154`, `:1287-1290`; campaign diagnosis at `docs/ops/constraint-routing-20261206/FINAL_CAMPAIGN_REPORT.md:42-45`). Live multiturn verification preserved a user correction and citations while preventing topic bleed (`docs/ops/constraint-routing-20261206/FINAL_CAMPAIGN_REPORT.md:108-114`).

**Reusable rule:** carry forward user constraints, corrections, active question, evidence provenance, and failed approaches as structured state. Do not paste the whole internal transcript or hidden planner state into the answer.

### 3.3 Tool invocation is gated by declaration, execution position, admission, and receipt

The analyzer counts recognized planner tool names individually and groups unknown names. It compares repeated `read_file` and `run_command` arguments by SHA-256 and reduces command text to command-family counts. Tool status attribution requires contiguous model-owned `GENERIC` records at the expected indexes. A mismatch clears the in-memory binding. The aggregate reports declarations without a bound status record. That count was zero in the saved sample, while 421 outcomes remained unresolved. These are transcript attribution checks. Live permission and admission are decided by the execution path (`scripts/agy_desktop_session_patterns.py:187-238`, `:275-286`, `:367-373`; `var/constraint-routing-eval/d03-agy-desktop-dynamic-exec/agy_patterns_summary.json:14-27`).

The orchestration layer adds real gates before execution:

- Prior verified comparison: the official Antigravity client evaluates file/terminal/tool actions under active permissions, while the operator owns model selection and submission (`docs/ops/constraint-routing-20261206/workers/d04-agy-cli-devin-exec-compare.md:7-12`).
- Native continuations require manual user handoff and fail closed when not current (`scripts/orchestra_route.py:399-404`; `scripts/orchestra_paste.py:199-207`). Native direct work rejects overlapping in-progress scopes (`scripts/orchestra_paste.py:187-196`).
- Method-policy packets verify declared source preimages and never fall through when malformed, unavailable, or overlapped (`scripts/orchestra_route.py:321-386`). The router also caps roundtrips and holds irreversible work for the user (`scripts/orchestra_route.py:411-443`).
- Secret-looking content is refused in signals (`scripts/orchestra_signal.py:62-74`, `:89-91`), and every rendered continuation is checked before output (`scripts/orchestra_paste.py:231-232`).

The `/chat` execution engine already applies the equivalent receipt rule: `TOOL_STARTED` is emitted at the actual invocation boundary, `TOOL_COMPLETED`/`TOOL_FAILED` only after the response or exception path, and `FILE_CHANGED` only when pre/post SHA-256 or absence proofs verify a real mutation (`main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:159-162`, `:228-236`, `:257-260`, `:271-274`, `:496-509`).

**Reusable rule:** never render a planned tool as if it ran. User-visible progress must be backed by a real start, terminal outcome, bounded reason, or verified file hash.

### 3.4 Progressive disclosure means quiet by default, countable detail on demand

The Antigravity analyzer itself is aggregate-only and does not observe the official UI, so it cannot prove how Antigravity renders progressive disclosure. The transferable local pattern is layered disclosure: short user request -> paste-ready brief -> validated signal -> execution receipt. The `/chat` implementation makes that layering explicit:

- The browser sanitizes each execution signal, allowlists event types, bounds text/counts, and drops secret-like narration (`main/resources/static/js/chat-progress-view.js:87-113`).
- The execution dock is a closed `<details>` element hidden by default (`main/resources/static/js/chat-progress-view.js:302-320`). A direct answer with no operations, files, validations, or searches suppresses both commentary and the dock (`main/resources/static/js/chat-progress-view.js:323-347`).
- When activity exists, the collapsed summary shows counts only — tools/agents, searches, evidence, changed files, validations, cancellation — while expanded rows are capped at 8 operations, 8 files, and 4 validations, with omitted-count disclosure (`main/resources/static/js/chat-progress-view.js:349-432`).
- The backend record is likewise bounded and answer-scoped (`main/java/com/example/lms/dto/AnswerExecutionTrace.java:18-28`), trims execution rows while recording `execution.events.omittedCount` (`main/java/com/example/lms/dto/AnswerExecutionTrace.java:444-460`), and preserves pinned milestones during eviction (`main/java/com/example/lms/dto/AnswerExecutionTrace.java:522-537`).
- The event contract says it never carries raw prompts, queries, tool arguments/outputs, private reasoning, secrets, or absolute paths (`main/java/com/example/lms/dto/ChatStreamEvent.java:346-349`); event type, lifecycle, actor, path, change kind, and narration are allowlisted/sanitized in the compact constructor (`main/java/com/example/lms/dto/ChatStreamEvent.java:366-391`), including PII/redactor rejection for narration (`main/java/com/example/lms/dto/ChatStreamEvent.java:443-451`).

For completed answers, the renderer can restore recorded events and reconcile the server's omitted count with the answer trace. This keeps the evidence available after the live progress display ends and carries the omission count into the completed-answer detail (`main/resources/static/js/chat-progress-view.js:735-755`, `:769-798`, `:877-878`). In a synthetic continuation such as “Same topic, shorter,” the answer can preserve the topic and latest constraint while the execution panel supplies any observed activity. A planned search with no start receipt contributes no executed-search claim.

**Reusable rule:** clean answers are not produced by hiding uncertainty; they are produced by separating final user value from bounded, optional operational evidence.

### 3.5 Dynamic effort scales internal work independently of visible brevity

The Antigravity-oriented orchestrator does not equate a short request with low effort:

- READY tasks are dynamically scored by base priority, downstream unblock fan-out, repair urgency, and age (`scripts/agy_continuous_engine.py:524-550`). Routing sends independent counterexamples/acceptance to SOL-5, repeated localized failures to Codex, fixed-core integration to the main orchestrator, deep architecture analysis to SOL-1, and disjoint slices to Devin when admission is open (`scripts/agy_continuous_engine.py:553-589`).
- SOL effort selection starts from task class, difficulty, criticality, downstream unblock count, and repeated failures: low only for narrow low-difficulty work, high for complex/critical/high-unblock work, and ultra for repeated failure on complex or critical work (`scripts/orch/dyn/adaptive_allocator.py:87-94`). Learned evidence can step effort up after rework or down after high acceptance/low rework (`scripts/orch/dyn/adaptive_allocator.py:95-106`), while the model remains fixed and the final tier is catalog-verified (`scripts/orch/dyn/adaptive_allocator.py:107-123`).
- Worker count is separately demand- and resource-shaped by critical work, Devin capacity, RAM, CPU, disk, in-flight workers, and verifier reserve (`scripts/orch/dyn/adaptive_allocator.py:148-170`). Prior comparison also notes that planner and executor roles can have separate effort where the client exposes them (`docs/ops/constraint-routing-20261206/workers/d04-agy-cli-devin-exec-compare.md:9-12`).

The product-side lesson is already encoded: `explicitReasoningEffort` is decoupled from output verbosity so a concise hard answer can retain high reasoning effort (`main/java/com/example/lms/llm/OpenAiEndpointCompatibility.java:318-352`; diagnosed at `docs/ops/constraint-routing-20261206/FINAL_CAMPAIGN_REPORT.md:42-43`). The routing priority order likewise puts security, explicit user constraints, factual/tool requirements, and completeness before model fit and cost/latency (`docs/ops/constraint-routing-20261206/FINAL_CAMPAIGN_REPORT.md:70-79`).

**Reusable rule:** visible brevity controls output verbosity only. Request complexity, evidence risk, repeated failure, and downstream impact control internal reasoning/tool effort.

## 4. Transfer contract for `/chat`

1. **Input expansion stays internal.** Treat short casual or technical inputs as intent seeds. Use deterministic classification and existing context before asking clarification; do not echo analyzer, router, prompt, or planner scaffolding in the final answer.
2. **Carryover is selective and owned.** Pin the newest user correction, active topic, explicit format/length constraints, evidence provenance, and unresolved question. Honor explicit topic reset; do not carry stale assistant recommendations or hidden planner state.
3. **Tool truthfulness is mandatory.** Emit user-visible tool/search/file events only at real invocation or verified mutation boundaries. Planned-but-not-run work stays invisible or is labeled as skipped/held with a bounded reason.
4. **Default quiet, optional evidence.** Direct answers with no external work remain silent. Complex work shows one sanitized progress line plus a collapsed count summary; detail is expandable, bounded, and omissions are counted honestly.
5. **Effort is invisible but accountable.** Output length and reasoning effort remain separate. The public answer need not expose effort mechanics, but the answer-scoped trace must retain enough selected/requested/observed fields for independent verification.
6. **No scaffold leakage.** Raw prompts, private reasoning, tool arguments/outputs, secrets, absolute paths, transcript IDs, and internal orchestration prose are never final-answer content. Final answers contain the user-facing result, needed uncertainty, citations, and at most a sanitized summary of executed work.

## 5. Remaining uncertainties

- No official Antigravity UI source was inspected; planner/executor and progressive-disclosure behavior in the official client remain partially unobserved. The strong evidence here is the local analyzer contract, orchestration code, and `/chat` implementation.
- The empirical corpus is operations-heavy and tail-clipped. It should not be used to tune casual-answer frequency or user-turn ratios without a clean interactive sample.
- Cache share is not semantic correctness. Multiturn correctness still requires direct tests of newest-correction priority, topic reset, citation preservation, and zero cross-session leakage.

## 6. Fallback verification

- `python -B -m pytest -q -p no:cacheprovider scripts/test_agy_desktop_session_patterns.py scripts/test_orchestra_resume.py` exited 0 with 10 passing tests. The synthetic cases cover extraction, tail clipping, contiguous tool-step binding, same-task continuation in both directions, and rejection of changed signals, validator revisions, and source preimages.
- The saved aggregates supply the empirical counts. The source review and local fixtures leave the official Desktop rendering and current provider execution unobserved.
