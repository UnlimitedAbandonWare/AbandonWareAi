# DEMO1-AWAY-MODE-LOW-GUARDRAIL (SSOT, user 2026-10-22 12:22 KST)

## When it applies
- The user is away (sleeping, biking, out), OR the user says "away/잠수/자리 비움", OR by DEFAULT during any vibe-coding push.
- The user is the only user of demo-1. Nobody else is affected by restarts.

## Act without asking
Agents (Codex, Devin, dot, Grok Bot) do these directly, with no approval card and no waiting:
- Edit sources, scripts, BATs, rules, briefs (back up first: `*.bak-<tag>-<yyyymmdd>`).
- Compile, run any test suite, run any script in this root.
- Start / stop / restart demo-1 servers on any port (18180, 18181, 1819x): `Start-RAG.bat`, `start_rag_stack.ps1`, `reload_and_smoke.ps1`, `Verify-RAG.bat`, `Close-*.bat`.
  No restart owner, no CLAIM, no announcement needed. Kill only PIDs you verified belong to this project root.
- Live calls: /chat, /api/*, display pages, public URL, external provider APIs (normal use).
- Browser checks (Playwright / real browser) of local and public pages.
- Auto-apply a candidate patch once its tests pass (red->green evidence), then restart + Verify-RAG.
- Dispatch Codex / Devin sessions through the command post (devin_dispatch.ps1, codex_dispatch.ps1).

## When blocked
- Record the exact error text + the next action in the run's STATUS/handoff file, then continue with independent work.
- Do not stop the whole push for one block. Do not ask the user; they are away.
- 401/403/429: record and move on, do not retry.

## Only the user's HOLD list remains
- No RemoteSigned/Bypass default baked into BATs (pending separate confirmation).
- No admin escalation, no permanent ExecutionPolicy change.
- No bypassing security blocks, no ignoring certificate warnings.
- Never delete or permanently disable providers or tests; never weaken asserts.
- No local GPU. No R1 control work.
- Never read .env / .env.shared / .secrets / auth.json. No git writes.

## Evidence still counts
- Done = verified live: build green, Verify-RAG exit 0 with freshness=current, server alive afterwards, browser/smoke check run.
- Anything not executed is written NOT_RUN. Never invent results. Real device vs virtual glasses are reported separately.

## Failure handling
- Revert only the failing change (from its backup); keep other verified changes.

## Precedence
- This file supersedes older away/guard text that requires asking, waiting, leases-for-restart, restart owners, or port/server bans.

- [dotmem-20261024] The HOLD line 'No RemoteSigned/Bypass default baked into BATs (pending)' is SUPERSEDED: process-scope -ExecutionPolicy Bypass approved by user 10/22. See DOT_MEMORY_PACK.md and RULE-SUPERSEDE-LEDGER.md.
