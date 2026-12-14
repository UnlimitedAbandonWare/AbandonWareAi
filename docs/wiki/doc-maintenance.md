---
{
  "owner_session": "codex-inherit-1213-ed8378a4",
  "verified_at": "2026-12-13T18:37:04+09:00",
  "sources": [
    {"path": "scripts/doc_maintenance.py", "sha12": "f30ebe219ec0"},
    {"path": "scripts/doc_maintenance_schedule.ps1", "sha12": "53a885c63e1e"},
    {"path": "docs/kb/daily-document-maintenance.md", "sha12": "931446b106c6"}
  ],
  "facts": {"doc_maintenance.executor": "python", "doc_maintenance.timezone": "Asia/Seoul"}
}
---

# Daily document backup maintenance

Read-only reference checks accept hardlinked regular files and reject reparse points. The PAUSE marker suspends maintenance. See scripts/doc_maintenance.py:136 and scripts/doc_maintenance.py:146.

The Python worker selects allowlisted untracked Markdown backups, with age, reference, sensitive-name, link and ownership checks. It holds shared target leases and uses the existing pinned Windows file helpers for recoverable no-replace moves. Its manifest and progress receipt retain the recovery ID. See scripts/doc_maintenance.py:361 (`plan`), scripts/doc_maintenance.py:325 (`target_lease`), scripts/doc_maintenance.py:594 (`move_file`), scripts/doc_maintenance.py:623 (`quarantine`), and scripts/doc_maintenance.py:662 (`restore`). The residue-scan pipeline added on 2026-11-26 plans bounded `os.walk` scans from `configs/doc-maintenance.json` `residueScans`. It archives verified files under `D:\auto\doc-maintenance\<runId>` with an incremental manifest and supports `--restore RUN_ID`. See scripts/doc_maintenance.py:424, scripts/doc_maintenance.py:502, scripts/doc_maintenance.py:740, and scripts/doc_maintenance.py:809 for scanning, planning, archiving, and restoring residues.

The Windows scheduler wrapper registers one daily 04:00 task, checks the current account by SID, rejects related duplicate jobs and supports status, pause, resume and removal. Its principal is limited and interactive; the Windows account must remain signed in. See scripts/doc_maintenance_schedule.ps1:1 and scripts/doc_maintenance_schedule.ps1:62.

SOL and Devin assisted development. The recurring worker is Python. Optional Free-only Devin review does not control file mutation. The date cutoff is configurable, and an empty run uses no model. See scripts/doc_maintenance.py:1012 (`devin_route`) and scripts/doc_maintenance.py:1077 (`main`).

The operational commands, preservation policy, limitations and live installation evidence are in [the maintenance runbook](../kb/daily-document-maintenance.md). Active documentation is not rewritten or merged, and quarantine has no expiry or total disk-space cap.
