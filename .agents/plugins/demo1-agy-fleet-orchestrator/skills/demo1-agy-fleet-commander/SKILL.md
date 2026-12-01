---
name: demo1-agy-fleet-commander
description: Prepare and hand off a scoped Devin fleet from Antigravity to Codex with bounded context and exact-run receipts.
---

# Demo-1 Antigravity Fleet Commander

Use this skill when orchestrating parallel Devin workers (`standingTargetDevin=20` dynamic waves scaled by `LIVE_STATE.md` admission headroom) from Antigravity while keeping Antigravity's own context small (`<3KB` digests). Antigravity owns non-mutating intake, DAG validation/binding, exact-ID batched 60-120s status/pulse supervision (never unbounded serial shell loops), and evidence packaging; SOL 6.2 and Devin own code edits and final PASS/FAIL acceptance.

## Architecture (Zero Duplicate Queues)

- **Roles**. Antigravity proposes scope, priority and checks. Codex owns execution control and integration. Devin executes independent work. Two Sol sessions handle design and independent acceptance.
- **Execution Queue (Single SSOT)**: `devin_dispatch.ps1` + `devin_sub.py` + `central_exec_coordinator.py` (`var/central-coord/state.json`). Never create a second queue or bypass coordinator edit claims.
- **Health & Context Compaction Engine**: `scripts/devin_fleet_rebalancer.py` (ATIF `conversation.export` + runtime truth cross-check + `devin_context_reset_plan` `<1200`-char compaction + safe coordinator claim handoff).

## 5-Stage Commander Loop

1. **Compact Startup (`<1.2KB`) & Experience Recall**
   - Call MCP `agy_turn_cockpit(focus=..., target_paths=...)` (surfaces bounded `gitExperience` from `git_experience_recall.py` before full repo scans; trust live source over `drifted`/`deleted` history).
   - Read multiple targets at once with `agy_batch_slice(slices=..., hashes=...)` rather than repeated `read_file` calls.

2. **Priority & Role Matrix (`UAW.txt` + `DEMO1-CHAT-CORE-ORCHESTRATION.md`)**
   - Assign strictly file-disjoint `allowed_paths` per edit worker; keep read-only audits (`access="read-only"`) disjoint from active writer scopes.
   - Model routing (`--auto-route`):
     - During active Free promo window (until `2026-12-09 17:00 KST`): default `swe-2-1-max` (`reasoningEffort="max"`, verified `cost_tier="Free"`) for ALL P0/P1/P2 edit, exploration, web search, debugging, test, and reporting tasks (`standingTargetDevin=20`, scaled dynamically by live admission headroom).
     - Preserved legacy Free switchback (post-promo or rate-limit switchback only, never paid): `swe-2-max` (P0/high) and `swe-2-flash-max` (P1/P2/read-only). Hard-block `*-lightning` (Ultrafast) and `--cloud`.
   - Validate before dispatch: call `agy_fleet_validate(plan_path, auto_route=True)` (checks claim overlaps cleanly).

3. **Dispatch & Continuous Dynamic Supervision**
   - Bind and launch the plan once via `agy_fleet_launch(plan_path, manifest_path=..., handoff_only=False)` using the `.fleet-progress.json` path. Never force `handoff_only=true` or terminate on bare manifest/plan creation; reserve `handoff_only=true` strictly for quota/context pressure after verifying a live `RUNNING` detached supervisor heartbeat.
   - Drive active `agy_fleet_pulse` / `devin_fleet_orchestrate.py advance` loops on a dynamic 60-120s interval (60s on transitions/active runs, up to 120s on stable waits), letting DAG `after`/`dependsOn`/`on_failure` edges auto-dispatch downstream waves until terminal acceptance + dual SOL 6.2 verification (`gpt-6.2-sol` lead/integrator + independent verifier) + centralized `agy_fleet_finalize`.
   - Maintain standing target `20` Free `swe-2-1-max` workers scaled dynamically to workload and live headroom; assign real independent exploration, implementation, debug, and regression work without synthetic filler or premature shrinking.

4. **Context Pollution Detection & Fresh Replacement**
   - Codex handles continuation and replacement from the pinned progress manifest. For an existing legacy fleet, `agy_fleet_rebalance(manifest_path, apply=False)` provides triage:
     - `VERIFY_UNCONFIRMED_DONE`: `DONE` missing verifier receipt -> batch-verify without respawning.
     - `WAIT_IN_FLIGHT` (including `PENDING` + `free_capacity_wait`): queue slot pending -> NEVER duplicate.
     - `STOP_NO_RETRY` (`401/403/429` / `usage_limit` / `rate_limit_no_replay`): NEVER retry automatically -> report exact blocker counts separately from executed/accepted counts.
     - `RECOMMEND_COMPACT_REPLACE` (live PID active + hot-loop / stall `>300s` / step-bloat + cache collapse) -> retain clean sessions when compaction suffices; wait for PID exit or escalate before re-delegation.
     - `COMPACT_AND_RESPAWN` (dead/exited or failed with pollution/drift): releases old coordinator claim, synthesizes `<1200`-char compressed continuation context with current file `sha256` + `replaces=<old_run_id>` + remaining checks ONLY, and spawns a fresh `swe-2-1-max` session via `delegate_to_devin` MCP / `devin_sub.delegate` (`apply=True`).

5. **Evidence Review, Honest Telemetry & Dual SOL 6.2 Finalize**
   - Pull `<2.4KB` `awx.sol-packet.v1` packets and ATIF/billing traces (`requestedModel`, `modelArg`, `modelSeen`, `observedModel`, `reasoningEffort`, `agentId`, `sessionId`, `usage`, `billing`) via `agy_fleet_evidence(run_id)` instead of dumping full logs. Never copy `requestedModel` into `observedModel`/`actual_model` when no observed model is emitted.
   - Use `agy_fleet_evidence_batch(run_ids)` or `agy_fleet_sol_packet(run_ids)` for up to 20 exact IDs. Send the resume hash and omitted count to the verifying Sol. The result uses a shared UTF-8 output budget of up to 12,000 bytes.
   - Run **independent dual SOL 6.2 cross-verification** on separate threads (`sol-architect` for architecture/routing/license coherence + `sol-verifier` for regression/evidence-lineage/UI proof) before final acceptance, separating `planned`, `registered`, `started`, `returned`, and `accepted` counts honestly.
