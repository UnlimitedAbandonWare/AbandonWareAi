# Conditional Git auto-commit cycle

The canonical Git checkout is `C:\AbandonWare\demo-1\demo-1\src`. Its sibling
`..\main` is the non-Git legacy snapshot dated 2025-08-28. Diagnose checkout
identity with `python -B scripts/git_cycle_health.py --repo . --json`.

작업 배정 → 소스 수정 → 변경 사항 분석 → 관련 테스트 → 독립 검증 → 조건부 커밋
→ 허용된 원격 브랜치 반영 → 다음 작업

1. Assign exact task-owned paths and check foreign scope leases and coordinator claims.
2. Edit within the scope and preserve pre-existing unrelated hunks.
3. Inspect the full selected diff. A unit may carry up to 40 paths and 15 deletions.
4. Run focused verification through explicit commands or `--auto-verify`.
5. Review verification independently of the write and recheck current postimages,
   branch, HEAD, lease and coordinator state, the user commit window, and the index.
6. Invoke `git_auto_commit_orchestrator.py`. It delegates to
   `agent_git_vibe_commit.py --preserve-foreign-staged`, scans the selected blobs,
   uses active `.githooks`, and records `Reason`, `Verify`, `Constraint`, and `Task-Id`.
7. With explicit authorization, use `git_conditional_push.py` for an approved
   non-protected branch. It verifies the configured `origin` target and ref,
   checks fast-forward ancestry and publish review, and confirms the remote OID
   after an applied push. The `main` merge and deployment approval flow is separate.
8. Record the receipt and assign the next unit. An empty diff is `noop`.

Triage reads tracked status and uses a bounded untracked script/doc/skill scan.
It quarantines bulk deletions during a deletion wave, reports foreign claims,
and excludes temporary and protected paths. A safe unit is a candidate until
the orchestrator checks its full scope, runs the tests, and scans the blobs.
Foreign staged paths are preserved. Staging on a selected path is deferred.
If a failure reports a commit SHA, reconcile it before repeating the task.

Closing a work journal returns a read-only `commitAdvisory` for the dirty
owned paths. A verified close can run the same orchestrator, save its receipt
reference, and append `AUTO:committed=<sha>` or `AUTO:deferred=<reason>`.
Use an exact journal scope with focused checks that `--auto-verify` can infer.
Deletions require a separately reviewed explicit orchestrator unit.

```powershell
python -B scripts/work_journal.py close --task <task-id> --result verified --summary "<evidence>" --auto-commit
```

Add `--commit-dry-run` to preview or `--queue-daily` to preview and queue the
unit. On either the orchestrator or the journal close, pass
`--reuse-verify-receipt <repo-relative-json>` to use a passing orchestrator
receipt while it is at most 1,800 seconds old. Reuse requires the same HEAD,
branch, selected file SHA-256 hashes, verification commands, and verifier
script hashes. A missing or mismatched receipt triggers fresh verification.
The cycle waits up to the default three seconds for a transient Git index lock.

`AWX-DailyGitAutoCommit` runs at 04:30 local time using the current user's
interactive Windows account and the configured checkout branch. It is a safety
net for reviewed units that remain uncommitted after the interactive cycle. The runner
uses an exclusive `daily.lock`, verifies at most three eligible units per tick
by default, and records the result in `var/git-autocommit/daily/yyyy-MM-dd.json`.
To hand an owned unit to the next tick, add `--queue-daily` to the scoped
`--auto-verify --dry-run` command. The task intersects the queue with fresh
triage and requires the reviewed postimages. An unleased file discovered by
triage still needs a task owner to authorize its complete diff.
The installer leaves publication disabled. Run the runner with `-DryRun` to
inspect plans without running candidate verification or creating a commit.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install_daily_git_autocommit_task.ps1 -Status
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_daily_git_autocommit.ps1 -DryRun
python -B scripts/git_conditional_push.py --repo . --offline-check --json
```

Apply requires `--apply`, `AWX_PUBLISH_APPROVED=1`, an approved target and ref,
and a clean publish review. The offline check uses locally observed remote refs.
For a local publication candidate built from individual approved blobs, run
`python -B scripts/git_safe_publish_candidate.py --help` and provide the source
revision plus one `--approve <path>=<blob-oid>` for each reviewed file.
