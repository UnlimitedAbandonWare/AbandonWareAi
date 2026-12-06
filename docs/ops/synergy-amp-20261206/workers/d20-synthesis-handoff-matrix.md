# D20 — Cross-worker artifact synthesis, deduplication & acceptance cross-check

Status: DONE (synthesis/handoff only; no production source, hook config, scheduler, server, secret, or git mutation).

## Scope and method

- Inputs: 19 worker Markdown reports, 36 top-level worker JSON artifacts under `var/synergy-amp-poc/d01..d19`, and the five SOL context reports. Recursive fixtures/sandbox/session-cache files are evidence leaves, not independent recommendations.
- Write scope stayed inside this report, `var/synergy-amp-poc/d20-synthesis-handoff-matrix/`, and the required `data/agent-handoff/devin-sub/20261206-011113-devin-20-cross-worker-artifact-s-0c4275/` result files; machine rollup: `var/synergy-amp-poc/d20-synthesis-handoff-matrix/rollup.json:1`.
- Anchor method: machine-extracted file:line-shaped references from those primary inputs, then checked live file existence and line ranges. Sensitive-shaped paths were skipped without opening. Bare basenames were resolved only when unique in the live repo.

## Executive synthesis

1. The strongest convergence is not “add another orchestrator”; it is **compose existing owners**. D01 supplies exact bounded routes, SOL-01/D02 explain why hooks do not first-use them, D13 proves a nine-scenario composition prototype, and D19 supplies the cost evidence. The missing work is production-grade composition, budgets, corpus/diagnostics repair, and guard closure.
2. Antigravity work must be telemetry-correct before automation-correct: `0.1275` is a lower-bound all-brain ratio, RUNNING is censored async, the same-host `agy_fleet` MCP mount is duplicated, and two PreInvocation owners compete. Account-boundary compliance is currently PASS, so fixes must not spawn Antigravity, reuse OAuth, or scan private transcript content.
3. Handoff/receipt infrastructure is strong in isolated evidence but not yet production-proof: Sub-Dealer continuity, receipt reuse, CAS rollback, and compact recovery pass fixtures; SOL-05 still blocks activation on bare HTTP denial handling and secret-output ambiguity, while D15 notes missing full baseCommit+independence binding.
4. Recovery evidence favors a single ownership-aware decision gate. Power/WoL is conditional and partly external to Windows; strict service/on-demand separation is currently contradicted; watchdogs must supply evidence and never direct-kill port owners.
5. Legacy consolidation is a disposition ledger problem, not mass deletion. Protected recovery/integrity/API lanes stay protected. T5 rows consolidate only after drain/equivalence proof; T6 rows receive no new routes.
6. The unified 100-point outcome score remains **N/E**, not zero. The rubric is now unified below, but production numerators/denominators and matched control/treatment pairs do not yet exist.

## Deduplicated recommendation matrix

