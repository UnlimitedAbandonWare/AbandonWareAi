# Fleet Orchestrator Subcommands & MCP Batch Contract

Split from `references/offload-patterns.md` to stay under the 8,192-byte per-file skill budget.

## `devin_fleet_orchestrate.py` Subcommands

`python -B scripts/devin_fleet_orchestrate.py <cmd>` — one JSON object per call; exit `0` ok | `1` failed/gate | `2` usage. Caps: `MAX_WORKERS=20`, claim TTL `3600s`. `--devin-sub PATH` is supported only by `launch`, `status`, `finalize`, and `reallocate`; `validate` and `advance` do not accept it. The SWE-2.1 Free policy gate is external at `C:/Users/nninn/grokbot-tools/devin-dispatch/swe21_policy.py` (no repo-local `scripts/swe21_policy.py`).

### `validate`

`validate --plan P [--max-workers N] [--auto-route]` — `devin_offload_cli` guards + strict file-disjointness across all edit tasks + duplicate-worker check. With `--auto-route`, `devin_orch_router.route_task` fills `priority`/`priorityLabel`/`difficulty`/`model`/`routeReason` per task and `order_workers_for_launch` sorts P0 first, then heavy edits, then index.

### `launch`

`launch --plan P [--dry-run] [--force] [--fleet-id F] [--manifest M] [--store DIR] [--ttl-sec N] [--max-workers N] [--auto-route] [--sequential] [--devin-sub PATH]` — re-validates, claims each edit task's `allowed_paths` via `scripts/central_exec_coordinator.py` (`devin_fleet_parallel_ext`), then delegates through `devin_sub`. Writes `data/agent-handoff/devin-fleet/<fleetId>.json`. Claim conflict sets `claimStatus!=claimed`, `delegated=false`, exit `1`.

### `status`

`status --manifest M [--watch] [--interval 15] [--timeout 900] [--delta] [--devin-sub PATH]` — one batch `devin_sub status` for all manifest run_ids (`modelArg`, `modelSeen`, `modelSwitches`, `status_delta`).

### `finalize`

`finalize --manifest M [--verify-chat] [--verify-target main|dev] [--dry-run] [--store DIR] [--rollup] [--packet-out DIR] [--sol-digest MD] [--devin-sub PATH]` — marks workers terminal/accepted, releases terminal edit claims, and optionally triggers `chat_patch_verify_cycle.py` once (`--verify-chat`). `--rollup` / `--sol-digest` builds per-worker SHA-256 evidence packets (`awx.sol-packet.v1`) and `.md`+`.json` SOL digests (`awx.sol-fleet-digest.v1`).

### `reallocate`

`reallocate --manifest M [--out OUT] [--devin-sub PATH]` — classifies workers via `classify_failure_action`:
- `KEEP_ACCEPTED` (`DONE` + accepted)
- `FALLBACK_MODEL_PRELAUNCH` (pre-launch cooldown, no pid/run_dir)
- `HOLD_RATELIMIT_NEEDS_CONFIRM` (`401`/`403`/`429` -> never auto-retry)
- `RECLAIM_STALE_LEASE_OR_RESCOPE` (claim/lease/scope conflict)
- `WAIT_IN_FLIGHT` (`PENDING`/`RUNNING`/`DISPATCHING` -> `devin_sub_wait_batch`)
- `ESCALATE_SOL_OR_SPLIT` (unaccepted/unknown -> `gpt-6.2-sol`)

## MCP Batch Polling (`devin_sub` / `agy_fleet`)

- `devin_sub_wait(run_ids=[...], wait_mode="all"|"any", timeout_sec=240, poll_sec=15)` / `devin_sub_wait_batch`
- `devin_sub_status(run_ids=[...], compact=True)`
- `devin_sub_results_batch(run_ids=[...], summary_only=True, max_chars=1500)` (≤20 IDs/call)
- `devin_sub_verify_batch(run_ids=[...], n=2)`
- Antigravity orchestrator MCP (`agy_fleet`): `agy_fleet_validate`, `agy_fleet_launch`, `agy_fleet_pulse`, `agy_fleet_rebalance`, `agy_fleet_evidence`, `agy_fleet_evidence_batch`, `agy_fleet_finalize`.
