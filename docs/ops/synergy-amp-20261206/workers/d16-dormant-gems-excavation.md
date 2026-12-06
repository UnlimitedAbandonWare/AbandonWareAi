# D16 dormant high-value tool excavation

Status: **PASS with integration caveats**. The benchmark receipt is [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L1). Scope stayed read-only for product source: external API calls 0, secret files opened 0, git writes 0, Gradle runs 0. Generated files are confined to `var/synergy-amp-poc/d16-dormant-gems-excavation/` plus this report and the required handoff result files. The requested base was `codex/owned-runtime-browser-restart @ 8d3e5bb3464ca6bf7237166754e1649aded02156`; the live input/script hashes are recorded in the receipt. [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L36-L63)

## Method

Five repository operations queries were fixed before execution: build-log error extraction, D30 budget extension judgment, unhooked-seam audit, local tool-lesson retrieval, and dynamic skill ranking. Standalone selection means either `tool_learning_rag.py query` or the UAW ranker alone selected the tool. Combined selection used BM25 over the excavated tools' own docstrings, any live tool-learning retrieval hit, UAW health as a small tie-breaker, and an existence check. Selection accuracy is exact expected tool / 5. Execution accuracy uses explicit count, field, invariant, or numeric-schema validators rather than exit-code-only claims. [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L58-L64)

## Standalone versus combined tool selection

| Selector | Correct | Latency evidence | Accuracy | Interpretation |
| --- | ---: | ---: | ---: | --- |
| `tool_learning_rag.py` standalone BM25 | 0/5 | 634.640 ms total, mean 126.928 ms/query | 0.0 | Every query failed soft with `no chunks` because `docs/tool-learning-rag/chunks` is absent. |
| `uaw_dynamic_skill_bridge.py` standalone | 1/5 | 6723.437 ms cold batch, amortized 1344.687 ms/query | 0.2 | It ranked `probe_unhooked_seams_guard` first for every query; it is health/usage ranking, not natural-language routing. |
| Combined capability-BM25 + signals | 5/5 | 7362.528 ms cold batch, amortized 1472.506 ms/query; local scoring only 4.451 ms | 1.0 | +100 accuracy points over tool-RAG standalone and +80 over UAW standalone. The cold cost is dominated by the UAW session scan. |

The comparison table is machine-recorded at [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L2-L34). A warm UAW cache repeat took **107.872 ms** with the same ranking, versus **6723.437 ms** cold, so repeat integration should reuse the cache rather than rescan sessions. [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L761-L768)

## Measured tool value

| Tool | Real input / command result | Latency | Accuracy evidence | Excavation verdict |
| --- | --- | ---: | --- | --- |
| `tools/build_error_miner.py` | Real `var/audit-reports/awx-structural-acceptance-20261202/gradle.log`; exit 0 | 105.583 ms | Exact `JavacCannotFindSymbol=13`, `GradleBuildFailed=3`, no extra pattern codes; JSON/CSV/NDJSON/MD written | **High value, ready for focused build-log triage** |
| `scripts/codex_auto_unblock.py budget` | Real ledger `data/agent-handoff/codex-autonomy/adaptive-chat-depth-20261128-7a10a8d9`; exit 0 | 131.586 ms | Exact `allowed=true`, `extendBy=12`, `observedUsed=25`, `recountedUsed=25`, `preModelFails=0`, reason `extend-allowed` | **High value for D30 evidence collection** |
| `scripts/probe_unhooked_seams_guard.py` | Live tree static invariant audit; exit 3 | 119.263 ms | 35 assertions; the only hard failure was independently verified missing `docs/design/UNHOOKED_SEAMS_CONTRACT_SPEC.md` | **High-value guard; also exposed a real documentation/spec gap** |
| `scripts/tool_learning_rag.py query` | Real tool-selection query against current corpus state; exit 2 | 125.938 ms | Retrieval utility 0/1: no rows because the eligible corpus is absent; fail-soft behavior itself was correct and emitted no fake rows | **Dormant but blocked; do not wire as a router until eligible chunks exist** |
| `scripts/uaw_dynamic_skill_bridge.py` | Aggregate-only scan of recent local Codex rollout files; exit 0 | 6723.437 ms cold, 107.872 ms warm | Probability sum 1.0, Boltzmann recomputation max abs diff `7.627e-114`, circuit ordering and MoE fields valid | **Numerically sound health ranker; not a standalone semantic selector** |

