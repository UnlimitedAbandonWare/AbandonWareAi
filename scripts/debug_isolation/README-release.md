# debug_isolation release lock + per-instance jar staging (dbgiso-B2)

Only one holder may restart a production instance, and every instance runs from its
own copied jar `run\<instance>\<buildId>.jar` — never the shared
`build\desktop-meta-display\classes` dir (any agent's compile would change what a
restart serves).

## Files (new, dbgiso-B2)

- `instances.json` — registry: `meta-display` (live 18180/18181/18182, profiles
  `local,meta-display`), `even-realities` (test 18190-92), `llm-rag` (planned 18200-02).
- `Release-Lock.ps1` — `-Action acquire|release|status|break-stale -Instance <id>
  -Holder <agent> [-BuildId x] [-TtlMin 30] [-LockRoot <dir>]`.
- `Stage-InstanceJar.ps1` — `-Instance <id> [-SkipBuild [-SourceJar p]] [-Keep 3]
  [-GradleProjectCacheDir <dir>]`.
- `Start-InstanceFromJar.ps1` — `-Instance <id> [-Jar p|-Current] [-PortOverride b]
  [-Holder a] [-Action start|stop|status]`.
- `tests\releaselock_jar_tests.ps1` — lock + buildId-parse unit tests (temp dir), exit 0.

## Lock semantics

Lock file `var\debug-isolation\locks\release-<instance>.lock.json`
`{instance, holder, buildId, pid, host, acquiredAt, expiresAt}`, created atomically
(`FileMode.CreateNew`). Every action appends one JSON line to `locks\history.jsonl`.

- `acquire`: exit 0 held; **exit 3** if a lock is present and not expired (or if
  `var\port-reload\reload.lock.json` is live — ReloadLock interop). `-Holder` required.
- `release`: only the same holder; exit 4 `holder-mismatch`.
- `break-stale`: removes ONLY an expired lock whose recorded pid is gone; exit 5 otherwise.
- `status`: exit 0, prints present/held/expired/pidAlive + record.

Held = lock present and `expiresAt` not reached. The recorded pid is the acquiring
script's own PID — an in-process hold (Start-InstanceFromJar keeps it alive for the
whole start). A dead pid alone never frees an unexpired lock; it only permits
`break-stale` once expired.

## Jar staging

`Stage-InstanceJar.ps1 -Instance meta-display` runs
`gradlew -Pawx.splitBuildOutputs=true -Pawx.buildHostId=jar-<instance> --offline bootJar`
(GRADLE_USER_HOME defaults to `C:\Users\nninn\.gradle-awx-rag-launcher`) so the build
never writes the shared `build\desktop-meta-display` dir. Then:

1. Reads `awx.build.id` / `git.commit.id.abbrev` from `BOOT-INF/classes/git.properties`
   in the jar (produced by lane dbgiso-A). If absent, computes
   `<git short hash>[-dirty]-<yyyyMMdd-HHmmss>`.
2. Copies to `run\<instance>\<buildId>.jar` + writes `<buildId>.jar.sha256` and
   `<buildId>.manifest.json` `{buildId, sha256, srcCommit, dirty, builtAt, stagedAt, sourceJar}`.
3. Keeps the newest `-Keep` (default 3) jars; older ones MOVE to `run\<instance>\_old\`
   — never deleted.
4. Updates `run\<instance>\current.json`.

Note: `run\` is NOT in `.gitignore` at write time — treat contents as untracked
runtime artifacts (do not commit); policy is to report, not edit `.gitignore`.

## Starting an instance from a jar

`Start-InstanceFromJar.ps1 -Instance meta-display -PortOverride 19950` →
server 19950, mgmt 19951 (127.0.0.1), netty 19952; detached java with cwd
`run\meta-display\work-19950\` (isolated H2 file DB + logs there), then health-polls
`http://127.0.0.1:19951/actuator/health` (200 or 503 + listening = healthy, matching
the app's optional-indicator posture) and prints `/actuator/info`. Receipt:
`work-<port>\instance.receipt.json`. Stop only kills the recorded PID after verifying
its cmdline contains the staged jar path: `-Action stop`.

Production ports (no `-PortOverride`) auto-acquire the release lock first and release
it in `finally` after the health check; acquisition failure exits 3.

## Tests

`powershell -NoProfile -ExecutionPolicy Bypass -File scripts\debug_isolation\tests\releaselock_jar_tests.ps1`
— uses a temp `$env:TEMP` lock dir; prints `PASS/FAIL` lines and `RESULT: pass=n fail=m`.
