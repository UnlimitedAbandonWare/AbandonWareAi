---
name: demo1-completed-directive-cleanup
description: "Use when a verified patch or report task should automatically stop · 지시서 정리"
---
# Completed Directive Cleanup
## Automatic task finalization

For a whole completed patch or report-only task, use the existing helper's
`awx.completed-task-cleanup.v1` request described in
[task-cleanup-contract.md](references/task-cleanup-contract.md). The user's
2026-09-15 request authorizes this finalization and cleanup of proven surplus;
no additional routine confirmation is needed. This is a completion hook in the
active task, not a periodic scan of other tasks or files.

The final verification owner supplies the exact task ID, required acceptance
results with actual logs, current postimages, final report and recovery files,
and each disposable artifact's current hash and retained replacement. Patch
tasks require actual application plus whole-task Desktop proof; report-only
tasks require final report verification and claim no source patch success.
One successful test, an unfinished patch's analysis report, file age, and a
filename containing `done` never establish whole-task completion.

When using a checkpoint, write `task-cleanup-request.json` in that exact cycle
after the final report is complete and before calling `finish`. A successful
`finish` automatically detects it, binds it to the checkpoint goal ID and
postimages, and invokes cleanup once with its pinned request hash. Other verified
intermediate checkpoints continue normally. Without a checkpoint, the final
owner invokes the same helper directly with the v1 task request. Do not create
a checkpoint merely to run artifact cleanup.

The helper publishes `taskStatus=completed` and `stopWork=true` before deleting.
Keep `status=verified` for checkpoint proof separate from task and cleanup states.
On cleanup failure, stop completed patch/report work and resume only cleanup
after the reported condition changes. Revalidate the receipt, report and current
postimages before using an old completion marker to skip work. Never retry the
patch to address a cleanup failure.

After publishing the final user-facing report and required evidence, end the
current work loop. Mark the active Codex goal complete only if its entire objective
is satisfied. If task archiving is part of the current user's authorized completion
request, use the available `set_thread_archived` tool for that exact task; retain
the result in the report. Local `stopWork` is a consumer signal, not proof of
Codex UI archival or process termination. Release only owned leases/children by
their existing lifecycle helpers; never kill a process inferred from age, a
filename, or a reused PID. Other tasks require their own bound completion proof.

Preserve original source, the applied final patch, final reports, verification
logs, receipts, manifests and recovery bytes. Duplicate reports require exact
byte equality with a retained report. A unique older report is retained. Obsolete
patches require the preserved applied patch binding. Temporary work is limited
to explicitly listed `.tmp`, `.temp`, `.scratch`, and `.draft` files. No recursive
deletion, broad glob, active PatchDrop bundle deletion, or cleanup of other tasks.

Run `.agents\skills\demo1-completed-directive-cleanup\scripts\test_cleanup_completed_tasks.ps1` alongside the legacy directive
tests and `python -B -m unittest discover -s scripts -p test_codex_completion_cleanup_hook.py`.
The existing standalone-directive contract below remains supported unchanged.

Mark completed disposable Markdown instructions visibly, then remove them from
their queue when deletion is authorized and available, after the existing patch
owner has verified every required acceptance item. The user
authorized cleanup, its completion hook, and visible completion fallback on
2026-09-12; do not
ask again for the same verified files. Later narrower user instructions prevail.
This skill does not patch source or infer completion from a filename or age.
## Completion boundary

1. At intake, remember the exact directive path and SHA-256 of the bytes read.
   Use current source and the existing owner/verification workflow. At the end,
   retain the final report, acceptance results, source postimages and rollback.
2. Require whole-directive completion: `sourcePatchCompletion=verified` and
   `desktopFinalProof=verified` in the actual source owner's final JSON report,
   an exact `directive` path, all required work done, and current postimages.
   A bare `APPLY`, `COMPLETE`, passed subset, producer receipt, or a completed
   analysis report is insufficient. Missing runtime proof holds deletion only
   when that runtime proof is required by this directive.
3. For historical directives without an intake hash or usable final report,
   inspect every original requirement against current source and acceptance
   evidence. Publish a fresh reconciliation report under the current task using
   the retention criteria, or bind still-valid existing final evidence. Bind
   current bytes explicitly; never fabricate a historical hash, backdate proof,
   or overwrite another task's completion report.
4. Build one exact cleanup request in the existing task report directory using
   [the request contract](references/request-contract.md). Include every related
   disposable `.md` explicitly. Do not recursively delete a directory.
5. Run the helper first without `-Apply`, inspect its exact candidate/reason
   result, then run with `-Apply` under the standing authorization. When called
   by an already prepared end hook, the helper performs its own pre-delete
   checks and durable plan logging, so a second human approval is unnecessary.
6. Record deleted/already-absent/held/failed separately. A deletion failure must
   not requeue a completed patch: keep it completed and retry only cleanup after
   the reported condition changes. On the next intake, consult the existing
   completion report and cleanup journal before reading a stale pointer. Never
   recreate a deleted directive merely because an old pointer references it.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\.agents\skills\demo1-completed-directive-cleanup\scripts\cleanup_completed_directives.ps1 `
  -Root . -RequestPath data\agent-handoff\codex\report\<task>\cleanup-request.json `
  -LogDirectory data\agent-handoff\codex\report\<task>\cleanup -Apply
```

The helper validates paths, report, current directive and source hashes without
DELETE access before marking; separately guarded DELETE access follows only
for authorized deletion. It keeps write/delete sharing closed during validation,
rechecks the target before deletion, and flushes the exact planned list plus
completion receipts before removing any file. Recovery content uses `.bin` outside the queue,
so restoring a working queue entry is an explicit later action. Plain `.md`
copies are not left in a backup queue. Journal failure prevents further deletes.
## Existing pipeline integration

- Desktop canonical intake calls this skill immediately after final verified
  completion or a verified already-complete result, before selecting more work.
- The Docker wrapper accepts `-CompletedDirectiveRequest` together with
  `-CleanupLogDirectory` for a pre-reconciled final directive. It calls cleanup
  only after a successful `GREEN_VERIFICATION`; the helper still requires the
  whole final report. A RED probe, failed/empty grade, or ordinary `COMPLETE`
  cannot trigger deletion. If the final report is only produced after grading,
  call this helper from that finalization step instead.
- Standalone directives use this skill; sealed Canary and PatchDrop bundle
  records keep their existing consumers. The legacy consolidated program's
  disabled public retirement action is not activated or bypassed.

## 상세 (references)

아래 섹션은 본 파일에서 이동됨(삭제 없음): `references/review-retention-recovery.md`

- ## Accumulated directive review
- ## Visible completion and retention
- ## Scope, budgets and recovery
