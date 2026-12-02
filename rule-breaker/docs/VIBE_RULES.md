# VIBE_RULES — vibe-coding contract for rule-breaker agents

Rules for agents (Devin / Codex / Grok Bot / agy) doing vibe-coding work on or through the
Rule Breaker NestJS service. Supplements `AGENTS.md` and `docs/OWNERSHIP.md`; hard rules
there still win on conflict.

## Toolchain (standard vibe stack, pinned 2026-11-10)

Node >=18.17, TypeScript 5.x, `node:test`. The standard NestJS vibe-coding stack is
installed in `package.json` — use it, do not re-add or upgrade it:

| Area | Packages | Rule |
|---|---|---|
| DTO validation | `class-validator`, `class-transformer` | all inbound DTOs get decorators; the global `ValidationPipe({whitelist:true, transform:true})` in `src/main.ts` strips unknown fields and transforms payloads |
| API docs | `@nestjs/swagger`, `swagger-ui-express` | served at `/docs` on the loopback listener only — never expose publicly |
| Config | `@nestjs/config` | new env-driven settings go through it (env NAMES only; secrets stay env-only) |
| Testing / CLI (dev) | `@nestjs/testing`, `@nestjs/cli` | harness + schematics; runtime code must not import them |

Further dependency/framework additions are still forbidden in vibe tasks — work with
what is installed.

| Command | Purpose |
|---|---|
| `npm run build` | `tsc -p tsconfig.build.json` -> `dist/` |
| `npm run typecheck` | `--noEmit` fast check; use before and after edits |
| `npm run watch` | `tsc -w` for iterative edits |
| `npm test` | build + focused suite `test/core.test.js` |
| `npm run test:all` | build + every `test/*.test.js` |
| `npm start` / `npm run start:dev` | serve `http://127.0.0.1:18290` (loopback only) |
| `npm run smoke` | one dry-run via CLI against a live service |
| `node dist/cli/rb.js <cmd>` | `health`, `run`, `get`, `metrics`, `smoke`, `mcp` |

## Service facts

- Binds `127.0.0.1` only — never expose publicly (`src/main.ts`).
- Config: `rb.config.json`; env overrides `RB_ROOT`, `RB_CONFIG`, `RB_PORT`,
  `RB_POSITIVE_URL`, `RB_NEUTRAL_URL`, `RB_NEUTRAL_MODEL`, `RB_URL` (CLI), `RB_NESTED`.
- Runtime copy `C:\AbandonWare\rule-breaker` is deployed via `ops/sync-deploy.ps1`;
  editing canonical source does not change the running service.

## Edit discipline

1. Own your paths (see `docs/OWNERSHIP.md`; dispatch brief scope wins). Foreign paths go
   through a `FOR_CORE.md` request in your ledger.
2. Minimal diff, RED->GREEN: show a failing check before the fix and a passing check after.
   `npm test` is the default gate; unrun checks are recorded `NOT_RUN`.
3. Secrets: env var NAMES only — never read `.env`/`.secrets`, never print values.
   `policy.secretEnvNames` in `rb.config.json` is the redaction list.
4. `hardDeny` / `needsUserOk` in `rb.config.json` cannot be weakened by a run; a failing
   test never accepts (arbiter rule).
5. Live-mode writes stay inside `var/sandboxes/<runId>/iter-n` — never the original workdir.
6. No 401/403/429 retries, no killing foreign processes, no restarting demo-1 :18180 or
   Antigravity, groq is never a default provider.
7. `bootstrap` hardening: `src/main.ts` runs `enableShutdownHooks()` so SIGTERM/SIGINT
   executes Nest lifecycle cleanup — agents that spawn the service should still send a
   signal and wait, not `taskkill /f`.
