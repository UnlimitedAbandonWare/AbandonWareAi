# G2 main and development runtime

Main: https://abandonwareai.kro.kr/assets/g2-connect/index.html (18180; management18181).
Dev: http://127.0.0.1:18190/assets/g2-connect/index.html (management18191; loopback only).

This release promotes the **already-applied compiled development runtime**, not uncompiled Java source. Capture source.json records the original ordered169entry classpath. Main uses full independent copies of classes/resources/dependencies under releases/. Later development builds/static updates cannot modify those files. Development uses the captured mutable build output. Separate development H2 database and working/log directories are configured; owner-token issuance is main-only.

From C:\AbandonWare\demo-1\demo-1\src:

```powershell
python -B run/g2-runtime/manage.py status
python -B run/g2-runtime/manage.py promote
python -B run/g2-runtime/manage.py promote --force
python -B run/g2-runtime/manage.py dev
python -B run/g2-runtime/manage.py ensure
```

`promote` inventories/hash-checks current applied outputs, copies a complete snapshot, starts/tests an isolated candidate, then replaces only the identity-verified main process. Unchanged content is checked without restarting. `--force` explicitly restarts the same release. `dev` restarts only the owned development process. `ensure` checks the owned main and starts the committed release if stopped. File locking and TaskScheduler IgnoreNew prevent overlap. A failed candidate leaves main running; a failed main cutover restores the previous release or the original captured launch configuration. Initial original-classpath fallback is mutable and is not claimed to reproduce old JVM-loaded bytecode.

TaskScheduler: AWX-G2-Main-Daily-Refresh at04:00 Korea every day; AWX-G2-Main-Recovery at sign-in and everyfive minutes. Both run as the current signed-in Windows user without elevation. The PC must be powered on; logged-out/pre-login operation is not configured. Java is detached from the maintenance task; no30minute runtime limit. A fifteen-minute limit bounds an individual maintenance command, not the server.

Receipts: main.json/dev.json (PID/creation/argfile hash); current.json (committed release); transaction.json (promotion); last-result.json. Logs per run. PID reuse never authorizes termination. Relative Java @argfile separates the new runtime from legacy root-string restart discovery; the dedicated receipt is the owner. Legacy Start-RAG is not the development command for this separated arrangement.

Readiness checks actual datasource and both web starts, PID-bound listener, /chat and G2 pages, and every required G2asset hash. Main owner status uses real public TLS ingress. Aggregatehealth503 is recorded as degraded, never rewritten toUP. Candidate/dev owner control is intentionallydisabled and must not be probed for a positive status. Auth/rate failures create access-boundary.json and block automated retries; investigate the cause before resuming. No credentials appear in receipts.

No physical G2device end-to-end claim. Existing token client contract mismatch and aggregatehealthDOWN require separate resolution; see task report. Do not edit deployed release files in place or replace credential stores.

## Refresh the local chat after a vibe coding change

```powershell
python -B scripts/vibe_chat_refresh.py build
```

This runs the focused chat tests and `:bootJar` in a fresh Gradle output directory. A verified JAR is checked on isolated port 19950 before the runtime manager replaces the owned process serving [local chat](http://127.0.0.1:18190/chat). It records the SHA-256, test count, resulting PID and health in `var/chat-vibe-refresh`. A failed build or candidate check preserves the running dev process. A failed cutover restores the previous dev release. Equivalent rebuilt content retains the running PID.

The explicit `build --on-stop` option uses the trusted project hooks to start the refresh in a separate process. The `*.claimed.result.json` receipt records its outcome. The scheduled path below uses Codex completion and lease records directly.

## Automatically apply completed Codex source edits

`AWX-Chat-Source-Refresh` checks for completed edits once a minute while the Windows user is signed in. A Codex turn can trigger the task when its source-edit lease covers the edited files, has matching before and after hashes, and closes inside that completed turn. The initial installation records the working tree as its baseline after checking for active writers. Only later source deltas qualify. Aborted turns, unrelated completions, documentation-only edits, and an unchanged working tree do not start a build. The scheduled path runs independently of Codex hook approval.

When the trusted Stop hook is available, it also wakes the same task as soon as the exact turn completion and a changed build-input lease appear. The hook returns immediately while a short-lived helper waits for completion. The one-minute trigger covers unavailable completion evidence, a disabled hook, and a task already running. The task still decides whether to build and replace the managed process.

The task is scoped to Java, resources, and the build inputs for the canonical app. The worker defers while a conflicting source lease is present, then rechecks the workspace before applying the verified JAR. A failed source snapshot is recorded and waits for another source revision. `var/chat-vibe-refresh/automatic/last-tick.json` reports the scheduler result, and `last-completed.json` retains the last build or rollout result.

The manager verifies the Boot JAR SHA-256 and starts a candidate on loopback `19950`. For changed content it rechecks ownership, replaces the managed process on `18180`, and checks local and public `/chat` and the served `/js/chat.js` hash before committing the release. A failed candidate leaves main running. A failed cutover triggers recovery with the previous release. Equivalent content retains the running PID. The result records the release, PID, health, and public chat asset hash.

The scheduled main recovery continues to restore the selected release. It shares the runtime operation lock with this workflow. The explicit `build --main` and `build --on-stop` commands remain available for separately requested maintenance.
