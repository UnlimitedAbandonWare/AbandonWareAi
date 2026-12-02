---
name: pex-process-explorer
description: Use when an agent must see what processes/ports are running now, what was running when, or must kill only its own spawned processes - headless JSON Process Explorer with git-snapshotted state.
---

# pex — Process Explorer for agents

Run from `proc-toolkit/pex/`: `python -B cli/pex.py <verb> ...`
(or `cli/pex.cmd`). ONE JSON document on stdout; `--format text|md` for humans.

## When to call
- "what is running / who is on port N" -> `ports --listen`, `who-owns <port>`.
- "what did I spawn / what leaked" -> `tree`, `snapshot`, `diff a b`.
- "did it restart-loop / zombie" -> `loops --state` (or `--dir snaps/`).
- "record what was running when" -> `commit-state`, then `state-log`/`state-show <rev>`.
- "kill a process I started" -> `own add <pid>` when you spawn it; `kill <pid>` later.
- "can pex run here" -> `doctor`.
- `inspect <pid>` needs the `modules` lane; absent -> `{"ok":false,"error_class":"crash","detail":"lane modules missing"}` exit 1.

## Exit codes
0 ok | 2 finding (loops found, port conflict, who-owns no owner, kill refused)
| 3 timeout | 4 permission | 1 internal / missing lane / bad input.
Never a traceback; `error_class` in {crash,zombie,timeout,permission,schema}.

## Safety
- Read-only by default. `kill` is DRY-RUN unless `--execute`; it only signals
  pids recorded via `own add` with matching live uid, and always refuses
  protected names (system, lsass, devin*, codex*, ...). Kill only your own pids.
- `commit-state` writes ONLY to the state-store worktree (`PEX_STATE_DIR` or
  `<repo>/../../worktrees/pex-proc-state`, orphan branch `proc-state`).
  Never pushes, never touches the caller's branch/index.
- No secrets: cmdlines are redacted before storage; env VALUES are never read.
- 401/403/AccessDenied -> no retry (error_class `permission`).
