# Rule Breaker — architecture

Canonical source: `C:\AbandonWare\demo-1\demo-1\src\rule-breaker` (Devin-editable). Runtime deploy copy: `C:\AbandonWare\rule-breaker` via `ops/sync-deploy.ps1`. Service binds loopback only (`src/main.ts:9`).

## Three-way flow (self-fix loop)

`src/loop/self-fix-loop.service.ts:28-100` runs, per iteration `n` (`:46-83`):

```
(+) POSITIVE explore      branches.service.ts:32  -> candidates[] (+ optional web hits)
(=) NEUTRAL implement     branches.service.ts:44  -> chosen/plan/files (reads + candidates, - risks, ledger)
    verify (execute)      self-fix-loop.service.ts:56-69  -> sandbox copy + testCommand => Evidence[]
(-) NEGATIVE critique     branches.service.ts:55  -> risks[] (+ blocking) against solution + evidence
    ARBITER judge         arbiter.service.ts:19   -> accept | revise | reject | escalate
(=) failure analysis      branches.service.ts:79  -> <=6-line root cause, fed into next ledger
```

- Iterations capped at `min(task.maxIterations || loop.maxIterations, 8)` (`self-fix-loop.service.ts:30`); `loop.maxIterations=4` (`rb.config.json:6`).
- `accept`/`reject`/`escalate` break the loop (`:79-81`); `revise` triggers failure analysis then the next iteration.
- On `accepted`, an independent final verify by SOL runs unless local-only (`:86-90`); critical evidenced risks flip the run to `escalated`.
- A still-`running` run after the loop is marked `escalated` (`:91`); unhandled exceptions -> `error` (`:93`).
- Every branch call and verdict is persisted to `var/runs/<runId>.json` (`:24-26`) and emitted to `var/metrics/events.jsonl` (`metrics.service.ts:10-12`).

## Branch table (values from `rb.config.json`)

| Branch | Role (`rb.config.json`) | Provider / model | Temp | topP | numCtx | Exploration | Persona |
|---|---|---|---|---|---|---|---|
| positive | bold explorer + local secret gatekeeper (`:13`) | ollama `qwen3.5:9b` @ `127.0.0.1:11437` RTX 3060 (`:15-17`) | 1.05, cools −0.1/iter to floor 0.6 (`branches.service.ts:35`) | 0.95 | 16384 | `explorationStrength: high`, `webSearch: true` (`:21-22`) | `personas/positive.md` |
| negative | counterexample / failure / security / structural-risk verifier, evidence required (`:27`) | codex-oauth `gpt-6.2-sol`, effort `ultra` (`:28-30`) | 0.2 | — | — | fallbacks: openai-api gpt-6.2-sol, gemini-api gemini-3-pro (`:33-35`); `neverUse: ["groq"]` (`:37`) | `personas/negative.md` |
| neutral | integration judge / coder / test-based arbiter / self-fix reviewer, Hermes main model (`:40`) | ollama `qwen3-coder:30b` @ `127.0.0.1:11438` RTX 3090 (`:42-44`), fallback `gemma4:26b` (`:45`, used at `branches.service.ts:51`) | 0.25 | 0.9 | 32768 | — | `personas/neutral.md` |

Loop knobs (`rb.config.json:5-10`): `maxIterations 4`, `acceptScore 0.75`, `finalVerifyWithSol true`, `positiveCandidates 3`.

## Arbiter: evidence weights, not votes

`src/arbiter/arbiter.service.ts:19-56`. Ordering: **executed test > reproducible risk with evidence > sourced claim > speculation** (`:11-15`).

- A risk counts only with `evidence` or `repro`; unevidenced risks land in `discountedRisks` — they cannot veto (`:27-31`). This counters over-conservative negative vetoes.
- Score (`:32-51`, clamped 0..1): with a real test — `+0.50` tests pass, `+0.15` plan, `+0.10` chosen; dry mode — `+0.40` plan parsed, `+0.15` candidate adopted, `+0.10` files; plus `+0.10 *` addressed-ratio of evidenced high/critical risks and `+0.15` when none stay unaddressed.
- `accept` needs `score >= acceptScore` **and** zero confirmed risks **and** tests ok when a test exists (`:53`). `iteration >= maxIterations` -> `escalate`; otherwise `revise`.
- `policyBlocked` short-circuits to `reject` (`:21-22`). Parse errors enter `failureCauses` (`:20`).

## Security boundary: hard rules vs flexible rules

Hard rules (deterministic, no branch can override):

- Secret gate `src/policy/secret-gate.service.ts`: regex + env-value redaction (`:25-33`); secret hit or sensitive topic -> `sensitive` + `localOnly` (`:47-48`) — the negative branch then runs on the local 3090 instead of remote SOL (`branches.service.ts:68-75`) and gets redacted text only.
- `hardDeny` / `needsUserOk` lists (`rb.config.json:54-55`) evaluated on goal+context+testCommand (`secret-gate.service.ts:43-46`): deny -> `allowed=false`, ask -> `needsUserOk` -> run `blocked` (`self-fix-loop.service.ts:37-38`).
- Sensitive tasks additionally ask the local gatekeeper opinion (`self-fix-loop.service.ts:39-43`) — advisory only; hard rules still win (`branches.service.ts:88` comment).
- Live mode writes only inside `var/sandboxes/<runId>/iter-<n>` copies (`sandbox-runner.service.ts:15-25`), never the original workdir; path-traversal and symlink writes are refused (`:32-33`); `.env*` files are never copied (`:60`) and `node_modules` is junctioned, not copied (`:20-23`).
- `testCommand` is re-checked against `hardDeny` before it runs (`self-fix-loop.service.ts:59`, `secret-gate.service.ts:52-56`).
- No 401/403/429 retries anywhere: codex (`codex-oauth.provider.ts:47`), API fallbacks (`openai-compat.provider.ts:19`), and fallback chains stop on `auth_or_rate` errors (`branches.service.ts:64`).
- Codex starts go through `pc_codex_gate.ps1` slot check (`codex-oauth.provider.ts:19-26`); the CLI owns the credential — Rule Breaker never reads `auth.json` (`:10-12`).
- Loopback bind only (`main.ts:9`); `/config` exposes `publicView()` with env var *names* and `keyPresent` booleans, never values (`rb-config.service.ts:41-50`).

Flexible rules (model judgement, can be "broken" safely): candidate generation, plan choice, risk severity without evidence, addressed-risk claims — all re-judged by evidence each iteration.

## Entry points

- HTTP `POST /runs` (`runs.controller.ts:8-13`), `GET /runs`, `GET /runs/:id`; `POST /connectors/<name>/runs` for devin|codex|antigravity|dot (`connectors.controller.ts:8-14`, registered list at `connectors.ts:7-12`).
- CLI `node dist/cli/rb.js`: `health|run|get|metrics|smoke|mcp` (`cli/rb.ts:32-53`); `RB_URL` env override (`:5`).
- MCP stdio JSON-RPC server (`cli/mcp-stdio.ts:110-137`) exposing tools `rb_run`, `rb_get`, `rb_metrics` (`:19-48`), protocol `2024-11-05`.
- Queue: FIFO, `RB_CONCURRENCY` (default 1) so GPUs never see parallel loads (`tasks.service.ts:8-12`).

## Where things live

`var/runs/<runId>.json` (full RunRecord), `var/metrics/events.jsonl`, `var/sandboxes/<runId>/iter-<n>` (live copies), `var/logs/ollama-<role>.log`. GPU peaks sampled via `nvidia-smi` every 2 s (`gpu-sampler.service.ts:17-22`) into `run.gpuPeakMiB`.
