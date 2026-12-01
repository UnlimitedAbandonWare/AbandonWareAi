---
trigger: always_on
---

<!-- BEGIN GROKBOT-SESSION-MEMORY-FOR-AGY -->
# GrokBot Session Memory Bridge for Antigravity CLI
<!-- Synced: 2026-11-27 16:21 UTC | Sessions: 114 | Topics: 11 -->
> Recall-only snapshot (never current truth); re-verify live files & `data/agent-handoff/LIVE_STATE.md` before acting.

## GrokBot Standing Context & Shared Memory
- GrokBot and Antigravity CLI share the Project Root: `C:\AbandonWare\demo-1\demo-1\src`.
- GrokBot sessions are indexed and accessible via `scripts/grok_to_agy_memory_bridge.py`.
- Full memory catalog: `docs/GROKBOT_MEMORY_INDEX.md` and `data/agent-handoff/grokbot/sessions_index.json`.

## Key Topic Knowledge (Inherited from GrokBot)
- **ATT GraphRAG / CTX**: Codex owns ATT-0 through ATT-6 product code; assist tools produce handoffs only.
- **AutoGrade B Assist**: B00 registered; Codex owns B02 search failure repair.
- **Jev Gateway ZDR**: Default OFF; Hobby 403 plan gate handled via offline mock fixtures.
- **ma312in / Adaptive Wait**: ChatWorkflow & timeout layers split; Codex owns product Java; Grok/agy assists via diagnostic probes.
- **Clean MAX-PUSH Dynamic Rail** (2026-10-11 종료): Tools-only dynamic push rail; product Java stays with Codex.
- **Agent Port Lease**: Dynamic port acquire/release (`demo1-agent-port-lease`).
- **RTX 3090**: Hardware resolved 2026-09-24. Local GPU lane available for heavy local runs; model priority stays AUTH > API > local fallback (`LIVE_STATE.md`).

## GrokBot Recent High-Impact Sessions
- `[2026-11-27]` **Improve chat edit tools via Devin Codex** (`01a212c0-4790-7623-bbfc-784a6f4ae3be`): 18 of 20 chat tools passed; CT16·CT18 closed offline
- `[2026-11-17]` **Receipt freshness and doc-code drift tools** (`01a10725-82f4-78c3-b5ce-d5827a62b419`): Claim tools closed; 15 tests OK, two DRIFT hits
- `[2026-11-16]` **Cycle03 blocked runlock next-priority JSON** (`01a1e599-cbab-71c1-a6d9-891693da4678`): Cycle03 blocked runlock next-priority JSON
- `[2026-11-16]` **Cycle22 dispatcher heartbeat NO_NEW_ACTION JSON** (`01a1e4d8-e068-73e0-8ea0-7531bf7b064d`): Cycle22 dispatcher heartbeat NO_NEW_ACTION JSON
- `[2026-11-16]` **Cycle18 scheduler next-priority bottleneck assessment** (`01a1e419-831e-7b71-a8ee-a90d027c6dec`): Cycle18 scheduler next-priority bottleneck assessment
- `[2026-11-16]` **Cycle15 evidence coordination, NO_NEW_ACTION Korean JSON** (`01a1e358-7a7d-7830-86f2-de79ceb27060`): Cycle15 evidence coordination, NO_NEW_ACTION Korean JSON

- Prompt history excerpts (25 indexed) live on-demand in `docs/GROKBOT_MEMORY_INDEX.md` (`grok_to_agy_memory_bridge.py prompts`).

## Quick Retrieval Commands for agy
- Search Grok sessions/topics/asks: `python -B scripts/grok_to_agy_memory_bridge.py search <query>`
- Show session details: `python -B scripts/grok_to_agy_memory_bridge.py show <id>`
- List recent user asks: `python -B scripts/grok_to_agy_memory_bridge.py prompts [--limit N]`
- Sync fresh Grok turns: `python -B scripts/grok_to_agy_memory_bridge.py sync`
<!-- END GROKBOT-SESSION-MEMORY-FOR-AGY -->
