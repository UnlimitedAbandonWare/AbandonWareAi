<!-- 진입 요약은 docs/agents-rules/DEMO1-ENTRY-CARD.md (2026-10-18 add-only pointer) -->
# Session intent registry

The registry records planned work. Existing source_edit_session leases and
checkpoint guards continue to decide whether a file may be edited.

Before starting, read `data/agent-intents/BOARD.md` when present, then declare
and check. Use the work journal task ID as session_id so native lease begin
can identify the declaration. Keep the declaration heartbeat current at least
every 30 minutes and record outputs with done at task close.

```powershell
python -B scripts/orch/intent/intent.py declare --agent codex --session-id <taskId> --brief <brief.txt> --topic <topic>
python -B scripts/orch/intent/intent.py check --agent codex --session-id <taskId>
python -B scripts/orch/intent/intent.py heartbeat --agent codex --session-id <taskId>
python -B scripts/orch/intent/intent.py done --agent codex --session-id <taskId> --output <repo-relative-map-or-tool>
```

Seven commands: declare, check, heartbeat, done, board, gc, lease-sync. Every
command supports --help; operational output is one UTF-8 JSON line followed
by a short summary. Exit 0 = PASS, 1 = FAIL, 2 = WARN. WARN is coordination
information, not a passed build, successful runtime, or permission to edit.
The --root option precedes the subcommand.

Each declaration is a separate `<agent>-<session_id>.json`. Writes use a
temporary file in the destination directory and os.replace. A short OS file
lock serializes mutation and BOARD publication; process exit releases it.
BOARD.md is generated, ordered by conflict risk, and must not be hand-edited.
This metadata lock is unrelated to source edit ownership.

declare --brief extracts only explicitly named modification allowlists, never
all paths mentioned in prose. Add missing specific paths with repeated --write,
read-heavy scopes with --read-heavy, topics with --topic, and restart need with
--needs-restart. --dry-run does not create declarations, BOARD, or tickets.
Repeated declaration of the same identity fails; use heartbeat to update status.

check compares fresh PLANNING/ACTIVE/WAITING plans:

- CONFLICT: the earlier declaration takes priority. Only the later plan's
  overlapping scopes are deferred through existing `scripts/orch/queue.py`.
  Other files remain available subject to lease verification.
- DUPLICATE: the later plan queries existing `scripts/orch/know.py`. Reuse
  requires current source-hash verification; an absent or stale map is
  EVIDENCE_NEEDED, not a claim that another output was verified.
- BATCH: the later plan calls existing restart_window.request only. It never
  calls run, starts a server, or bypasses a live test window.

Coordination tickets are idempotent. If C's interfaces are absent, a PENDING
request is kept under data/agent-queue/session-intents; rerun check once C's
interfaces exist. No second queue or restart executor is created.

Native source_edit_session begin calls lease-sync only after successful lease
acquisition. Undeclared targets add SCOPE_EXPAND events and WARN metadata to
the acquired JSON receipt. Failed or absent declaration synchronization never
changes lease admission or suppresses an overlapping writer failure.
The promotion lock is released before synchronization. The advisory child has
a five-second deadline; timeout reports intent-sync-timeout while the acquired
lease and successful begin receipt remain valid.

gc marks plans with a heartbeat older than 30 minutes STALE and excludes them
from plan coordination. It never deletes declarations or releases source leases.
DONE and ABANDONED records remain available. Glob intersection is conservative:
a possible overlap may be reported; this never grants authority over a file.

Cloud agents that cannot write PC files include this JSON block first in their
report. A local operator imports only the declaration fields:

```json
{"agent":"devin","session_id":"cloud-example","goal":"Inspect module map","files_write":[],"files_read_heavy":["scripts/orch"],"topics":["orch"],"needs_restart":false}
```

```powershell
python -B scripts/orch/intent/intent.py declare --from-report <report.txt>
```

Do not place credentials, browser state, raw conversations, or provider
responses in declarations, tickets, BOARD, or reports. Registry JSON and
reports accept repository-relative paths and reject secret/path traversal scopes.
