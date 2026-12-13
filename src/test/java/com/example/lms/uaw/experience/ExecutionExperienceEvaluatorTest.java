package com.example.lms.uaw.experience;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import ai.abandonware.nova.orch.compress.DynamicContextCompressor;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.infra.exec.ContextAwareExecutorService;
import com.example.lms.search.TraceStore;
import com.example.lms.service.FollowUpTopicCarryoverHelper;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.service.rag.graph.reasoning.ChatRelationEvidenceStep;
import com.example.lms.service.web.BraveSearchService;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.CandidateEntry;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.OutcomeReceipt;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.OutcomeVerdict;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.RecallContext;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.RuntimeStats;
import com.example.lms.uaw.experience.ExecutionExperienceEvaluator.StrategyHint;
import com.example.lms.util.QueryTypeHeuristics;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Method;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.Executors;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class ExecutionExperienceEvaluatorTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void loadsCuratedBundleVerifiesRuntimeBindingsAndAppliesStrictRemZeroLookupGate() throws Exception {
        var evaluator = new ExecutionExperienceEvaluator();
        assertTrue(evaluator.positiveCandidateCount() >= 1);

        var mapper = new ObjectMapper();
        assertTrue(ExecutionExperienceEvaluator.verifyRuntimeSourceBindings(mapper.readTree(
                "[{\"repoPath\":\"main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java\","
                        + "\"symbol\":\"ChatRelationEvidenceStep.queries\"}]")));
        assertFalse(ExecutionExperienceEvaluator.verifyRuntimeSourceBindings(mapper.readTree(
                "[{\"repoPath\":\"main/java/com/example/lms/service/rag/graph/reasoning/ChatRelationEvidenceStep.java\","
                        + "\"symbol\":\"ChatRelationEvidenceStep.nonExistentMethodSymbol\"}]")));

        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.DIRECT_ANSWER, DynamicRagRoute.DIRECT_ANSWER, "direct",
                false, false, true, false)).isEmpty());
        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.DIRECT_ANSWER, DynamicRagRoute.LITE_RAG, "default_public_auto_light_search",
                false, false, true, false)).isEmpty());
        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                true, false, true, false)).isEmpty());
        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, true, true, false)).isEmpty());
        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, false, false)).isEmpty());

        assertEquals(0L, evaluator.lookupCount());
        assertEquals(5L, evaluator.remSkipCount());

        var selected = evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop_relation",
                false, false, true, false));
        assertTrue(selected.isPresent());
        assertEquals(StrategyHint.PREFER_CORROBORATED_RELATION_ANCHOR, selected.get().hint());
        assertEquals(1L, evaluator.lookupCount());

        var trace = AnswerExecutionTrace.capture(TraceStore.getAll(), null, false, 1L);
        String encoded = trace.encode();
        assertTrue(encoded.length() <= 8_192);
        for (String internalId : List.of("EXP-CHAT-REL-001", "EXP-CHAT-CTX-002", "EXP-CHAT-WEB-003", "CEX-429-CASCADE-002")) {
            assertFalse(encoded.contains(internalId));
        }
    }

    @Test
    void deduplicatesSameRootProvenanceAndRanksLowFrequencyHighEfficiencyAboveNoisyHighFrequency() {
        var lowFreqHighEff = new RuntimeStats(
                2.0d, 0.0d, 0.85d, 1, 0.85d, 0.20d, 0.20d, 0.20d, 0.20d, 0.08d, 7.0d, true, false, "", 0);
        var highFreqLowEff = new RuntimeStats(
                2.0d, 0.0d, 0.85d, 40, 0.15d, 0.04d, 0.75d, 0.75d, 0.75d, 0.08d, 7.0d, true, false, "", 0);

        var dupGit = new CandidateEntry("EXP-A-GIT", "POSITIVE_STRATEGY",
                ExecutionExperienceEvaluator.RELATION_GAP_CONDITION,
                "PREFER_CORROBORATED_RELATION_ANCHOR", "chat_runtime", "root-same-01", true, Set.of(), lowFreqHighEff);
        var dupJournal = new CandidateEntry("EXP-A-JRN", "POSITIVE_STRATEGY",
                ExecutionExperienceEvaluator.RELATION_GAP_CONDITION,
                "PREFER_CORROBORATED_RELATION_ANCHOR", "chat_runtime", "root-same-01", true, Set.of(), lowFreqHighEff);
        var noisy = new CandidateEntry("EXP-NOISY", "POSITIVE_STRATEGY",
                ExecutionExperienceEvaluator.RELATION_GAP_CONDITION,
                "PREFER_CORROBORATED_RELATION_ANCHOR", "chat_runtime", "root-noisy-02", true, Set.of(), highFreqLowEff);

        var evaluator = new ExecutionExperienceEvaluator("v-test", List.of(noisy, dupGit, dupJournal));
        assertEquals(2, evaluator.positiveCandidateCount());

        assertTrue(ExecutionExperienceEvaluator.computeScore(lowFreqHighEff) > 80.0d);
        assertTrue(ExecutionExperienceEvaluator.computeScore(highFreqLowEff) < 72.0d);
        assertEquals(0.0d, evaluator.evaluateCandidateScore("EXP-NOISY"));

        var winner = evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, true, false));
        assertTrue(winner.isPresent());
        assertEquals("EXP-A-GIT", winner.get().experienceId());
    }

    @Test
    void preventsReplayAcross5000InterveningEventsAndBlocksTerminal429InRelationStep() {
        var evaluator = new ExecutionExperienceEvaluator();
        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, true, true)).isEmpty());
        assertEquals(Boolean.TRUE, TraceStore.get("uaw.experience.blockedByCounterexample"));

        var sel = evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, true, false)).orElseThrow();
        double beforePasses = evaluator.inspectStats(sel.experienceId()).orElseThrow().independentPasses();

        var passReceipt = new OutcomeReceipt("run-1:session-7:qhash", sel.selectionId(), sel.experienceId(),
                sel.snapshotVersion(), sel.hint(), OutcomeVerdict.PASS, true, false, 0.88d);
        evaluator.observeOutcome(passReceipt);
        assertEquals(beforePasses + 1.0d,
                evaluator.inspectStats(sel.experienceId()).orElseThrow().independentPasses(), 1e-6);

        // Push 5,000 distinct INVALID events (> old 4,096 boundary) then replay passReceipt: must NOT double-count!
        for (int i = 0; i < 5_000; i++) {
            evaluator.observeOutcome(new OutcomeReceipt("run-fill-" + i, "ext-sel-" + i, sel.experienceId(),
                    sel.snapshotVersion(), sel.hint(), OutcomeVerdict.INVALID, false, false, 0.0d));
        }
        evaluator.observeOutcome(passReceipt);
        var afterReplayAttempt = evaluator.inspectStats(sel.experienceId()).orElseThrow();
        assertEquals(beforePasses + 1.0d, afterReplayAttempt.independentPasses(), 1e-6,
                "Single-use issued selectionId + LRU ring must block replay even after 5,000 intervening events");
        assertEquals(5_000, afterReplayAttempt.invalidObservations());

        // Relation step itself must also skip Brave calls when a terminal 429 receipt was observed
        TraceStore.clear();
        TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", 429)));
        var exec = new ContextAwareExecutorService(Executors.newSingleThreadExecutor());
        try {
            SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
            var brave = mock(BraveSearchService.class);
            when(brave.isEnabled()).thenReturn(true);
            var step = new ChatRelationEvidenceStep(brave, exec, false);
            var input = List.of(Content.from("doc1"), Content.from("doc2"));
            assertEquals(input, step.expand("Explain causal relationship", "query", input,
                    List.of("supabase.com"), mock(RagEvidenceAttributionService.class), 1_500L));
            assertEquals("terminal_provider_receipt", TraceStore.get("relationReasoning.expandSkipReason"));
            verifyNoInteractions(brave);
        } finally {
            exec.shutdownNow();
        }
    }

    @Test
    void formatInstructionsNeverPenalizeCodeOrTableMemoryInCompressor() throws Exception {
        DynamicContextCompressor compressor = new DynamicContextCompressor(new NovaOrchestrationProperties());
        String filler = java.util.stream.IntStream.range(0, 22)
                .mapToObj(i -> "보조 설명 배경 라인 " + i + " — 일반 동작 참고 기록입니다.")
                .collect(java.util.stream.Collectors.joining("\n"));
        String memory = String.join("\n",
                "Recent turns:",
                "User: CompletableFuture 비동기 예외 처리 코드 핵심만 기억해 줘.",
                "Assistant: exceptionally와 handle 조합입니다.",
                filler,
                "User: 코드 말고 목록으로 설명해줘",
                "Assistant: 1. exceptionally 2. handle 3. whenComplete");

        assertNull(QueryTypeHeuristics.explicitSubjectCorrection("코드 말고 목록으로 설명해줘"));
        assertNull(QueryTypeHeuristics.explicitSubjectCorrection("표 말고 목록으로 설명해줘"));
        String compressed = compressor.compressMemoryForPrompt("CompletableFuture 핵심이 뭐였지?", memory);
        assertTrue(compressed.contains("CompletableFuture"),
                "Format-only instruction '코드 말고 목록으로' must not penalize earlier '코드' assignment line");

        var c1 = new RagEvidenceMetadata("W1", "WEB", "Release appendix", "https://postgresql.org/docs/appendix",
                null, null, null, null, null, null);
        var c2 = new RagEvidenceMetadata("W2", "WEB", "MVCC intro", "https://postgresql.org/docs/mvcc/intro",
                null, null, null, null, null, null);
        var c3 = new RagEvidenceMetadata("W3", "WEB", "MVCC locks", "https://postgresql.org/docs/mvcc/locks",
                null, null, null, null, null, null);
        Method queriesMethod = ChatRelationEvidenceStep.class.getDeclaredMethod(
                "queries", List.class, List.class, Optional.class);
        queriesMethod.setAccessible(true);
        assertTrue(queriesMethod.invoke(null, List.of(c1, c2, c3), List.of("postgresql.org"),
                Optional.of(StrategyHint.PREFER_CORROBORATED_RELATION_ANCHOR)).toString().contains("site:postgresql.org mvcc"));
    }

    @Test
    void quarantinesImmediatelyOnPolicyViolationOrDriftAndIssuesUniqueConcurrentSelectionTokens() throws Exception {
        var evaluator = new ExecutionExperienceEvaluator();
        // Concurrent token uniqueness across 16 parallel callers
        var pool = Executors.newFixedThreadPool(8);
        try {
            var futures = java.util.stream.IntStream.range(0, 16)
                    .mapToObj(i -> pool.submit(() -> evaluator.selectRelationHint(new RecallContext(
                            DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                            false, false, true, false)).orElseThrow().selectionId()))
                    .toList();
            Set<String> uniqueTokens = new java.util.HashSet<>();
            for (var f : futures) {
                uniqueTokens.add(f.get());
            }
            assertEquals(16, uniqueTokens.size(), "Concurrent selections must never collide on selectionId");
        } finally {
            pool.shutdownNow();
        }

        var sel = evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, true, false)).orElseThrow();
        evaluator.observeOutcome(new OutcomeReceipt("run-policy-viol", sel.selectionId(), sel.experienceId(),
                sel.snapshotVersion(), sel.hint(), OutcomeVerdict.FAIL, true, true, 0.0d));
        assertTrue(evaluator.inspectStats(sel.experienceId()).orElseThrow().quarantined());
        assertEquals("policy_or_attribution_boundary_violation",
                evaluator.inspectStats(sel.experienceId()).orElseThrow().quarantineReason());
        assertTrue(evaluator.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, true, false)).isEmpty());

        var evaluator2 = new ExecutionExperienceEvaluator();
        evaluator2.quarantineOnDrift("EXP-CHAT-REL-001", "anchor_sha_mismatch");
        assertTrue(evaluator2.inspectStats("EXP-CHAT-REL-001").orElseThrow().quarantined());
        assertTrue(evaluator2.selectRelationHint(new RecallContext(
                DynamicRagRoute.GRAPH_RAG, DynamicRagRoute.GRAPH_RAG, "multi_hop",
                false, false, true, false)).isEmpty());
    }

    @Test
    void supportsMultiConditionSelectionCounterexampleBlockingAndProgressiveGrowthVerdicts() throws Exception {
        var evaluator = new ExecutionExperienceEvaluator();

        // New EXP-CHAT-ART-005 strategy must be selectable when gap/condition applies, and blocked by counterexample triggers
        var toolSelected = evaluator.selectForCondition(
                "within_turn_readonly_tool_and_artifact_reuse",
                new RecallContext(DynamicRagRoute.HYBRID_AGENTIC_RAG, DynamicRagRoute.HYBRID_AGENTIC_RAG,
                        "explicit_cross_verification", false, false, true, false),
                Set.of());
        assertTrue(toolSelected.isPresent());
        assertEquals(StrategyHint.REUSE_VERIFIED_TOOL_ARTIFACT_WITHIN_TURN, toolSelected.get().hint());

        var blockedByScope = evaluator.selectForCondition(
                "within_turn_readonly_tool_and_artifact_reuse",
                new RecallContext(DynamicRagRoute.HYBRID_AGENTIC_RAG, DynamicRagRoute.HYBRID_AGENTIC_RAG,
                        "explicit_cross_verification", false, false, true, false),
                Set.of("cross_owner_scope_mismatch"));
        assertTrue(blockedByScope.isEmpty());
        assertEquals(Boolean.TRUE, TraceStore.get("uaw.experience.blockedByCounterexample"));

        // Directive §7/§8 anti-overgeneralization rules:
        // 1) One-off low-prior single pass -> EXPERIMENT_KEEP (never globally ADOPTED)
        var oneOffPass = new RuntimeStats(
                1.0d, 0.0d, 0.70d, 1, 0.70d, 0.12d, 0.30d, 0.30d, 0.30d, 0.10d, 0.0d, true, false, "", 0);
        assertEquals(ExecutionExperienceEvaluator.GrowthVerdict.EXPERIMENT_KEEP,
                evaluator.classifyGrowthVerdict(oneOffPass));

        // 2) Mature multi-pass zero-failure high-efficiency -> ADOPTED
        var maturePass = new RuntimeStats(
                4.0d, 0.0d, 0.92d, 4, 0.86d, 0.22d, 0.15d, 0.15d, 0.15d, 0.05d, 0.0d, true, false, "", 0);
        assertEquals(ExecutionExperienceEvaluator.GrowthVerdict.ADOPTED,
                evaluator.classifyGrowthVerdict(maturePass));

        // 3) Single transient failure after 3 passes keeps risk <= 0.40 -> CONDITIONAL_ADOPT (never permanent ban)
        var singleTransientFail = new RuntimeStats(
                3.0d, 1.0d, 0.90d, 4, 0.80d, 0.20d, 0.20d, 0.20d, 0.20d, 0.06d, 0.0d, true, false, "", 0);
        assertEquals(ExecutionExperienceEvaluator.GrowthVerdict.CONDITIONAL_ADOPT,
                evaluator.classifyGrowthVerdict(singleTransientFail));

        // 4) Quarantined entry -> HOLD_QUARANTINED
        var quarantined = new RuntimeStats(
                1.0d, 4.0d, 0.80d, 5, 0.40d, 0.05d, 0.50d, 0.50d, 0.50d, 0.10d, 0.0d, true, true, "failure_risk_exceeded", 0);
        assertEquals(ExecutionExperienceEvaluator.GrowthVerdict.HOLD_QUARANTINED,
                evaluator.classifyGrowthVerdict(quarantined));

        var snapshot = evaluator.exportGrowthSnapshot();
        assertFalse(snapshot.isEmpty());

        var trace = AnswerExecutionTrace.capture(TraceStore.getAll(), null, false, 1L);
        String encoded = trace.encode();
        assertTrue(encoded.length() <= 8_192);
        assertFalse(encoded.contains("EXP-CHAT-ART-005"));
        assertFalse(encoded.contains("CEX-CROSS-SCOPE-CACHE-004"));
    }
}
