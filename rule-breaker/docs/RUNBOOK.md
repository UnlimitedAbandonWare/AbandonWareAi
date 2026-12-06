# Rule Breaker — runbook

Service: `http://127.0.0.1:18290` (loopback). Source of truth for models/ports: `rb.config.json` + `docs/MODEL_SELECTION.md`.

## 1. Start GPU-pinned Ollama instances (once per boot)

```powershell
powershell -NoProfile -File ops\start-ollama-gpu.ps1 -Role positive   # -> 127.0.0.1:11437, RTX 3060
powershell -NoProfile -File ops\start-ollama-gpu.ps1 -Role neutral    # -> 127.0.0.1:11438, RTX 3090
```

What it pins (`ops/start-ollama-gpu.ps1:4-21`):

- `CUDA_VISIBLE_DEVICES=<GPU UUID>` per role (`:8-11`). The 3090 uses `GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586`. Rule Breaker requests `qwen3.6-27b-coding:q4_k_m` (fallback `hermes4:14b-q5`) on `:11438` with `numCtx: 16384` (bounded at 32,768) and an 18,000 MiB VRAM budget.
- `OLLAMA_VULKAN=0` + `GGML_VK_VISIBLE_DEVICES=-1` (`:66-67`): prevents Vulkan device enumeration from bypassing `CUDA_VISIBLE_DEVICES`.
- `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1` — one model, one request at a time per GPU.
- `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_CONTEXT_LENGTH` (`16384` on `:11437`, `8192..32768` on `:11438`), `OLLAMA_GPU_OVERHEAD` (`2923429888` -> 9,500 MiB cap on `:11437`; `6895435776` -> 18,000 MiB cap on `:11438`), `OLLAMA_KEEP_ALIVE=10m`, plus pre-launch Windows commit (`>= 6144 MiB`) and physical RAM (`>= 3072 MiB`) checks.
- Idempotent: exits 0 if the port already listens (`:8-9`). Logs: `var/logs/ollama-<role>.log(.out)` (`:22-23`).
- Does **not** touch the default Ollama on `:11434` or demo-1 `:18180`.

### Optional RTX 3090 coding profile

