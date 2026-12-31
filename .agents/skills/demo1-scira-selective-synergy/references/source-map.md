# Source Map, Verified Local Seams & Ownership Boundaries

Reference for `demo1-scira-selective-synergy`. Verified read-only on `2026-12-31 KST` against local HEAD `b842271add5a95c21c49bf7e27c3c68def8b30cb` (`codex/owned-runtime-browser-restart`). Re-verify hashes before acting on live files.

## 1. License & Pinned Scira Reference Boundary (Principles Only)

- **AbandonWareAi local `LICENSE`**: `MIT` (SHA12 `6769D4027E4E`).
- **Scira pinned ref**: `https://github.com/zaidmukaddam/scira` @ `e1692f5bdec7ec3f6482a24e0c6cf9b483d810f9` (`AGPL-3.0`).
- **Hard Rule**: Metadata/hashes via `scripts/scira_ref_fingerprint.py` only (6/6 matched in `data/agent-handoff/scira-tool-setup-20261231/scira_fingerprint_live.json` & `scira_fingerprint_snapshot.json`). Zero copying, translation, or porting of Scira code, prompts, tests, logos, or UI assets. Check AGPL-3.0 obligations whenever reviewing distribution or modified network use.

| Principle | Scira Pinned Anchor (blob12) | Re-Review Trigger | Local Disposition |
|---|---|---|---|
| **P0** Tool eligibility / lazy load / 1-round convergence | `lib/search/group-config.ts` (`634ac1e9fff2`, L2431–2465), `lib/search/tool-loader.ts` (`4ecae931ad74`, L27–76), `app/api/search/route.ts` (`97c9ab4fe4a9`, L1458–1488) | Blob SHA change or new tool surface | Adapt principle in thin selector; keep existing Java registries |
| **P1** Partial success preservation vs failure/fallback | `lib/tools/retrieve.ts` (`c952404882eb`, L580–646), `lib/tools/web-search.ts` (L563–591, L687–736) | Blob SHA change or failure-class redesign | Keep existing `WebSearchRetriever` outer classifier; mirror separation in skill verdicts |
| **P2** Core answer + on-demand depth | `lib/search/group-config.ts` (`634ac1e9fff2`, L440–469, L2197–2236) | Observed answer compression defect on same-input trace | Keep existing verbosity/output policies; concise summary + on-demand references |
| Out of scope | `lib/tools/extreme-search.ts` (`e50de62dd30f`), Scira DB/Auth/Next.js/Vercel AI SDK/Scira MCP/UI clone/unlimited deep search | Never auto-adopt | `REJECT` (do not import or clone) |

## 2. Verified AbandonWareAi Local Java Seams (Preserve — Do Not Duplicate)

Verified read-only by Wave 1 Devin `D02-D03` & `D04-D05` (2026-12-31 KST):

### Tool Eligibility, Registry & Prompt Allowlist (`D02-D03`)
- `main/java/com/example/lms/config/AgentToolOpsConfig.java:113-119,122-126,133-141` — filters `web.search` by `catalog.webSearchEnabled()`, registers fallback only when absent, constructs single `AgentToolInvoker` wiring.
- `main/java/com/abandonware/ai/agent/tool/ToolRegistry.java:15-19,36-51,64-67` — first-writer ownership; duplicate registrations increment counters/trace keys without replacing first tool.
- `main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:40-41,94-101` — `invokeForPrompt` allowlists only `web.search` and `kg.query`; rejects others with `prompt_tool_not_supported`.
- `main/java/com/abandonware/ai/agent/tool/AgentToolInvoker.java:127-152,195-202,468-494` — manifest/registry check, `@RequiresScopes` + consent/admin gate, per-request `allowWeb` guard (`web_search_request_disallowed`).

### Outer Failure Classification & Partial Success Preservation (`D02-D03`)
- `main/java/com/example/lms/service/rag/WebSearchRetriever.java:201-245` — catches outer failures, re-interrupts thread (`214-216`), preserves prior same-query evidence (`224-229`), writes `failureClass/resultState/zeroResults` only when empty (`230-236`), rethrows caller cancellation via `ChatRunExecutionContext.throwIfCancelled()` (`241-242`).
- `main/java/com/example/lms/service/rag/WebSearchRetriever.java:249-261,1519-1542,1570-1589` — maps `cancelled`, `timeout_or_budget` (exhausted), `provider_empty` (confirmed empty), `parse_error`, `auth_or_config` (401/403), `rate_limit` (429), `provider_error`.

