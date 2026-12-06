# D11 Tool Execution, File-Change Receipt & Multi-Agent Attribution Prototype

Run: `devin-sub/20261206-092002-devin-11-tool-execution-file-cha-42e730`  
Base inherited from the brief: `codex/owned-runtime-browser-restart @ d325a1e2d00e7c45226ed7c455a543ad4feda6a7`  
Status: **reference contract implemented and verified offline**. This is not a product-source mutation, compile verdict, or live-server verdict.

## Evidence base and artifact index

Inputs used without re-auditing their upstream scope:

- d02 separates PLANNED from STARTED, MODEL_EXPLANATION from TOOL_RECEIPT, and file mutation from validation. It also states that the live wire literal is `FILE_CHANGED`, not `FILE_MODIFIED`, and that runtime verification needs a separate validation receipt (`d02-codex-cli-agy-event-bridge.md:52-93`).
- d07 identifies the current invoker, receipt, roster, Nova and publication seams and proposes the ownership model implemented here (`d07-agent-tool-multiagent-hooks.md:19-31`).

D11 artifacts:

| Artifact | Role |
| --- | --- |
| `var/codex-chat-poc/d11-tool-file-agent-hooks/hook_contract_reference.py` | Executable offline reference model. Wire allowlists and redaction are lines 14-31 and 63-129; exact-run/attempt fencing lines 142-164; file receipt verifier lines 183-235; tool hook ordering lines 245-318; deterministic merge lines 333-335; roster ownership lines 338-418; Nova absolute-budget rule lines 421-431. |
| `var/codex-chat-poc/d11-tool-file-agent-hooks/run_hook_contract_tests.py` | Runnable stdlib `unittest` suite and receipt writer. Redaction scanner: lines 34-77; file-receipt cases: lines 97-126, 160-171, 196-237, 307-321; roster/Nova cases: lines 128-158, 239-248, 259-287; terminal matrix: lines 289-305; receipt writer: lines 328-365. |
| `var/codex-chat-poc/d11-tool-file-agent-hooks/hooks_test_receipt.json` | Generated receipt. Command and exit code lines 3-6; 15/15 pass lines 7-13; artifact hashes lines 14-17; redaction PASS over 26 public events with zero violations lines 18-38; acceptance coverage lines 39-75; per-case outcomes lines 77-203. |

## Reference wire contract

Use the existing `ChatStreamEvent.ExecutionEventSignal` envelope. It already allowlists `TOOL_STARTED`, `TOOL_COMPLETED`, `TOOL_FAILED`, and `FILE_CHANGED`, plus lifecycle states `STARTED`, `COMPLETED`, `PARTIAL`, `FAILED`, `CANCELLED`, and `SKIPPED` (`main/java/com/example/lms/dto/ChatStreamEvent.java:351-371`). The wire sanitizer already restricts actor/token shape, relative target paths, protected secret-shaped filenames, change kinds, and narration (`ChatStreamEvent.java:374-452`).

| Event | Owner | Required ordering and fields |
| --- | --- | --- |
| `TOOL_STARTED/STARTED` | Tool invoker or roster worker | Exactly once per admitted attempt, immediately before `tool.execute` or `agent.run`; actor is `tool:<manifestId>` or `agent:<registryId>`; one server-generated opaque `operationIdHash` is stable for the attempt. No event for policy rejection, disabled admission, pre-call skip, expired deadline, unavailable agent, or capacity rejection. |
| `FILE_CHANGED/COMPLETED` | Authorized mutation owner through invoker projection | Optional, at most eight accepted facts, after start and before the tool terminal. Public fields are only `targetPath`, `changeKind`, `count=1`, `verdict=APPLIED`, actor, operation hash, and time. It is a mutation receipt only, never a validation/build/test claim. |
| `TOOL_COMPLETED/COMPLETED` | Single terminal owner | Tool `OK` or roster accepted `OK`; exactly one terminal per started attempt. |
| `TOOL_COMPLETED/PARTIAL` | Roster collector | Preserve a usable `PARTIAL` agent result as partial; do not project it as a clean completion. |
| `TOOL_FAILED/FAILED` | Single terminal owner | Tool `FAIL_SOFT`, typed execution exception, evidence-path failure, agent failure, or timeout. |
| `TOOL_FAILED/SKIPPED` | Single terminal owner | A post-start skip only. Pre-start skip has no execution-start event. |
| `TOOL_FAILED/CANCELLED` | Collector/run fence | Cancellation or race retirement while the exact run remains open. A closed/retired fence suppresses later worker events. |

