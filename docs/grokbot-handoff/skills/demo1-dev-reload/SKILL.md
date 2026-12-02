> MERGED 2026-11-02 -> canonical: .agents/skills/demo1-dev-reload/SKILL.md (archive copy - do not edit or re-merge).
---
name: demo1-dev-reload
description: >-
  Use when editing AbandonWare demo-1 Java/Spring/Meta Display sources so
  changes reach the live Start-RAG process—compile then ForceRestart/DevWatch;
  never reuse a stale bootRun classpath.
---
# demo1-dev-reload

## Why
Spring keeps the old classpath in a running JVM. After `.java`/config edits under `C:\AbandonWare\demo-1\demo-1\src`, recompile then recycle Spring. Do not restart only the old PID or serve previous `build/` outputs.

## Project SSOT
- `AGENTS.md` section `DEMO1-SPRING-VIBE-RELOAD`
- Project skill `.agents/skills/demo1-dev-reload/`
- Launcher: `Start-RAG.bat` → `-MetaDisplay -ForceRestart -DevWatch`
- Watcher: `scripts/dev_reload_watch.ps1`; logs `var/dev-reload/dev-reload.log`

## Do
1. Prefer one armed DevWatch session; wait for `[DEV-RELOAD] socket ready` after Java/config edits.
2. Or run `Start-RAG.bat` / `start_rag_stack.ps1 -MetaDisplay -ForceRestart`.
3. Static js/css/html: no Spring restart required; client reconnect may suffice.
4. Alive-only: `-MetaDisplay -CheckOnly` (does not prove new bytecode).

## Don't
- Don't add spring-boot-devtools unless the user asks (duplicates DevWatch).
- Don't claim UI proof from a process that never recompiled after the edit.
- Don't start a second watcher or second Spring on 18180–18182.

## Status wording (added 2026-10-18)
Java fixes are "source only" until 18180 is restarted; say so in every report; any agent may restart 18180 at any time without asking or announcing (user 2026-10-22). Proof of live = [demo1-runtime-health-recover](sand-workflow:demo1-runtime-health-recover) §3.

## Runtime rule (user, 2026-10-21)
- Agents (Codex, dot, Devin) launch and restart the demo-1 servers themselves. That includes Start-RAG.bat, start_rag_stack.ps1, reload_and_smoke.ps1 and the 18180 restart.
- No brief may forbid running these.
- Order: compile green, then Start-RAG.bat, then Verify-RAG.bat (exit 0, freshness=current), then a smoke check.
- An isolated server (start_second_instance.ps1 or Agent-Port.bat) is an optional extra, not a replacement.
- If elevation blocks stopping the admin 18180 process, report BLOCKED_ELEVATION with the exact error. Never skip it silently.

