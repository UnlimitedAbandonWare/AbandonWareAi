# Rule Breaker — model selection & GPU settings (re-measured 2026-11-10 08:49–08:51 KST, DESKTOP-M5NOV6K)

2026-11-10 swap: qwen3-coder:30b 사용 중 PC 다운 이력 — 사용자 08:43 지시로 중립/Hermes 모델 교체. qwen3-coder:30b는 `ollama list`에 없음(제거됨). 아래 중립·폴백 수치는 당일 :11438(RTX 3090) 실측.

## Decision
| GPU | Branch | Model | Why |
|---|---|---|---|
| RTX 3060 12GB (index 0, display attached) | POSITIVE explorer + local gatekeeper | **qwen3.5:9b** (installed, kept) | Fits with headroom: peak 7,863 MiB total incl. ~1.2 GB desktop at num_ctx 16384; 26.2 tok/s. runllmlocal lists Qwen3.5 9B as a 12 GB coding pick. Hermes-4-14B Q5_K_M needed 11,487 MiB peak at only 8k ctx and spilled to CPU (size_vram 9.9/10.67 GB, 20.9 tok/s) — too tight next to the monitor. |
| RTX 3090 24GB (index 1) | NEUTRAL coder/arbiter + Hermes Agent main model | **hermes4:14b-q5-64k** (installed) | Load OK; 68.0 tok/s, 600-token coding output; peak 13,529 MiB @64k ctx (base variant 12,833 MiB @32k, 68.1 tok/s) — ~10 GB headroom under the 18,000 MiB budget. 64k default ctx covers Hermes Agent's ≥64k requirement; Rule Breaker still requests num_ctx 32768 per call. |
| RTX 3090 fallback | NEUTRAL fallback | hermes4:14b-q5 (installed) | Same Hermes-4-14B Q5 weights, standard default ctx; measured today: load OK, 68.1 tok/s, peak 12,833 MiB @32k. gemma4:26b stays a manual reserve only — 125.7–128.4 tok/s but peak 18,293 MiB @32k exceeds the 18,000 MiB budget and it failed once to load at 08:02 with `unable to allocate CUDA_Host buffer` while host commit memory was low. |
| — | NEGATIVE | gpt-6.2-sol, reasoning effort ultra, via `codex exec` (ChatGPT OAuth) | Live config `rb.config.json` negative model is gpt-6.2-sol. Earlier codex log recorded gpt-6.1-sol, provider openai, reasoning effort ultra, sandbox read-only. |

Not chosen: gemma4:26b (peak 18,293 MiB > 18,000 MiB budget + CUDA_Host load-failure history), smtek/Qwen3.8-27B:IQ2_XXS (2-bit quant; too lossy for code — Qwen3.8-27B at Q4/Q5 needs ~18–21 GB and would be the next candidate to test), hermes3:8b (Llama-3.1-8B era, weak at code), qwen3-coder:30b (PC-down history — removed).

## Hermes placement (VRAM math)
hermes4:14b-q5-64k @64k ctx peaks 13.5 GB → ~10 GB free on the 3090. **Hermes Agent (the orchestrator software) runs on the neutral model** via the OpenAI-compatible endpoint http://127.0.0.1:11438/v1 (proposed context_length 65536 — see FOR_CORE.md in the devin-rb-18-neutral-swap handoff). No second resident model needed; the Hermes persona/self-improvement comes from Hermes Agent (skills + memory), the three branches come from Rule Breaker.

## Ollama instances (ops/start-ollama-gpu.ps1)
- :11437 → RTX 3060 only (CUDA_VISIBLE_DEVICES=GPU-3d34…, OLLAMA_VULKAN=0), ctx 16384, NUM_PARALLEL 1, MAX_LOADED 1, KV q8_0, flash attn, GPU_OVERHEAD 1.5 GB, keep_alive 10m.
- :11438 → RTX 3090 only (GPU-4032…), ctx 65536 default (Rule Breaker requests 32768), same flags, GPU_OVERHEAD 2 GB.
- Ollama 0.32.13 also enumerates **Vulkan** devices that ignore CUDA_VISIBLE_DEVICES — without OLLAMA_VULKAN=0 the "3060" instance loaded onto the 3090.
- Default :11434 (Ollama app, Hermes gateway uses hermes4:14b-q5) is untouched and still sees both GPUs → it can collide with :11438 on the 3090. Fix needs an Ollama app restart with CUDA_VISIBLE_DEVICES set (user decision).

## Raw results
See docs/bench-results.jsonl (bench-model.ps1: same TS coding prompt, temp 0.2, 600 tokens max, nvidia-smi peak sampling).