## AgentToolInvoker integration contract

The live invoker already has the relevant seams: start currently precedes `tool.execute` at `main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:139-163`; terminal branches are at `AgentToolInvoker.java:224-277`; the existing file-receipt consumer is `AgentToolInvoker.java:484-510`. The reference contract tightens those seams as follows:

1. **Admission boundary.** Resolve manifest, consent, policy, feature flags, budget, and request-level skip before creating execution facts. A rejection or pre-call skip is a typed local result only; it must not fabricate `TOOL_STARTED`.
2. **Start boundary.** Create the opaque operation hash before dispatch. Capture wall time and monotonic time immediately before `tool.execute`, then emit `TOOL_STARTED` once. Admission time is not execution duration.
3. **Single terminal decision.** After the response, file-receipt projection, and evidence path have been classified, emit exactly one terminal. Matrix: `OK -> TOOL_COMPLETED/COMPLETED`; `FAIL_SOFT -> TOOL_FAILED/FAILED`; post-start `SKIPPED -> TOOL_FAILED/SKIPPED`; typed exception -> `TOOL_FAILED/FAILED`; cancellation while open -> `TOOL_FAILED/CANCELLED`. An evidence-callback failure may change the single terminal to failure, but must never produce completion followed by a second failure.
4. **Ordering.** Per operation, drain in this order: start, verified file facts, terminal. Ordering is causal evidence; it is not proof that validation ran.
5. **Redaction.** Never project raw prompts, queries, tool input/output, stdout, stderr, exception text, private reasoning, credentials, file contents, absolute paths, owner identifiers, or digest values. Digest values stay inside the trusted mutation lane.

## File-change receipt contract

The current live consumer validates tuple shape and modified-hash inequality but still accepts untyped `response.changedFiles` (`AgentToolInvoker.java:484-510`). The reference verifier in `hook_contract_reference.py:183-235` is the integration target:

| Rule | Required behavior |
| --- | --- |
| Provenance | Accept only an operation-bound internal receipt from the authorized mutation owner. Reject spoofed/freeform response rows, unknown owners, and operation mismatches. |
| Path | Canonical workspace-relative path only; reject absolute paths, `..` escape, protected secret-shaped paths, and link/reparse escape before projection. |
| Batch | Reject a batch over eight rows before projection. Deduplicate by operation, path, and change kind; conflicting duplicates are rejected. |
| `MODIFIED` | Require valid pre and post SHA-256 values and require them to differ. Equal, missing, or malformed digests produce no `FILE_CHANGED`. This is the strict meaning of “only when pre/post SHA-256 differs.” |
| `ADDED` | Preimage absence must be independently verified and the postimage SHA-256 must be valid. Because the pre-image is absent, there is no pre digest to compare. |
| `DELETED` | The pre-image SHA-256 must be valid and postimage absence must be independently verified. Because the post-image is absent, there is no post digest to compare. |
| Projection | Emit only safe path/kind/count/verdict metadata. Never emit pre/post hashes or file bytes. A file receipt can coexist with a later tool failure; validation remains a separate receipt. |

## MultiAgentRunService/NovaCore integration contract

Live seams: worker admission/start/result behavior is `main/java/com/example/lms/agent/roster/MultiAgentRunService.java:109-177`; collector and cancellation are `MultiAgentRunService.java:194-235`; deterministic merge is `MultiAgentRunService.java:237-269`; `AgentResult.ok()` includes `PARTIAL` at `main/java/com/example/lms/agent/roster/ProductAgent.java:47-53`; Nova full-run and stage budgeting are `main/java/com/example/lms/agent/nova/NovaCoreAgent.java:152-200` and `main/java/com/example/lms/agent/nova/NovaCorePlanner.java:160-244`.

