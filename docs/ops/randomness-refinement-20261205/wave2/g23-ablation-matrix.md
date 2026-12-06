# G23 ablation/combination matrix — reproduced 24-sample offline harness

Generated-UTC: `2026-12-05T11:21:20+00:00`
Status: **offline sensitivity matrix complete**. This is not a live-service claim and no component was deleted or disabled in the repository.

## 1. Evidence anchors and measurement boundary

| Anchor | Evidence |
| --- | --- |
| g22 reproduction verdict | `data/agent-handoff/devin-sub/20261205-195244-read-only-devin-22-sol-08-re-run-b482fd/result.md:28-47` reproduces all 12 documented values with driftCount=0 |
| Benchmark implementation | `scripts/randomness_refinement/engine.py:1224-1444` (24 cases and 12 metric strings) |
| Route function | `scripts/randomness_refinement/engine.py:920-1046` |
| Ownership fence | `scripts/randomness_refinement/engine.py:815-917` |
| Search/prompt pipeline verifier | `scripts/randomness_refinement/engine.py:1068-1192` |
| Catalog inputs | `docs/ops/randomness-refinement-20261205/03-component-weight-refinement-catalog.md:11-18` |
| Disposition inputs | `docs/ops/randomness-refinement-20261205/04-seven-tier-disposition-matrix.md:5-23` |
| Prior 12-metric table | `docs/ops/randomness-refinement-20261205/09-before-after-12metrics-quantification.md:7-18` |

Executable anchor re-run inside this measurement:

| Check | Observed | Required by g22 |
| --- | ---: | ---: |
| `cases` | 24 | 24 |
| `shared` | 9 | 9 |
| `search` | 12 | 12 |
| `late` | 3 | 3 |
| `duplicate` | 2 | 2 |
| `fallback` | 1 | 1 |
| `fullModelFit` | 24 | 24 |
| `fullRouteCost` | 50 | 50 |
| `fullFenceConflicts` | 0 | 0 |
| `fullFenceDuplicates` | 0 | 0 |
| `fullPipelineOk` | 12 | 12 |
| `fullPipelineOfficial` | 12 | 12 |

Exact sample-tuple SHA-256 (`repr` of the AST-extracted tuple list): `95008b51c00b9e79efc0c248713d13de1db15879bb36c660c8b96a7f487ab695`. The cases were extracted from `run_paired_12metric_benchmark` rather than copied, so the cohort is identical by construction.

**Boundary.** g22 exposes endpoint functions, not a per-component switch API. The endpoint values below are exact reproductions. Intermediate ablations are deterministic sensitivity measurements of the same 24-case harness, using the explicit equations in §3; they measure harness sensitivity, not live production causality. Components not exercised by these samples are therefore marked `KEEP-AS-IS`, never `REMOVE`.

## 2. Numeric encoding of the 12 g22 metrics

Deltas in all tables are **variant minus reference**. For lower-is-better metrics a negative delta is an improvement. `pp` means percentage points; M04 is a count, M09 is calls/accepted task, and M10 is seconds.

| Order | Metric | Numeric encoding | Legacy baseline | Full refined engine |
| ---: | --- | --- | ---: | ---: |
| 1 | `M01` | task completion % (higher better) | 79.2% | 100.0% |
| 2 | `M02` | agent conflict % over 9 shared cases (lower better) | 33.3% | 0.0% |
| 3 | `M03` | duplicate work % over 24 cases (lower better) | 8.3% | 0.0% |
| 4 | `M04` | harness regression count (lower better) | 2 | 0 |
| 5 | `M05` | search accuracy % over 12 search cases (higher better) | 83.3% | 100.0% |
| 6 | `M06` | official-source rate % over 12 search cases (higher better) | 75.0% | 100.0% |
| 7 | `M07` | evidence delivery % over 12 search cases (higher better) | 83.3% | 100.0% |
| 8 | `M08` | model allocation fit % over 24 cases (higher better) | 33.3% | 100.0% |
| 9 | `M09` | tool calls per accepted task (lower better) | 3.58 | 2.08 |
| 10 | `M10` | recovery seconds (lower better) | 3600 | 5 |
| 11 | `M11` | offline throughput % over 24 cases (higher better) | 79.2% | 100.0% |
| 12 | `M12` | rework % over 24 cases (lower better) | 20.8% | 0.0% |

The compact `Δ12` columns use the fixed order `M01/M02/M03/M04/M05/M06/M07/M08/M09/M10/M11/M12`. Composite is an analysis-only mean of the 12 baseline-to-full normalized movements (legacy=0, full=100); it is not a product quality score.

## 3. Variant construction and sensitivity equations

