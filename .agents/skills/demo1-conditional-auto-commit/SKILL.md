---
name: demo1-conditional-auto-commit
description: "Use for an authorized demo-1 Desktop conditional local commit, bounded backlog triage, or AWX-DailyGitAutoCommit maintenance."
---

# Conditional auto-commit

Work in `C:\AbandonWare\demo-1\demo-1\src`. Use the exact paths authorized for
the task. Check leases, coordinator claims, the user commit window, and any
pre-existing changes in the same files. Keep verified task changes together.

```powershell
python -B scripts/git_cycle_health.py --json
python -B scripts/git_backlog_triage.py --json
python -B scripts/git_auto_commit_orchestrator.py --repo . --path <owned-path> --task-id <task-id> --purpose "<purpose>" --auto-verify --dry-run --json
```

After confirming the scoped plan, run the same command without `--dry-run`
within the authorization already granted. Supply repeatable `--verify-cmd`
arguments when a focused check cannot be inferred. Preserve the run receipt
and exact SHA. For a deferred result with a SHA, reconcile the recorded commit
before attempting another unit. Review each backlog unit's complete diff and
ownership before selecting it for an interactive commit.

The commit helper uses `.githooks` and preserves foreign staged entries. The
daily task runs at 04:30 local time. Add `--queue-daily` to the scoped preview
to authorize that exact unit and its current postimages for a daily tick.
Use the offline publication check to inspect
readiness. Live branch publication requires its own explicit authorization.
See [the cycle rules](../../../docs/agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md).
