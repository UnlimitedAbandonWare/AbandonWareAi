<!-- moved-from: AGENTS.md L186-L192 sha256=8f05f64e12e782288193ed7910c181d58cf8e7c1396ae5a704145e76618856ea movedAt=2026-10-04T02:47:32.936911+00:00 -->
<!-- BEGIN DEMO1-SPRING-VIBE-RELOAD -->
## Spring / Start-RAG vibe reload (Java changes must rebuild)
- Runner: `Start-RAG.bat` -> `scripts/start_rag_stack.ps1 -MetaDisplay -ForceRestart -DevWatch -OpenBrowser`. Ports `18180`/`18181`/`18182`; profile `local,meta-display`. **Spring fact:** a running JVM keeps the old classpath — editing `.java` does not update what executes. This repo uses **DevWatch**, not `spring-boot-devtools`.
- Agent headless: `set AWX_RAG_NO_PAUSE=1` before any `*.bat` (shell agents MUST set this, else the bat waits on `pause`).
- After changes under `main/java` or active `main/resources` (dev Meta Display): 1) prefer live DevWatch — wait for `[DEV-RELOAD] socket ready` in `var/dev-reload/dev-reload.log`, or recycle `Close-RAG.bat` then `Start-RAG.bat`; 2) prove with `Verify-RAG.bat` (`debug_rag_stack.ps1 -Action verify -WithCompile`: compileJava+processResources + runtime/ports/HTTP/freshness/DevWatch; exit 0=verified, 3=not-running, 6=checks-failed); 3) boot-failure first read `Read-RAG-Debug.bat` -> `var/rag-launcher/LATEST.json`; 4) `Status-RAG.bat`/`-CheckOnly` = alive-only, never proof.
- **Forbidden as proof:** restarting only the old PID; previous `build/` outputs without `:compileJava`/`:processResources`; `-CheckOnly`, `Status-RAG.bat`, or HTTP 200 on the old process; a second Meta Display Spring on the same ports. Skills `$demo1-dev-reload`/`$start-rag-reload` remain as archives — agents do not need them for this loop.
<!-- END DEMO1-SPRING-VIBE-RELOAD -->

<!-- BEGIN GROKBOT-RUNTIME-DECISION-20261021 (rev2 10:30 KST per user: agents launch servers themselves) -->
## Runtime decision table (BAT = the "bot pod"; read this before any runtime claim)
User decision 2026-10-21: agents (Codex/dot/Devin) MAY and SHOULD launch/restart demo-1 servers themselves. No brief may forbid Start-RAG.bat, start_rag_stack.ps1, reload_and_smoke.ps1, Verify-RAG.bat, start_second_instance.ps1, Agent-Port.bat.
| Situation | Do exactly | Proof |
|---|---|---|
| Edited Java/yml, test proof | `cmd /d /c gradlew.bat compileJava compileTestJava --offline --no-daemon --console=plain` then targeted `test --tests ...` | exit codes + TEST-*.xml; label `SOURCE+BUILD` |
| Deploy + verify on 18180 (DEFAULT after compile green) | `set AWX_RAG_NO_PAUSE=1` -> `Start-RAG.bat` (ForceRestart+DevWatch; or `scripts\start_rag_stack.ps1` / `scripts\reload_and_smoke.ps1`) -> `Verify-RAG.bat` must exit 0 with freshness=current -> HTTP smoke of the changed path | Verify exit0 + freshness + smoke result; label `LIVE-18180` |
| Optional extra isolation | `scripts\start_second_instance.ps1 -Action start` (18190-18197) or `Agent-Port.bat acquire/start/health/verify/stop/release` | label `ISOLATED-RUNTIME` |
| Stop of admin-owned 18180 process denied | do not silently skip: report `BLOCKED_ELEVATION` with exact command + exact error text; then continue compile/isolated proof | |
Never: run two Springs on 18180-18182 at once, `bootRun` directly, claim live from build/ outputs or HTTP200 alone. Any agent may stop/restart 18180 or any port at any time; no claim or announcement needed (user 2026-10-22).
<!-- END GROKBOT-RUNTIME-DECISION-20261021 -->