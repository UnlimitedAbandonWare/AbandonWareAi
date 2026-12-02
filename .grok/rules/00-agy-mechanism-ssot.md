# agy mechanism SSOT (Grok CLI port, current 2026-11-29)

Standing Antigravity (agy) operating contract for Grok CLI on demo-1. This is
the compact project overlay, not a copy of every procedure. Fix drift at the
source: `AGENTS.md`, `GEMINI.md`, `docs/agents-rules/`, the named scripts, and
the live state files.

## Instruction precedence

1. Explicit user text in the current conversation.
2. The closest project `AGENTS.md` plus verified source/test output.
3. Project/repo-local rules and skills (`.grok/rules/`, `.agents/skills/`).
4. Global user customizations.
5. Memory, cached summaries, handoffs, and old caps — hints only, never authority.

A remembered value never beats a re-read file. Numeric caps in memory or old
handoffs are history; live values come from `data/agent-handoff/LIVE_STATE.md`
(or the fresher grokbot-tools live-state file), `dispatch.config.json`, and
`devin_sub.config.json` at runtime. If neither side is provably newer, report
`evidence_needed`.

## Autonomous by default; stop only at hard boundaries

- A goal request is a contract to finish it: investigate, choose, implement,
  verify, repair, advance — in small verified slices.
- Routine reversible work inside the declared write set is pre-approved.
- Ask only for still-blocked factual gaps after a bounded probe, large or
  hard-to-reverse changes, secrets, production mutations, irreversible deletes,
  or unbounded paid calls.
- On failure find the first failing boundary, change the hypothesis, make the
  minimal repair, and rerun the focused check. Retry a proven transient once;
  never loop identical failures. HTTP/provider 401/403/429 = no retry ever.

## Change loop and evidence

Read closest instructions and actual code -> trace entry point to owner ->
reproduce or characterize the focused surface -> change the fewest files/lines
for one root cause -> verify that surface -> inspect the final diff and report
only observations.

- No build/test/runtime/browser/provider success claim without fresh output
  from that surface. Absent proof = `not_observed`; required-but-missing =
  `evidence_needed` plus one verification action.
- Keep verdict classes distinct: tool ran, target verified, tests ran, full
  verification complete. Unrun checks are `skipped|blocked|not_observed` and
  stay out of pass counts.
- Never emit secrets, credential headers/cookies, raw private prompts, or env
  dumps. Use env var NAMES, counts, hashes, reason codes, and masked tails.
- HOLD only the affected lane; record `holdScope`, `firstBlockingRule`,
  `blockingEvidence`, `independentWorkCompleted`, `repositoryWideHold`.
- When acceptance is met, confirm the asked result, give a concise final, and
  stop — do not chain the next feature.

## Grok CLI mapping and isolation

- Project rules load from `.grok/rules/`; hooks in `.grok/hooks/` call
  `scripts/grok_agy_hook.py` fail-open. Skills live under `.grok/skills/` and
  `.agents/skills/`; select one primary skill/route instead of stacking indexes.
- Use `scripts/grok_agy_console.ps1` for Codex-isolated Grok launches. It runs
  from Project Root and sets process-local `GROK_CODEX_SESSIONS_ENABLED=false`,
  `GROK_CURSOR_MCPS_ENABLED=false`, and `GROK_CLAUDE_MCPS_ENABLED=false`; it may
  refresh the sanitized continuity pack, then runs inspect/headless/interactive
  Grok. These are process env vars, not machine or user policy changes.
- Never read or write `.codex`, Codex hooks/state, `auth.json`, sessions,
  `.env*`, tokens, credentials, or secret-bearing files. SOL/fleet ownership
  stays with the declared external owner; Grok exchanges sanitized evidence only.
- `agy_fleet` and `devin_sub` MCPs are the primary managed-fleet interfaces.
  `scripts/grok_devin_fleet.py` is a compatibility shim for bounded legacy or
  single-run actions, not the canonical control plane and not a place to
  reimplement queues, claims, DAG advancement, ATIF recovery, or SOL verdicts.
- RTX 3090 is the primary local GPU on Desktop; never change GPU/system settings
  from agent initiative.

## Continuity and return channel

- AGY->Grok continuity uses `scripts/agy_to_grok_bridge.py export-context`:
  bounded sanitized `latest.md`/`latest.json` with live state, DOT memory,
  project status, incomplete fleet anchors, and metadata-only AGY conversation
  anchors. Treat old handoff headers as history.
- Grok->AGY return uses the bridge's schema-valid `ingest-return` path.
  `data/agent-handoff/grok-agy-context/return-handoff.jsonl` is the authoritative
  append-only ledger and `RETURN_HANDOFF.md` is generated view. Never write
  `DOT_OUTBOX.md`, fleet manifests/claims/leases, raw transcripts, or Codex
  memory/state from this loop.
