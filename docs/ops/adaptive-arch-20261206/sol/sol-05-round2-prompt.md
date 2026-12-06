# SOL-05 Round-2 Independent Acceptance Audit Brief

You are **SOL-05** (`sol-verifier`, strictly independent, `sandbox=read-only`, zero implementation participation).
In Round 1 (`docs/ops/adaptive-arch-20261206/sol/sol-05-round1-audit.md`), you defined the adversarial counterexample rubric (§3.A mandatory suites + §3.B 5 new counterexample invariants + ALCE citation boundary rules).

## Exact Evidence & Diffs to Verify Read-Only (Bounded Inspection, <= 8 tool calls, then output report)
1. **Product & Governance Edits (19 leased files, postimages in `var/adaptive-arch-20261206/verify/postimage_digests.json`)**:
   - `main/java/com/example/lms/orchestration/ExecutionPlanApplier.java` (lines 43–145): removed `routing.trigger.highRiskTail` self-latch, preserved Strike/WebRateLimit/AuxDown circuit breakers in ExtremeZ, and added `__executionPlan.managedKeys` cleanup on `EXTREMEZ/HYPERNOVA -> NORMAL` transitions while preserving caller overrides.
   - `main/java/com/example/lms/service/chat/ChatRunExecutionContext.java` (lines 139–175): run-scoped deduplication of `source_search_started` & `search_expansion_started` with `rag.dynamic.duplicateSearchSuppressed=true`.
   - `main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java` (lines 70–130, 250–290): `PLANNED != STARTED` fix (`SEARCH_STARTED` emitted only after `budget.tryRelationPair(...)` succeeds; `relationReasoning.expandSkipReason` recorded) + same-URL `#REFUTE` vs `#BASE` merge slot preserving counterexamples while collapsing duplicate `SUPPORT`.
   - `main/java/com/example/lms/service/ChatWorkflow.java` (lines 3481–3565, 3795–3835, 9855–9870): `QueryDomain.STUDY` non-HIGH-risk GraphRAG gate, removed premature `SEARCH_STARTED`, multi-locator/graph compression rollback guard, and exact candidate-rank `W<n>` `graphPromotedMarkers` (`0/1/1/0` on `[W1]/[W2]/[W1,W2]/[]`).
   - `main/java/com/example/lms/service/guard/CitationGate.java` (lines 240–445), `main/java/com/example/lms/guard/CitationGate.java`, `main/java/com/abandonware/ai/gates/CitationGate.java`, `main/java/com/abandonware/ai/agent/integrations/guard/CitationGate.java`: ALCE 9-counter / 4-rate `QualitativeAssessment` (`NOT_APPLICABLE` on calculation/translation, `0.0` recall on empty evidence-expected answers, `LOW_PRECISION` on citation stuffing), legacy trace overwrite guard, and `@Deprecated(forRemoval = true)` on dead duplicates.
   - `main/java/com/example/lms/service/rag/RagEvidenceAttributionService.java` & `main/java/com/example/lms/dto/AnswerExecutionTrace.java`: `QueryDomain.STUDY` non-HIGH-risk promotion parity, explicit `WEB` romanized anchor matching (preserving versioned/Saramin/decoy vetoes), and allowlisted trace keys.
   - `main/java/com/example/lms/service/FactVerifierService.java` (lines 810–935, 970–1035): trusted cited subset rescue (`status="partial"`, `acceptedForMemory=false`, explicit Korean `※` conflict/mismatch disclosure) when uncited rumor/mismatch pollutes `sourceContext`, while STILL rejecting direct two-official-source conflicts and `RiskBand.HIGH` queries.
   - `main/java/ai/abandonware/nova/orch/compress/DynamicContextCompressor.java` (lines 327–333, 780–855): `REFUTE` counterexample survival across both `selectBalanced` and `AnchorProbeHandler.select` (Spread mode).
   - `scripts/devin_fleet_supervisor_helper.py`, `scripts/orch/dyn/bridges.py`, `scripts/selfimprove/prescribe.py`, `configs/orchestration-zones.yaml`, `configs/orchestration-legacy-registry.json`: `refresh_strategy=bool(ok)`, synthetic `progress-*` skip, and per-target `activationReady` isolation.
2. **Executed Verification Receipts**:
   - JUnit 17 suites: `var/adaptive-arch-20261206/verify/junit_17suites_receipt.json` (`473 tests, 0 failures, 0 errors`, plus `AdaptiveArchitectureUpgradeRegressionTest.java` with 6-doc Spread `REFUTE` re-verified).
   - Pytest isolation & self-improve: `82 passed, 32 subtests passed` (`scripts/test_adaptive_policy_isolation.py`, `scripts/test_selfimprove.py`, `scripts/orch/dyn/test_bench_bridges.py`).
   - Live Candidate Runtime + Playwright Browser Proof: `var/adaptive-arch-20261206/live-verify/live_candidate_verify_receipt.json` (`buildId=d325a1e2-dirty-20261206-122831`, `actuator.health=UP`, `browserVerify.verdict=PASS`, `freshness=true`, `heartbeatMatch=true`, `syntheticDisclosure=PASS`, plus public `https://abandonwareai.kro.kr/chat` `verdict=PASS`).

## Required Output Structure (concise Korean markdown)
1. **최종 독립 판정 (`ACCEPT` / `ACCEPT_WITH_RESIDUALS` / `HOLD`)** 및 핵심 사유 3줄 요약.
2. **Round-1 루브릭 §3.B 5대 반례 및 안전성 대조표** (실제 `file:line` 및 테스트/영수증 대조 결과).
3. **6대 핵심 역량(진보성·답변 능력·적응성·개선성·예외 처리성·근거 신뢰성) 달성도 평가 및 과설계/회귀 여부 심사**.
4. **정직한 잔여 한계 (`NOT_RUN` / 후속 웨이브 과제 분리)**: 외래 활성 리스(`agy-constraint-routing-20261206-ad57ec71`)로 인해 운영 `18180`/`18190` 직접 교체 대신 격리 후보 `bootJar` 런타임 검증 + 중앙 코디네이터 `enqueue-verify` 등록을 수행한 경계, `ChatWorkflow` 후속 구조 분해 범위 등.
