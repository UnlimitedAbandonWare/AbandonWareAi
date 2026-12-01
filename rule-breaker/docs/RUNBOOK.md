# Rule Breaker — runbook

Service: `http://127.0.0.1:18290` (loopback). Source of truth for models/ports: `rb.config.json` + `docs/MODEL_SELECTION.md`.

## 1. Start GPU-pinned Ollama instances (once per boot)

```powershell
powershell -NoProfile -File ops\start-ollama-gpu.ps1 -Role positive   # -> 127.0.0.1:11437, RTX 3060
powershell -NoProfile -File ops\start-ollama-gpu.ps1 -Role neutral    # -> 127.0.0.1:11438, RTX 3090
```

What it pins (`ops/start-ollama-gpu.ps1:4-21`):

- `CUDA_VISIBLE_DEVICES=<GPU UUID>` per role — 3060 `GPU-3d34…`, 3090 `GPU-4032…` (`:5-6`).
- `OLLAMA_VULKAN=0` + `GGML_VK_VISIBLE_DEVICES=-1` (`:13-14`): Ollama 0.32.x also enumerates **Vulkan** devices that ignore `CUDA_VISIBLE_DEVICES` — without this the "3060" instance loads onto the 3090.
- `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1` — one model, one request at a time per GPU.
- `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_CONTEXT_LENGTH` (16384 / 65536), `OLLAMA_GPU_OVERHEAD` (1.5 GB / 2 GB), `OLLAMA_KEEP_ALIVE=10m` — host commit memory is tight on this PC (CUDA_Host alloc failure seen 2026-11-10 08:02).
- Idempotent: exits 0 if the port already listens (`:8-9`). Logs: `var/logs/ollama-<role>.log(.out)` (`:22-23`).
- Does **not** touch the default Ollama on `:11434` or demo-1 `:18180`.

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

A healthy smoke returns `status: "accepted"` (or `escalated` with evidence) — `blocked`/`error` means see §4.

## 4. Failure playbook

| Symptom | Cause | Action |
|---|---|---|
| `unable to allocate CUDA_Host buffer` on neutral/fallback load | Host commit memory exhausted (3090 weights spill to pinned host RAM); seen 08:02 with gemma4:26b while qwen3-coder was downloading | Free RAM, wait for the pull to finish, retry `-Role neutral`. `keep_alive=10m` limits resident time. Escalate if persistent — run stays `escalated`, never silently retries |
| neutral branch down / 3090 over budget | Default Ollama `:11434` still sees both GPUs and can grab the 3090 (`docs/MODEL_SELECTION.md:20`) | `rb health` -> `ollama.neutral.ps` empty. Restart the :11438 instance; the :11434 fix needs an Ollama app restart with `CUDA_VISIBLE_DEVICES` (user decision — do not restart it yourself) |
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
# Per-agent: POST /connectors/{devin|codex|antigravity|dot}/runs?wait=true {...}
```

- `mode:"dry"` (default) = plan only, no sandbox. `live` copies the workdir to `var/sandboxes/<runId>/iter-<n>` and applies model files there — the original tree is never touched.
- `--local-negative` forces the negative branch onto the local GPU (sensitive work).
- MCP clients: `node dist/cli/rb.js mcp` (stdio JSON-RPC; tools `rb_run`, `rb_get`, `rb_metrics`).

## 6. Deploy canonical source -> runtime

```powershell
powershell -NoProfile -File ops\sync-deploy.ps1 -DryRun   # robocopy /L preview
powershell -NoProfile -File ops\sync-deploy.ps1           # copy + npm install + npm test at C:\AbandonWare\rule-breaker
```

Copies `src\`, `ops\`, `personas\`, etc.; excludes `node_modules`, `dist`, `var`, `reviews` (`ops/sync-deploy.ps1:5`). Runtime state (`var/runs`, `var/metrics`) survives deploys.

## 7. Data locations

`var/runs/*.json` run records · `var/metrics/events.jsonl` metric events · `var/sandboxes/` live-run copies · `var/logs/` ollama logs · `docs/bench-results.jsonl` model bench raw data (`ops/bench-model.ps1`).
