# D13 unified 7-step auto-trigger pipeline prototype

Status: **PASS (isolated prototype)**. The prototype and all nine priority scenario tests pass in `var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/`. This is not a production service integration; it is a bounded, side-effect-light composition prototype using the existing demo-1 router, triage, recovery-probe, provider-routing, and evidence-cache primitives.

## Pipeline contract

The orchestrator records exactly seven transitions for every event: `Event/Request`, `Intent/State Analysis`, `Tool Selection`, `Auth/Precondition Check`, `Auto-Execute/Recommend`, `Result Verification`, and `Next-Action Link`. The canonical tuple is in [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L43), and the ordered executor is in [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L321). A step failure closes the chain instead of silently continuing: analysis/precondition `HOLD` or any `ERROR` marks downstream steps `SKIPPED` in the result object.

The scenario-to-tool map is explicit rather than hard-coded inside individual handlers. See [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L65).

## Composition of existing components

| Existing component | Prototype use |
| --- | --- |
| `scripts/demo1_vibe_skill_router.py` | Live catalog-backed intent/skill resolution through `RepoComposer.skill_resolve`; used by source-edit, RAG/GraphRAG, and handoff analysis. [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L194) |
| `scripts/env_session_ensure.py` | Real bounded TCP service-spec evaluation for the server-fault scenario. The test injects only the recovery-start seam; before/after health rows come from the existing evaluator. [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L211) |
| `scripts/codex_triage_cli.py` | Spring path classification, port/restart planning, and the read-only `spring port-owner` recommendation shape. [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L654) |
| `scripts/subagent_router.py` | Provider selection, non-retryable 401/403/429 handling, fallback chains, and protected-edit SOL routing with controlled health snapshots. [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L231) |
| `scripts/session_evidence_cache.py` | Canonical digest generation and matching-report comparison for receipt reuse. The prototype cache is in-memory so the test has no filesystem side effects. [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L255) |
| `scripts/vibe_test_sieve.py` | Focused-test command output preset detection (`gradle`) through the existing triage/sieve path. [`auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/auto_trigger_pipeline.py#L247) |

## Nine-scenario coverage

| Priority scenario | Covered behavior | Unit test |
| --- | --- | --- |
| Source edit skill pick | The real router resolves the source-write ask and links the selected skill as the next action. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L72) |
| Server fault recovery | A fixture TCP service is initially down, an owned injected recovery starter opens the listener, and the existing evaluator verifies the post-recovery healthy state. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L86) |
| RAG/GraphRAG trace | BM25/vector retrieval, one graph hop, answer citations, and persisted citations are compiled into a trace receipt candidate; unsupported citations fail verification. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L128) |
| Port conflict | A foreign lease/listener produces a no-kill HOLD-style recommendation and a read-only owner-check command. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L149) |
| Agent failure retry/rebalance | A Devin HTTP 429 is treated as non-retryable, Devin is excluded, and the real router selects Grok with `[401, 403, 429]` marked non-retryable. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L176) |
| Receipt cache reuse | The first identical comparison populates a digest receipt; the second identical event is a cache hit with zero comparison calls. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L233) |
| SOL/Devin/Codex routing | A protected `ChatWorkflow.java` edit is routed to SOL (`gpt-6.2-sol`) by the real router fixture. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L263) |
| Focused test selection | The exact test source becomes `com.example.chat.ChatWorkflowTest`; the recommendation contains `--tests` and split-output properties, never a blank full-suite Gradle test invocation. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L286) |
| Session-end handoff | A digest-bound handoff packet retains task, owner, phase, completed/remaining work, evidence, next command, and write boundary, with secret-material detection before acceptance. | [`test_auto_trigger_pipeline.py`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/test_auto_trigger_pipeline.py#L307) |

The machine-readable artifact records nine results, nine distinct scenarios, nine verified results, and seven step records per result in [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L1374). Notable scenario evidence includes server `downAfter: []` at [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L159), one GraphRAG hop at [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L297), Grok rebalancing at [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L536), cache hit reuse at [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L749), SOL protected routing at [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L883), and the focused selector list at [`evidence.json`](../../../../var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json#L1126).

## Verification performed

Command run from the project root:

```powershell
cmd /d /c "python -B var\synergy-amp-poc\d13-intent-auto-trigger-pipeline\test_auto_trigger_pipeline.py -v > data/agent-handoff/devin-sub/20261206-002851-devin-13-unified-7-step-auto-tri-a357d6/green.log 2>&1"
```

Observed exit code: **0**. The log shows all nine scenario tests as `ok` on lines 1-9, `Ran 9 tests` on line 12, and `OK` on line 14: [`green.log`](../../../../data/agent-handoff/devin-sub/20261206-002851-devin-13-unified-7-step-auto-tri-a357d6/green.log#L1). Python compilation of both prototype and test files also exited 0 before execution.

An earlier development run did fail one assertion because the real router returns the protected-edit reason wrapped as `conditional_fallback_from_grok:protected_edit_scope_sol_only`; the assertion was corrected to verify the stable protected-edit substring, after which the full suite passed. This was a test expectation correction, not a change to production router behavior.

## Safety and integration boundary

- No `.env`, secret, token, credential, or key material was read or printed.
- No git write operation was performed.
- No provider API call, live agent launch, Gradle test/build, server restart, port kill, or production recovery spawn was performed.
- The server test uses a loopback fixture listener and controlled service spec; production use still needs the normal guard, ownership, lease, and detached-recovery receipt path.
- Provider tests use controlled health snapshots so routing logic is deterministic and does not probe live accounts.
- The receipt cache is deliberately in-memory. Durable reuse should bind the digest receipt to the existing secure cache directory and preimage/postimage evidence before activation.
- RAG/GraphRAG verification is offline structural verification. A live rollout should connect the same seven-step receipt shape to the existing `rag-evidence-tracer` evidence path and real citation persistence records.

## Reproduction

```powershell
python -B var\synergy-amp-poc\d13-intent-auto-trigger-pipeline\test_auto_trigger_pipeline.py -v
```

The test suite rewrites `var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json` with module/test SHA-256 values and the nine scenario results.
