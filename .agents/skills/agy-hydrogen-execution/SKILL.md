---
name: agy-hydrogen-execution
description: "Adaptive execution profile for Gemini 4 Hydrogen in Antigravity Desktop on demo-1: run clear 1-2 file reversible work directly on Hydrogen High, use selective Extra once on narrow confirmed scope, escalate ambiguous/cross-module or 2nd identical failures to SOL 6.2, and offload disjoint parallel work to Free Devin (swe-2-1-max). Non-triggers: general chat, simple search, other projects/accounts, non-Hydrogen sessions, or bypassing owner/security approvals."
---

# Hydrogen Adaptive Lightweight Execution (`agy-hydrogen-execution`)

Use this workspace skill when **Gemini 4 Hydrogen** (`HYDROGEN_SUBDEALER` / `HYDROGEN_ORCHESTRATOR`) executes demo-1 work inside the official Antigravity Desktop client. It extends the existing policy in [DEMO1-SWE21-SOL-ORCHESTRATION.md](../../../docs/agents-rules/DEMO1-SWE21-SOL-ORCHESTRATION.md) and `scripts/agy_native_policy.py` — never create a parallel orchestrator.

## 1. Triggers vs Non-Triggers

- **Triggers**: Explicit Hydrogen code edits, lightweight Antigravity execution, bounded Hydrogen + SOL 6.2 / Devin delegation, or compact resume under `HYDROGEN_SUBDEALER` / `HYDROGEN_ORCHESTRATOR`.
- **Non-Triggers**: General chat, simple web/code search, other projects or accounts, sessions where Hydrogen is not identified (`UNIDENTIFIED_EXPLICIT_REQUIRED` — never guess), or security/auth/ops/destructive changes attempting to bypass owner approval.

## 2. Adaptive Execution Matrix (`32 KiB` Soft Prompt Budget)

Default posture reuses `HYDROGEN_SUBDEALER` and its `32 KiB` (`0.25x`) **soft prompt byte guidance** (bytes are not provider tokens or quota percentages). Decide the smallest adequate route with `scripts/agy_native_policy.py:evaluate_hydrogen_execution_mode(...)` or `scripts/agy_challenger_engine.py plan --model hydrogen --bounded-direct ...`:

| Situation | Decision / Tier | Rule |
|---|---|---|
| Clear, narrow, reversible (`<= 2` files, reproduced cause, `0` prior failures, non-security) | **Hydrogen High direct** (`H1_HYDROGEN_HIGH_DIRECT`) | Execute directly with focused test; zero SOL/Devin overhead. |
| Narrow confirmed scope, hard local impl (`1` prior failure, `<= 2` files) | **Selective Hydrogen Extra** (`H1_HYDROGEN_EXTRA_BOUNDED`) | One bounded Extra attempt; never lock Extra globally or retry infinitely. 2nd identical failure pivots to SOL. |
| Ambiguous root cause, cross-module design, or `>= 2` identical failures | **SOL 6.2 escalation** (`SOL_ESCALATION_DESIGN_OR_COUNTEREXAMPLE`) | Send compact card (counterexample, original ask, `file:line`, 1st failure) to SOL (`sol-1` / `codex_sol:sol_review`). |
| `>= 2` disjoint independent investigations/tests/impls or `> 2` files | **Hydrogen + Free Devin parallel** (`H2_HYDROGEN_PARALLEL_DEVIN`) | Check existing run IDs first. Single writer per file (`swe-2-1-max`, Free verified via `swe21_policy.py`). |
| Security / auth / destructive / production ops risk | **HOLD approval gate** (`HOLD_APPROVAL_OR_OWNER_GATE`) | Model effort never replaces user approval, product owner, or independent acceptance. |
| Codex commander available | Keep `HYDROGEN_SUBDEALER` | `recommendedCommander=codex`, `agy=sub-dealer-selective`. |
| Codex commander unavailable | Bounded fallback only | Reversible bounded work only when official MCP/SOL review is available; `commanderTakeoverAllowed=False` (no automatic scope/authority expansion). |
| `401/403/429`, `sharedGeminiExhausted`, `hydrogenAvailable=false`, or `remaining == 0` | **HOLD blocked boundary** (`HOLD_QUOTA_OR_DENIAL`) | Preserve existing run IDs/receipts. Zero auto-retry, account rotation, VPN/region switch, token extraction, or paid fallback. |
| Unobserved quota / plan allowance | Record `"UNKNOWN"` | Keep requested model, observed model, logged transcript tokens, and subscription quota separate. |

- **Helium policy**: Keep Helium strictly `optional_compare_only_no_auto_switch`. Consider Helium only when actually selectable in the official picker and explicitly requested by the user for a matched comparison.
- **Neon / Carbon preservation**: Never revive superseded Neon exclusions (revoked 2026-12-24 KST) and never mutate the user's picker selection.

## 3. Compact Execution & 2-Fail Stall Pivot

- Work from a **compact task card** instead of loading full session histories, full Git logs, or every skill body. See [execution-card-and-eval.md](references/execution-card-and-eval.md) for the field list and 5-archetype comparison rubric.
- **Stop-and-pivot rule**: Before retrying a failed step, require a new observation. On the **2nd identical failure** or an ambiguous interface, stop local loops and escalate one falsifiable question/counterexample to SOL 6.2.
- On compaction or resume, preserve `taskId`, `revision`, `baseCommit`, dirty file hashes, valid PASS receipts, active owner/leases, HOLDs, and the single next check.

## 4. Verification & Rollback Boundaries

- Always separate: (1) file save + lint (`skill_frontmatter_lint.py`, `antigravity_skill_doctor.py`), (2) local/synthetic policy tests, (3) fresh Antigravity Hydrogen client discovery/auto-load (requires live Hydrogen session — otherwise mark `NOT_RUN` / `HOLD`), and (4) live subscription quota savings (`NOT_OBSERVED` unless backed by an attributable receipt).
- Keep preimage/postimage SHA-256 records and revert single edits via `python -B scripts/agy_challenger_engine.py rollback --manifest <PREIMAGES> --postimages <POSTIMAGES> --change-id <ID> --dry-run` before `--apply`.
- Related owners: [agy-light-work](../agy-light-work/SKILL.md) (MCP/local support), [agy-carbon-change-challenger](../agy-carbon-change-challenger/SKILL.md) (Carbon/challenger tiers & CAS rollback), [demo1-swe21-sol-orchestrator](../demo1-swe21-sol-orchestrator/SKILL.md) (fleet recovery & Codex handoff).
