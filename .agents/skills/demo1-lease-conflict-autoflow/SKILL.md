---
name: demo1-lease-conflict-autoflow
description: "Use when overlapping source-edit leases block a task: live/stale/foreign classify · 리스 충돌"
# Use when overlapping source-edit leases block a task: live/stale/foreign classify.
---

# demo1 Lease Conflict Autoflow

Overlapping source-edit leases must not stall a task into repeated "lease를 종료해 주세요" prompts or turn the user into a messenger. Classify each blocker as **live | stale | orphan**, preserve unknown owners, continue free targets, and leave one standard release request per conflict fingerprint for live owners. Live leases are never force-released.

## When

- `agent_scope_lease.py claim`/`check`, `__patch_drop__/source_edit_session.ps1 -Action begin`, or `codex_work_checkpoint.py begin` fails with a conflict/lease error (`leaseConflictAutoflow` plan attached).
- A leftover lease from a finished/abandoned session blocks your target, or right before you would ask the user or another agent to end a lease.

## Do (Core Steps 1–5; Wait/Resume/Heartbeat Steps 6–9 in `references/live-wait-and-resume.md`)

1. `python -B scripts/lease_conflict_autoflow.py scan --root . --targets <files>`
   -> returns `topic`, `leaseId`, `lifecycle` (`live` | `stale` | `orphan`), `status` (`active` | `expired_unknown` | `finishing`), `ownerTaskId`, `expiredSeconds`, `lastHeartbeatUtc`.
2. `python -B scripts/lease_conflict_autoflow.py plan --goal-files <files> --task <myTaskId> --execute`
   -> returns `staleReclaim`, `proceed_without`, `blocked`, `user_prompt`, `auto_actions`. `--execute` natively recovers expired overlaps only with fresh same-host dead-owner proof; unknown/remote/corrupt owners stay blocked (`--no-mark` = pure preview).
3. Continue on `proceed_without` immediately (`claim` runs this automatically and retries `begin` once after valid stale reclaim).
4. Manual reclaim of known leftovers:
   `python -B scripts/lease_conflict_autoflow.py reclaim [--targets <files>] --task <myTaskId>` (`agent_scope_lease.py reclaim`, `--dry-run`, `--include-orphan`, `--stale-grace-seconds 120` via `source_edit_session.ps1 -Action recover`).
5. For **live** foreign leases, leave one release request per conflict fingerprint on the owner's channel (never user relay):
   - `data/agent-handoff/codex-autonomy/<ownerTaskId>/LEASE_RELEASE_REQUEST.md` (fallback `data/agent-handoff/lease-conflict-autoflow/release-requests/`)
   - prompt marker `data/agent-handoff/lease-conflict-autoflow/prompted/<fp>.json` + optional device-bus `proposal_created`.
   - Report status cleanly: live lease owner, blocked scope, continuing free scope, and one release request left.
6. For `blocked` live leases (`WAIT` / `WAITING`), follow [references/live-wait-and-resume.md](references/live-wait-and-resume.md) (`codex_auto_unblock.py lease-wait`, FIFO waiter queue, `plan --waited` resumeChecks, heartbeat/release, and `patch_rebase_check.py` 3-way check + `codex_parallel_preflight.py`).

## Don't

- Never force-release, quarantine, or hand-delete a **live** foreign lease (`valid TTL`, `liveHeartbeat`, or `ownerState=alive`). Never reclaim on TTL alone without same-host dead-owner + fingerprint/heartbeat proof.
- Never edit targets covered by another task's live lease; proceed on free targets only.
- Never re-prompt an already-prompted fingerprint or write into the owner's journal/checkpoint dirs (`LEASE_RELEASE_REQUEST.md` only).
- Do not mix unrelated business logic into a lease-autoflow change.

## Validate

`python -B -m unittest scripts.test_lease_conflict_autoflow -v`

Next: `agent-scope-lease`, `demo1-codex-parallel-lanes`.
