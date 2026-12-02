---
name: agy-devin-supervisor
description: >-
  Use when Grok Bot monitors, unblocks, reaps, rebalances, or audits the running
  Devin fleet on demo-1 through scripts/grok_devin_supervisor_bridge.py plus the
  agy_fleet/devin_sub MCPs — DevinSupervisor circumstance monitoring, ATIF
  rebalance, and evidence handoff without touching dispatcher internals.
---

# Grok DevinSupervisor monitoring bridge

`python -B scripts/grok_devin_supervisor_bridge.py` exposes the Antigravity
`DevinSupervisor` (`scripts/agy_devin_supervisor.py`: fleet circumstances,
management pass, stale-lock reap, run watch, unblock, daemon) plus read-only
approval/batch views as one JSON-per-call CLI for Grok. It observes and nudges;
it does not dispatch.

For managed fleet action use the `agy_fleet` MCP in parallel with the supervisor
view: `agy_fleet_pulse` for triage, `agy_fleet_rebalance` for verified respawn
or replacement recommendations, `agy_fleet_evidence`/`agy_fleet_sol_packet` for
redacted receipts, and `agy_fleet_finalize` for release/rollup. Use `devin_sub`
MCP exact run-id tools only when a receipt or verifier row must be inspected
directly.

## When

- User asks Grok "how is the Devin fleet doing", "watch this run", "clean dead
  locks", or "are approvals stalled".
- Periodic fleet patrol between batches, before launching more workers, or when
  a run looks alive but produces nothing.
- A `devin-fleet-progress/v1` manifest reports ACCESS_HOLD, UNOBSERVED,
  CLAIM_WAIT, RELEASE_PENDING, or review evidence gaps.
- NOT for: launching work (use `agy-devin20-fleet` / `agy-devin-offload`),
  editing run folders, or killing other bots' PIDs.

## Commands

```powershell
python -B scripts/grok_devin_supervisor_bridge.py pulse [--json]             # instant circumstance overview
python -B scripts/grok_devin_supervisor_bridge.py manage [--json]            # one management pass (reap + audit)
python -B scripts/grok_devin_supervisor_bridge.py reap [--json] [--no-force] # dead locks + stale singletons
python -B scripts/grok_devin_supervisor_bridge.py approvals <rid...|acp>     # passive approval rollup
python -B scripts/grok_devin_supervisor_bridge.py batch <rid...>             # passive batch progress view
python -B scripts/grok_devin_supervisor_bridge.py watch <target> [--timeout S] [--poll S] [--json]
python -B scripts/grok_devin_supervisor_bridge.py self-test                  # offline sanity check
```

Managed fleet equivalents:

```text
agy_fleet_pulse(manifest_path=<manifest>)                  # compact ATIF triage
agy_fleet_rebalance(manifest_path=<manifest>, apply=false) # dry-run recommendation first
agy_fleet_rebalance(manifest_path=<manifest>, apply=true)  # only after dry-run evidence
agy_fleet_evidence_batch(run_ids=[...])                    # redacted exact receipts
agy_fleet_finalize(manifest_path=<manifest>)               # release + rollup when terminal
```

Direct supervisor equivalents for deeper passes:
`python -B scripts/agy_devin_supervisor.py pulse|manage|watch <run>|unblock|reap|daemon`.
Keep `daemon` runs detached and end the spawning session.

## Live facts (2026-11-29)

- Fleet admission still applies while supervising: live worker ceiling is 999,
  with free RAM plus dispatcher cooldown. Report pulse headroom before
  recommending more launches.
- Managed default worker model is `swe-2-1-max`. `swe-2-max` and
  `swe-2-flash-max` are legacy managed families that may appear in older or
  explicitly routed runs; do not interpret their presence as a new automatic
  fallback chain.
- Terminal + `accepted` is judged from exact receipts and, when pinned, dual
  SOL 6.2 (`gpt-6.2-sol`) verification. Supervise to terminal, then hand exact
  run ids to `agy-sol-pair-verify` or `agy_fleet_sol_packet`.
- ATIF/rebalance distinguishes context overflow, persistent-quality
  degradation, stall, claim wait, and auth/rate cooldown. Only the approved
  replacement path may create `[replaces=<run_id>; ...]` lineage; a 401/403/429
  cooldown is never retried.

## Do not

- Do not kill other bots' runs or the Devin Desktop app; `--no-force` keeps
  reap conservative.
- Do not treat a silent run as dead without evidence — check pulse circumstance
  first (approval prompt, stall, claim conflict, and rate-limit cooldown have
  different actions).
- No retry on 401/403/429 and no writes outside the run's own report files;
  the bridge is read/watch/reap only unless a managed rebalance explicitly
  authorizes the next action.