Per-tool command lines, output paths, snippets, and validators are recorded at [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L500-L769). The real Gradle input contains 13 `cannot find symbol` errors and the failed `compileJava` task at [gradle.log](../../../../var/audit-reports/awx-structural-acceptance-20261202/gradle.log#L10-L15) and [gradle.log](../../../../var/audit-reports/awx-structural-acceptance-20261202/gradle.log#L79-L94). The real ledger records the same public generation budget at 25/25 at [journal.json](../../../../data/agent-handoff/codex-autonomy/adaptive-chat-depth-20261128-7a10a8d9/journal.json#L87).

## Excavation findings

1. **Filename mismatch:** the brief-named `scripts/unhooked_seams_guard.py` does not exist. The live implementation is `scripts/probe_unhooked_seams_guard.py`, and the existing rules also point to that probe name. [DEMO1-JEV-RERANK-BOUNDARY.md](../../../agents-rules/DEMO1-JEV-RERANK-BOUNDARY.md#L4-L9) [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L36-L40)
2. **Seam guard result is a true positive, not a tool failure:** exit 3 is the intended hard-finding code. The sole failed invariant was `spec-doc-present`; `docs/design/UNHOOKED_SEAMS_CONTRACT_SPEC.md` is missing in the live tree. The guard still reported three warnings: cancel late-frame window, outcome-unknown HOLD, and promotion starvation. [gems_benchmark.json](../../../../var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json#L621-L666)
3. **Tool-learning RAG is installed but corpus-starved:** its documented corpus is `docs/tool-learning-rag/chunks`, and `cmd_query` returns exit 2 when no eligible chunks exist. That is exactly what happened on all five real queries. [tool_learning_rag.py](../../../../scripts/tool_learning_rag.py#L16-L19) [tool_learning_rag.py](../../../../scripts/tool_learning_rag.py#L865-L894)
4. **UAW is a tie-breaker, not a router:** the bridge exposes rank-only CLI use and emits EWMA/Boltzmann/MoE health data. It has no query text parameter, so using it alone forces one query-insensitive winner onto every task. [uaw_dynamic_skill_bridge.py](../../../../scripts/uaw_dynamic_skill_bridge.py#L19-L24) [uaw_dynamic_skill_bridge.py](../../../../scripts/uaw_dynamic_skill_bridge.py#L562-L591)
5. **The two operational utilities are immediately useful:** `build_error_miner.py` already defines focused build-log extraction and machine-readable outputs, while `codex_auto_unblock.py budget` defines the D30 recount/extension contract. Both passed exact-output validation on real artifacts. [build_error_miner.py](../../../../tools/build_error_miner.py#L4-L10) [codex_auto_unblock.py](../../../../scripts/codex_auto_unblock.py#L11-L20)

## Integration recommendation

Use the combined pattern, not either dormant selector alone: semantic capability retrieval should choose the candidate, UAW should only demote unhealthy/circuit-open candidates or break near-ties, and tool-learning RAG should be added only after a real eligible lesson corpus exists. Do not present UAW's top-ranked tool as the answer to a natural-language task. Treat the missing unhooked-seams specification document as a separate documentation ownership gap; this benchmark did not edit product docs or source.

## Reproduction and limits

```powershell
python -B var\synergy-amp-poc\d16-dormant-gems-excavation\run_gems_benchmark.py
```

The harness exited 0 and rewrote the receipt. An independent JSON assertion command printed `VERIFY_BENCHMARK_PASS scenarios=5 combined=5/5 bm25=0/5 uaw=1/5` and exited 0. This is a five-scenario tool-selection benchmark, not a project completion-rate experiment. Combined selection is a benchmark harness, not a product patch. Cold UAW latency depends on the local rollout window; the warm-cache number is the relevant repeat-invocation signal.
