# Antigravity Desktop Long-Session Context Optimization & Anti-Pollution Campaign (2026-12-06)

- **Commander Session**: Antigravity `70028db7-12cb-4187-83ec-fb9d2e4465c1` (`agy-ctx-opt-20261206`)
- **Base Commit**: `d325a1e2d00e7c45226ed7c455a543ad4feda6a7`
- **Fleet Manifest**: `data/agent-handoff/devin-fleet/agy-94811bb3261771a605cdbc11.fleet-progress.json` (`executionOwner="agy"`, `handoff_only=false`)
- **Prior Verified Assets (REUSE, DO NOT RECOMPUTE)**:
  - `docs/ops/agy5-parallel-20261206/REPORT.md` + `workers/d04,d09,d10,d11,d17`
  - `var/agy5-parallel-poc/baseline/baseline_7d.json` (`sha256: FEA11012E6A9E4BC8042CEC6F58FBBC464644A3214002013DCF7D865326A9A9D`)

## Verified Preflight Empirical Facts (Measured Live on 2026-12-06)

1. **Real Antigravity Long-Session Corpus (`431` demo-1 sessions)**:
   - `64` sessions >= 120 min wall time; `35` sessions >= 180 min (3+ hours); `16` continuous active sessions >= 97-373 active min (mean `175.0 min`, mean `274.5` planner turns).
   - Across `40` registered recent sessions (`61.18 MB` read, `7,669` planner turns): `92.71M` uncached input tokens + `2.096B` cache-read tokens, `127.82` planner turns per user step, `168` repeated identical `read_file` calls, `68` repeated identical `run_command` calls.
   - Only `56 / 234` (`23.08%`) recent transcripts had `.mark` files; `76.92%` (including `a6d0d77b` 14.14 MB / 9.6h, `eadcff57` 11.66 MB / 7.4h) were invisible to `agy_desktop_session_patterns.py`.
2. **Measured Late-Session Quality Degradation**:
   - Across the 16 active multi-hour sessions, repeated `read_file`/`run_command` rate more than doubles from **Early 1/3 (`5.0%`) -> Late 1/3 (`10.8%`, `+116%`)** (e.g., `ecd4d7bf` `0.0%->22.4%`, `bb605b65` `4.4%->16.2%`, `642ed5cd` `1.3%->13.3%`, `b792c442` `11.4%->24.2%`).
   - High hook-pollution sessions (`0eba3ae0`, `21.5%` `SYSTEM_MESSAGE` share, `513` contradictions) suffer **Early->Late tool error rate `1.6% -> 3.6% (+125%)`** (`660301b1`: `0.7% -> 1.8%`, `+157%`).
3. **Six Live Root Causes Observed**:
   - **RC-1 (`agy_fleet_hook.py` Role & Contradiction Pollution)**: `ULTRA_TEXT_HINT` misses natural Korean orchestration directives (`지휘서`, `SOL 6.2 ... 출격시켜`, `직접 연구하고 설계하고 적용`), injecting contradictory `"handoff_only=true"` and `"yield to Codex"` into Antigravity Main Orchestrator sessions (`78.9` contradictions/session mean; up to `1,196` in `7a57c20d`).
   - **RC-2 (`agy_websearch_hook.py` Self-Inflicted Spam)**: Instructs running `devin_search_plugin.py research` via `run_command`, yet `_web_done()` only checks `search_web` tool calls, re-injecting `565B` on every turn (`258` times in `a6d0d77b`).
   - **RC-3 (`awx_auto_trigger_engine.py` Broken CLI & Misrouting)**: Line 497 injects `python -B scripts/subagent_router.py --status` (invalid CLI arg; actual subcommands are `{health,route}`) and misroutes context optimization to `demo1-cross-subsystem-guard`.
   - **RC-4 (`agy_fleet_mcp.py` Stale In-Memory Bytecode in Long Sessions)**: `_refresh_modules()` reloads helper modules while `__main__` tool functions in `agy_fleet_mcp.py` remain frozen at startup bytecode for hours (live `commander:` pulse returned stale `"commander-requires-codex-owner"` despite updated disk source).
   - **RC-5 (Lossy Flat Compaction & Unbounded Multi-Agent Return Payloads)**: Current wave/resume cards lack **Anchor-Delta-Tombstone** separation (immutable `Goal + LatestUserDirectiveChain + NonGoals` vs `VerifiedReceipts(SHA-256)` vs `QuarantinedClaims` vs `SupersededTombstones`), and raw subagent/poll outputs inflate parent context.
   - **RC-6 (Cross-Session & Codex<->AGY Continuity Drift)**: Mid-session user directive overrides and Codex<->AGY handoffs lack unified `instructionEpoch` + stale-fact quarantine barriers.
