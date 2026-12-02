---
verified_at: 2026-11-04
review_by: 2027-02-02
owner: devin-codexmemroot-261104h16
sources:
  - https://learn.chatgpt.com/docs/customization/memories
  - https://learn.chatgpt.com/docs/config-file/config-reference
  - https://github.com/openai/codex/blob/main/codex-rs/memories/README.md
  - https://github.com/openai/codex/pull/11369
---

# Codex memory write conditions (codex-cli 0.163 / Desktop app-server)

## Official generation conditions (사실 — official sources above)

The memory pipeline is triggered **when a root session starts**, and only if:

- the session is **not ephemeral**
- the memory feature is **enabled** (`[features] memories = true`; `memories.generate_memories`/`use_memories`)
- the session is **not a sub-agent session**
- the **state DB is available**

Phase 1 (rollout extraction) claims rollouts from the **state DB** only when they are:

- from **allowed interactive session sources**
- within the **age window** (v2 plan: 30 days)
- **idle long enough** (v2 plan: >= 12 h)
- not already owned by another in-flight worker (job lease)
- within **startup scan/claim limits**
- `memories.disable_on_external_context` excludes threads that used MCP/web/tool-search
- `memories.min_rate_limit_remaining_percent` gates generation on remaining quota
- candidate requires `memory_mode = 'enabled'` on the thread row

Job outcomes: `succeeded`, `succeeded_no_output`, `failed` (retry backoff).
Phase 2 (global consolidation) takes a 1 h DB lock, syncs `raw_memories.md` +
`rollout_summaries/`, and runs the consolidation agent only when the git-baseline
workspace diff is non-empty; it rewrites `MEMORY.md` / `memory_summary.md`.

## Local verdict (2026-11-04, this machine)

**CONFIRMED — the rollout freeze is the starvation cause.**
`state_5.threads` and `sessions/rollout-*.jsonl` are frozen since 11-01 ~16:09 KST
while new sessions are recorded only in `~/.codex/sqlite/codex.db
local_thread_catalog` (n=1678, `source_updated_at` advancing, 11-04 15:39).
The memory pipeline claims candidates from the state-DB thread/rollout feed, so
zero new candidates have appeared since 11-01: `memories_1.jobs` last
`started_at` = 11-01 11:44 (403 done / 5 old ctx errors), `stage1_outputs` n=5,
`MEMORY.md`/`memory_summary.md` untouched since 10-24 11:02. No memory-pipeline
ERROR lines exist in `logs_2` — it is not failing, it has nothing new to claim.

### Why sessions stopped reaching state_5

Since ~11-01 16:09 all observed sessions arrive via `app_server` `thread/start`
RPC (Desktop/app-server path, `logs_2` target `codex_app_server::*`,
`codex_otel::auth_storage` WARN). Those threads update `local_thread_catalog`
in `sqlite/codex.db` but do not create `threads` rows or rollout jsonl files.
Only 1 of 10 distinct `thread_id`s seen in logs since 11-03 exists in
`state_5.threads`. Mechanism (추정, needs vendor confirmation): in recent builds
the app-server recorder no longer emits the legacy state-DB/rollout-file feed,
or its writer stalled; either way the memory candidate scan sees a dead feed.

## Staged prescription (NOT applied — see ledger APPLY.ps1/REVERT.ps1)

Backup `state_5.*`, `memories_1.*`, `sqlite/codex.db*` -> quarantine the stale
`thread-writer-locks/.coordination.lock` (08-02) -> restart user-scope codex
app-server/Desktop processes so the rollout/state-DB recorder is re-created.
Success signal: `state_5.threads.max(updated_at)` advances past 11-01 16:09 and
a new `memory_stage1` job appears once a thread is >= 12 h idle.
