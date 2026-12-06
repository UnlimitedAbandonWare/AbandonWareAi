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

- **Discovery Precedence**: Workspace `.agents/skills/<name>/SKILL.md` (with `.agent/skills` legacy compatibility) overrides global `~/.gemini/antigravity/skills/<name>/SKILL.md` and built-in skills of the same `name`.
- **Cumulative Rules & Token Budget**: `always_on` rules share Antigravity's `20,000`-token `defaultRulesBudget` (`24,000` bytes per file). Over-budget root rules (`AGENTS.md`) are demoted to file-path pointers — keep `.agents/rules/*.md` concise and store episodic logs in on-demand indexes (`data/agent-handoff/grokbot/sessions_index.json`).
- **Platform Separation**: ChatGPT personal skills/memory, Antigravity local workspace/global files, and product `/chat` RAG memory are separate stores. Never assume cross-platform sync without reading the local target file; do not claim CLI-only `/skills reload` as a Desktop UI command.
- **Verification**: Validate edited skills with `python -B scripts/skill_frontmatter_lint.py` and confirm discovery -> selection -> task application separately from file creation.

## 3. Execution, Scoped Memory & Currency Cycle

1. **Checkout & Lease Currency**:
   - Inspect live ownership and leases first: `python -B scripts/agent_scope_lease.py check --path <repo-rel>`.
   - Reuse [task_context.py](../../../scripts/task_context.py) (`capture_checkout` / `require_current_checkout`) to detect same-`HEAD` byte changes across `scripts/`, `main/java/`, `src/test/`, `docs/`, `.agents/skills/*/SKILL.md`, and `.agents/rules/*.md` (`STALE_PASS` vs `VERIFIED_PASS`).
2. **Goal/Scope-Matched Memory Primer**:
   - Pull task-scoped context and `work_journal` commit experiences (`AUTO:committed` / `AUTO:experience`) without cold `git log` scans:
     `python -B scripts/grokbot_memory_primer.py --task-id <taskId> --path <repo-rel> --query "<keywords>" --max-chars 1200`
   - Query historical Grok sessions on demand via `python -B scripts/grok_to_agy_memory_bridge.py search "<keyword>"` or `python -B scripts/grok_memory_recall.py "<keyword>"`.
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
