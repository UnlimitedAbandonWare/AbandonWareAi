# Daily document backup maintenance

The Windows Task Scheduler definition is `\AWX-DailyDocumentMaintenance`, daily at **04:00 Asia/Seoul**. It uses the current Windows user's limited interactive token. Keep that user signed in for automatic execution. Windows can run a missed trigger when that account is available. Registration checks the Windows timezone and checks task names and actions for existing maintenance jobs before creating a task. If inventory is denied or a related task exists, registration stops before creating a duplicate.

## Status and controls

Run from the demo-1 repository root in a Windows PowerShell session under the intended desktop account.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/doc_maintenance_schedule.ps1 -Action Register
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/doc_maintenance_schedule.ps1 -Action Status
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/doc_maintenance_schedule.ps1 -Action Pause
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/doc_maintenance_schedule.ps1 -Action Resume
```

Successful registration reports an enabled state and the next run timestamp with `+09:00`. The launcher records the Python executable selected during registration. Pass `-PythonPath` with an absolute path to the desktop account's Python executable if needed. `Pause` disables future triggers. `Unregister` removes the matching task definition. The last local apply receipt is in `data/agent-handoff/doc-maintenance-20261113/runtime/last-run.json`.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/doc_maintenance_schedule.ps1 -Action Run -DryRun -Offline
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/doc_maintenance_schedule.ps1 -Action Run -Offline
```

The first command counts candidates with zero maintenance writes. The second applies the archive policy with local execution. Omit `-Offline` for the exact scheduled behavior.

## Archive policy and restoration

Defaults are **30 days**, **20 files**, and **20 MiB** per run. Eligible names are Markdown backup suffixes `.preimage.md`, `.md.bak` (optionally followed by a numeric date-style suffix), and `.md.backup`. The only input locations are direct files in `docs/kb` and direct files in `backups/loop-YYYYMMDD-HHMMSS-*`. Regular Markdown, nested backup trees, application source, current instructions, tracked paths, lease overlaps, hardlinks, reparse points, and sensitive names are excluded. The reference check looks for literal filenames, case-insensitively, in the selected documentation, script, configuration and agent instruction trees and active top-level handoff documents. Unreadable required reference evidence blocks that run.

Before moving any candidate, the job writes a manifest listing original paths, byte sizes, modification times, and SHA-256 hashes. It then moves files into `runtime/quarantine/<archiveId>/files/` on the same volume. Quarantine has no expiration; this reduces clutter in the active folders and does not impose a total disk-space limit or permanently delete stored data.

Apply and restore share an overlap lock. Each move also acquires the repository's real shared target lease, bound to the maintenance process. Journal/claim advisories block mutation. Source and destination directory chains are held open while an exclusive source handle is checked and renamed without replacement, reusing the existing Windows file helpers. This prevents a parent-directory junction swap or a destination overwrite during the move. The child Windows PowerShell process builds its own module search path; no system environment setting changes.

The manifest precedes the moves. `last-run.json` records the archive ID before the first move and checkpoints the completed count after each one. A blocked run retains this ID and count, so restore can recover moved files and recognize entries still at their original paths. After an abrupt process termination, use that receipt or list `runtime/quarantine` to find the recovery ID.

```powershell
python -B scripts/doc_maintenance.py --restore <archiveId>
```

Use the archive ID from the apply receipt or quarantine directory. Restore verifies the manifest and bytes, and stops if an original path is already occupied, tracked or leased, or if integrity verification fails. A repeated restore recognizes already restored files by hash.

## Residue scan classes (added 2026-11-26)

