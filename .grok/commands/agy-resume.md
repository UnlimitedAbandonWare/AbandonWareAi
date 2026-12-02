---
name: agy-resume
description: Zero-reanalysis AGY<->Grok resume and return handoff — refresh/read the sanitized continuity pack, choose one exact resume anchor, continue without broad repo rediscovery, and ingest a sanitized structured return for AGY.
argument-hint: [refresh|status|resume <taskRef|resumeAnchor>|return <file|text>] [notes]
---

# /agy-resume — zero-reanalysis continuity handoff

Request: $ARGUMENTS

Use this command when Grok resumes Antigravity/Codex work or returns a result
without making the next agent re-scan the repository. The bridge of record is
`scripts/agy_to_grok_bridge.py`; all content is bounded and sanitized. Never
write Codex memory files, `DOT_OUTBOX.md`, `.codex`, hooks, fleet claims, or
checkpoint `state.md` from this command.

## 1. Refresh or inspect the continuity pack

Preferred Codex-isolated launch path:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\grok_agy_console.ps1 -RefreshContext -Inspect
```

Direct bridge commands when already inside Grok:

```powershell
python -B scripts/agy_to_grok_bridge.py export-context --json
python -B scripts/agy_to_grok_bridge.py status --json
```

Read only `data/agent-handoff/grok-agy-context/latest.md` and `latest.json`
first. Treat them as the continuity pack: live-state snapshot, memory digest,
recent handoff headers, and (when present) exact fleet/conversation anchors.
If the pack is missing, stale, truncated, or contradictory, run one fresh
`export-context`; do not compensate by broadly re-reading the repository.

## 2. Resume exactly one anchor

Parse $ARGUMENTS for `resume <taskRef|resumeAnchor>`. Choose exactly one
explicit anchor from the pack, normally shaped like:

`fleet=<fleetId> job=<job> run_id=<runId|not-started> output=<allowedPaths|read-only>`

Resume rules:

- Reuse the pinned plan+manifest pair and exact run ids from the anchor;
  never rebind an existing run id and never start a duplicate wave.
- For managed fleet continuation use `agy_fleet_launch(plan_path=<pinned plan>,
  manifest_path=<pinned manifest>, auto_route=true, instruction_ref=<checkpoint if present>,
  sol_review_task=<anchor if present>)`, then supervise with `agy_fleet_pulse`.
  Exact-run status/result/verify compatibility uses the `devin_sub` MCP tools.
- Omit model or use `auto`; managed routing selects `swe-2-1-max` / reasoning
  `max`. Never resume into lightning/cloud/paid fallback.
- Adjunct design/review evidence may use `scripts/agy_codex_sol.py`; worker
  briefs should keep the current `@demo1-vibe-max-agency` preset line.
- `/chat` anchors are P0: verify the primary `/chat` surface, not `/interview`.
- Use Grok native `task` subagents only for bounded read-only validation of the
  anchor. Implementation writes belong to the managed fleet or the explicitly
  allowed local scope.
- If the anchor is absent or ambiguous, stop that direction and return
  `NEEDS_INPUT`/`evidence_needed` with the exact missing field. Do not scan
  the whole repo to invent one.

## 3. Return handoff to AGY

Preferred structured return (when the installed bridge exposes it):

```powershell
python -B scripts/agy_to_grok_bridge.py ingest-return --file <return.json> --json
```

The return should carry `returnId`, `packRef`, `taskRef`, `resumeAnchor`,
`status` (`DONE|PARTIAL|BLOCKED|FAILED|NEEDS_INPUT`), `evidence` (file:line or
command+exit), `remainingWork`, `blockers`, and `nextAction`. It must be
redacted and must not contain raw prompts, secrets, tokens, cookies, or env
values.

Compatibility fallback when `ingest-return` is not implemented in the local
bridge: mirror a compact sanitized prose summary through the existing command

```powershell
python -B scripts/agy_to_grok_bridge.py ingest-summary --kind RETURN_HANDOFF --session <session> --text "<status> <taskRef/anchor> | evidence=<paths> | next=<action>"
```

and state in the reply that structured `ingest-return` is missing, so the
zero-reanalysis loopback is only compatibility-complete until the bridge is
upgraded.

## 4. Output contract

Report one short block:

- `pack=<latest.md/latest.json path + exportId/hash when present>`
- `anchor=<exact taskRef/resumeAnchor or none>`
- `action=<resumed|returned|needs-input|blocked>`
- `evidence=<file:line or command+exit>`
- `next=<single next action>`

No git writes, no secret reads, no retry on 401/403/429.