| Variant type | Construction |
| --- | --- |
| `LEGACY` | all positive levers off; legacy interference levers on. This reproduces 19/24 completion, 3/9 conflicts, 2/24 duplicates, 68 calls, 8/24 model fit and 5/24 rework. |
| `FULL` | all positive levers on; interference levers remediated in the model. This reproduces 24/24 completion, 0 conflicts, 0 duplicates, 50 calls, 24/24 model fit and 0/24 rework. |
| `ISOLATED_SINGLE` | start at `LEGACY`; activate one positive component or remediate one negative/interfering component. |
| `FULL_MINUS_ONE` | start at `FULL`; remove one positive component. For an interference component that is already absent in `FULL`, the measured row is explicitly labeled `FULL_PLUS_READDED_INTERFERENCE`. |
| `PAIR` | start at `LEGACY`; activate/remediate exactly the two named components. |

Sensitivity equations, chosen only to interpolate between the exact g22 endpoints while preserving the documented mechanisms:

1. Routing: `capability = 0` while `legacy_router` is active; otherwise `0.6*route_policy + 0.4*route_gate`, capped at 1. `model_fit = 8 + round(16*capability)` and over-promotion extra calls `= round(16*(1-capability))`. The constants 8, 16, 50 and 68 are fixed by the g22 endpoints.
2. Ownership: `ownership_score = 0.4*observer + ordered-prefix(relay_read=.12, relay_architect=.18, relay_edit=.18, relay_verify=.12)`; a missing earlier relay link zeroes downstream credit. `unbound_claim` multiplies the score by 0.25. Conflicts are `round(3*(1-score))`, clamped to 0..3; recovery seconds are `5 + (1-score)*3595`.
3. Search: authority and fusion each contribute half of the rumor-guard signal. Two rumor-sensitive failures occur when neither is present, one when exactly one is present, zero when both are present. Authority absence additionally loses the one non-rumor official-source case. Prompt-chain absence loses the two g22 evidence-delivery cases.
4. Completion/rework: completion defects are conflicts plus one completion-critical rumor defect (if any rumor guard failure remains) plus one prompt-fallback defect (if prompt chain is absent). FactVerifier, AnswerExecutionTrace and the validator side of C06 form a nonlinear independent-verification strength `(n/3)^2`; rework is the remaining unquarantined defect count.
5. Duplicates: C06 blocks the two duplicate-work cases and their two retry calls. M09 is total calls divided by accepted/completed tasks. M04 counts the legacy-router drift and stale-rule/residue drift. Device, reranker-backend, duplicate-adapter, duplicate-mode, Jev and live-cohort levers have no execution path in this 24-case harness and therefore measure zero rather than invented impact.

These equations intentionally make order and cancellation visible: a positive routing input cannot help while C10 still overrides it, relay roles downstream of a missing earlier link receive no credit, and C12 suppresses the ownership chain even when positive roles exist.

## 4. Component coverage map

| ID | Measurement component | Source coverage | Harness lever |
| --- | --- | --- | --- |
| `C01` | DynamicRagRoutePolicy + SearchDecisionService | 04:C01 / routing core | `route_policy` (positive capability) |
| `C02` | AuthorityScorer | 04:C02 / SYN-01 | `authority` (positive capability) |
| `C03` | ContextOrchestrator + PromptBuilder | 04:C03 / SYN-02/SYN-05 | `prompt` (positive capability) |
| `C04` | AnswerExecutionTrace (7-state) | 04:C04 / SYN-03 | `trace` (positive capability) |
| `C05` | DeviceSurfaceRegistry / DeviceSurfaceAdapter | 04:C05 | `device` (positive capability) |
| `C06` | SimHash64 + DecisionEvidenceReconstructionValidator | 04:C06 / SYN-02/SYN-03 | `dedup` (positive capability) |
| `C07` | MpAwareWeightedRrfRanking + DualHypothesisEvidenceScorer | 04:C07 / SYN-01 | `fusion` (positive capability) |
| `C08` | StrategyConflictResolver + NightmareBreaker + SafeRedactor | 04:C08 / SYN-05 gate | `resilience` (positive capability) |
| `C09` | Agent Eye + win32_identity + devin_fleet_rebalancer | 04:C09 | `observer` (positive capability) |
| `C10` | RouterPolicy.shouldPromote(tokensThreshold=280) | 04:C10 / SYN-04 | `legacy_router` (legacy interference/residue) |
| `C11` | HybridRetriever noopCrossEncoderReranker | 04:C11 | `noop_reranker` (legacy interference/residue) |
| `C12` | central_exec_coordinator unbound pid=null claim path | 04:C12 | `unbound_claim` (legacy interference/residue) |
| `C13` | 4-Namespace Duplicate Search/Retriever Adapters | 04:C13 | `duplicate_adapters` (legacy interference/residue) |
| `C14` | Duplicate ExtremeZ/Overdrive Mode Handlers | 04:C14 / SYN-05 | `duplicate_modes` (legacy interference/residue) |
| `C15` | Jev Body-Gen / Uncalibrated Confidence Aliases | 04:C15 | `jev_aliases` (legacy interference/residue) |
| `C16` | Inactive app/ reference tree + stale QUEUED markers | 04:C16 | `repo_residue` (legacy interference/residue) |
| `C17` | Live /chat Multi-Turn Browser Latency and Citation Cohort | 04:C17 | `live_cohort` (live-only measurement cohort) |
| `X01` | FactVerifierService | 03:SYN-03 | `factcheck` (positive capability) |
| `X02` | QueryComplexityGate | 03:SYN-04 | `route_gate` (positive capability) |
| `X03` | Devin swe-2-1-max Read-Only Wave | 03:SYN-06 | `relay_read` (positive capability) |
| `X04` | SOL 6.2 Architect | 03:SYN-06 | `relay_architect` (positive capability) |
| `X05` | Devin Disjoint Edit Wave | 03:SYN-06 | `relay_edit` (positive capability) |
| `X06` | SOL 6.2 Independent Verifier | 03:SYN-06 | `relay_verify` (positive capability) |