### Cancellation, Deadline Budget & Answer-Depth Policies (`D04-D05`)
- `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java:15,299-328,830-839,874-892,1017-1022` — per-request/total `TimeBudget`, tighter `requestDeadline()`, exact-run cancellation handles, interrupt/cancel throw boundary.
- `main/java/com/example/lms/service/verbosity/VerbosityDetector.java:13` — query/requested-length classifier.
- `main/java/com/example/lms/service/ChatWorkflowOutputLengthPolicy.java:8` — output-budget prompt policy.
- `main/java/com/example/lms/prompt/StandardPromptBuilder.java:51,831-838,925-938,1144-1191` — adaptive depth gate, evidence-depth instructions, output-budget block, expansion guidance.
- `main/java/com/example/lms/service/answer/AnswerExpanderService.java:33-36,140-164,199-220,231-281` — skips brief/exhausted/insufficient budget, time-bounded expansion, numeric/empty/short rejection.
- `main/java/com/example/lms/service/ChatWorkflow.java:4448-4451,4821-4824,5628-5633` — attaches output policy, maps ultra->deep `responseLength`, expands only when short & unsuppressed.

Also preserve existing Query Expansion/Self-Ask/ExtremeZ, NightmareBreaker/Silent Failure, official-doc attribution, Naver/Brave-first (Exa secondary HOLD), user context/save/Stop/ACK.

## 3. Orchestration, Model Policy & Skill Precedence Anchors (`D09`, `D10-D11`)

- **Model Profiles** (`scripts/agy_native_policy.py:17-30,266-341,361-383`, `configs/agy-model-policy.json:3-11`):
  - `NEON_ACTIVE_DEV` / `CARBON_ACTIVE_DEV`: `128 KiB` soft budget, direct active dev allowed, offload threshold 3 files.
  - `HYDROGEN_ORCHESTRATOR`: `32 KiB` soft budget, summary-only context, offload threshold 1 file (bounded direct max 2 files / 1 repeated failure).
  - Unidentified/legacy blocked fallback: `12 KiB`. `neverMutateUserModel: true`; auto never guesses silently.
- **Free Devin Admission & Zero Retry** (`scripts/devin_fleet_orchestrate.py:29,72,95-115,171,178-180,217-239,262-264,301-305,397`, `scripts/devin_free_model_policy.py:14-16,31-41,139-140,184-190`, `scripts/agy_native_policy.py:555-558,584-599`):
  - Default `swe-2-1-max`, `paidFallbackBlocked: True`, launch halts on `model_admission_hold`, `bind-edit-run` only after `run_id` exists, circuit opens on `401/403/429` (`DEFERRED_CIRCUIT_OPEN`, `retryAllowed: False`).
- **Skill Precedence (`A10`)** (`scripts/antigravity_skill_doctor.py:35-65,154-169`):
  - App: `workspace > workspace_plugins > global_config > global_config_plugins > global_agents`
  - CLI: `global_cli > global_cli_shared > workspace > workspace_plugins > global_config > global_config_plugins > global_agents`
  - IDE: `workspace > workspace_plugins > global_config > global_config_plugins` (verify legacy `~/.gemini/antigravity/skills` directly if surface fallback occurs).
  - Plugin skills are namespaced `<plugin>:<skill>`. Do not force-sync drifted legacy copies without cause.

## 4. Parallel Scira Track Ownership Boundary (Do Not Compete / Overwrite)

| Track / Signal | Recorded Artifact / Status | Boundary Rule |
|---|---|---|
| `SCIRA-TRACE` (`SCIRA-CODEX-20261231-02`) | `var/scira-trace-20261231-02/DOT.ko.md` (DTO skipReason 2 values, 8192B; original apply/deploy `HOLD`) | Read-only reference only |
| `SCIRA-DTO-BOUNDARY-20261231-01` | `var/scira-dto-boundary-20261231-01/README.ko.md` (boundary `run-03` PASS; apply `HOLD`) | Read-only reference only |
| `SCIRA-DOT-20261231-01-03` (Skydive outer) | `var/skydive-scira-outer-20261231/SCIRA-DOT-20261231-01-03.md` (`sdscira-*` released; runtime deploy `NOT_RUN`) | Do not re-edit `WebSearchRetriever.java` |
| `scira-ui-20261231-01` | `var/scira-ui-20261231-01/verification.json` (`productApplied=false`, isolated only) | Do not apply UI candidate |
| `scira-tool-setup-20261231` (Rev 2.2) | Signal `95ecd3f69b7d` (`STAGED_AWAITING_ACK`, `autoSent=false`) | Do not re-send or fabricate ACK |
| `codex_sol` PID `45596` | Live module `10f2e17c76c1` vs disk `7F42A72F9FFC` (`autoRespawnedByHost=false`) | Never kill; official UI refresh when idle |