| ID | Priority | Unified recommendation | Source workers | Acceptance cross-check |
|---|---|---|---|---|
| RC-01 | P0 | Compose one first-use auto-trigger path inside existing hook owners: deterministic router first, exact triage/batch/sieve routes, offline lesson/RAG only within budget, one post-failure publisher. | d01,d02,d08,d13,d16,d19,SOL-01 | Nine prototype scenarios pass; injection byte/latency budget holds; secrets/auth/git/unowned mutation remain HOLD. Evidence: `var/synergy-amp-poc/d13-intent-auto-trigger-pipeline/evidence.json:1374-1377`, `var/synergy-amp-poc/d19-before-after-perf-bench/perf_comparison.json:3137-3145` |
| RC-02 | P0 | Project plugin owns Antigravity `agy_fleet`; compose one managed PreInvocation only after merging completion injectSteps; correct registration/RUNNING metrics; preserve account boundary. | d04,d05,d06,SOL-02 | One active Antigravity MCP server; dual-fire fixture emits once; one zero-byte `.mark`; no private transcript scan. Evidence: `docs/ops/synergy-amp-20261206/workers/d05-agy-hook-mcp-dedupe.md:37-45`, `var/synergy-amp-poc/d04-agy-session-mark-gap/analysis.json:139-201` |
| RC-03 | P0 | Use one digest-bound evidence contract across handoff, receipt reuse, and selfimprove: baseCommit + scoped postimages + independent verification + acceptance IDs; close SOL-05 blockers first. | d03,d15,d17,d18,SOL-05 | Oversized/unbound/stale receipts fail; bare HTTP 401/403/429 fails closed; fixed redacted secret warning. Evidence: `var/synergy-amp-poc/d03-codex-subdealer-handoff/handoff_roundtrip_receipt.json:4-9`, `docs/ops/synergy-amp-20261206/sol/sol-05-counterexample-verifier.md:14-17` |
| RC-04 | P1 | Implement seven-state recovery as evidence-first DAG; consume service dependencies; `port_server_guard` remains the only restart decision gate. | d10,d11,d12,SOL-03 | Dependency fixture parent-before-child or structured HOLD; foreign/protected/peer-owned cases zero mutation. Evidence: `var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:1-29`, `var/synergy-amp-poc/d12-port-watchdog-resilience/evidence.json:298` |
| RC-05 | P1 | Use the six-tier rollup as sole legacy ledger: protect T4, consolidate T5 only after drain/equivalence, exclude/archive T6. | d05,d08,d09,d16,SOL-04 | OAuth/AutoChain/PC/rationale/H2 have consumer+receipt proof before consolidation; protected rows are not merged. Evidence: `var/synergy-amp-poc/d09-legacy-scripts-triage/legacy_matrix.json:86-138` |
| RC-06 | P1 | Connect trace-linker output to existing rag-evidence-tracer/scoped-reload paths; emit focused commands only and gate live reproduction. | d13,d14,d19 | Java uses `--tests`; Node/Python name focused files; live steps remain marked/gated. Evidence: `var/synergy-amp-poc/d14-rag-graphrag-trace-linker/evidence.json:334-340` |
| RC-07 | P0-measurement | Treat SOL-04 as strict outcome contract; no numeric production score until matched pairs and denominators exist. | d01,d03,d07,d15,d17,d18,d19,SOL-04 | Every row has numerator, denominator, receipts, matched comparison, or explicit N/E. Evidence: `docs/ops/synergy-amp-20261206/sol/sol-04-synergy-quant-legacy.md:22-34` |

## Contradictions reconciled

| Topic | Reconciled judgment |
|---|---|
| MCP usage | D01's zero is a bounded Codex-tail parser result, not global MCP non-use; D02 observes other plugin/host lanes. Measurement must be lane-aware. |
| BootTrigger count | Correct statement is zero AWX/core boot triggers, not zero host-wide boot triggers; MemHub/MemHubWaveRunner are counterexamples (`var/synergy-amp-poc/d10-power-wol-7state-matrix/power_wol_7state_evidence.json:473-485`). |
| `registeredRecentShare` | 13/102 all-brain lower bound only; 89 is an upper bound, dominated by pre-instrumentation censoring and unknown project relevance (`var/synergy-amp-poc/d04-agy-session-mark-gap/analysis.json:23-45`). |
| RUNNING rows | 152 `run_command` RUNNING rows are censored async observations, not active processes or failures. |
| Tool-learning RAG | D19 hitRate 1.0 used a rebuilt artifact-local corpus; the production corpus remains absent (`var/synergy-amp-poc/d16-dormant-gems-excavation/gems_benchmark.json:52`). |
| `agy_fleet` duplication | Preserve separate host integrations such as Codex; dedupe only the same Antigravity host's global+plugin duplicate (`docs/ops/synergy-amp-20261206/workers/d05-agy-hook-mcp-dedupe.md:7-14`). |
| On-demand separation | Strict Tier-3/4 separation is a target, not current fact; spring-dev, Rule Breaker, and dependency consumption contradict it (`var/synergy-amp-poc/d11-service-dag-on-demand/evidence.json:1-29`). |
| Handoff cap | D03's cap is producer-side; validators/callers must reject unrestricted notes when the cap is contractual (`docs/ops/synergy-amp-20261206/workers/d03-codex-subdealer-handoff.md:65-69`). |

