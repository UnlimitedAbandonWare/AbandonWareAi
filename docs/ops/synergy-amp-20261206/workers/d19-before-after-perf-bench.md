# D19 observable before/after performance and cache benchmark

The reproducible harness is [`benchmark_runner.py`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/benchmark_runner.py#L733). The final run exited 0 in 31,658.128 ms and wrote [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L1) with raw per-round wall-clock samples, physical-byte counters, input SHA-256 fingerprints, module SHA-256 values, and golden accuracy rows.

```powershell
python -B var\synergy-amp-poc\d19-before-after-perf-bench\benchmark_runner.py
# exit 0; stdout summary included session 190.626->126.236 ms, batch 126.205 vs 962.435 ms,
# cockpit 2386.436->5.910 ms, routerGoldenAccuracy 1.0
```

## Measurement boundary

- Wall clock means `time.perf_counter()` around the named operation; raw milliseconds are preserved in the JSON rather than replaced by averages.
- Session physical bytes are the cache implementation's own `physicalLogBytesRead` metric. Batch physical bytes are the exact fixture payload bytes represented in hash rows. Router/RAG bytes are pathlib bytes entering the benchmark process. Child-process interpreter/DLL bytes are not claimed.
- The router golden benchmark is exactly the first 20 rows of `scripts/tests/fixtures/vibe_router_golden.jsonl` after the existing test file's retired-successor repinning. The selection and canonical input hash are recorded in [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L824).
- `docs/tool-learning-rag` is absent in this working tree, so the harness rebuilt a local benchmark corpus inside the allowed artifact folder from the 30 existing `data/tool-learning-rag` result files. It produced 163 chunks (158,232 bytes), including base-rate chunks; input and chunk fingerprints are in [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L850).

## Verified results

| Surface | Before/after evidence | Exact result |
| --- | --- | --- |
| `session_evidence_cache.py` through `codex_session_friction --tool-summary` | 12 deterministic rollout files, same cache input hash, 3 cold/warm pairs | End-to-end median 190.626 ms cold vs 126.236 ms warm (1.51x). The cache-owned analysis phase was 85.07 ms cold vs 14.66 ms warm. Physical log bytes fell from 200,072 to 0; warm reused 12/12 files, all aggregate comparisons were `matching`, and input hashes were stable. [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L220-L239) |
| `codex_batch_exec.py` | One batched hash call for 8 files vs 8 separate one-file CLI calls, 6 alternating rounds | Median 126.205 ms for one process vs 962.435 ms for eight sequential processes (7.626x). Both logical passes read exactly 131,072 payload bytes; all exits were 0 and every hash matched the fixture. [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L675-L688) |
| `agy_turn_cockpit(focus="eye:summary")` | Real Agent Eye collection with snapshot storage redirected into the artifact folder, 3 cold/warm pairs | Median 2,386.436 ms cold vs 5.910 ms warm (403.796x). Every cold call was a cache miss, every warm call a hit, state hashes matched, and degraded count was 0. [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L785-L815) |
| `demo1_vibe_skill_router.py` standalone | 20 separate CLI processes | 4,756.883 ms total, 20/20 correct, accuracy 1.0, all exits 0. [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L866) |
| Router/RAG standalone vs combined | In-process router-only, RAG-only, and combined modes, 20 prompts x 3 rounds each | Router-only median 114.328 ms and 135,932 pathlib bytes. RAG-only median 622.677 ms and 3,164,640 pathlib bytes. Combined median 737.271 ms and 3,300,572 pathlib bytes. Router accuracy stayed 1.0 in router-only and combined; RAG hit rate was 1.0 in RAG-only and combined. Combined minus router-only median was 622.943 ms. [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L3037-L3145) |

## Interpretation

1. The strongest cache effect is Agent Eye singleflight: warm cockpit reuse avoids almost all collection cost while returning the same state hash. The 8,881.916 ms first cold sample is retained in the raw array; the median, not that outlier, is the comparison value.
2. Session evidence caching eliminates all source-log payload reads on warm reuse, but the end-to-end speedup is only 1.51x because report construction and repository script inventory still cost time outside the cache-owned analysis phase.
3. Batching is a process/orchestration win, not a payload-byte reduction: both approaches hash the same 131,072 bytes, while one batched process avoids seven Python startups and seven separate result envelopes.
4. The local RAG path is much more expensive than the deterministic router on this 20-prompt slice because `tool_learning_rag.py query` rereads all eligible chunks for every prompt. The combined path preserves router accuracy but adds a median 622.943 ms per 20 prompts.
5. RAG `hitRate=1.0` is not answer accuracy. It only means at least one BM25 chunk matched each prompt in the rebuilt local corpus. The accuracy claim in this worker is limited to exact router primary/optional matches on the golden rows.

## Production wiring observation

A read-only probe of the production auto-trigger integration produced only one high-signal trigger, zero positive expected-primary matches out of 17 positive rows, and zero BM25 lesson hits on the same golden prompts. The three remaining matches were null-expected rows and are counted separately in the JSON. [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L3026-L3035)

Static inspection shows why this probe should not be treated as the standalone router contract: `awx_auto_trigger_engine.py` attempts `vsr.resolve_ask(...)` in its integration path, while the router's resolver entry point in the inspected file is `resolve(...)`. [`awx_auto_trigger_engine.py`](../../../../scripts/awx_auto_trigger_engine.py#L390-L397), [`demo1_vibe_skill_router.py`](../../../../scripts/demo1_vibe_skill_router.py#L782) The production auto-trigger also looks for the absent committed `docs/tool-learning-rag/lessons.json`; this worker did not edit either production path because its write boundary was limited to the benchmark artifacts and this report.

## Reproduction and artifact inventory

- Runner: [`benchmark_runner.py`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/benchmark_runner.py#L204) (session), [`benchmark_runner.py`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/benchmark_runner.py#L308) (batch), [`benchmark_runner.py`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/benchmark_runner.py#L387) (cockpit), [`benchmark_runner.py`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/benchmark_runner.py#L667) (router/RAG).
- Machine result: [`perf_comparison.json`](../../../../var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json#L1).
- Deterministic session fixture fingerprint: `560aef41c2544bf10162e1ceef734cc615088be35d975cacd87736f87a04caa3`. Batch fixture fingerprint: `1c993b748fe4ed2cc75c84cf1866ebe048c2091fc9b397b7f8d739f7201767a5`. Golden selection fingerprint: `ab5d188b2c7795bcd0eaf403fd7678c834b3715af9bf14901b5afa95e4cb7115`.
- No production source, secret, git, or server state was modified. Live cockpit observation was read-only; its snapshot store was redirected inside this worker's artifact folder.
