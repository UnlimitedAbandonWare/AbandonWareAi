# Devin Fleet Orchestrator — Polling, Finalize & Reallocate

Detail split from `SKILL.md` (`demo1-devin-offload-orchestrator`) to stay within the 8,192-byte per-file budget.

## 3. Free Model Rate Limits & Prompt Hygiene

- Keep `swe-2-1-max` as the managed primary. Current official terms list Standard SWE-2.1 as Free in Devin Desktop and CLI on Pro, Max, and Teams with no announced end. The December 8 Pacific cutoff applies to trial plans. Confirm the executing plan and exact Free model at launch. Cloud, Ultrafast and paid or cross-model fallback stay blocked. Reuse exact task IDs and limit each spec to its owned files and checks.
- `devin_dispatch` verifies current Free eligibility, concurrency, stagger, CPU/RAM headroom, cooldowns, and edit ownership against `LIVE_STATE.md`. Register once and track by exact original `run_id`.
- `model_cooldown_wait` / `free_capacity_wait` / `free_pacing_wait` / `free_recovery_wait` / `cpu_wait` / `wave_fenced` are normal `PENDING` admission states — not `BLOCKED` and not an excuse to switch models mid-flight.

## 4. Batched Polling (No Serial Per-Run Loops)

- For `*.fleet-progress.json`, `python -B scripts/devin_fleet_orchestrate.py status --manifest var/job.fleet-progress.json --decision` reads a saved snapshot. Even `--watch` returns that snapshot. Only the authorized execution owner resumes `advance` below with the original plan and manifest. It can launch work. Legacy manifests support `status --manifest m.json --watch --delta`.
- For known IDs choose one operation. Inspect with `devin_sub_status(run_ids=ids, compact=True)` or `python -B scripts/devin_offload_cli.py batch-status <rid...>`. To wait, use `devin_sub_wait_batch(run_ids=ids, mode="all")` and reuse its rows. Collect newly returned IDs with `devin_sub_results_batch(run_ids=ids, summary_only=True)` (≤20). On Antigravity use the corresponding `agy_fleet_pulse` or `agy_fleet_evidence_batch`. Reconcile missing IDs against the original registration. Never resend or switch models on uncertainty.

## 5. Collection, Finalize & Reallocate

- Reconcile a held `existingRunId` before treating it as a bound `run_id`. If the compact return omits the reviewer or model, inspect that ID’s detailed receipt only.

- Reuse matching acceptance or request [independent verification](fleet-commands.md) once. Bind task revision, original ID, observed route/model, owner, scope and input/result hashes. Distinguish registration, waiting, confirmed start, return and acceptance. Require `accepted=true`, `acceptanceStatus=PASS` and a distinct reviewer's evidence. Carry only unresolved checks, their owner and HOLD reason into the checkpoint.

- Small path: `python -B scripts/devin_offload_cli.py collect-results <rid...> --out agg.json` (`--require-accepted`/`--require-terminal`).
- Fleet: `python -B scripts/devin_fleet_orchestrate.py finalize --manifest m.json [--verify-chat] --rollup --sol-digest digest.md [--packet-out dir]` — releases terminal edit claims, collects SHA-256 evidence packets (`awx.sol-packet.v1`), and writes compact `.md`+`.json` SOL digests (`awx.sol-fleet-digest.v1`). Pass `--verify-chat` only when primary `/chat` deploy+verify is required.
- Failure/stall triage: `python -B scripts/devin_fleet_orchestrate.py reallocate --manifest m.json [--out r.json]` (`KEEP_ACCEPTED`, `FALLBACK_MODEL_PRELAUNCH`, `HOLD_RATELIMIT_NEEDS_CONFIRM`, `RECLAIM_STALE_LEASE_OR_RESCOPE`, `WAIT_IN_FLIGHT`, `ESCALATE_SOL_OR_SPLIT`). Use compressed `replaces=<old_run_id>` (≤1,200 chars) only after verified release and non-429 eligibility. Never auto-retry `401`/`403`/`429`.

## Dependent Auto-Advance & Continuation (`advance`)

Each task takes a unique `worker`, optional `after: ["probe-id"]`, `on_failure: ["check-id"]`, or `existing_run_id`:

```powershell
python -B scripts/devin_fleet_orchestrate.py advance --plan plan.json --manifest var/job.fleet-progress.json --slots 20 --watch-sec 300
```

Resume interrupted work with the same plan + progress manifest (`agy_fleet_launch` / `agy_fleet_finalize` `continuation_plan` on Antigravity). Keep `SUBMITTING` IDs under reconciliation before re-submitting; pass product edits to Sol-2 + central verification only after independent acceptance.