Coverage note: the 17 `Cxx` rows are the disposition-matrix units. `X01`, `X02`, and `X03`-`X06` are the extra atomic components explicitly named in the 03 synergy catalog but not separately represented in the 04 matrix. Atomic pieces already contained in a `Cxx` composite are measured through that composite lever.

## 5. Reference endpoint values

| Reference | M01 | M02 | M03 | M04 | M05 | M06 | M07 | M08 | M09 | M10 | M11 | M12 | Key counts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| LEGACY baseline | 79.2 | 33.3 | 8.3 | 2 | 83.3 | 75.0 | 83.3 | 33.3 | 3.58 | 3600 | 79.2 | 20.8 | C19/CF3/D2/R5/Fit8/Calls68 |
| FULL refined engine | 100.0 | 0.0 | 0.0 | 0 | 100.0 | 100.0 | 100.0 | 100.0 | 2.08 | 5 | 100.0 | 0.0 | C24/CF0/D0/R0/Fit24/Calls50 |

## 6. Isolated single-component variants vs LEGACY

Positive rows activate only that positive component. Negative/residue rows remediate only that interference while leaving all other legacy conditions active. `Δ12` is vs `LEGACY`.

| ID | Component | Composite Δ | Key counts | Δ12 vs LEGACY |
| --- | --- | ---: | --- | --- |
| `C01` | DynamicRagRoutePolicy + SearchDecisionService | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C02` | AuthorityScorer | +9.7 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C03` | ContextOrchestrator + PromptBuilder | +14.3 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| `C04` | AnswerExecutionTrace (7-state) | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C05` | DeviceSurfaceRegistry / DeviceSurfaceAdapter | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C06` | SimHash64 + DecisionEvidenceReconstructionValidator | +8.9 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| `C07` | MpAwareWeightedRrfRanking + DualHypothesisEvidenceScorer | +6.9 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C08` | StrategyConflictResolver + NightmareBreaker + SafeRedactor | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C09` | Agent Eye + win32_identity + devin_fleet_rebalancer | +0.8 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| `C10` | RouterPolicy.shouldPromote(tokensThreshold=280) | +4.2 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C11` | HybridRetriever noopCrossEncoderReranker | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C12` | central_exec_coordinator unbound pid=null claim path | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C13` | 4-Namespace Duplicate Search/Retriever Adapters | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C14` | Duplicate ExtremeZ/Overdrive Mode Handlers | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C15` | Jev Body-Gen / Uncalibrated Confidence Aliases | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C16` | Inactive app/ reference tree + stale QUEUED markers | +4.2 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C17` | Live /chat Multi-Turn Browser Latency and Citation Cohort | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X01` | FactVerifierService | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X02` | QueryComplexityGate | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X03` | Devin swe-2-1-max Read-Only Wave | +0.2 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| `X04` | SOL 6.2 Architect | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X05` | Devin Disjoint Edit Wave | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X06` | SOL 6.2 Independent Verifier | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |

## 7. Full-engine single-component removal / interference re-addition vs FULL

For positive components this is the requested full-minus-one ablation. For interference/residue components the component is already remediated in FULL, so the table measures the inverse unsafe operation (re-adding it) and labels it explicitly. `Δ12` is vs `FULL`.

