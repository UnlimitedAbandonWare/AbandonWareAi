---
name: adapt-antigravity-development
description: 'Connect Antigravity Desktop discovery, byte-fingerprint currency, scoped memory primer, and 6-stage Git/runtime verification without duplicating Self-Ask.'
---

# Adapt Antigravity Development (Thin Desktop Bridge)

Use this thin connection skill when running or resuming development cycles in **Antigravity Desktop** on `C:\AbandonWare\demo-1\demo-1\src`. It bridges Desktop-specific customization discovery, checkout currency checks, scoped episodic recall, and Git/runtime stage separation while keeping common Self-Ask judgment in its single canonical owner.

## 1. Role Separation & Non-Duplication

- **Common Self-Ask (Single Owner)**: Delegate approval-quiz and reversible/irreversible classification to [demo1-vibe-selfask-judge-auto](../demo1-vibe-selfask-judge-auto/SKILL.md). Do not copy or fork the `POSITIVE -> NEGATIVE -> COUNTEREXAMPLE -> NEUTRAL JUDGE` loop across skills.
- **Deadline & Scope Judgment**: Apply [DEMO1-DEADLINE-SCOPE-JUDGMENT.md](../../../docs/agents-rules/DEMO1-DEADLINE-SCOPE-JUDGMENT.md) before adding optional scope.
- **Fleet & Multi-Agent Handoff**: Use [demo1-agy-fleet-commander](../../plugins/demo1-agy-fleet-orchestrator/skills/demo1-agy-fleet-commander/SKILL.md) for Antigravity-led campaigns (`executionOwner="agy"`) and [demo1-swe21-sol-orchestrator](../demo1-swe21-sol-orchestrator/SKILL.md) for Codex continuation handoffs.

## 2. Customization Discovery, Precedence & Storage Boundaries

