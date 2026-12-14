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
python -B scripts/git_auto_commit_risk.py classify --path <owned-path>
python -B scripts/git_auto_commit_orchestrator.py --repo . --path <owned-path> --task-id <task-id> --purpose "<purpose>" --auto-verify --dry-run --json
```

## Risk-tiered & state-transition workflow (`git_auto_commit_risk.py`)

Separate backup necessity from verified branch commits across five risk tiers
(`high_risk_core`, `medium_risk_integration`, `experimental_progressive`,
`low_risk_verified`, `transient_ephemeral`) and six transitions
(`pre_high_risk_backup`, `verified_feature_complete`, `phase_milestone`,
`interruption_checkpoint`, `verified_perf_gain`, `tooling_rule_change`):

1. **Pre-edit shadow recovery point** (mandatory before `high_risk_core` or
   `experimental_progressive` edits; keeps `.git/index` and `HEAD` untouched):
   `python -B scripts/git_auto_commit_risk.py run --repo . --path <owned-path> --task-id <task-id> --agent <agent> --transition pre_high_risk_backup`
2. **Verified conditional commit with deduplication & stale-lock healing**:
   `python -B scripts/git_auto_commit_risk.py run --repo . --path <owned-path> --task-id <task-id> --agent <agent> --purpose "<purpose>" --transition verified_feature_complete --auto-verify --non-blocking`
3. **Measured performance commit & selective rollback on regression/failure**:
   Supply `--transition verified_perf_gain --perf-receipt <metrics.json> --rollback-on-verify-fail`.
   Unmeasured or regressed accuracy/latency/cost claims are blocked before
   commit, and `--rollback-on-verify-fail` restores only owned candidate
   postimages while preserving foreign dirty files and foreign staged entries.
4. **Interruption / 429 shadow checkpoint** (never pollutes branch `HEAD`):
   `python -B scripts/git_auto_commit_risk.py run --repo . --path <owned-path> --task-id <task-id> --agent <agent> --transition interruption_checkpoint`

After confirming the scoped plan, run the same command without `--dry-run`
within the authorization already granted. Supply repeatable `--verify-cmd`
arguments when a focused check cannot be inferred. Preserve the run receipt
and exact SHA. For a deferred result with a SHA, reconcile the recorded commit
before attempting another unit. Review each backlog unit's complete diff and
ownership before selecting it for an interactive commit.

For an already verified work journal, run
`python -B scripts/work_journal.py close --task <task-id> --result verified --summary "<evidence>" --auto-commit`.
Journal experience lines (`INTENT:`, `PATTERN:`, `PITFALL:`, `FOLLOWUP:`) are
automatically forwarded into commit trailers (`Decision`, `Pattern`,
`Failed-Approach`, `Follow-Up`). Pass `--transition`, `--perf-receipt`,
`--rollback-on-verify-fail`, or `--checkpoint-on-defer` to invoke the risk
engine directly during journal close.
Use `--commit-dry-run` to preview a risk transition. Reserve `--queue-daily`
for the classic path without risk options. Interrupted checkpoints stay in
shadow refs. For a measured gain, bind `baselineRef` to the current HEAD and
provide accuracy, regressionFailures, latencyP95Ms and costUnits on both sides.
Record matching workload, environment, sampleCount and units for comparison.
Both the journal close and orchestrator accept `--reuse-verify-receipt <json>`
for a passing receipt from the same checkout within 1,800 seconds. Reuse
requires matching path hashes, HEAD, branch, and verification context.

The commit helper uses `.githooks` and preserves foreign staged entries. The
daily safety net, `AWX-DailyGitAutoCommit`, runs at 04:30 local time.
Add `--queue-daily` to the scoped preview
to authorize that exact unit and its current postimages for a daily tick.
Use `git_safe_publish_candidate.py` to prepare a local candidate from approved
blobs, and the offline publication check to inspect readiness. Live branch
publication requires its own explicit authorization.
See [the cycle rules](../../../docs/agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md).