| ID | Variant type | Composite vs FULL scale | Key counts | Δ12 vs FULL |
| --- | --- | ---: | --- | --- |
| `C01` | `FULL_MINUS_ONE` | 92.5 | C24/CF0/D0/R0/Fit14/Calls60 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/-41.7/+0.42/+0/+0.0/+0.0` |
| `C02` | `FULL_MINUS_ONE` | 86.4 | C23/CF0/D0/R0/Fit24/Calls50 | `-4.2/+0.0/+0.0/+0/-8.3/-16.7/+0.0/+0.0/+0.09/+0/-4.2/+0.0` |
| `C03` | `FULL_MINUS_ONE` | 87.8 | C23/CF0/D0/R0/Fit24/Calls50 | `-4.2/+0.0/+0.0/+0/+0.0/+0.0/-16.7/+0.0/+0.09/+0/-4.2/+0.0` |
| `C04` | `FULL_MINUS_ONE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C05` | `FULL_MINUS_ONE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C06` | `FULL_MINUS_ONE` | 91.2 | C24/CF0/D2/R0/Fit24/Calls52 | `+0.0/+0.0/+8.3/+0/+0.0/+0.0/+0.0/+0.0/+0.08/+0/+0.0/+0.0` |
| `C07` | `FULL_MINUS_ONE` | 89.2 | C23/CF0/D0/R0/Fit24/Calls50 | `-4.2/+0.0/+0.0/+0/-8.3/-8.3/+0.0/+0.0/+0.09/+0/-4.2/+0.0` |
| `C08` | `FULL_MINUS_ONE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C09` | `FULL_MINUS_ONE` | 90.1 | C23/CF1/D0/R0/Fit24/Calls50 | `-4.2/+11.1/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.09/+1438/-4.2/+0.0` |
| `C10` | `FULL_PLUS_READDED_INTERFERENCE` | 83.8 | C24/CF0/D0/R0/Fit8/Calls66 | `+0.0/+0.0/+0.0/+1/+0.0/+0.0/+0.0/-66.7/+0.67/+0/+0.0/+0.0` |
| `C11` | `FULL_PLUS_READDED_INTERFERENCE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C12` | `FULL_PLUS_READDED_INTERFERENCE` | 80.5 | C22/CF2/D0/R0/Fit24/Calls50 | `-8.3/+22.2/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.19/+2696/-8.3/+0.0` |
| `C13` | `FULL_PLUS_READDED_INTERFERENCE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C14` | `FULL_PLUS_READDED_INTERFERENCE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C15` | `FULL_PLUS_READDED_INTERFERENCE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C16` | `FULL_PLUS_READDED_INTERFERENCE` | 95.8 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `C17` | `FULL_REFERENCE_NOOP` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X01` | `FULL_MINUS_ONE` | 100.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| `X02` | `FULL_MINUS_ONE` | 95.5 | C24/CF0/D0/R0/Fit18/Calls56 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/-25.0/+0.25/+0/+0.0/+0.0` |
| `X03` | `FULL_MINUS_ONE` | 81.7 | C22/CF2/D0/R0/Fit24/Calls50 | `-8.3/+22.2/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.19/+2157/-8.3/+0.0` |
| `X04` | `FULL_MINUS_ONE` | 89.4 | C23/CF1/D0/R0/Fit24/Calls50 | `-4.2/+11.1/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.09/+1726/-4.2/+0.0` |
| `X05` | `FULL_MINUS_ONE` | 90.9 | C23/CF1/D0/R0/Fit24/Calls50 | `-4.2/+11.1/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.09/+1078/-4.2/+0.0` |
| `X06` | `FULL_MINUS_ONE` | 99.0 | C24/CF0/D0/R0/Fit24/Calls50 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+431/+0.0/+0.0` |

## 8. All pairwise combinations vs LEGACY

All `C(23,2)=253` unordered pairs are listed exactly once. `interaction = pair composite - isolated composite(A) - isolated composite(B)`; positive values indicate amplification, negative values cancellation/interference. Rows are sorted by descending pair composite, not by importance. `Δ12` is vs `LEGACY`.

