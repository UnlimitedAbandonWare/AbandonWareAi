# Live Wait, Resume, Heartbeat & Parallel Preflight Details

Detail split from `SKILL.md` (`demo1-lease-conflict-autoflow`) to stay within the 8,192-byte per-file skill budget.

## 6. Wait & Auto-Resume Flow (D32)

For **live** foreign leases (`blocked` targets), do not end the turn with `BLOCKED` or ask the user "should I wait?". When `plan` emits `nextAction: "WAIT"` or `"WAITING"` with `waitCommand`, execute:

```powershell
python -B scripts/codex_auto_unblock.py lease-wait --paths <blocked> --max-min auto --enqueue --task <myTaskId>
```

- `--max-min auto`: chooses budget from blocker state (`finishing`/`releasePending` with healthy heartbeat -> expiry + 5m; `active` -> 20m; `stale` -> 0m; cap 60m). Explicit `--max-min N` also works.
- `--enqueue`: writes waiter ticket `__patch_drop__/source-edit-locks/waiters/<sha12>/<UTC>-<task>.json` so waiters proceed FIFO (ignoring expired tickets, creating/deleting only own ticket).
- `--task`: refreshes own lease heartbeat during backoff polls; monotonic elapsed timing with sleep capped to 60s and remaining round deadline. Round exhaustion is not task completion.
- `--dry-run`: pure read-only single scan (no waiter ticket).
- While waiting: work on unblocked files, prepare tests, or draft patches under ledger `.diff` without modifying live blocked files. Log `LEASE_WAIT_START` / `LEASE_WAIT_END` lines in your journal.
- When `result=free`: run `plan --waited` -> `nextAction: "RESUME"` + `resumeAllowed=false` and execute `resumeChecks`: fresh `begin` receipt -> full SHA-256 + path comparison against baseline -> re-read/re-plan/RED or already-done verification -> strict pre-edit verify -> bound checks. If still live at round end, `plan --waited` returns `WAITING` with `resumeWhen`.

For shared hot files like `ChatWorkflow.java`, assign at most one writing agent while parallel workers read/test/stage `.diff`.

## 7–9. Heartbeat, Journal & Rebase Check

7. **Heartbeat & Release**: Run `python -B scripts/lease_conflict_autoflow.py heartbeat --task <myTaskId>` (or `agent_scope_lease.py heartbeat`, TTL 1–540 min) at progress boundaries, and always release via `agent_scope_lease.py done|abort --task <id>` on every exit path (`STOP`/`BLOCKED`/`timeout`/`cancel`).
8. **Journal**: `plan --execute --task` logs `lease_conflict` (`{owner, files, action, reclaimedStale}`) and reclaims log `AUTO:lease-reclaimed=<owner|reason>` in your own journal only.
9. **Prepared-patch staleness**: before applying any staged copy or earlier diff, run:
   `python -B scripts/patch_rebase_check.py file --base <preimage> --staged <copy> --live <target>` (or `diff --patch p.diff --live-dir .`). On FAIL, merge hunk-by-hunk (3-way); never blindly overwrite.

## Parallel-Lane Preflight & Redirect Notes

- Run `python -B scripts/codex_parallel_preflight.py --root . --goal-key <key> --scope <paths> --agent <name> --json` before shared multi-chat edits; reports `FOREIGN_CLAIM_OVERLAP`, `blockingClaims` + `freeScope`, and dry-run `STALE_CLAIM` hints (`demo1-codex-parallel-lanes`).
- Includes merged `demo1-parallel-auto-resume` redirect (`lease-wait` -> re-read -> re-plan -> auto-resume without asking).
