# demo1-dev-reload — runtime-gates-and-decision-table

> SKILL.md 본문에서 이동된 상세(삭제 없음). skillopt-r4 2026-11-01.

## Runtime-reloaded check (grokbot 2026-10-09)

- Before any test after a change, confirm the running server took it: `var/dev-reload/watch.state.json` / `last-restart.out.log` newer than the edit, `/api/chat/models` reflects config, and `python C:\Users\nninn\grokbot-tools\served_asset_check.py <static file>` shows served sha = disk sha.
- A reverted config with no restart since leaves the old state live (2026-10-09 19:09 revert vs 19:03:58 restart). See `$demo1-reachability-first-debug` R5.


## Compile failure + apply window (2026-10-11 stumble rules)

- S2 compile-failed-at-boot: run ONE diagnostic compile, then match each failed file to its lease/journal owner (`python -B scripts/lease_conflict_autoflow.py scan --root . --targets <failed files>`). Foreign file = EXTERNAL_DRIFT — record owner, never restart-loop, never repair another session's hunks. (2026-10-10 `external-compile-blocker-1731.json`: NovaFocusState.java:56,59 foreign View-ctor drift; evidence `data/agent-handoff/devin-codex-stumble-skills-20261011/EVIDENCE.md`.)
- S3 apply window: `var\live-test\active.json` absent AND `logs\debug-events.ndjson` quiet ≥15 min → apply a verified patch + ONE restart without an approval question; otherwise wait and re-check — never ask "적용해도 될까요". Before touching DevWatch confirm it is armed (PID/root/start time in `var/dev-reload/watch.state.json`) and pause/resume that watcher — never kill a foreign one.
  SUPERSEDED(2026-10-11, `docs/agents-rules/DEMO1-ECONOMY-DEVIN-FIRST.md` §4 + `docs/agents-rules/DOT-GROKBOT-PORT.md` R1): `RELOAD_WINDOW` broadcast가 잡힌 창이 있으면 quiet≥15m 조건 없이 그 창이 적용 창이고, 같은 작업 묶음의 재시작 승인 1회(`restart_approval.py check` VALID)는 재질문 없이 진행 후 `consume` — quiet≥15m은 공지 창이 없을 때의 대체 조건이다.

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
