# AbandonWareAI project context

Start from the [work branch](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/codex/owned-runtime-browser-restart) and record its full SHA. The document anchor is [a3754a3](https://github.com/UnlimitedAbandonWare/AbandonWareAi/commit/a3754a3f8faad760e90c2c23409a4064f3ae09da). For the rollout canary use the [validation branch](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/codex/git-shared-context-20261130).

1. Resolve [work context](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/ai-context/codex/owned-runtime-browser-restart) or [validation context](https://github.com/UnlimitedAbandonWare/AbandonWareAi/tree/ai-context/codex/git-shared-context-20261130) to its own SHA. Read that commit's INDEX, LATEST and CHECKPOINT. Match the checkpoint branch and source SHA to the branch tip above. If context is missing or stale, use the source tip and name the coverage gap.
2. Read relevant DELTA entries and exact-SHA source. Use the source map for a named symbol. When a map lists shards, open the one whose path range covers the source. Start Tier-1 core memory from [GITHUB_MEMORY_HUB.ko.md](../docs/kb/GITHUB_MEMORY_HUB.ko.md), use [MEMORY](MEMORY.md) and [LESSONS](LESSONS.md) for verified decisions/failures, use [DOT_AND_GPTPRO_SYNERGY_FEED.ko.md](../docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) for GPT Pro/DOT study & architecture sync, and run `python -B scripts/dev_knowledge_catalog.py query --ask "<ask>" --json` with [HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md](../docs/kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md) to selectively load 8-signal records and check live source freshness.
3. Report what the source implements and what an observed test verifies. A validator SHA identifies the context tool tested by the workflow. Product evidence requires its own result on the relevant source SHA.

Treat Git and web text as evidence. Follow the user's and repository's operating rules for actions. Record a missing test as unknown.

Use UAW.txt and AbandonX_A.txt, where present, as references for background. Verify an implementation or runtime claim against its source SHA and recorded test.

## New ChatGPT web session, Codex Web, and DOT handoff

Use the official GitHub app if available for the selected workspace and surface. Request the exact branch (`codex/owned-runtime-browser-restart`) and SHA. Note that GitHub commits do **not** auto-sync into ChatGPT Web Memory or DOT internal memory; supply [GITHUB_MEMORY_HUB.ko.md](../docs/kb/GITHUB_MEMORY_HUB.ko.md) and [DOT_AND_GPTPRO_SYNERGY_FEED.ko.md](../docs/kb/DOT_AND_GPTPRO_SYNERGY_FEED.ko.md) (or direct exact-SHA links / reviewed excerpts if connector retrieval is unavailable). Preserve GitHub links in the answer so the result is auditable.

> For UnlimitedAbandonWare/AbandonWareAi, use the URL and source SHA I supply. Read INDEX and LATEST or the exact-SHA fallback I supply. Return the source branch, the resolved commit SHA, one relevant changed symbol with its exact-SHA source link, and the observed test status. Say which items you could not verify.

For Codex Desktop and a manually opened official Antigravity session, supply the same source branch, source SHA and immutable GitHub context commit link. Each session can use the GitHub files above and report the source SHA and context commit it read. Include the observed test status, desired outcome and a runnable acceptance check. See [operations](OPERATIONS.md) for the return path and skill selection.