`configs/doc-maintenance.json` `residueScans` declares four bounded `os.walk` scan classes evaluated alongside the legacy candidate plan: `root-residue` (repo root direct files only, `maxDepth` 0, 7 days, name globs `*.args`, `*.bak`, `*.bak-*`, `*.tmp`, `*.temp`, `*.orig`, `*.old`, `*.pend`, `*.partial`, `*.preimage.md`, `includeZeroByte`, `maxScan` 2000), `docs-reports-stale` (`docs/reports`, depth 8, 30 days, `maxScan` 20000), `playwright-cli-stale` (`.playwright-cli`, depth 6, 14 days, `maxScan` 20000), and `scratch-expired` (`scratch`, depth 8, 30 days, `maxScan` 30000). Scan stages are `residue_files`/`plan_residue`; apply archives verified files to `D:\auto\doc-maintenance\<runId>\files\<repoRelativePath>` — the configured archive root must be absolute, resolve without reparse/junction drift, and sit outside the repository root (`archive_root_path`) — with an incremental `manifest.json` recording `repoRelativePath`, `archivedTo`, `bytes`, `sha256`, `sha256VerifiedAfterMove`, `class` and `mtimeNs` (`archive_residue`, `copy_verified`). Restore is `python -B scripts/doc_maintenance.py --restore <runId>`; it falls back to the archive manifest when no repo quarantine manifest exists (`restore_archive`). The same gates apply — git-tracked skip, reference protection, `KEEP_NAME_RE`/`SENSITIVE`/`PROTECTED`, shared file+byte budget, sha256+mtimeNs preimage verification — with lease-conflict checks deferred to apply time. Upgrade evidence: `data/agent-handoff/cleanup-20261126/c06.json`.

## Devin and local execution

SOL 6.1 and Devin were used to implement and review this feature. The recurring executor itself is **Python**, not a Codex or Antigravity model session. Its file selection, archive and restoration do not require a model, API quota, an open agent conversation, or an agent application launch. Receipts explicitly report `executor: python`; an empty run reports `status: noop` and `route: python-local-no-candidates`.

Before `devinCutoffKst` in `configs/doc-maintenance.json` (default **2026-12-01**, a planning date rather than a verified service shutdown), a nonempty scheduled run can request one advisory review using the existing local Devin bridge. The bridge requires an authenticated, matching canary and the Free `swe-2-1-max` default confirmed by current local admission. Its packet is a synthetic policy example; repository document content is not submitted to this review. Local execution continues when the bridge is absent, unavailable, disabled, past cutoff, or offline. A failed or uncertain review leaves `runtime/devin-review-state.json` latched to suppress later attempts. After independently resolving the issue, an operator can pause the task, rename the latch for audit, and resume. `enableFreeDevinReview: false` opts out. The workflow has no paid or cloud fallback.

The recurring task organizes eligible backup files; it does not rewrite, summarize, or automatically merge active documentation. Keep that distinction when interpreting a successful run.

## Installation evidence & Live status — 2026-11-16 KST

- Registered exactly one `AWX-DailyDocumentMaintenance` task; enabled state `Ready`.
- **2026-11-16T04:00:01+09:00 실가동 확인**: Task Scheduler가 정상 실행되어 `data/agent-handoff/doc-maintenance-20261113/runtime/last-run.json` 영수증을 갱신함 (`executor=python`, `status=noop`, `count=0`, `route=python-local-no-candidates`).
- **2026-11-16 오프라인 감사 확인**: `python -B scripts/doc_maintenance.py --offline` 실행 결과 `{"status": "dry-run", "count": 0, "writes": 0}` 로 쓰기 0건 무결성 유지 확인.
- The exact Python interpreter recorded in the task action ran all **19 focused tests successfully**. Tests cover real shared lease contention/release, stale ownership, byte-exact restore, source/destination collisions, junction swaps during directory creation and move, interrupted batches, release failures, duplicate task detection, account SID matching, cutoff/offline behavior and rejection of repeated authentication or paid fallback attempts.
- The optional daily Devin review was not invoked during the empty live run. Routing and refusal behavior were tested with synthetic provider receipts. The independent SOL review passed the corrected file-operation boundaries.
- Pause and resume were executed and read back successfully. Scheduled work uses the logged-in user's limited token; keep the Windows account signed in. A powered-off PC cannot run the job; `StartWhenAvailable` allows catch-up when it becomes available.