1. **Attempt identity.** Create one opaque attempt/operation ID before queueing so worker and collector refer to the same attempt. Do not derive identity from session lookup or mutable thread state.
2. **Per-agent attribution.** The real worker emits `TOOL_STARTED` as `agent:<registryId>` only after permit acquisition and after cancellation, deadline, and availability checks, immediately before `agent.run`.
3. **Collector-only terminal ownership.** Workers return typed results; they do not emit terminal dispositions. The collector accepts a finished result or retires the attempt exactly once. `OK -> TOOL_COMPLETED/COMPLETED`, `PARTIAL -> TOOL_COMPLETED/PARTIAL`, failure/timeout -> `TOOL_FAILED/FAILED`, race/cancel retirement -> `TOOL_FAILED/CANCELLED`.
4. **P6 deadline/cancel safety.** Fence race losers before interrupting them. An interrupt-ignoring loser cannot publish late progress or a late result. A cancellation request never releases capacity; the permit returns only when the actual worker exits. Child and judge work spend the inherited absolute deadline.
5. **Deterministic merge.** Response rows keep the user's requested agent order. Merge input uses only nonblank `OK`/`PARTIAL` results and deterministic ordering: `OK` before `PARTIAL`, citation count descending, then `agentId` ascending. The judge merge is optional; judge rejection, timeout, cancel, or expiry falls back to the same deterministic merge without retry.
6. **Nova boundary.** The roster owns outer Nova run status. Nova's nested correct/decide/retrieve/compose/verify stages remain observe-only diagnostic facts unless a future explicitly scoped metadata publisher is added. Stage budgets derive from the inherited absolute deadline and cannot rebase or extend it. `ChatWorkflow` retains ownership of separate defense-verification events.

## P6 boundary matrix

| Boundary | Integration invariant |
| --- | --- |
| Pre-dispatch | Capture exact run/owner, revision, consent/settings generation, manifest/roster admission, capacity, and parent monotonic deadline. No start event on rejection or pre-call skip. |
| In-flight | Bounded work and telemetry queues; immediate rejection; no caller-runs. Pass the same absolute deadline through workers, Nova stages, and judge. Cancellation requests interruption but never releases a live worker's permit. |
| Result acceptance | Recheck exact run, owner, lease/revision, current consent/settings, arrival time, result shape, and attempt fence. Serialize terminal ownership with race/cancel/expiry decisions. Discard late events and results. |

## Publication and redaction contract

The publication path must remain metadata-only and non-blocking, consistent with `ChatRunExecutionContext.reportExecution` (`main/java/com/example/lms/service/chat/ChatRunExecutionContext.java:157-174`). Use exact-run binding, bounded ingress, immediate try-offer, one serialized drain at the publication owner, and private drop counts. Never wait for telemetry during answer finalization, retry terminal telemetry on the request thread, stamp a dropped offer, or publish through a session lookup into another run.

The executable redaction model mirrors the wire sanitizer in `hook_contract_reference.py:14-31` and `63-129`. The test scanner blocks the key names and value shapes listed in `run_hook_contract_tests.py:34-77`. The generated receipt reports redaction `PASS`, 26 public events scanned, and zero violations (`hooks_test_receipt.json:18-38`).

## Verification performed

Command run from the project root:

```text
python -B var/codex-chat-poc/d11-tool-file-agent-hooks/run_hook_contract_tests.py
exit 0
```

Receipt summary (`hooks_test_receipt.json:7-20`):

- 15 tests run, 15 passed, 0 failed, 0 errors, 0 skipped.
- Redaction PASS over 26 sampled public events; zero violations.
- Coverage includes the invoker terminal matrix, pre-start gates, evidence-callback single-terminal behavior, modified-hash ordering, equal-hash suppression, ADDED/DELETED absence proofs, provenance/path/batch rejection, per-agent attribution, partial preservation, admission-no-start behavior, race/cancel fencing, deterministic merge, Nova absolute-budget containment, and hostile-event redaction.

## Product implementation acceptance tests still required

This D11 run verifies the reference contract offline only. Before product completion, add focused Java tests for: post-start skip, evidence-callback failure producing one terminal, untrusted/oversize/unchanged file receipts, symlink/reparse escape rejection, an interrupt-ignoring race loser, capacity pressure, partial status preservation, stalled observer/backpressure, failed sink offer without replay cursor advance, cancel/expiry/revision-change fencing, and a second run on the same session. Those tests are not run here and must not be claimed from this artifact.
