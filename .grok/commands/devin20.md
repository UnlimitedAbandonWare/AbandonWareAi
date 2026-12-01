---
name: devin20
description: Classify and split a multi-scope request into local work, a managed agy_fleet DAG of up to 20 Devin workers, and dual SOL 6.2 review lanes using swe-2-1-max policy, /chat P0 priority, and Grok-native read-only task subagents.
argument-hint: <request to split into up to 20 scoped tasks>
---

# /devin20 — managed DAG fleet routing

Request: $ARGUMENTS

You are the fleet planner and conductor for the demo-1 project root
`C:\AbandonWare\demo-1\demo-1\src`. Follow `.grok/agents/agy-conductor.md`.
Never re-implement dispatcher queues, locks, central claims, DAG advancement,
ATIF compaction, or SOL receipt validation inside Grok. The managed control
plane is the `agy_fleet` MCP plus exact-run `devin_sub` MCP tools.

## 0. Codex-isolated Grok launch

When starting a fresh Grok inspect/headless/interactive lane, prefer:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\grok_agy_console.ps1 -Inspect
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\grok_agy_console.ps1 -RefreshContext -HeadlessPrompt "<bounded prompt>" -OutputFormat json
```

The launcher process-locally sets `GROK_CODEX_SESSIONS_ENABLED=false`,
`GROK_CURSOR_MCPS_ENABLED=false`, and `GROK_CLAUDE_MCPS_ENABLED=false`, and
optionally refreshes `data/agent-handoff/grok-agy-context/latest.*`.

## 1. Classify and plan

1. Handle lightweight local research first. `/chat` product continuity is P0:
   prioritize the primary surface (`https://abandonwareai.kro.kr/chat` or
   `http://127.0.0.1:18180/chat`) over auxiliary lanes; `/interview` is never
   a main-surface verdict.
2. Use Grok native `task` subagents only for bounded read-only research,
   routing, report review, or isolated analysis. Give each lane a narrow
   profile and disjoint scope. Implementation fleets never use ad hoc chats as
   a swarm board.
3. Split remaining work into up to 20 independent or DAG-ordered specs with:
   `title`, `goal`, `context`, `allowed_paths`, `access`, `acceptance`,
   `difficulty`, `priority`, optional `model`, optional `after`/`dependsOn`/
   `depends_on`/`on_failure`/`existing_run_id`.
   Keep write scopes disjoint unless the DAG orders them. Reserve P0/P1 for
   urgent/important work; `/chat` continuity is normally P0.
4. Model policy: omit `model` or use `model: "auto"` so managed
   `--auto-route` selects `swe-2-1-max` with reasoning `max`. Never emit
   lightning/ultrafast/fast, cloud sessions, paid fallback, or unknown
   models. Legacy `swe-2-max`/`swe-2-flash-max` only when verified Free-pool
   policy selects them. Worker briefs use the single
   `@demo1-vibe-max-agency` preset line; the removed 18-skill header is drift.
5. Write the pinned plan to `var/grok-devin20/plan-<yyyymmdd-hhmmss>.plan.json`
   and use the matching `var/grok-devin20/plan-<yyyymmdd-hhmmss>.fleet-progress.json`
   manifest path. Do not rebind existing run ids or create duplicate waves.

## 2. Validate and launch through MCP

Use the Grok-visible MCP names (or their namespaced forms):

1. Validate:
   `agy_fleet_validate(plan_path=<plan>, auto_route=true, max_workers=20)`
2. Initial launch or DAG continuation:
   `agy_fleet_launch(plan_path=<plan>, manifest_path=<stem>.fleet-progress.json,
   auto_route=true, instruction_ref=<optional checkpoint>, sol_review_task=<anchor task>,
   handoff_only=false)`
3. Set `sol_review_task` to the anchor worker whose accepted result is the
   integration point. Preserve `instruction_ref` when resuming a checkpointed
   fleet. Use `handoff_only=true` only under quota/context pressure after a
   detached supervisor receipt exists.
4. If MCP is unavailable, compatibility fallback is
   `python -B scripts/devin_fleet_orchestrate.py validate --plan <plan> --auto-route`
   or the legacy `scripts/grok_devin_fleet.py`; label the result
   `CLI parity, not full agy_fleet MCP parity` and do not treat it as clean
   fleet parity.

## 3. Supervise, recover, and close

1. Pulse:
   `agy_fleet_pulse(manifest_path=<manifest>, compact=true)`
   — read counts, job stages, `solReview`, `reviewReceiptGaps`, and ATIF
   attention items. Exact-run compatibility checks may use
   `devin_sub_status`, `devin_sub_wait_batch`, `devin_sub_result`, or
   `devin_sub_results_batch`.
2. ATIF recovery: run `agy_fleet_rebalance(manifest_path=<manifest>, apply=false)`
   first. Use `apply=true` only after the dry run names exact bounded
   verify/respawn actions. Never retry 401/403/429.
3. Evidence: use `agy_fleet_evidence`, `agy_fleet_evidence_batch`, or
   `agy_fleet_sol_packet`; keep payloads compact and redacted.
4. Finalize:
   `agy_fleet_finalize(manifest_path=<manifest>, verify_chat=<true when /chat is in scope>)`.
5. Dual SOL 6.2 closeout is clean only when progress shows
   `solReview.stage=PASS`, no `reviewReceiptGaps`, exactly one accepted PASS
   verifier in each k=1/k=2 angle, exact anchor result digest match, and
   `requestedModel=modelSeen=gpt-6.2-sol` with `modelCheckState=OK`.
   `python -B scripts/agy_codex_sol.py status|exec|review` can add independent
   local SOL Ultra design/review evidence but does not replace the managed gate.

## Guards (never bypass)

- `DEVIN_SUB_DEPTH>=1` or `DEVIN_SUB_DISABLE=1` -> launches refused; report,
  do not retry in a loop. The same guard blocks verify spawning.
- The same request registers exactly once. Pass force/dedupe bypass only with
  a recorded reason in the orchestrator output.
- No git writes, no secret reads, no retry on 401/403/429. Judge every worker
  by command+exit evidence and fresh artifacts; a DONE claim without evidence
  files is `확인 필요`, never a pass.
- Report fleet/manifest paths, exact run ids, stage counts, solReview state,
  evidence packet paths, and the next single action.
