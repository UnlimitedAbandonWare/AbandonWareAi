# Rule Breaker — model selection and GPU settings

## Active defaults

| Branch | GPU and endpoint | Configured model | Context and budget |
|---|---|---|---|
| POSITIVE explorer and local gatekeeper | RTX 3060 12 GB, `127.0.0.1:11437` | `qwen3.5:9b` | `numCtx: 16384`, `vramBudgetMiB: 9500` |
| NEGATIVE counterexample and risk review | ChatGPT OAuth via `codex exec` | `gpt-6.2-sol`, effort `ultra` | Groq is permanently retired (`neverUse: ["groq"]`) |
| NEUTRAL integration, coding, and test review | RTX 3090 24 GB, `127.0.0.1:11438`, `GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586` | `qwen3.6-27b-coding:q4_k_m` (fallback `hermes4:14b-q5`) | `numCtx: 16384` (max `32768`), `vramBudgetMiB: 18000` |

Values come from [rb.config.json](../rb.config.json) and the [GPU launcher](../ops/start-ollama-gpu.ps1). The neutral request context defaults to 16,384 tokens and stays at or below 32,768 tokens. Installed tags in `E:\models` include `qwen3.6-27b-coding:q4_k_m`, `qwen3.8-27b-coding:ud-q4_k_m`, `hermes4:14b-q5`, and `qwen3.5:9b` (`hermes4:14b-q5-64k` is absent; `qwen3-coder:30b` is excluded due to historical PC-down events). Hermes Agent can share the neutral endpoint via `http://127.0.0.1:11438/v1`.

## Verified 2026-12-02 RTX 3090 coding benchmark (`num_ctx=16384`)

| Model | Test pass rate | First-try pass | JSON compliance | Reworks | Eval tok/s | Peak VRAM (3090) | Peak committed MB |
|---|---|---|---|---|---|---|---|
| `qwen3.6-27b-coding:q4_k_m` (default) | 100.0% (3/3) | 33.3% (1/3) | 100.0% | 4 | 40.9 | 16,525 MiB | 69,319 MB |
| `qwen3.8-27b-coding:ud-q4_k_m` (`rtx3090-coding` profile) | 66.7% (2/3) | 33.3% (1/3) | 75.0% | 5 | 41.1 | 15,945 MiB | 74,826 MB |
| `qwen3.5:9b` (lightweight / 3060 explorer) | 33.3% (1/3) | 0.0% (0/3) | 90.0% | 7 | 90.5 (3090) / 42.0 (3060) | 6,837 MiB (3090) / 8,159 MiB (3060) | 57,581 MB |
| `hermes4:14b-q5` (preserved fallback) | 0.0% (0/3) | 0.0% (0/3) | 50.0% | 9 | 62.5 | 11,485 MiB | 65,048 MB |

Context scaling on `:11438` (`q8_0` KV cache, 0 MiB CPU spill across all stages):
- `qwen3.6-27b-coding:q4_k_m` (`E:\models\gguf\Qwen3.6-27B-Q4_K_M.gguf`, 16,038 MiB): `16,221 MiB` @ 8,192 · `16,525 MiB` @ 16,384 · `17,147 MiB` @ 32,768 (`<= 18,000 MiB`).
- `qwen3.8-27b-coding:ud-q4_k_m` (`E:\models\gguf\Qwen3.8-27B-UD-Q4_K_M.gguf`, 15,797 MiB): `15,639 MiB` @ 8,192 · `15,941 MiB` @ 16,384 · `16,565 MiB` @ 32,768 (`<= 18,000 MiB`).

## Optional RTX 3090 coding profile

Setting `RB_PROFILE=rtx3090-coding` loads [rtx3090-coding.profile.json](../profiles/rtx3090-coding.profile.json), switching the neutral model to `qwen3.8-27b-coding:ud-q4_k_m` (`numCtx: 8192`, `fallbackModel: "hermes4:14b-q5"`) with bounded context stages `[8192, 16384, 32768]`. Both 27B coding Modelfiles use text-only GGUF weights without `mmproj-BF16.gguf` (saving ~888 MiB VRAM) and `q8_0` KV cache. Before execution, `GpuSamplerService.precheckAdmission` enforces GPU VRAM, physical RAM, Windows commit headroom, and `:11434` competing-model checks. `OllamaProvider` serializes inference per GPU/endpoint and unloads any stale model via `keep_alive=0` before switching. Heretic weight-abliteration experiments remain strictly isolated per [HERETIC_EXPERIMENT_ISOLATION.md](HERETIC_EXPERIMENT_ISOLATION.md).

## Ollama instances

- `:11437` pins the RTX 3060 (`GPU-3d34d77c-1173-6bc7-a96d-c2d9b7c4e670`) with 16,384 server context, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_GPU_OVERHEAD=2923429888` (9,500 MiB operational cap), and `10m` keep-alive.
- `:11438` pins the RTX 3090 (`GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586`) with the same controls, `OLLAMA_GPU_OVERHEAD=6895435776` (18,000 MiB operational cap), and bounded `8192..32768` context (`numCtx: 16384` default in `rb.config.json`).
- `OLLAMA_VULKAN=0` and `GGML_VK_VISIBLE_DEVICES=-1` keep Ollama from selecting a Vulkan GPU outside the CUDA pin. The default instance on `:11434` can still share the physical GPUs.

See [bench-results.jsonl](bench-results.jsonl) for historical measurements and the [runbook](RUNBOOK.md#3-smoke--health) for benchmark parameters.
