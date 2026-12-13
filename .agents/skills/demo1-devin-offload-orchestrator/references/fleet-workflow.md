# Devin Fleet Orchestrator — Polling, Finalize & Reallocate

Detail split from `SKILL.md` (`demo1-devin-offload-orchestrator`) to stay within the 8,192-byte per-file budget.

## 3. Free Model Rate Limits & Prompt Hygiene

- Keep `swe-2-1-max` as the managed primary. Current official terms list Standard SWE-2.1 as Free in Devin Desktop and CLI on Pro, Max, and Teams with no announced end. The December 8 Pacific cutoff applies to trial plans. Confirm the executing plan and exact Free model at launch. Cloud, Ultrafast and paid or cross-model fallback stay blocked. Reuse exact task IDs and limit each spec to its owned files and checks.
- `devin_dispatch` verifies current Free eligibility, concurrency, stagger, CPU/RAM headroom, cooldowns, and edit ownership against `LIVE_STATE.md`. Register once and track by exact original `run_id`.
- `model_cooldown_wait` / `free_capacity_wait` / `free_pacing_wait` / `free_recovery_wait` / `cpu_wait` / `wave_fenced` are normal `PENDING` admission states — not `BLOCKED` and not an excuse to switch models mid-flight.

## 4. Batched Polling (No Serial Per-Run Loops)

- CLI: `python -B scripts/devin_offload_cli.py batch-status <rid...> [--watch]`; fleet: `python -B scripts/devin_fleet_orchestrate.py status --manifest m.json [--watch] [--delta]`.
- MCP (`devin_sub` / `agy_fleet`): `devin_sub_wait(run_ids=[...], wait_mode="all", poll_sec=15)` + `devin_sub_results_batch(run_ids=[...])` (`summary_only=True` compact, ≤20 IDs/call) + `devin_sub_status(run_ids=[...], compact=True)`. On Antigravity, use `agy_fleet_pulse`, `agy_fleet_evidence`, and `agy_fleet_evidence_batch`. Never re-dispatch or model-swap queued/active IDs.

## 5. Collection, Finalize & Reallocate

- Small path: `python -B scripts/devin_offload_cli.py collect-results <rid...> --out agg.json` (`--require-accepted`/`--require-terminal`).
- Fleet: `python -B scripts/devin_fleet_orchestrate.py finalize --manifest m.json [--verify-chat] --rollup --sol-digest digest.md [--packet-out dir]` — releases terminal edit claims, collects SHA-256 evidence packets (`awx.sol-packet.v1`), and writes compact `.md`+`.json` SOL digests (`awx.sol-fleet-digest.v1`). Pass `--verify-chat` only when primary `/chat` deploy+verify is required.
- Failure/stall triage: `python -B scripts/devin_fleet_orchestrate.py reallocate --manifest m.json [--out r.json]` (`KEEP_ACCEPTED`, `FALLBACK_MODEL_PRELAUNCH`, `HOLD_RATELIMIT_NEEDS_CONFIRM`, `RECLAIM_STALE_LEASE_OR_RESCOPE`, `WAIT_IN_FLIGHT`, `ESCALATE_SOL_OR_SPLIT`). Use compressed `replaces=<old_run_id>` (≤1,200 chars) only after verified release and non-429 eligibility. Never auto-retry `401`/`403`/`429`.

## Dependent Auto-Advance & Continuation (`advance`)

Each task takes a unique `worker`, optional `after: ["probe-id"]`, `on_failure: ["check-id"]`, or `existing_run_id`:

```powershell
python -B scripts/devin_fleet_orchestrate.py advance --plan plan.json --manifest var/job.fleet-progress.json --slots 20 --watch-sec 300
```

Resume interrupted work with the same plan + progress manifest (`agy_fleet_launch` / `agy_fleet_finalize` `continuation_plan` on Antigravity). Keep `SUBMITTING` IDs under reconciliation before re-submitting; pass product edits to Sol-2 + central verification only after independent acceptance.
