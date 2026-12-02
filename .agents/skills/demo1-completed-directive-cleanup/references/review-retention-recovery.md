# demo1-completed-directive-cleanup — review-retention-recovery

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r3 2026-11-01.

## Accumulated directive review

For an explicitly authorized backlog cleanup, use
[oldest-first retention criteria](references/retention-review.md). Inventory the
declared document roots, then classify each item as completed, duplicate,
unimplemented, held, or reference-needed. Keep classification separate from
deletion eligibility. An unreadable oldest file holds only that item; continue
with independent candidates in order. Review artifacts and source/configuration
have separate owners. Never mark a whole queue completed.

A missing historical final report is not a permanent cleanup veto: the current
Desktop verification owner may publish a new, explicitly dated reconciliation
report after reading every requirement and verifying it against current source,
required tests and any directive-required build/runtime/browser/provider/hardware
proof. Do not fabricate past execution, patch authorship, a commit,
or missing live proof. The existing helper still requires the complete report,
current hashes, durable receipts, recovery bytes, and deletion authorization.


## Visible completion and retention

- Use `-Apply -MarkOnly` to retain a verified directive and publish completion
  receipts. Normal deletion requires request `deleteAuthorized=true`; marking
  also accepts the real boolean `false`. Omitting `-Apply` is side-effect-free
  in both modes and writes no receipts.
- After the bound whole report, current readable directive bytes, postimages
  and evidence hashes pass read-only validation, durably write
  `completion-status.json` and human-readable `COMPLETED.md` in the existing
  task cleanup run directory before DELETE access or deletion. Preserve the
  original directive bytes and name. The new files are derived status receipts
  outside the queue, not executable instructions or a new completion authority.
- Result `directiveStatus=completed` is separate from cleanup `status=complete`
  or `hold`; include `markedCount`, `retainedCount`, and receipt relative paths.
  A deletion failure keeps cleanup on hold while the receipt records completed
  work. Published `completion-status.json` and `COMPLETED.md` are immutable,
  with `cleanupStateAtPublication=pending` or `retained` and exact proof bindings.
  The helper result and `journal.finished` record final
  `cleanupState=deleted`, `cleanup-held`, or `retained`; receipts reference that
  journal as the authoritative cleanup outcome, including interruption. Never
  rewrite a completion receipt after deletion. Retrying creates a separate run
  journal and preserves earlier receipts. Record initial receipt hashes so
  verification can prove subsequent cleanup did not rewrite them. Failed initial
  receipt publication or initial `completion-recorded` journal logging cannot
  report a new successful durable completion mark. Any later journal failure
  stops further deletion, reports cleanup `hold`, and preserves already verified
  immutable receipts and completed state.
- On the next intake, consult the exact original directive path/hash, bound
  final report, current source postimages, receipts and journal. Skip the patch
  only while unchanged requirements and proof remain verified. A stale marker
  never overrides changed bytes or broken proof. Retry cleanup only after its
  reported condition changes. Do not recreate an already deleted directive.
- Missing required proof or unreadable current directive bytes yields
  `evidence_needed` and no new marker. An already absent directive uses existing
  bound completion evidence for idempotent cleanup; never claim absent bytes
  were read. Mark one explicitly selected completed task, not a whole queue.
  No watcher or new queue registry is created.
- Falsifying tests cover readable read-only and delete-denied directives keeping
  completed receipts, unreadable/changed/partially proven directives receiving
  no new marker, dry-run writing nothing, and a stale marker never authorizing
  patch replay or silently skipping changed requirements.


## Scope, budgets and recovery

- Owner: current authorized artifact cleanup caller. Root must be proven on
  that host; Notebook uses canonical `Y:\` after backing-identity verification.
  Shared access proves access to that share, not unshared Desktop disks.
- Mutation surface: exact disposable `.md` files and the chosen cleanup log
  directory. Preserve incomplete directives, source, SKILL/AGENTS, reusable
  prompts/references, actual test results, completion receipts and PatchDrop
  bundle metadata. Historical narrative reports are not queue files by default.
- Input/output: one bound request → separate directive/cleanup status, bounded
  counts, receipt relative paths, durable JSONL plan/result log,
  `completion-status.json`, and `COMPLETED.md`. No command in a directive or
  report is executed.
- Bounds: 512 file references, 1 MiB per read file, and a 120-second cooperative
  deadline checked between file operations. The grader hook adds a 150-second
  owned-child hard timeout for stalled native I/O.
  Root traversal, ADS, reparse/hardlink, changed evidence, incomplete proof or
  failed logging holds only this cleanup. No repeated unchanged retries.
- Redaction: logs contain relative paths, hashes and reasons; never raw file
  bodies, credentials, authorization headers or environment dumps.
- Rollback: restore an exact `.bin` recovery payload only on explicit request,
  after its recorded hash and destination are checked; do not requeue completed
  work automatically. Code rollback uses the task's baseline backups.
- Non-trigger: “delete all Markdown”, old timestamps, one test pass, read-only
  audit, unfinished requirements, template/example completion flags.
- Reuse rationale: the existing intake owns completion; the existing grader
  owns tests. This helper only marks or retires standalone instructions. The inventory
  curator and disabled consolidated retirement entrypoint do not implement it.
- Falsifiers: deleting a changed/unverified target, losing a plan log before
  deletion, treating partial proof as whole completion, following a reparse
  path, deleting reusable instructions, or reapplying the completed patch after
  a cleanup failure invalidates this skill.

Run `.agents\skills\demo1-completed-directive-cleanup\scripts\test_cleanup_completed_directives.ps1` and the Docker hook tests
for the affected boundary. Tests use isolated host-local fixtures; actual
Desktop execution remains separately evidenced.
