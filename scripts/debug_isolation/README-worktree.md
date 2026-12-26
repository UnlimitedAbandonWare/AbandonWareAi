# Agent debug isolation: per-agent worktree + test server

Agents editing the same Spring tree get an isolated git worktree each plus their own
temporary server on a leased port block, so verification never touches production
18180-18182 or the Even test range 18190-18192 (all of 18180-18199 is refused).

## Files

- `New-AgentWorktree.ps1 -Agent <a> -Task <t> [-Branch] [-NoSnapshot]`
  - Creates `C:\AbandonWare\worktrees\wt-<a>-<t>` (`git worktree add --detach HEAD`,
    or branch `agent/<a>/<t>` with `-Branch`).
  - Snapshots the live working tree (HEAD is stale vs ~1300 uncommitted changes):
    applies `git diff HEAD --binary` into the worktree, then copies untracked
    non-ignored files. Skips: files > 20 MB; top-level `data/ var/ logs/ build/
    Downloads/ uploads/`; any `build/` or `node_modules/` segment; `.env*`,
    `*.secrets*`, `auth.json`. The snapshot diff sha256 lands in
    `<wt>\.awx-worktree.json`.
  - Leases a port slot in `var\debug-isolation\port-leases.json` (in the MAIN tree,
    file-locked). Slot `n` in `0..79` -> `server=19100+10n`, `management=+1`, `netty=+2`;
    first slot whose three ports are not LISTENING and not already leased wins.
  - Prints a JSON summary on stdout. Exit 0 ok / 2 usage / 3 lease-or-exists / 4 git / 5 snapshot.

- `Start-TestServer.ps1 -Agent <a> -Task <t> [-Mode bootRun|classes] [-TimeoutSec 600]`
  - The worktree owner and slot must match one current lease. Stale metadata cannot reserve ports.
    An exclusive handle on `var/test-server/start.lock` blocks concurrent starts in the same worktree.
    The handle closes on exit. The file can remain in place.
    Any port in 18180-18199 is refused; busy ports refuse too.
  - Child env: `AWX_WORKTREE=wt-<a>-<t>`, `AWX_AGENT`, `AWX_SPLIT_BUILD_OUTPUTS=1`,
    `AWX_BUILD_HOST_ID=wt-<a>-<t>`, `GRADLE_USER_HOME=C:\Users\nninn\.gradle-awx-rag-launcher`.
    No `.env` file is ever read; values are never printed. The child only inherits
    the caller's environment (same posture as `start_test_instance.ps1`).
  - `bootRun` (default): detached `cmd /c` wrapper runs
    `gradlew.bat --offline -Pawx.splitBuildOutputs=true -Pawx.buildHostId=<id>
    --project-cache-dir <wt>\var\test-server\gradle-project-cache bootRun "--args=<app args>"`.
  - `classes` (fallback when bootRun is too slow): synchronous
    `gradlew.bat ... classes` then `awxWriteRuntimeCp` (an ad-hoc init-script task
    in `var\test-server\print-runtime-cp.init.gradle`) writes the resolved runtime
    classpath to `runtime-cp.txt`; the server then runs detached via
    `java @<runId>.args` using only the Gradle runtime classpath for that build.
  - App args (both modes): `--spring.profiles.active=local,meta-display
    --local-llm.enabled=false --local-llm.autostart=false --awx.runtime.no-gpu=true
    --awx.runtime.role=dev --awx.runtime.run-id=dbgiso-<a>-<t> --server.port=<p>
    --server.address=127.0.0.1 --management.server.port=<p+1>
    --management.server.address=127.0.0.1 --netty.port=<p+2>`.
  - Fully detached: stdout/stderr to `<wt>\var\test-server\server.out.log|.err.log`;
    receipt at `<wt>\var\test-server\server.json` (pid, ports, runId, mode).
  - Polls `http://127.0.0.1:<mgmt>/actuator/health` until HTTP 200 or 503 with a JSON
    body (alive), then prints the `/actuator/info` body. Timeout/early-exit dumps the
    first error lines and exits 4.
  - H2 DB separation: the `meta-display` profile uses `./var/meta-display-db`
    relative to the process working directory. Because `Start-Process` sets
    `WorkingDirectory` to the worktree, the H2 file DB lives under the worktree's
    own `var/` and never collides with the main tree's DB.

- `Stop-TestServer.ps1 -Agent <a> -Task <t>`
  - Reads `server.json`; refuses when the recorded pid's command line does not name
    the worktree. Kills the recorded `cmd` wrapper's descendant tree plus any process
    whose command line carries `dbgiso-<a>-<t>` or the worktree path (this catches the
    forked boot JVM, which is a child of the Gradle daemon, not of our wrapper).
    Waits up to 30 s for the three ports to free. Exit 4 if still listening.

- `Remove-AgentWorktree.ps1 -Agent <a> -Task <t> [-Force]`
  - Stops the test server, refuses paths outside `C:\AbandonWare\worktrees\wt-*`,
    verifies `.awx-worktree.json` ownership (skip with `-Force`), then
    `git worktree remove` -> `--force` -> `--force --force` -> guarded manual delete +
    `git worktree prune`. Releases the port lease. Snapshot-applied worktrees are
    dirty by design, so `--force` is the normal path.

- `tests\worktree_testserver_tests.ps1` - pure tests (slot/port math, path and port
  guards, JSON shapes, snapshot skip rules). No network, no git writes. Exit 0 = green.

## Safety invariants

- Never touches ports 18180-18199 or the main JVM (Stop only kills pids/procs that
  name this worktree or its run-id).
- No `.env`/secret reads anywhere; inherited env only.
- `git worktree add/remove/prune` only; no commit/add/stash/reset/checkout/push in
  the main tree.
- Every script: `Set-StrictMode`, ASCII source, `-NoProfile`-runnable, structured
  JSON on stdout for both success and failure.

# Managed agent roles (clean HEAD worktrees)

The existing entry points also accept `-Role` for agent workspaces without a
snapshot or a port lease:

```powershell
powershell -NoProfile -File scripts\debug_isolation\New-AgentWorktree.ps1 -Agent codex -Role sol
python -B scripts\agent_worktree.py list
powershell -NoProfile -File scripts\debug_isolation\Remove-AgentWorktree.ps1 -Agent codex -Role sol
```

`-Role` delegates to `scripts/agent_worktree.py`. It creates
`C:\AbandonWare\worktrees\agents\<agent>-<role>` on
`codex/agent/<agent>-<role>`. Existing `-Task` behavior above is unchanged.
Role mode rejects mixing `-Task`, `-Branch`, `-NoSnapshot`, or removal `-Force`.
Removal verifies the common Git directory, branch, OS owner and creation record,
and refuses tracked, staged, untracked **and ignored** files. It uses ordinary
`git worktree remove`, retains the branch, and never prunes. Creation is
idempotent for verified owned worktrees; it never copies dirty files or secrets.

See [role worktree setup and dispatcher integration](../../docs/kb/2026-11-12-agent-worktrees.md)
for the five installed roles and the current `-Root` / `codex -C` contract.

