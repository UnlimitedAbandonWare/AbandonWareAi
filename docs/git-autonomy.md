# Unattended Git maintenance

Use the existing `scripts/agent_git_vibe_commit.py` entry point for a verified,
owned change. Keep scheduling, source verification, local commits and GitHub
publication as separately recorded outcomes.

## Recurring operation

The Codex app heartbeat named **Git 개선·검증·자동 커밋 관리** (ID `git`) is
configured every two hours in its supervising conversation. Its registration
does not prove a future scheduled run has occurred. This is an app automation,
not a separately installed Windows service.

Each tick first reconciles existing task/run IDs, source ownership and the
latest work journal. It must not duplicate a running or ambiguously delivered
job. Select one reproducible improvement from bounded, project-scoped session
metadata and failure categories. Keep prompts, transcripts and credentials
out of Git and shared reports.

Start workers only for concrete, independent queued work when existing CPU,
RAM and concurrency admission permits it. This goal allows at most two new
concurrent jobs. Use SOL 6.1 and the installed local Devin route as appropriate;
do not recursively delegate or substitute a paid model on failure. An empty
queue produces an idle record and zero new jobs. Resource deferral retains
the original queued ID. Authentication failures are not retried.

## Commit a verified task

1. Open or reuse the task's work journal. Hold the exact file lease, preserve
   preimages and bind current source hashes to fresh focused checks.
2. Review the exact diff, expected branch/HEAD and selected files. Never use a
   directory-wide `git add` or include another worker's changes. Record the
   existing staged entries so their preservation can be checked afterward.
3. Write a UTF-8 commit message containing `Reason:`, `Verify:` and
   `Constraint:` labels. The helper appends the `Task-Id` trailer.
4. Preview the precise file list, then execute the same reviewed arguments.

```powershell
$commitArgs = @(
    '--repo', '.',
    '--path', 'scripts/owned_change.py',
    '--path', 'scripts/test_owned_change.py',
    '--message-file', 'data/agent-handoff/<task>/commit-message.txt',
    '--task-id', '<open-journal-task-id>'
)
python -B scripts/agent_git_vibe_commit.py @commitArgs --dry-run
# Execute only after the preview and current verification/ownership agree.
python -B scripts/agent_git_vibe_commit.py @commitArgs
```

Use the default selected-path mode, which preserves foreign staging. A dry run
is a plan, not proof of the final candidate scan or successful commit.

| Outcome | Required follow-up |
| --- | --- |
| `committed` | Verify SHA, parent, exact changed paths, source bytes, foreign staging and `journalNote=ok`. |
| `noop` | No new commit. Record an idle tick in scheduler history. HEAD and shared index remain unchanged. Any orphan-lock archival still has its dedicated journal note. |
| `deferred` | Record the reason. Reconcile uncertain delivery before any retry, and retry only after the blocking input changes. |

A live user commit window returns `user-commit-window-open`, exit 4, before
lock remediation or staging. An expired window allows normal operation. Do
not remove the user's window flag. If a commit succeeded but its journal note
failed, reconcile its SHA and `Task-Id` before another commit attempt; a missing
note must not be treated as an absent commit.

The built-in `repo.root` path can be resolved without the path registry. When
the registry is missing, `git.exe` can use Git already discoverable on PATH.
Other missing registry keys, unreadable files and unknown explicit entries
retain their errors. This does not restore or change the registry.

## GitHub publication

Local commit success does not imply publication. Inspect the configured
destination, actual remote base and the entire outgoing history with the
existing publication guard. A smaller `--base` scan does not reduce what a
branch push transmits. Do not send unrelated old commits or dirty-tree
deletions with a small new change. A guard rejection holds publication only;
keep useful independent local work moving. Never bypass hooks, force push or
rewrite history to get around a rejection.

## Focused checks

```powershell
python -B scripts/test_awx_paths.py MissingRegistryBootstrapTest
python -B scripts/test_agent_git_vibe_commit.py
python -B scripts/test_conditional_local_git.py
```

These checks cover missing-registry bootstrap, idempotent selected-path
commits, foreign staging, lock audit records, manual commit windows and the
existing local Git guards. They are tool-level evidence, not a full application
build, server test or remote publication result.
## Conditional daily cycle

`..\src` is the canonical Git checkout. `..\main` is the non-Git legacy
snapshot dated 2025-08-28. The [conditional Git cycle](agents-rules/DEMO1-AUTO-COMMIT-CYCLE.md)
covers assignment, editing, change analysis, focused tests, independent
verification, scoped local commits, authorized branch publication, and the
next task. The round starts with `git_backlog_triage.py` for backlog discovery
and uses `git_auto_commit_orchestrator.py` for each owned unit.

`AWX-DailyGitAutoCommit` runs daily at 04:30 local time. Its lock serializes
daily ticks, and the commit helper protects the index during publication of
each owned commit. Check the task and latest receipt with `git_cycle_health.py`.
An approved owner can queue a reviewed unit with `--auto-verify --dry-run
--queue-daily`. Use `run_daily_git_autocommit.ps1 -DryRun` to preview the tick. Conditional
publication applies to an expressly approved non-`main` branch. The `main`
merge and deployment follow their separate approval flow.