## Unified 100-point evaluation

Strict outcome score: **N/E** (not zero). SOL-04 requires missing numerators/denominators and matched pairs to remain N/E rather than renormalizing the total. Unofficial instrumentation-readiness heuristic: **56/100**; this only means partial measurement machinery exists and must not be reported as completion, ROI, or production quality.

| Points | Signal | Strict result | Readiness pts | Missing evidence |
|---:|---|---|---:|---|
| 15 | `task_outcome` | N/E | 10 | deadline-bound verified PASS numerator/denominator for preassigned tasks |
| 20 | `devin_lifecycle` | N/E | 10 | exact run-ID accepted PASS / actual starts plus explicit zero retry-violation evidence |
| 20 | `tool_skill_roi` | N/E | 10 | same-workload token and P95 latency control-vs-treatment ratios |
| 15 | `correction_pattern` | N/E | 10 | tasks with/without explicit user correction over an observed denominator |
| 15 | `context_regression` | N/E | 5 | checked tasks with confirmed current context and policy match |
| 10 | `handoff_synergy` | N/E | 8 | verified handoffs without duplicate claims / handoff targets plus rework-time regression guard |
| 5 | `patch_effect` | N/E | 3 | acceptance+postimage+rollback pass ratio over verified patches |

Tool-surface scores, which are related but not the system outcome score: `codex_triage_cli` 90.36 (`var/synergy-amp-poc/d07-mcp-cli-surface-eval/scores.json:1538-1539`), `codex_batch_exec` 87.98 (`var/synergy-amp-poc/d07-mcp-cli-surface-eval/scores.json:2019-2020`), `agy_fleet_mcp` 82.05 (`var/synergy-amp-poc/d07-mcp-cli-surface-eval/scores.json:1012-1013`), `agent_obs_cli` 69.66 (`var/synergy-amp-poc/d07-mcp-cli-surface-eval/scores.json:2486-2487`), `db_agent` 66.7 (`var/synergy-amp-poc/d07-mcp-cli-surface-eval/scores.json:2997-2998`).

## Legacy disposition rollup

| Inventory | T1 | T2 | T3 | T4 | T5 | T6 | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| Skills | 22 | 13 | 4 | 16 | 3 | 0 | 58 |
| Registry modules | 11 | 0 | 3 | 0 | 0 | 14 | 28 |
| Scheduled tasks | 5 | 12 | 0 | 20 | 7 | 17 | 61 |
| Root scripts | 10 | 1507 | 0 | 72 | 16 | 9 | 1614 |
| Tools | 2 | 8 | 0 | 2 | 2 | 1 | 15 |

- T5 consolidation queue: OAuth keepalive duplicate triggers, AutoChain new intake, PC audit+digest, rationale pipeline, H2 artifacts, same-host `agy_fleet` MCP duplicate, and overlapping report/fleet skills. Each requires active-work drain, consumer mapping, redacted receipts, and replacement-equivalence proof (`var/synergy-amp-poc/d09-legacy-scripts-triage/legacy_matrix.json:4100-4254`).
- T6 archive/no-new-route queue: deprecated orchestrators, twelve disabled GrokFleet cadence tasks, disabled RAG limited run-stacks, expired G2 learning schedule, and disabled `AgyAutoTriggerTick` (`var/synergy-amp-poc/d09-legacy-scripts-triage/legacy_matrix.json:4153-4209`).
- T4 protected rows: HashVerify, postboot/recovery, emergency recovery, API/provider, integrity verification, watchdog evidence, and cooperative verification are not ordinary duplicates (`var/synergy-amp-poc/d09-legacy-scripts-triage/legacy_matrix.json:131-138`).

