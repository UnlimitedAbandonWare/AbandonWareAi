---
name: demo1-devin-detached-exit
description: "Use when a Devin/dispatch run (re)starts a long-lived process (server, JVM, daemon, watcher) so DONE does not degrade to TIMEOUT_DONE_STOP_UNCONFIRMED · 분리 실행"
---

# demo1-devin-detached-exit

devin.exe cannot exit while a session child holds its pipes — a lingering
child turns a DONE run into TIMEOUT_DONE_STOP_UNCONFIRMED (dispatcher
downgrade). Any run that (re)starts a long-lived process must leave zero
session-attached children before printing STATUS.

## Steps

1. Launch fully detached, never in the exec session:
   `Start-Process -FilePath <exe> -ArgumentList <args> -RedirectStandardOutput <log.out> -RedirectStandardError <log.err> -WindowStyle Hidden`
   or `schtasks` for anything meant to outlive the session.
2. Record the spawned PID; verify it is detached (no parent in your session
   process tree) and healthy (port answer / expected log line) before
   continuing.
3. Kill only PIDs verified to belong to this project root — PID + command
   line + working directory all checked. Never bulk-kill java/node.
4. End the exec session that spawned any helper BEFORE printing STATUS.
   If a shell still holds a pipe, redirect it to a file or close the shell.
5. Report: verdict line first, then `detached: <pid> (<log path>)`.

## Never

- `Start-Process` without detached std handles inside the live session.
- Leave watchers / tail loops running in-session at STATUS time.
- Claim DONE while a spawned child still holds stdout/stderr of the session.
