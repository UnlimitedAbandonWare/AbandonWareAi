# Rule Breaker — file ownership

One owner per path. Edit only your rows; request changes to foreign paths via your ledger `FOR_CORE.md`. Rows are append-only — do not rewrite other sessions' rows.

| Owner | Paths | Evidence / scope |
|---|---|---|
| rb-core (Grok Bot) | `src/contracts/types.ts`, `src/app.module.ts`, `rb.config.json`, `package.json` (base deps/scripts) | AGENTS.md ownership note; `types.ts:1` header "Owned by core (rb-core)" |
| rb-08..rb-11 (connector owners) | `src/connectors/*.connector.ts`, `integrations/<agent>/*` instruction files | `src/connectors/connector.types.ts:10` — `delegate?` implemented by connector owners rb-08..rb-11 |
| rb-13 (test-bench) | `package.json` `scripts.bench`, `ops/bench-suite.ps1`, bench tests in `test/core.test.js` | `test/core.test.js:49` marker `rb-13 test-bench` |
| rb-15 (Devin, docs-skills) | `AGENTS.md`, `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md`, `docs/OWNERSHIP.md` | dispatch brief DEVIN rb-15, 2026-11-10 |

Unlisted paths are claimed in each session's own dispatch brief; if your change needs a foreign row, write a `FOR_CORE.md` request instead of editing.

## Module index (who does what)

| Path | Role |
|---|---|
| `src/contracts/types.ts` | Shared DTOs (rb-core only; import, never redefine) |
| `src/loop/self-fix-loop.service.ts` | Iteration driver: explore -> implement -> verify -> critique -> arbitrate -> failure analysis |
| `src/branches/branches.service.ts` | Builds prompts, calls providers, wraps BranchOutput; ledger compaction |
| `src/arbiter/arbiter.service.ts` | Evidence-weighted verdict (no LLM) |
| `src/policy/secret-gate.service.ts` | Redaction, sensitive-topic detect, hardDeny/needsUserOk |
| `src/tasks/*` | FIFO queue (RB_CONCURRENCY, default 1) + `/runs` REST |
| `src/connectors/*` | Per-agent inbound normalize/describe; `connectors.ts` = registered CONNECTORS list |
| `src/llm/*` | Providers: ollama, codex-oauth (`codex exec` SOL), openai-compat fallbacks, extractJson |
| `src/tools/*` | Sandbox copy, patch and test runner. Optional SearXNG JSON search through an approved engine list. |
| `src/metrics/*` | events.jsonl store, summary endpoint, nvidia-smi sampler |
| `src/health/*` | `/health` + `/config` (publicView) |
| `src/cli/*` | `rb` CLI + MCP stdio JSON-RPC server |
| `ops/*` | GPU ollama launcher, deploy sync, model bench |
| `personas/*` | Per-branch system prompts |
| `test/*` | node:test suites against `dist/` (`npm test` builds first) |