In an integrated Rule Breaker 2.0 build with `profiles/rtx3090-coding.profile.json` and its loader, set `$env:RB_PROFILE = 'rtx3090-coding'` before starting Rule Breaker. The profile stages context validation at 8,192, 16,384, and at most 32,768 tokens. GPU VRAM and host commit admission run before inference. The per-GPU mutex serializes model requests and unloads the previous model with `keep_alive=0` when switching. See [model selection](MODEL_SELECTION.md#optional-rtx-3090-coding-profile).

## 2. Build and start the service

```powershell
cd C:\AbandonWare\rule-breaker          # runtime copy (or the demo-1 src\rule-breaker checkout for dev)
npm run build                           # tsc -p tsconfig.build.json
npm start                               # node dist/main.js -> listening on 127.0.0.1:18290
```

Dev loop: `npm run start:dev` (build + start). Port override: `RB_PORT`. Config override: `RB_CONFIG`; root override: `RB_ROOT` (`rb-config.service.ts:23-30`).

## 3. Smoke / health

```powershell
npm run smoke                     # dry 1-iteration run, negative forced local (cli/rb.ts:44-46)
node dist\cli\rb.js health        # queue stats + ollama /api/ps for both branches (health.controller.ts:8-12)
node dist\cli\rb.js metrics       # rates, failure causes, tokens, GPU peaks (metrics.controller.ts:7)
curl http://127.0.0.1:18290/gpu   # live nvidia-smi sample
```

Smoke uses local negative review. Check the run's `status` and verdict evidence. In a 2.0 build that supplies `solVerified`, only `solVerified: true` confirms independent SOL review. Use `failureCategory`, when present, alongside the run evidence to diagnose failures.

For the Windows Node.js test suite, use `npm run test:all`. It builds and passes explicit test file paths to the Node test runner.

For the GPU benchmark, `npm run bench` uses `hermes4:14b-q5` and 8,192 context tokens. Pass `-NeutralModel` or `-Ctx` through `npm run bench --` to override them. The suite flags peaks above 10,500 MiB on the RTX 3060 and 18,000 MiB on the RTX 3090, and unloads each target model with `keep_alive=0`.

## 4. Failure playbook

| Symptom | Cause | Action |
|---|---|---|
| `unable to allocate CUDA_Host buffer` on neutral load | Host commit headroom was insufficient for pinned memory; observed during historical model testing | Check GPU memory, host commit, and other model residents before another load. In an integrated 2.0 build, check the pre-execution admission result |
| neutral branch down / 3090 over budget | Default Ollama `:11434` still sees both GPUs and can grab the 3090 (see [Ollama instances](MODEL_SELECTION.md#ollama-instances)) | `rb health` -> `ollama.neutral.ps` empty. Restart the :11438 instance; the :11434 fix needs an Ollama app restart with `CUDA_VISIBLE_DEVICES` (user decision — do not restart it yourself) |
| `codex_gate_refused` in negative branch | `pc_codex_gate.ps1` slot cap reached (`codex-oauth.provider.ts:19-26`) | Wait for a slot; never kill other codex processes. Run degrades to local 3090 negative with `remote_failed:` error tag (`branches.service.ts:68-75`) |
| `codex_auth_or_rate_limit_no_retry`, `http_401/403/429_no_retry` | Auth or rate limit on SOL / API fallback | No retry anywhere — fix the credential/quota, then resubmit. Check `keyPresent` flags at `GET /config` |
| run `blocked` with `needs_user_ok:` or `hard_deny:` | Policy gate matched `rb.config.json` policy lists (`self-fix-loop.service.ts:37-38`) | Expected behavior — rewrite the goal/command outside the deny list or ask the user |
| run `blocked` with `local_gatekeeper_denied:` | Sensitive task refused by local gatekeeper opinion (`:39-43`) | Split the task so secrets never leave the PC, or run manually |
| `positive_no_candidates` / `neutral_no_plan` in failureCauses | Model returned unparseable JSON (`extractJson` failed) | Check `var/runs/<runId>.json` `parseError` fields; retry; if persistent check model + `numCtx` budget |
| `test_failed(exit=n)` loops to `escalated` | The task's `testCommand` genuinely fails in the sandbox | Read `iterations[*].verdict.evidence` in the run JSON — each carries the last 1500 chars of test output (`sandbox-runner.service.ts:51,56`) |

## 5. Submit a run

```powershell
node dist\cli\rb.js run --goal "fix X" --workdir C:\path\repo --test "npm test" --live --source devin --max 3
# HTTP: POST /runs {"goal":"...","workdir":"...","testCommand":"...","mode":"live","maxIterations":3}
# Hermes CLI and connector HTTP
node dist\cli\rb.js run --source hermes --goal "review X"
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:18290/connectors/hermes/runs?wait=true' -ContentType 'application/json' -Body '{"goal":"review X","maxIterations":3}'
```

- `mode:"dry"` (default) = plan only, no sandbox. `live` copies the workdir to `var/sandboxes/<runId>/iter-<n>` and applies model files there — the original tree is never touched.
- `--local-negative` forces the negative branch onto the local GPU (sensitive work).
- The Hermes HTTP connector clamps `maxIterations` to 1–6. Omit the field to use the config default. For nested HTTP calls, use `nested: true` or `x-rb-nested: 1`. A service or CLI process with `RB_NESTED=1` forces local negative review on the nested lane.
- MCP clients launch `node dist/cli/rb.js mcp` with `RB_URL` set to the loopback service. Call `rb_health` for `GET /health`, `rb_run` to submit, `rb_get` for a run record, and `rb_metrics` for summaries. The Hermes client configuration example is in [its skill](../integrations/hermes/SKILL.md).

## 6. Deploy canonical source -> runtime

```powershell
powershell -NoProfile -File ops\sync-deploy.ps1 -DryRun
```

Use `-DryRun` to preview the root copy and source mirror. The explicit `-VerifyDeploy` path writes to the runtime installation, runs `npm install`, builds a staged `dist`, and checks for `main.js` before promotion. Run the regression suite against the intended artifact separately. The script preserves the installed configuration and runtime state. Use a separately retained, hash-verified backup for rollback after a successful promotion.

Confirm approval, the runtime process owner, and an empty queue before activation. Verify the running artifact and the analysis route alongside `/health`. A query for an unknown valid-format analysis ID should return the controller's 404, and a bounded approved submission should return HTTP 202 and a readable receipt for the same run ID. The Telegram bridge requires its own live approval and managed HOLD review.

## 7. Data locations

`var/runs/*.json` run records · `var/metrics/events.jsonl` metric events · `var/sandboxes/` live-run copies · `var/logs/` ollama logs · `docs/bench-results.jsonl` model bench raw data (`ops/bench-model.ps1`).
