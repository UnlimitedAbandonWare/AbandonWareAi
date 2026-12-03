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
- After provisional acceptance, the current loop calls the negative branch again when `finalVerifyWithSol` is enabled and the task is eligible for remote review. Failed or unparseable output and evidenced critical risks escalate the run.
- Rule Breaker 2.0 reserves `solVerified: true` for a successful, usable independent review by the configured SOL verifier (`gpt-6.2-sol`). A skipped, failed, or fallback review gives no SOL proof. An accepted verdict and SOL verification are separate facts. The current loop stores `finalVerify` using its normal provider chain. The CLI includes `solVerified` and `failureCategory` in brief output when the server supplies them.
- A still-`running` run after the loop is marked `escalated` (`:91`); unhandled exceptions -> `error` (`:93`).
- Every branch call and verdict is persisted to `var/runs/<runId>.json` (`:24-26`) and emitted to `var/metrics/events.jsonl` (`metrics.service.ts:10-12`).

## Branch table (values from `rb.config.json`)

| Branch | Role (`rb.config.json`) | Provider / model | Temp | topP | numCtx | Exploration | Persona |
|---|---|---|---|---|---|---|---|
| positive | bold explorer + local secret gatekeeper (`:13`) | ollama `qwen3.5:9b` @ `127.0.0.1:11437` RTX 3060 (`:15-17`) | 1.05, cools −0.1/iter to floor 0.6 (`branches.service.ts:35`) | 0.95 | 16384 | `explorationStrength: high`, `webSearch: true` (`:21-22`) | `personas/positive.md` |
| negative | counterexample / failure / security / structural-risk verifier, evidence required (`:27`) | codex-oauth `gpt-6.2-sol`, effort `ultra` (`:28-30`) | 0.2 | — | — | fallbacks: openai-api gpt-6.2-sol, gemini-api gemini-3-pro (`:33-35`); `neverUse: ["groq"]` (`:37`) | `personas/negative.md` |
| neutral | integration judge, coder, test-based arbiter, self-fix reviewer (RTX 3090 coding model) | ollama `qwen3.6-27b-coding:q4_k_m` (fallback `hermes4:14b-q5`) @ `127.0.0.1:11438` on RTX 3090 | 0.25 | 0.9 | 16384 | 18,000 MiB VRAM budget | `personas/neutral.md` |

The neutral launcher pins `GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586` with `OLLAMA_GPU_OVERHEAD=6895435776` (18,000 MiB cap). The configured request context defaults to 16,384 tokens and is bounded at 32,768 tokens. `hermes4:14b-q5-64k` is absent from `E:\models`. The PC-down history excludes `qwen3-coder:30b`. Groq is permanently retired under `neverUse: ["groq"]`.

Loop knobs (`rb.config.json:5-10`): `maxIterations 4`, `acceptScore 0.75`, `finalVerifyWithSol true`, `positiveCandidates 3`.

## Optional coding profile and GPU admission

`rb.config.json` defaults neutral coding to `qwen3.6-27b-coding:q4_k_m` (`numCtx: 16384`, `fallbackModel: "hermes4:14b-q5"`) after `qwen3.6-27b-coding:q4_k_m` achieved 100% pass rate and 100% JSON compliance on the multi-language sandbox suite within 16,525 MiB VRAM. Setting `RB_PROFILE=rtx3090-coding` loads `profiles/rtx3090-coding.profile.json` (`qwen3.8-27b-coding:ud-q4_k_m`, staged contexts `8192 -> 16384 -> 32768`), using text-only GGUF weights without `mmproj` and `q8_0` KV cache.

Before execution on `:11437` or `:11438`, `GpuSamplerService.precheckAdmission` checks GPU VRAM headroom, physical RAM, Windows host commit headroom, and competing `:11434` GPU models. `OllamaProvider` enforces a per-GPU/endpoint FIFO mutex (releasing between iterations so a parent run waiting in `sandbox.run()` never deadlocks a `nested` run) and unloads any previous resident model with `keep_alive=0` before loading the next model.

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

- HTTP supports `POST /runs`, `GET /runs`, `GET /runs/:id`, and `POST /connectors/<name>/runs` for devin, codex, antigravity, dot, and hermes. Hermes submissions default `source` and `requester` to `hermes`. The connector bounds an explicit `maxIterations` to 1–6 and leaves an omitted value to the loop config. Body `nested: true`, header `x-rb-nested: 1`, and service env `RB_NESTED=1` all route through the dedicated nested lane with local negative review.
- `node dist/cli/rb.js` supports `health|run|get|metrics|smoke|mcp`, the `RB_URL` environment override, and `run --source hermes`.
- MCP uses JSON-RPC stdio protocol `2024-11-05`. Its HTTP backend exposes `rb_run`, `rb_get`, `rb_metrics`, and `rb_health`. `rb_health` calls `GET /health`. A custom backend without health support keeps the original tool list and returns `{"ok":true}` to a direct `rb_health` call.
- The process-local FIFO defaults to `RB_CONCURRENCY=1`. A one-slot nested lane handles nested runs, and each Ollama instance limits request parallelism separately.

## Where things live

`var/runs/<runId>.json` (full RunRecord), `var/metrics/events.jsonl`, `var/sandboxes/<runId>/iter-<n>` (live copies), `var/logs/ollama-<role>.log`. GPU peaks sampled via `nvidia-smi` every 2 s (`gpu-sampler.service.ts:17-22`) into `run.gpuPeakMiB`.
