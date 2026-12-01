# GPU Benchmarks — rb-13 test-bench

Harness: `ops/bench-suite.ps1` (`npm run bench`). 3 coding prompts x 2 branch
models via `ops/bench-model.ps1`; one JSONL record per run appended to
`docs/bench-results.jsonl`. FAIL flag when peak VRAM exceeds the branch budget
(RTX 3060 > 10,500 MiB, RTX 3090 > 22,000 MiB). Models are never pulled or
deleted; after each model the suite unloads it with `keep_alive=0`.

## Run bench-20261110-083003 (2026-11-10 KST)

| Branch | Model | GPU | Prompt | tok/s | prompt tok/s | eval tok | load s | wall s | peak VRAM MiB | Budget | Result |
|---|---|---|---|---|---|---|---|---|---|---|---|
| positive | qwen3.5:9b | RTX 3060 (:11437, gpu0) | merge-intervals | 43.0 | 150.6 | 400 | 22.1 | 32.9 | 7,871 | 10,500 | PASS |
| positive | qwen3.5:9b | RTX 3060 (:11437, gpu0) | lru-cache | 43.3 | 191.5 | 400 | 0.5 | 11.2 | 7,711 | 10,500 | PASS |
| positive | qwen3.5:9b | RTX 3060 (:11437, gpu0) | rotated-search | 43.3 | 272.6 | 400 | 0.5 | 11.1 | 7,714 | 10,500 | PASS |
| neutral | qwen3-coder:30b | RTX 3090 (:11438, gpu1) | merge-intervals | 136.9 | 216.3 | 385 | 45.0 | 49.2 | 19,567 | 22,000 | PASS |
| neutral | qwen3-coder:30b | RTX 3090 (:11438, gpu1) | lru-cache | 139.7 | 420.6 | 400 | 0.3 | 4.4 | 18,309 | 22,000 | PASS |
| neutral | qwen3-coder:30b | RTX 3090 (:11438, gpu1) | rotated-search | 139.7 | 315.2 | 381 | 0.3 | 4.3 | 18,309 | 22,000 | PASS |

Notes: first run per model includes model load (22.1 s / 45.0 s load_s);
both models were already resident from the 08:0x smoke so later loads are
sub-second. Live generate calls used this run: 6/6 session cap. No 401/403/429.
