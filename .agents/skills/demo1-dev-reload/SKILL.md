---
name: demo1-dev-reload
description: "Use when demo-1 Java/Spring/Display sources change; compile+ForceRestart to live · 재시작 반영"
---
# demo1-dev-reload
## Project Root

- Default: `<repo>`. All relative launcher/script paths are from here.
## Why this exists
Spring Boot keeps the old classpath in a running JVM. Codex must not "restart the same process" or serve previous `build/` artifacts and claim the edit is live. Official Boot hot-swapping expects **recompile then restart** (or DevTools restart classloader). This project uses **Start-RAG ForceRestart + DevWatch** instead of adding `spring-boot-devtools`.
## Launcher facts
- `Start-RAG.bat` → `scripts/start_rag_stack.ps1 -MetaDisplay -ForceRestart -DevWatch -OpenBrowser`
- Ports: `18180` / `18181` / `18182`; profile `local,meta-display`
- **ForceRestart**: stop meta-display Spring on those ports, then start fresh (picks up new classes after Gradle compile inside the launcher path)
- **DevWatch**: after READY, arms `scripts/dev_reload_watch.ps1` (single-instance mutex)
- Logs: `[DEV-RELOAD] ...` in `var/dev-reload/dev-reload.log` (also `watcher.out.log` / `last-compile.*` / `last-restart.*`)
- Launcher mutex `Local\AWX-RAG-*`: `var/rag-launcher/mutex-owner.json` records the holder; the mutex is released right after `result.json`/`LATEST.json` are written (before DevWatch/browser), and HTTPS helper children are file-redirected so no inherited pipe can stall the wrapper again (2026-10-12).
- AGENTS.md section: `DEMO1-SPRING-VIBE-RELOAD`
## Required sequence after Java/config edits
1. Confirm DevWatch is armed (`armed MetaDisplay=True port=18180` in the log) **or** run Start-RAG with ForceRestart.
2. Save/patch sources under watched roots (`main/java`, `main/resources`, `app/src/main/java`, `app/src/main/resources`).
3. Wait for tiered reload:
   - static → no Spring restart; refresh/reconnect client if needed
   - java/yml/properties → `source changed → rebuild → Spring restart` then `socket ready → client reconnected`
4. Only then hit Fold/Meta URLs or APIs for proof.
## Do
- Use one Start-RAG + DevWatch session for vibe loops.
- After Java edits, wait for `[DEV-RELOAD] socket ready` (or a completed ForceRestart READY) before verification claims.
- Prefer root `main/java` owners per AGENTS Runtime Boundary unless Gradle proves another active set.
- Keep Ollama reuse; do not kill unrelated Java (MCP helpers, etc.).
## Don't
- Don't restart only the old PID / reuse stale `bootRun` without compile.
- MAIN_LAUNCHER는 충돌이 아니다: 18180을 쥔 java가 gradlew/bootRun 체인이면 정상 운영 런처 — HOLD·재질문 금지 (`python -B scripts/runtime_launcher_classify.py`).
- 격리 검증 패치는 `scripts/safe_apply_patch.py`(git unified diff 전용)로만 적용 — 전체 파일 덮어쓰기 금지(외국 hunk 유실).
- Don't treat `-CheckOnly` or an already-up port as proof new bytecode is loaded.
- Don't add `spring-boot-devtools` unless the user explicitly asks (duplicates DevWatch; multi-module classloader risk).
- Don't watch `build/` or `var/` (restart loops).
- Don't start a second watcher or second Spring on 18180–18182.
## Manual commands
```powershell
# full recycle + arm watcher
.\Start-RAG.bat

# alive only (no rebuild claim)
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\start_rag_stack.ps1 -MetaDisplay -CheckOnly
```
## Ready gate + restart notice (grokbot3 2026-10-09)
- Before saying "서버 준비/테스트해도 됩니다": `python -B scripts\model_default_probe.py --ready` must print `NOVA_READY=READY`; otherwise relay its `한 줄:`.
- User asked for restart notice → announce BEFORE saving into a watched root, then report `--restarts-since <HH:MM>` ("재시작 감지 HH:MM") and the `--ready` result.
- `launcher-already-running` = run refused, JVM untouched → do not relaunch; run `--ready` and tell the user to close the new window. Exception: `runtime.staleLauncherWrapper`=true means a finished run's zombie wrapper still holds the mutex (e.g. `caddy.exe` inheriting the helper's pipe, 2026-10-12) — since 2026-10-12 a new launch self-collects it via `Clear-StaleRagLauncher`, so close leftover launcher windows and rerun Start-RAG once instead of waiting. Details: `$demo1-reachability-first-debug` R7-R10.
- `live-test-window-active` = user live-test marker (`var/live-test/active.json`) is active → launcher refuses without `-UserRequestedRestart`, DevWatch defers before compile; do not work around it. SSOT: `$demo1-live-test-window`.

## 상세 (references)

아래 섹션은 본 파일에서 이동됨(삭제 없음): `references/runtime-gates-and-decision-table.md`

- ## Runtime-reloaded check (grokbot 2026-10-09)
- ## Compile failure + apply window (2026-10-11 stumble rules)
- ## Runtime decision table (BAT = the "bot pod"; read this before any runtime claim)

## Status wording (added 2026-10-18; merged 2026-11-02)
Java fixes are "source only" until 18180 is restarted; say so in every report; any agent may restart 18180 at any time without asking or announcing (user 2026-10-22). Proof of live = Verify-RAG exit 0 (freshness=current) + served sha = disk sha -> `references/runtime-gates-and-decision-table.md` §Runtime-reloaded check.

## Runtime rule (user, 2026-10-21; merged 2026-11-02)
- Agents (Codex, dot, Devin) launch and restart the demo-1 servers themselves. That includes Start-RAG.bat, start_rag_stack.ps1, reload_and_smoke.ps1 and the 18180 restart.
- No brief may forbid running these.
- Order: compile green, then Start-RAG.bat, then Verify-RAG.bat (exit 0, freshness=current), then a smoke check.
- An isolated server (start_second_instance.ps1 or Agent-Port.bat) is an optional extra, not a replacement.
- If elevation blocks stopping the admin 18180 process, report BLOCKED_ELEVATION with the exact error. Never skip it silently.