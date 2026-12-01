---
name: agy-pulse
description: Managed Devin fleet heartbeat — agy_fleet_pulse progress, SOL review state, ATIF attention, and exact devin_sub run status in one read-only view. Use for /agy-pulse or "how is the Devin fleet doing".
argument-hint: <manifest-path> [--json] [--run-id <id>]...
---

# /agy-pulse — managed fleet pulse

Request: $ARGUMENTS

Read-only supervision view over the managed `agy_fleet` control plane and
exact-run `devin_sub` receipts. It never answers approval prompts, never kills
processes, never writes dispatch state, and never treats legacy CLI wrappers as
full MCP parity.

## Steps

1. Parse $ARGUMENTS: the first path-like token is the pinned progress manifest
   (`*.fleet-progress.json`) when present. Bare `run`-shaped tokens are exact
   run ids for compatibility status checks.
2. Primary heartbeat:
   `agy_fleet_pulse(manifest_path=<manifest>, compact=true)`
   Report `status`, counts, `detailedCounts`, `solReview`,
   `reviewReceiptGaps`, supervisor digest, and `attentionItems` exactly as
   returned. Missing manifest or missing MCP is reported as-is.
3. ATIF triage when attention items appear:
   `agy_fleet_rebalance(manifest_path=<manifest>, apply=false)`
   Do not apply respawn/verify from this command; `/agy-pulse` is read-only.
   Escalate the exact dry-run actions to the parent/conductor.
4. Exact-run compatibility rollups when the parent provides run ids:
   `devin_sub_status`, `devin_sub_wait_batch`, `devin_sub_result`, or
   `devin_sub_results_batch`. Use batch forms for multiple ids and compact
   output whenever available.
5. Legacy CLI fallback only when MCP is absent:
   `python -B scripts/grok_devin_supervisor_bridge.py pulse --json` or
   `python -B scripts/grok_devin_fleet.py pulse` may supplement circumstances,
   but label it `CLI parity, not full agy_fleet MCP parity`.

## Reporting rules

- Report state counts and flagged runs first: STALLED / HOT_LOOP /
  AWAITING_APPROVAL / STOP_NO_RETRY / REVIEW_GAP, then the next single action.
- For `/chat` P0 fleets, call out whether primary `/chat` verification is
  still missing; never substitute `/interview` or static evidence.
- Dual SOL state is clean only at `solReview.stage=PASS` with no receipt gaps
  and `gpt-6.2-sol` verifier metadata. Anything else is not final acceptance.
- Managed model drift to mention: `swe-2-1-max`/`auto` is current;
  lightning/cloud/paid fallback is forbidden; legacy swe-2 models need
  verified Free-pool evidence. Worker brief drift includes the removed
  18-skill header; the current preset is `@demo1-vibe-max-agency`.
- If the parent needs independent design or review while pulsing, hand off to
  `scripts/agy_codex_sol.py` as an adjunct; use Grok native `task` subagents
  only for bounded read-only cross-checks. If a fresh Grok lane must be
  started, use `scripts/grok_agy_console.ps1` for Codex isolation.
- No git writes, no secret reads, no 401/403/429 retries.