| # | Pair | Composite Δ | Interaction | Key counts | Δ12 vs LEGACY |
| ---: | --- | ---: | ---: | --- | --- |
| 1 | `C02+C03` | +24.1 | -0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+8.3/+16.7/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 2 | `C03+C06` | +23.2 | -0.0 | C20/CF3/D0/R4/Fit8/Calls66 | `+4.2/+0.0/-8.3/+0/+0.0/+0.0/+16.7/+0.0/-0.28/+0/+4.2/-4.2` |
| 3 | `C02+C07` | +22.7 | +6.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+16.7/+25.0/+0.0/+0.0/-0.18/+0/+4.2/-4.2` |
| 4 | `C03+C07` | +21.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+8.3/+8.3/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 5 | `C02+C06` | +18.6 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+8.3/+16.7/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 6 | `C03+C10` | +18.5 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/-1/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 7 | `C03+C16` | +18.5 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/-1/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 8 | `C06+C07` | +15.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+8.3/+8.3/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 9 | `C03+C09` | +15.2 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/-360/+4.2/-4.2` |
| 10 | `C03+X03` | +14.6 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/-108/+4.2/-4.2` |
| 11 | `C01+C03` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 12 | `C03+C04` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 13 | `C03+C05` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 14 | `C03+C08` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 15 | `C03+C11` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 16 | `C03+C12` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 17 | `C03+C13` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 18 | `C03+C14` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 19 | `C03+C15` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 20 | `C03+C17` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 21 | `C03+X01` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 22 | `C03+X02` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 23 | `C03+X04` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 24 | `C03+X05` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 25 | `C03+X06` | +14.3 | +0.0 | C20/CF3/D2/R4/Fit8/Calls68 | `+4.2/+0.0/+0.0/+0/+0.0/+0.0/+16.7/+0.0/-0.18/+0/+4.2/-4.2` |
| 26 | `C02+C10` | +13.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 27 | `C02+C16` | +13.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 28 | `C06+C10` | +13.1 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/-1/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 29 | `C06+C16` | +13.1 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/-1/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 30 | `C01+C10` | +12.3 | +8.1 | C19/CF3/D2/R5/Fit18/Calls58 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+41.7/-0.53/+0/+0.0/+0.0` |
| 31 | `C04+C06` | +12.3 | +3.3 | C19/CF3/D0/R3/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/-8.3` |
| 32 | `C06+X01` | +12.3 | +3.3 | C19/CF3/D0/R3/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/-8.3` |
| 33 | `C09+C12` | +12.1 | +11.3 | C20/CF2/D2/R4/Fit8/Calls68 | `+4.2/-11.1/+0.0/+0/+0.0/+0.0/+0.0/+0.0/-0.18/-1438/+4.2/-4.2` |
| 34 | `C07+C10` | +11.1 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 35 | `C07+C16` | +11.1 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 36 | `C02+C09` | +10.6 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 37 | `C02+X03` | +10.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 38 | `C06+C09` | +9.8 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/-360/+0.0/+0.0` |
| 39 | `C01+C02` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 40 | `C02+C04` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 41 | `C02+C05` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 42 | `C02+C08` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 43 | `C02+C11` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 44 | `C02+C12` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 45 | `C02+C13` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 46 | `C02+C14` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 47 | `C02+C15` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 48 | `C02+C17` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 49 | `C02+X01` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 50 | `C02+X02` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 51 | `C02+X04` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 52 | `C02+X05` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 53 | `C02+X06` | +9.7 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+16.7/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 54 | `C06+X03` | +9.2 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/-108/+0.0/+0.0` |
| 55 | `C10+X02` | +9.1 | +4.9 | C19/CF3/D2/R5/Fit14/Calls62 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+25.0/-0.32/+0/+0.0/+0.0` |
| 56 | `C01+C06` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 57 | `C05+C06` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 58 | `C06+C08` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 59 | `C06+C11` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 60 | `C06+C12` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 61 | `C06+C13` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 62 | `C06+C14` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 63 | `C06+C15` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 64 | `C06+C17` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 65 | `C06+X02` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 66 | `C06+X04` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 67 | `C06+X05` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 68 | `C06+X06` | +8.9 | +0.0 | C19/CF3/D0/R5/Fit8/Calls66 | `+0.0/+0.0/-8.3/+0/+0.0/+0.0/+0.0/+0.0/-0.11/+0/+0.0/+0.0` |
| 69 | `C10+C16` | +8.3 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-2/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 70 | `C07+C09` | +7.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 71 | `C07+X03` | +7.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 72 | `C01+C07` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 73 | `C04+C07` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 74 | `C05+C07` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 75 | `C07+C08` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 76 | `C07+C11` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 77 | `C07+C12` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 78 | `C07+C13` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 79 | `C07+C14` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 80 | `C07+C15` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 81 | `C07+C17` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 82 | `C07+X01` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 83 | `C07+X02` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 84 | `C07+X04` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 85 | `C07+X05` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 86 | `C07+X06` | +6.9 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+8.3/+8.3/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 87 | `C09+C10` | +5.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 88 | `C09+C16` | +5.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 89 | `C10+X03` | +4.4 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 90 | `C16+X03` | +4.4 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 91 | `C01+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 92 | `C04+C10` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 93 | `C04+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 94 | `C05+C10` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 95 | `C05+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 96 | `C08+C10` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 97 | `C08+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 98 | `C10+C11` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 99 | `C10+C12` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 100 | `C10+C13` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 101 | `C10+C14` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 102 | `C10+C15` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 103 | `C10+C17` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 104 | `C10+X01` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 105 | `C10+X04` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 106 | `C10+X05` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 107 | `C10+X06` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 108 | `C11+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 109 | `C12+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 110 | `C13+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 111 | `C14+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 112 | `C15+C16` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 113 | `C16+C17` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 114 | `C16+X01` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 115 | `C16+X02` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 116 | `C16+X04` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 117 | `C16+X05` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 118 | `C16+X06` | +4.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/-1/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 119 | `C04+X01` | +3.3 | +3.3 | C19/CF3/D2/R3/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/-8.3` |
| 120 | `C09+X03` | +1.1 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-467/+0.0/+0.0` |
| 121 | `C12+X03` | +1.0 | +0.8 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-431/+0.0/+0.0` |
| 122 | `C01+C09` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 123 | `C04+C09` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 124 | `C05+C09` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 125 | `C08+C09` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 126 | `C09+C11` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 127 | `C09+C13` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 128 | `C09+C14` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 129 | `C09+C15` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 130 | `C09+C17` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 131 | `C09+X01` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 132 | `C09+X02` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 133 | `C09+X04` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 134 | `C09+X05` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 135 | `C09+X06` | +0.8 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-360/+0.0/+0.0` |
| 136 | `X03+X04` | +0.6 | +0.4 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-270/+0.0/+0.0` |
| 137 | `C01+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 138 | `C04+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 139 | `C05+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 140 | `C08+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 141 | `C11+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 142 | `C13+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 143 | `C14+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 144 | `C15+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 145 | `C17+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 146 | `X01+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 147 | `X02+X03` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 148 | `X03+X05` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 149 | `X03+X06` | +0.2 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/-108/+0.0/+0.0` |
| 150 | `C01+C04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 151 | `C01+C05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 152 | `C01+C08` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 153 | `C01+C11` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 154 | `C01+C12` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 155 | `C01+C13` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 156 | `C01+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 157 | `C01+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 158 | `C01+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 159 | `C01+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 160 | `C01+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 161 | `C01+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 162 | `C01+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 163 | `C01+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 164 | `C04+C05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 165 | `C04+C08` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 166 | `C04+C11` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 167 | `C04+C12` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 168 | `C04+C13` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 169 | `C04+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 170 | `C04+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 171 | `C04+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 172 | `C04+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 173 | `C04+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 174 | `C04+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 175 | `C04+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 176 | `C05+C08` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 177 | `C05+C11` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 178 | `C05+C12` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 179 | `C05+C13` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 180 | `C05+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 181 | `C05+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 182 | `C05+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 183 | `C05+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 184 | `C05+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 185 | `C05+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 186 | `C05+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 187 | `C05+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 188 | `C08+C11` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 189 | `C08+C12` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 190 | `C08+C13` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 191 | `C08+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 192 | `C08+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 193 | `C08+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 194 | `C08+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 195 | `C08+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 196 | `C08+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 197 | `C08+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 198 | `C08+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 199 | `C11+C12` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 200 | `C11+C13` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 201 | `C11+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 202 | `C11+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 203 | `C11+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 204 | `C11+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 205 | `C11+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 206 | `C11+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 207 | `C11+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 208 | `C11+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 209 | `C12+C13` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 210 | `C12+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 211 | `C12+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 212 | `C12+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 213 | `C12+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 214 | `C12+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 215 | `C12+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 216 | `C12+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 217 | `C12+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 218 | `C13+C14` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 219 | `C13+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 220 | `C13+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 221 | `C13+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 222 | `C13+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 223 | `C13+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 224 | `C13+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 225 | `C13+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 226 | `C14+C15` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 227 | `C14+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 228 | `C14+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 229 | `C14+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 230 | `C14+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 231 | `C14+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 232 | `C14+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 233 | `C15+C17` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 234 | `C15+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 235 | `C15+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 236 | `C15+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 237 | `C15+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 238 | `C15+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 239 | `C17+X01` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 240 | `C17+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 241 | `C17+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 242 | `C17+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 243 | `C17+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 244 | `X01+X02` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 245 | `X01+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 246 | `X01+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 247 | `X01+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 248 | `X02+X04` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 249 | `X02+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 250 | `X02+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 251 | `X04+X05` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 252 | `X04+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |
| 253 | `X05+X06` | +0.0 | +0.0 | C19/CF3/D2/R5/Fit8/Calls68 | `+0.0/+0.0/+0.0/+0/+0.0/+0.0/+0.0/+0.0/+0.00/+0/+0.0/+0.0` |

## 9. Classification with numeric evidence

Classification uses the requested five labels. `KEEP-AS-IS` means no delete/disable recommendation. For interfering levers the disposition is modify/gate/isolate rather than removal, matching the brief constraint.

| ID | Classification | Disposition | Numeric evidence from this matrix |
| --- | --- | --- | --- |
| `C01` | **support-only** | KEEP-AS-IS + decouple from legacy token-cap promotion | isoComposite=+0.0; selectedPair=`C01+C10` composite=+12.3, interaction=+8.1, M08 +41.7pp, calls 68->58; fullVariantComposite=92.5 (FULL-minus-C01 loses 41.7pp M08). The positive route policy is cancelled while C10 remains active. |
| `C02` | **support-only** | KEEP-AS-IS / STRENGTHEN in SYN-01 chain | isoComposite=+9.7 with only M05/M06 improvement; selectedPair=`C02+C07` composite=+22.7, interaction=+6.0, M05 +16.7pp and M06 +25.0pp; fullVariantComposite=86.4. Low alone, high in the authority+fusion combination. |
| `C03` | **standalone-strong** | KEEP-AS-IS | isoComposite=+14.3, M07 +16.7pp, completion +4.2pp, rework -4.2pp; selectedPair=`C02+C03` composite=+24.1 but interaction=+0.0, meaning the gain is additive rather than dependent on pairing; fullVariantComposite=87.8. |
| `C04` | **support-only** | KEEP-AS-IS | isoComposite=+0.0; selectedPair=`C04+X01` composite=+3.3, interaction=+3.3, rework 5/24->3/24 (M12 -8.3pp); fullVariantComposite=100.0 because FULL already has zero defects for the trace to expose. Observational support, not a standalone quality driver. |
| `C05` | **situational** | KEEP-AS-IS | isoComposite=+0.0; every measured pair interaction involving C05 is +0.0; fullVariantComposite=100.0. The 24-sample cohort has no device-surface case, so there is no removal evidence. |
| `C06` | **standalone-strong** | KEEP-AS-IS / STRENGTHEN | isoComposite=+8.9, M03 -8.3pp, calls 68->66; selectedPair=`C04+C06` or `C06+X01` composite=+12.3, interaction=+3.3, rework 5/24->3/24; fullVariantComposite=91.2. Strong alone for dedup and supportive in SYN-03 verification. |
| `C07` | **support-only** | KEEP-AS-IS / STRENGTHEN in SYN-01 chain | isoComposite=+6.9; selectedPair=`C02+C07` composite=+22.7, interaction=+6.0, removes all measured search/official failures; fullVariantComposite=89.2. Low alone, high with AuthorityScorer. |
| `C08` | **situational** | KEEP-AS-IS | isoComposite=+0.0; every measured pair interaction involving C08 is +0.0; fullVariantComposite=100.0. Contradiction/low-recall/provider-outage bursts are outside this cohort, so no removal evidence exists. |
| `C09` | **order-sensitive** | KEEP-AS-IS | isoComposite=+0.8; selectedPair=`C09+C12` composite=+12.1, interaction=+11.3, conflicts -11.1pp, recovery -1,438s; fullVariantComposite=90.1. Its value depends on the ownership/fence sequence rather than isolated observation alone. |
| `C10` | **redundant-interfering** | MODIFY/GATE, not delete | isolated remediation composite=+4.2 only removes the regression because positive routing inputs are absent; selectedPair=`C01+C10` composite=+12.3, interaction=+8.1, M08 +41.7pp; re-adding to FULL gives composite=83.8, M08 -66.7pp, +1 regression, M09 +0.67. |
| `C11` | **situational** | KEEP-AS-IS | isoComposite=+0.0; every measured pair interaction involving C11 is +0.0; fullVariantComposite=100.0. The g22 search cases do not score reranker-backend quality, so there is no removal evidence. |
| `C12` | **redundant-interfering** | MODIFY/FENCE, not delete | isolated remediation composite=+0.0 because the positive ownership chain is absent; selectedPair=`C09+C12` composite=+12.1, interaction=+11.3; re-adding to FULL gives composite=80.5, conflicts +22.2pp, completion -8.3pp, recovery +2,696s. |
| `C13` | **situational** | KEEP-AS-IS | isoComposite=+0.0; every measured pair interaction involving C13 is +0.0; fullVariantComposite=100.0. Duplicate adapters are inventory noise but are not exercised by the 24-case metric path. |
| `C14` | **situational** | KEEP-AS-IS / ISOLATE pending burst-specific harness | isoComposite=+0.0; every measured pair interaction involving C14 is +0.0; fullVariantComposite=100.0. SYN-05 interference is not reproduced because no low-recall/contradiction burst input is present. |
| `C15` | **situational** | KEEP-AS-IS / ISOLATE | isoComposite=+0.0; every measured pair interaction involving C15 is +0.0; fullVariantComposite=100.0. No Jev confidence-alias path is invoked by the 24 samples. |
| `C16` | **redundant-interfering** | ISOLATE/QUARANTINE non-destructively | isolated remediation composite=+4.2 through one regression removed; pair behavior is additive rather than synergistic; re-adding to FULL gives composite=95.8 and +1 regression. Evidence supports non-destructive isolation, not deletion. |
| `C17` | **situational** | KEEP-AS-IS / DEFER live cohort | isoComposite=+0.0; every measured pair interaction involving C17 is +0.0; fullVariantComposite=100.0. This is a live measurement cohort, not a removable component; live remains NOT_OBSERVED. |
| `X01` | **support-only** | KEEP-AS-IS | isoComposite=+0.0; selectedPair=`C04+X01` composite=+3.3, interaction=+3.3, rework -8.3pp; selectedPair=`C06+X01` composite=+12.3, interaction=+3.3 with dedup also active; fullVariantComposite=100.0 because FULL has no defects left to quarantine. |
| `X02` | **support-only** | KEEP-AS-IS + require in routing decision | isoComposite=+0.0 while C10 is active; selectedPair=`C10+X02` composite=+9.1, interaction=+4.9, M08 +25.0pp, calls 68->62; fullVariantComposite=95.5 (FULL-minus-X02 loses 25.0pp M08). |
| `X03` | **order-sensitive** | KEEP-AS-IS | isoComposite=+0.2; selectedPair=`C12+X03` composite=+1.0, interaction=+0.8; selectedPair=`X03+X04` composite=+0.6, interaction=+0.4; fullVariantComposite=81.7 with 2 conflicts, -8.3pp completion and +2,157s recovery when removed. |
| `X04` | **order-sensitive** | KEEP-AS-IS | isoComposite=+0.0 without the prior read wave; selectedPair=`X03+X04` composite=+0.6, interaction=+0.4, while later pairs remain zero when the predecessor chain is missing; fullVariantComposite=89.4 with 1 conflict and +1,726s recovery when removed. |
| `X05` | **order-sensitive** | KEEP-AS-IS | isoComposite=+0.0 and `X04+X05` remains +0.0 because X03 is missing, a direct order-sensitivity result; fullVariantComposite=90.9 with 1 conflict, -4.2pp completion and +1,079s recovery when removed. |
| `X06` | **order-sensitive** | KEEP-AS-IS | isoComposite=+0.0 and `X05+X06` remains +0.0 without the earlier chain; fullVariantComposite=99.0 with conflict count unchanged but recovery +431s, matching the verifier-at-end role. |

## 10. Findings

1. **Measured positive amplification is concentrated in evidence/search and ownership chains.** `C02+C07` removes all measured search-accuracy and official-source failures in the pair state (M05 +16.7pp, M06 +25.0pp vs legacy), while neither alone reaches that result. This confirms the SYN-01 direction inside the harness.
2. **Prompt-chain preservation is the strongest standalone positive lever.** C03 alone improves M07 by +16.7pp, completion by +4.2pp and rework by -4.2pp even while routing and ownership interference remain active.
3. **C06 is standalone-strong for duplicate suppression.** It reduces duplicate work from 2/24 to 0/24 and total calls from 68 to 66 without depending on the rest of the chain.
4. **C10 and C12 are measured interfering couplings, not removable assets.** Re-adding C10 to FULL causes M08 -66.7pp and one regression; re-adding C12 causes two conflicts, -8.3pp completion and +2,696s recovery. The correct disposition is modify/gate/fence, not deletion.
5. **Relay components are order-sensitive.** X04-X06 are zero or near-zero alone because their predecessors are absent, but removing them from FULL degrades conflicts, completion or recovery in sequence-specific ways. This supports the SYN-06 ordered relay topology.
6. **No measured synergy is not a removal reason.** C05, C08, C11, C13, C14, C15 and C17 have zero harness deltas because the cohort does not exercise device surfaces, contradiction bursts, reranker quality, duplicate adapters, mode interference, Jev aliases or live browser cohorts. They are marked `KEEP-AS-IS`/`DEFER`, never `REMOVE`.

## 11. Limits and required follow-up

- This matrix intentionally uses the same offline cohort as g22. It does not claim live `/chat` improvement, provider behavior, latency, billing, MRBD/EvenG2 surface quality, or production reranker quality.
- M04 follows the g22 harness encoding (two legacy drifts vs zero refined drifts). It is not a fresh full-suite regression count and should not be compared with live test totals without a separate suite run.
- The intermediate sensitivity coefficients are explicit interpolation rules anchored to exact endpoints. A future harness with native per-component feature switches should re-run these variants directly before changing any production component disposition.
- Because the brief forbids deletion/disabling, every `redundant-interfering` outcome means modify/gate/isolate the coupling while preserving the asset and its owner/runtime constraints.
