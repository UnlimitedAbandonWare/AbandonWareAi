package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.service.rag.fusion.ReciprocalRankFuser;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankGate;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.LongSupplier;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class ChatInitialEvidencePipelineTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void keepsTerminalReserveAfterOptionalSearchAndRerank() throws ReflectiveOperationException {
        long searchDeadlineMs = 4_500L;
        long terminalReserveMs = 5_000L;
        var clock = new AtomicLong();
        var requestBudget = setRequestBudget(searchDeadlineMs + terminalReserveMs, clock);

        var stageAllowance = new AtomicLong(-1L);
        var rerankCalls = new AtomicInteger();
        var evidence = List.of(Content.from("published calibration rotor dimensions"),
                Content.from("published calibration rotor tolerances"));
        var metadata = new HashMap<String, Object>();
        metadata.put("plan.webBudgetMs", searchDeadlineMs);
        var request = hybridWebRequest("calibration rotor specifications", metadata);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess((queries, limit, session, hints) -> {
            stageAllowance.set(TimeBudgetContext.get().remainingMillis());
            clock.addAndGet(TimeUnit.MILLISECONDS.toNanos(searchDeadlineMs));
            return evidence;
        }, null, null, () -> fail("Located candidates do not need web fallback"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                (backend, onnx) -> (query, candidates, limit) -> {
                    rerankCalls.incrementAndGet();
                    clock.addAndGet(TimeUnit.MILLISECONDS.toNanos(250L));
                    return candidates;
                });

        assertEquals(evidence, result.topDocs(), "The terminal phase must keep the candidates already admitted");
        assertAll(
                () -> assertEquals(searchDeadlineMs, stageAllowance.get(), "Search needs an independent deadline"),
                () -> assertEquals(0, rerankCalls.get(), "Optional reranking cannot spend the terminal reserve"),
                () -> assertEquals(terminalReserveMs, requestBudget.remainingMillis(),
                        "Search and reranking must leave time for the terminal phase"));
    }

    @ParameterizedTest
    @CsvSource({"0, 7000", "2000, 5000"})
    void skipsWebSearchWhenOptionalAllowanceIsZero(long planBudgetMs, long requestBudgetMs)
            throws ReflectiveOperationException {
        var requestBudget = setRequestBudget(requestBudgetMs, new AtomicLong());
        var base = hybridWebRequest("calibration rotor specifications",
                new HashMap<>(Map.of("plan.webBudgetMs", planBudgetMs)));
        var priorEvidence = List.of(Content.from("previous calibration evidence"));
        var request = new ChatInitialEvidencePipeline.Request(base.query(), true, true, base.web(), null,
                priorEvidence, base.metadata(), base.signals(), base.hints(), false);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, session, hints) -> fail("hybrid lookup called with zero allowance"),
                query -> fail("analysis lookup called with zero allowance"),
                query -> fail("web lookup called with zero allowance"),
                () -> fail("fallback called with zero allowance"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                (backend, onnx) -> fail("reranker called for one prior passage"));

        assertAll(
                () -> assertSame(priorEvidence, result.fused()),
                () -> assertEquals("skipped_budget_exhausted", TraceStore.get("retrieval.web.admission")),
                () -> assertEquals("budget_exhausted", TraceStore.get("retrieval.web.failureClass")),
                () -> assertNull(TraceStore.get("retrieval.web.admittedCount")),
                () -> assertSame(requestBudget, TimeBudgetContext.get()),
                () -> assertEquals(requestBudgetMs, requestBudget.remainingMillis()));
    }

    @ParameterizedTest
    @CsvSource({"matched,1", "approved,1", "alias,1", "mismatch,0", "scope,0", "disabled,0",
            "emptyApproval,0", "wrongHash,0", "blockedPlan,0", "freshness,0", "unboundProvider,0"})
    void terminalReserveKeepsOnlyAlreadyAdmittedCurrentEvidence(String scenario, int expected)
            throws ReflectiveOperationException {
        var budget = setRequestBudget(5_000L, new AtomicLong());
        String query = "calibration rotor specifications";
        var metadata = new HashMap<String, Object>();
        metadata.put("plan.webBudgetMs", scenario.equals("blockedPlan") ? 0L : 2_000L);
        metadata.put("prefetch.web.query", scenario.equals("mismatch") ? "another query" : query);
        metadata.put("web.chatWorkflowPreparedQueryHash", com.example.lms.util.HashUtil.sha256(
                scenario.equals("wrongHash") ? "different query" : query));
        metadata.put("prefetch.web.snippets", List.of("Calibration rotor specifications https://example.org/spec"));
        if (scenario.equals("scope")) {
            metadata.put("prefetch.web.providerScope", "previous");
            metadata.put("webProviders", "current");
        }
        if (scenario.equals("unboundProvider")) {
            metadata.put("webProviders", "current");
        }
        if (scenario.equals("freshness")) {
            metadata.put("prefetch.web.freshness", "year");
            metadata.put("webFreshness", "day");
        }
        var base = hybridWebRequest(query, metadata);
        base.hints().setAllowWeb(!scenario.equals("disabled"));
        List<Content> approved = switch (scenario) {
            case "approved" -> List.of(Content.from("approved rotor specifications"));
            case "emptyApproval" -> List.of();
            default -> null;
        };
        String finalQuery = scenario.equals("alias") ? "rotor dimensions" : query;
        var planned = scenario.equals("alias") ? java.util.Arrays.asList(null, query) : List.of(query);
        var web = new ChatWebRetrievalStep.Request(finalQuery, planned, 2, 17L, metadata, base.hints(),
                false, approved, false, false);
        var request = new ChatInitialEvidencePipeline.Request(finalQuery, true, false, web, null,
                List.of(), metadata, base.signals(), base.hints(), false);
        var result = ChatInitialEvidencePipeline.run(request, unusedRetrievers(), () -> {}, ignored -> Map.of(),
                () -> 2, (backend, onnx) -> fail("No reranking inside the terminal reserve"));
        assertEquals(expected, result.topDocs().size());
        if (approved != null) assertEquals(approved, result.fused());
        assertEquals("skipped_budget_exhausted", TraceStore.get("retrieval.web.admission"));
        assertNull(TraceStore.get("retrieval.web.admittedCount"));
        assertEquals(5_000L, budget.remainingMillis());
    }

    @Test
    void recordsAdmittedEmptyWebSearchSeparatelyFromBudgetSkip() throws ReflectiveOperationException {
        var clock = new AtomicLong();
        var requestBudget = setRequestBudget(7_000L, clock);
        var request = hybridWebRequest("calibration rotor specifications",
                new HashMap<>(Map.of("plan.webBudgetMs", 2_000L)));
        var lookupCalls = new AtomicInteger();
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess((queries, limit, session, hints) -> {
            lookupCalls.incrementAndGet();
            assertEquals(2_000L, TimeBudgetContext.get().remainingMillis());
            clock.addAndGet(TimeUnit.MILLISECONDS.toNanos(2_000L));
            return List.of();
        }, query -> fail("unexpected analysis lookup"), query -> fail("unexpected web lookup"), () -> false);

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                (backend, onnx) -> fail("reranker called without evidence"));

        assertAll(
                () -> assertEquals(1, lookupCalls.get()),
                () -> assertTrue(result.fused().isEmpty()),
                () -> assertEquals("admitted", TraceStore.get("retrieval.web.admission")),
                () -> assertNull(TraceStore.get("retrieval.web.failureClass")),
                () -> assertEquals(0, TraceStore.get("retrieval.web.admittedCount")),
                () -> assertSame(requestBudget, TimeBudgetContext.get()),
                () -> assertEquals(5_000L, requestBudget.remainingMillis()));
    }

    @Test
    void lowBudgetSkipsScoringWithoutDroppingAnAdmittedComparisonOperand() throws ReflectiveOperationException {
        var clock = new AtomicLong();
        var budget = setRequestBudget(7_079L, clock);
        var first = Content.from("ArrayDeque stores elements in a resizable array.");
        var second = Content.from("LinkedList links neighbouring nodes in both directions.");
        var evidence = List.of(first, Content.from("A queue can hold pending jobs."), second);
        var request = hybridWebRequest("ArrayDeque vs LinkedList",
                new HashMap<>(Map.of("plan.webBudgetMs", 2_000L)));
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess((queries, limit, session, hints) -> {
            clock.addAndGet(TimeUnit.MILLISECONDS.toNanos(2_000L));
            return evidence;
        }, null, null, () -> fail("No fallback needed"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                (backend, onnx) -> fail("No encoder budget"));

        assertEquals("skipped_budget_low", TraceStore.get("rerank"));
        assertEquals(5_079L, budget.remainingMillis());
        assertEquals(List.of(first, second), result.topDocs());
    }

    private static TimeBudget setRequestBudget(long millis, AtomicLong clock) throws ReflectiveOperationException {
        var constructor = TimeBudget.class.getDeclaredConstructor(long.class, LongSupplier.class);
        constructor.setAccessible(true);
        var budget = constructor.newInstance(millis, (LongSupplier) clock::get);
        TimeBudgetContext.set(budget);
        return budget;
    }

    @Test
    void alreadySatisfiedWorkDoesNotStartAnotherOptionalInvocation() {
        var lookupCalls = new AtomicInteger();
        var rankingInputs = new ArrayList<List<Content>>();
        var rankingQueries = new ArrayList<String>();
        var rankingLimits = new ArrayList<Integer>();
        CrossEncoderReranker encoder = (query, candidates, limit) -> {
            rankingQueries.add(query);
            rankingInputs.add(List.copyOf(candidates));
            rankingLimits.add(limit);
            return List.copyOf(candidates);
        };
        var gate = mock(RerankGate.class);
        when(gate.shouldRerank(anyList())).thenReturn(true);
        var evidence = List.of(Content.from("Atlas mount supports eighty kilograms"),
                Content.from("Orion mount supports sixty kilograms"));
        var hybrid = new HybridRetriever(null, gate, null, (query, output) -> output.addAll(evidence),
                new ReciprocalRankFuser(), null, null, null, null, null, null, null, null, null,
                null, null, null, null, null, null, null, null);
        ReflectionTestUtils.setField(hybrid, "rerankers", Map.of("embeddingCrossEncoderReranker", encoder));
        var metadata = new HashMap<String, Object>(Map.of(
                "enableCrossEncoder", "true", "rerank.backend", "embedding-model",
                "rerank.ce.topK", 2, "rerank.topK", 2));
        var request = hybridWebRequest("Compare Atlas and Orion mount payload limits", metadata);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess((queries, limit, session, hints) -> {
            lookupCalls.incrementAndGet();
            return hybrid.retrieveAll(queries, limit, session, hints);
        }, null, null, () -> fail("Both comparison operands are already covered"));

        try {
            var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                    (backend, onnx) -> encoder);
            assertEquals(1, lookupCalls.get(), "The complex comparison needs one hybrid retrieval");
            assertEquals(2, result.topDocs().size());
            for (Content source : evidence) {
                assertTrue(result.topDocs().stream().anyMatch(doc ->
                        doc.textSegment().text().equals(source.textSegment().text())));
            }
            assertFalse(rankingInputs.isEmpty(), "The complex comparison needs one scoring pass");
            assertTrue(rankingInputs.stream().allMatch(rankingInputs.get(0)::equals));
            assertTrue(rankingQueries.stream().allMatch(request.query()::equals));
            assertTrue(rankingLimits.stream().allMatch(limit -> limit == 2));
            assertEquals(1, rankingInputs.size(), "The same encoder, candidate list and keep limit need one scoring pass");
        } finally {
            ReflectionTestUtils.invokeMethod(hybrid, "shutdownRetrievalExecutor");
        }
    }

    private static ChatInitialEvidencePipeline.Request hybridWebRequest(String query, Map<String, Object> metadata) {
        var hints = OrchestrationHints.builder().allowWeb(true).allowRag(true).enableCrossEncoder(true).build();
        var web = new ChatWebRetrievalStep.Request(query, List.of(query), 2, 17L,
                metadata, hints, false, null, false, false);
        return new ChatInitialEvidencePipeline.Request(query, true, false, web, null, List.of(),
                metadata, signals(), hints, false);
    }

    @ParameterizedTest
    @ValueSource(booleans = {true, false})
    void reusedEvidenceSkipsBothRetrievalAndReranker(boolean webEnabled) {
        var evidence = List.of(Content.from("previous answer evidence"));
        var request = new ChatInitialEvidencePipeline.Request("compare previous evidence", webEnabled, true,
                null, null, evidence, null, signals(), null, false);

        var result = ChatInitialEvidencePipeline.run(request, unusedRetrievers(), () -> {},
                query -> Map.of(), () -> 1, (backend, onnx) -> fail("reranker called on prior evidence"));

        assertSame(evidence, result.fused());
        assertEquals(evidence, result.topDocs());
        assertFalse(result.ragOnlyCompleted());
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void ragOnlyRetrievalFeedsTheSameMetadataIntoRanking(boolean multipleCandidates) {
        var calls = new ArrayList<String>();
        var first = Content.from("first scoped document");
        var second = Content.from("second scoped document");
        var evidence = multipleCandidates ? List.of(first, second) : List.of(first);
        var rag = new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "fixture", null, 0.70d);
        var request = new ChatInitialEvidencePipeline.Request("rank this document", false, false,
                null, rag, List.of(), null, signals(), null, false);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> {
                    calls.add("retrieve");
                    assertEquals("false", metadata.get("allowWeb"));
                    assertEquals(0.70d, metadata.get("vecMinScore"));
                    metadata.put("rerank.topK", 1);
                    return evidence;
                }, null, null, () -> fail("RAG-only request asked for web fallback"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> calls.add("cancel-check"),
                query -> {
                    calls.add("rules");
                    return Map.of();
                }, () -> {
                    calls.add("default-keep");
                    return 4;
                }, (backend, onnx) -> {
                    assertTrue(multipleCandidates, "A singleton must bypass the reranker");
                    calls.add("select-reranker");
                    return (query, documents, limit) -> {
                        calls.add("rerank");
                        assertEquals(request.query(), query);
                        assertEquals(evidence, documents);
                        assertEquals(1, limit);
                        return List.of(second);
                    };
                });

        var expectedCalls = new ArrayList<>(List.of("cancel-check", "retrieve", "cancel-check", "rules", "default-keep"));
        if (multipleCandidates) {
            expectedCalls.addAll(List.of("select-reranker", "rerank"));
        }
        assertEquals(expectedCalls, calls);
        assertTrue(result.ragOnlyCompleted());
        assertEquals(1, result.keepN());
        assertEquals(List.of(multipleCandidates ? second : first), result.topDocs());
        assertEquals(1, result.metadata().get("rerank.topK"));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void ragOnlyRetrievalPreservesAnExplicitRerankVeto(boolean planDisable) {
        var evidence = List.of(Content.from("first evidence"), Content.from("second evidence"));
        var rag = new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "fixture", null);
        var request = new ChatInitialEvidencePipeline.Request("rank this document", false, false,
                null, rag, List.of(), planDisable ? null : Map.of("rerank.crossEncoder.enabled", false),
                signals(), null, planDisable);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> evidence,
                null, null, () -> fail("RAG-only request asked for web fallback"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {},
                query -> Map.of(), () -> 1,
                (backend, onnx) -> fail("explicit disable must bypass the reranker"));

        assertTrue(result.ragOnlyCompleted());
        assertEquals(evidence.subList(0, 1), result.topDocs());
        assertEquals(Boolean.FALSE, result.rerankKnobs().crossEncoderEnabled());
    }

    @Test
    void cancellationBetweenRetrievalAndRankingDoesNotRunRulesOrReranker() {
        var cancellation = new CancellationException("pipeline cancelled");
        var metadata = new HashMap<String, Object>();
        var request = new ChatInitialEvidencePipeline.Request("fixture", false, false,
                null, null, List.of(), metadata, null, null, false);

        assertSame(cancellation, assertThrows(CancellationException.class,
                () -> ChatInitialEvidencePipeline.run(request, unusedRetrievers(), () -> { throw cancellation; },
                        query -> fail("rules called for a cancelled request"),
                        () -> fail("ranking options called for a cancelled request"),
                        (backend, onnx) -> fail("reranker called for a cancelled request"))));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void identityReservationAppliesOnlyToFreshWebEvidence(boolean webEnabled) {
        String question = "Rovexa가 뭐냐?";
        Content first = Content.from("First general document");
        Content second = Content.from("Second general document");
        Content discussion = Content.from(TextSegment.from("Rovexa가 논란의 대상이 됐다는 게시물",
                Metadata.from(Map.of("title", "Rovexa 논란", "url", "https://forum.example/thread"))));
        Content profile = Content.from(TextSegment.from("Rovexa is a synthetic project.",
                Metadata.from(Map.of("title", "Rovexa", "url", "https://rovexa.example/profile"))));
        List<Content> evidence = List.of(first, second, discussion, profile);
        Map<String, Object> metadata = new HashMap<>(Map.of("rerank.ce.topK", 2));
        var web = webEnabled
                ? new ChatWebRetrievalStep.Request(question, List.of(question), 4, 17L,
                        metadata, null, false, evidence, false, false)
                : null;
        var rag = webEnabled ? null
                : new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "fixture", null);
        var request = new ChatInitialEvidencePipeline.Request(question, webEnabled, false, web, rag,
                List.of(), metadata, signals(), null, false);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, session, hints) -> {
                    hints.put("rerank.ce.topK", 2);
                    return evidence;
                },
                null, null, () -> fail("Optional web fallback must not be needed"));
        List<Content> expected = List.of(first, webEnabled ? profile : second);

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                (backend, onnx) -> (query, candidates, limit) -> {
                    assertEquals(expected, candidates);
                    return List.of();
                });

        assertEquals(expected, result.topDocs());
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }

    private static ChatInitialEvidencePipeline.RetrievalAccess unusedRetrievers() {
        return new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> fail("retrieval unexpectedly invoked"),
                null, null, () -> fail("web fallback unexpectedly invoked"));
    }
}
