# PORT-AWARE-RELOAD-CONTRACT

> T1 · SSOT contract aligned with `scripts/port_reload/port_registry.json`, `scripts/port_reload/PortRegistry.ps1`, `scripts/port_reload/ChangeClassifier.ps1`, `scripts/port_reload/PostReloadVerify.ps1`, `scripts/port_aware_reload.ps1`, and `scripts/dev_reload_watch.ps1`.

## 1. Service & Port Registry (`port_registry.json`)

- `meta-display-spring` (`role=main`): ports `18180` (HTTP), `18181` (management/actuator), `18182` (netty), managed via `run/g2-runtime/manage.py` (`current.json` / `main.json`), `restartPolicy=RESTART_ALLOWED`, `requiresExplicitMainIntent=true`. Production `18180` requires explicit main promotion/intent and is protected against casual dev-watch restarts.
- `spring-dev` (`role=dev`): ports `18190` (HTTP), `18191` (management/actuator), `18192` (netty), managed via `run/g2-runtime/manage.py ensure-dev` (`dev.json`), `restartPolicy=RESTART_ALLOWED`. Default target for `scripts/dev_reload_watch.ps1` dev iterations.
- `isolated-candidate`: ports `19950/19951/19952`, ephemeral pre-promotion proof runtime (`run/g2-runtime/manage.py` candidate), `restartPolicy=NEVER_KILL_FOREIGN`.
- `caddy-https`: ports `443/80`, external reverse proxy to `127.0.0.1:18180`, `restartPolicy=NEVER_RESTART`.
- `memhub` (`18790`), `ollama-llm` (`11434`): `restartPolicy=NEVER_KILL_FOREIGN`. `g2-preview-18790` conflicts with `memhub` (`BLOCKED_PORT_CONFLICT`, do not hijack or spawn on ad-hoc port).
- `g2-display-static`: served over `18180` (`main/resources/static/assets/g2-display/**`), `restartPolicy=STATIC_ONLY`.

## 2. Change Tiering & Ownership (`ChangeClassifier.ps1`, `dev_reload_watch.ps1`)

- `NONE`: Ignored paths (`\.git\`, `\build\`, `\var\`, `\out\`, `\node_modules\`, `\.gradle\`, `\project-cache\`, backups/docs-only changes per classifier) require zero rebuild and zero restart.
- `STATIC`: Static UI assets under `main/resources/static/**` (and non-Java frontend bundles tracked by static lanes) perform read-only freshness verification (`VERIFY_ONLY`) without restarting Java or external services.
- `SPRING`: Java sources (`main/java/**`), application config (`main/resources/application*.yml|yaml|properties`), or build scripts route through split-output build verification (`-Pawx.splitBuildOutputs=true`) and port-owned restart rules (`spring-dev` 18190 by default; `meta-display-spring` 18180 only with explicit main intent / managed runtime promotion).
- `UNKNOWN`: Treated conservatively on static verification (`Get-PostReloadFreshness`) without triggering unrequested server restarts.

## 3. Post-Reload Verification & Freshness (`PostReloadVerify.ps1`)

- `Invoke-PostReloadVerify` returns `{ok, verifyExit, smoke, freshness, skipped, reason, evidence}` with zero external side effects on `-DryRun`.
- For `STATIC`/`UNKNOWN` tiers, `Get-PostReloadFreshness` hashes changed `main/resources/static/...` files (`sha12`) against resolved served lanes:
  1. Expanded build lanes `build/<lane>/resources/main/static` when present (`desktop-meta-display`, `desktop-meta-display-wear`, `desktop-rag-launcher`), AND
  2. Active packaged boot JAR entries (`BOOT-INF/classes/static/...`) from `run/g2-runtime/current.json` (`meta-display-spring` / unscoped) and `run/g2-runtime/dev.json` (`spring-dev` / unscoped) when present.
- `SPRING` tier for `spring-dev` verifies `18190/chat` and `18191/actuator/health` without touching `18180`; `meta-display-spring` runs `Verify-RAG.bat` (`AWX_RAG_JSON=1`) + smoke `get`/`display` (no automated external paid chat-send) and writes redacted schemas via `Write-ReloadResult`.

## 4. Cross-Device Isolation Guard

- `dev` (`18190`) and `candidate` (`19950`) launches use per-run working directories and isolated `jdbc:h2:mem:*` DBs with `--awx.g2.owner.persist=false`, while `main` (`18180`) retains `var/meta-display-db/lmsdb`. Static/dev watch cycles targeting `dev` must never restart or mutate `main` (`18180`) or `caddy.exe`.