- **Discovery**: Antigravity App discovers workspace `.agents/skills/<name>/SKILL.md` up to the repository root and global `~/.gemini/config/skills/<name>/SKILL.md`. The legacy `~/.gemini/antigravity/skills/` applies to the standalone IDE. Confirm the active skill in the installed client. [Official skill locations](https://antigravity.google/docs/skills/#antigravity-app-skill-locations)
- **Cumulative Rules & Token Budget**: `always_on` rules share Antigravity's `20,000`-token `defaultRulesBudget` (`24,000` bytes per file). Over-budget root rules (`AGENTS.md`) are demoted to file-path pointers — keep `.agents/rules/*.md` concise and store episodic logs in on-demand indexes (`data/agent-handoff/grokbot/sessions_index.json`).
- **Platform Separation**: GPT Pro web personal skills and memory, Antigravity local sessions, Codex Desktop journals, project rules, and product `/chat` memory each have their own storage. Inspect the exact client before claiming a skill loaded. If GPT Pro web skills are inaccessible, record them as unobserved and use the local policy and verification evidence for a correction brief.
- **Verification**: Validate edited skills with `python -B scripts/skill_frontmatter_lint.py` and confirm discovery -> selection -> task application separately from file creation.

## 3. Execution, Scoped Memory & Currency Cycle

1. **Checkout & Lease Currency**:
   - Inspect live ownership and leases first: `python -B scripts/agent_scope_lease.py check --path <repo-rel>`.
   - Reuse [task_context.py](../../../scripts/task_context.py) (`capture_checkout` / `require_current_checkout`) to detect same-`HEAD` byte changes across `scripts/`, `main/java/`, `src/test/`, `docs/`, `.agents/skills/*/SKILL.md`, and `.agents/rules/*.md` (`STALE_PASS` vs `VERIFIED_PASS`).
2. **Goal/Scope-Matched Memory Primer**:
   - Pull task-scoped context and `work_journal` commit experiences (`AUTO:committed` / `AUTO:experience`) without cold `git log` scans:
     `python -B scripts/grokbot_memory_primer.py --antigravity --task-id <taskId> --path <repo-rel> --query "<keywords>" --max-chars 1200`
   - Query historical Grok sessions on demand via `python -B scripts/grok_to_agy_memory_bridge.py search "<keyword>"` or `python -B scripts/grok_memory_recall.py "<keyword>"`. Use these results as historical evidence. For current model selection, use the latest user instruction and the [model policy](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md#carbon-primary-commander-correction).
3. **Constants vs. Task Variables**:
   - Keep standing guards (secret redaction, foreign lease/staging preservation, common verifier) constant; record session-specific allocations (e.g., `SOL 6.2` session count, `Devin` slot target, live `effectiveModelCap`, model corrections) as bounded task variables in `campaign.json` / `journal.json` with timestamps and evidence. Never bulk-replace historical quotes or filenames such as [DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md](../../../docs/agents-rules/DEMO1-ROLE-DEVIN-API-LOCAL-HARNESS-SOL61.md).

## 4. Six-Stage Git vs. Runtime Verification

Keep each stage's proof distinct:
1. **Local Edit**: Preimage/postimage SHA-256 and focused diff.
2. **Staged Index**: Selected owned paths only (`python -B scripts/codex_git_inspect.py diff-names --cached`), preserving foreign staging.
3. **Local Commit**: Authorized selective commit via [agent_git_vibe_commit.py](../../../scripts/agent_git_vibe_commit.py) (`--dry-run` plan or `--task-id <taskId>` journal link).
4. **Remote Push**: Separate authorization boundary; never implied by local commit.
5. **Live Runtime / Process Apply**: Long-lived JVM (`18180`) or stdio MCP servers keep old in-memory code until explicitly reloaded/restarted; verify the live process separately from disk/commit state.
6. **Acceptance**: Focused test/verifier execution (`scripts/common_verifier.py` / independent `SOL-5` receipt) with `NOT_RUN` stated explicitly for unexecuted surfaces.

## 5. Bidirectional UnlimitedAbandon DOT Relay & Adaptive Context Battery

- **Single Owner per Operation**: [agy_context_sentinel.py](../../../scripts/agy_context_sentinel.py) owns native compaction `CHECKPOINT` re-anchoring; [agy_dot_relay.py](../../../scripts/agy_dot_relay.py) owns `chatgpt_dot` advisory cards, challenge linkage, and receipts; [demo1-vibe-selfask-judge-auto](../demo1-vibe-selfask-judge-auto/SKILL.md) owns unresolved conflict judgment (`<=1` recall and `<=1` decision evaluation per turn).
- **System Isolation & Origin Boundary**: Keep `antigravity_desktop`, `chatgpt_dot` (ChatGPT UnlimitedAbandon DOT), `local_codex_dot` (local `dot`/Codex CLI), and `product_rag_memory` (`/chat` RAG) strictly separated. Per-export one-time `challengeNonce` goes only into `DOT_PASTE_PACKET.md` (`challengeSha256` in ledger); offline file imports never set `liveCrossProductVerified=true`.
- **Live Hook Wiring & Zero-Bloat Adaptive Battery**: [agy_fleet_hook.py](../../../scripts/agy_fleet_hook.py) (`--managed-pre` and `--register-stop`) invokes [agy_dot_relay.py](../../../scripts/agy_dot_relay.py) under a `0.35s` fail-open lock budget and pure-Python `.git/HEAD` anchor:
  - Steady healthy turns emit **0 added bytes**; deltas (`<=1,199B` combined) fire only on compaction, context shortage/session switch, or unapplied `FRESH` DOT advisories.
  - Session switches preserve 5 verified continuity fields (`taskId`, `goal`, `allowedPaths`, `verifiedCheckoutAnchor`, `latestVerifiedCheckpoint`) plus `scopeState=="current"` commit experiences (`commit`, `pattern`, `failedApproach`), without evicting older `FRESH` goal-compatible memories when a newer sibling drifts.
  - `--register-stop` idempotently refreshes `agy_to_dot_outbound.card.json` (`<=1,599B`) and `DOT_PASTE_PACKET.md` only after verified task receipts advance the watermark.

## 6. Conditional 3-Stage Recall, Directive Guardrail & 5-Store Roles

- **3-Stage Recall (`scripts/conditional_memory_router.py`)**: Stage 1 checks scope/Git origin/leases/`C1..C7` (`0` scans when clean); Stage 2 retrieves `CDR` (`CURRENT`/`DRIFT`), `HK-*`, `CGP-*`, `CE-*`; Stage 3 reconciles Codex+AGY+GitHub (`agy_turn_cockpit(focus="recall:<q>")`).
- **Directive Correction & 9Q Self-Ask (`scripts/conditional_change_guardrail.py`, `scripts/dot_brief_check.py`)**: Outputs `NORMAL_EXECUTION` / `CONDITIONAL_CORRECTION` / `PARTIAL_HOLD` (`continuableLanes`) + `SCOPED_4Q`/`FULL_9Q` (`focus="guard:check:<q>"`).
- **5-Store Boundary**: `Memory` (criteria) · `Skill` (procedures) · `Project Rules` (constraints) · `GitHub` (commits/metrics) · `Session Log` (unverified).