## Handoff matrix

| Phase | Items | Suggested owner lane | Hard gates |
|---|---|---|---|
| P0 measurement/guard closure | RC-03 SOL-05 blockers, RC-07 measurement denominators, RC-01 composition design | Codex/SOL source-quality lane; bounded artifact slices to managed Devin only when file-disjoint | no secrets, no git writes, no auth retry, source-edit preflight |
| P0/P1 Antigravity composition | RC-02 hook composition before config dedupe; correct KPI labels | Codex implementation; user opens official Antigravity for acceptance | no external spawn, no OAuth reuse, no transcript-content scan |
| P1 recovery DAG | RC-04 dependencies, single port gate, observation fallback | Codex/SOL design plus isolated fixture verification | no direct watchdog kill; foreign/protected/peer-owned zero mutation |
| P1 legacy consolidation | RC-05 T5 drain/equivalence and T6 route exclusion | Grok inventory/triage plus Codex adjudication | protected lanes stay enabled; no scheduler deletion without approval |
| P1/P2 trace verification | RC-06 evidence-path wiring and focused tests | Codex local harness; live /chat only through deploy-verify gate | no blank full-suite Gradle; live reproduction gated |

## Anchor verification result

- Extracted 8590 raw references / 5980 unique anchors. Valid existing file:line anchors: **5941**. Skipped sensitive-shaped anchors without opening: **14**. External references not treated as repo validation targets: **11**.
- Invalid/unresolved classes: missing-file **0**, line-out-of-range **3**, unresolved-shorthand **4**. Total invalid/unresolved rows listed in rollup: **7**.
- Concurrent drift was confirmed in two D05 source anchors: `scripts/task_completion_gate.py:866-867` -> current `scripts/task_completion_gate.py:842-843`; `scripts/agy_fleet_hook.py:391-397` -> current `scripts/agy_fleet_hook.py:361-365`. Both corrected current anchors verified line-valid in `rollup.json`.

| Stale/unresolved anchor | Class | Resolved path | Note |
|---|---|---|---|
| `docs/ops/prepatch-foundation-20261205/PREPATCH_FOUNDATION_AND_HARMONY_REPORT.md:95` | line-out-of-range | `docs/ops/prepatch-foundation-20261205/PREPATCH_FOUNDATION_AND_HARMONY_REPORT.md` | live-tree check |
| `scripts/agy_fleet_hook.py:391-397` | line-out-of-range | `scripts/agy_fleet_hook.py` | live-tree check |
| `scripts/task_completion_gate.py:866-867` | line-out-of-range | `scripts/task_completion_gate.py` | live-tree check |
| `auto-chain.ps1:97-113` | unresolved-shorthand | `auto-chain.ps1` | bare-name-not-unique-or-not-in-repo |
| `devin_dispatch.ps1:1963-1976` | unresolved-shorthand | `devin_dispatch.ps1` | bare-name-not-unique-or-not-in-repo |
| `server.py:720` | unresolved-shorthand | `server.py` | bare-name-not-unique-or-not-in-repo |
| `zw_watchdog.ps1:1-6` | unresolved-shorthand | `zw_watchdog.ps1` | bare-name-not-unique-or-not-in-repo |

## Acceptance evidence

1. Consolidated deduplicated JSON rollup — PASS: `var/synergy-amp-poc/d20-synthesis-handoff-matrix/rollup.json:1`.
2. Synthesis report — PASS: `docs/ops/synergy-amp-20261206/workers/d20-synthesis-handoff-matrix.md:1`.

No `.env`, secret, token, credential, key, git-write, provider-call, server-restart, scheduler-mutation, or production-source mutation was performed by this synthesis worker.
