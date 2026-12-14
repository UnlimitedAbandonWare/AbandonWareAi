package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.domain.enums.ExecutionMode;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.SelfAskSearchBudget;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class ChatWebRetrievalStepTest {
    private static final List<Content> FOUND = List.of(Content.from("synthetic evidence"));

    @AfterEach
    void clearTrace() {
        TimeBudgetContext.clear();
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void opensAnExplicitPublisherDocumentBeforeDispatchingAnIndexQuery() {
        String question = "Use https://www.nist.gov/pml/data to answer from the official document.";
        var metadata = Map.<String, Object>of("webBudgetMs", 2_500L);
        var retriever = mock(WebSearchRetriever.class);
        var document = webPassage("Official measurement data", "https://www.nist.gov/pml/data");
        when(retriever.fetchRequestedOfficialDocument(question, 2_500L, metadata)).thenReturn(document);

        var result = ChatWebRetrievalStep.run(request(question, false, null, false, metadata),
                (q, k, s, m) -> fail("index search should not precede the requested document"),
                q -> fail("analyze"), retriever, () -> false);

        assertEquals(List.of(document), result);
        verify(retriever).fetchRequestedOfficialDocument(question, 2_500L, metadata);
    }

    @Test
    void skipsUnboundIndexSnippetWhenSelectedDocumentReadWasUnavailable() {
        String question = "https://docs.example.org/guide 분석";
        var retriever = mock(WebSearchRetriever.class);
        var unrelated = webPassage("Search snippet", "https://example.net/index-summary");
        var result = ChatWebRetrievalStep.run(request(question, false, null, false, Map.of()),
                (q, k, s, m) -> List.of(unrelated), null, retriever, () -> false);
        assertEquals(List.of(), result);
    }

    @Test
    void exactOriginUsesManagedBudgetAndKeepsExplicitPlanCeiling() {
        String question = "Use https://www.nist.gov/pml/data to answer from the official document.";
        var document = webPassage("Official measurement data", "https://www.nist.gov/pml/data");
        var defaultPlan = Map.<String, Object>of("searchMode", "AUTO", "webBudgetMs", 600L);
        var cappedPlan = Map.<String, Object>of("searchMode", "AUTO", "webBudgetMs", 600L, "plan.webBudgetMs", 1_100L);
        TimeBudgetContext.set(new TimeBudget(12_000L));
        for (var metadata : List.of(defaultPlan, cappedPlan)) {
            var retriever = mock(WebSearchRetriever.class);
            long expected = metadata.containsKey("plan.webBudgetMs") ? 1_100L : 2_500L;
            when(retriever.fetchRequestedOfficialDocument(question, expected, metadata)).thenReturn(document);

            var result = ChatWebRetrievalStep.run(request(question, false, null, false, metadata),
                    (q, k, s, m) -> fail("index search should not precede the requested document"),
                    q -> fail("analyze"), retriever, () -> false);

            assertEquals(List.of(document), result);
            verify(retriever).fetchRequestedOfficialDocument(question, expected, metadata);
        }
    }

    @Test
    void acceptedExactOriginWithoutDeadlineUsesBoundedDocumentWait() {
        String question = "Use https://www.nist.gov/pml/data to answer from the official document.";
        var document = webPassage("Official measurement data", "https://www.nist.gov/pml/data");
        var metadata = Map.<String, Object>of("searchMode", "AUTO", "webBudgetMs", 600L);
        var capped = Map.<String, Object>of("searchMode", "AUTO", "webBudgetMs", 600L, "plan.webBudgetMs", 1_100L);
        var retriever = mock(WebSearchRetriever.class);
        when(retriever.fetchRequestedOfficialDocument(question, 2_500L, metadata)).thenReturn(document);
        when(retriever.fetchRequestedOfficialDocument(question, 1_100L, capped)).thenReturn(document);

        try (var ignored = ChatRunExecutionContext.bind(mock(ChatRunExecutionContext.class))) {
            for (var plan : List.of(metadata, capped)) {
                var result = ChatWebRetrievalStep.run(request(question, false, null, false, plan),
                        (q, k, s, m) -> fail("index search should not precede the requested document"),
                        q -> fail("analyze"), retriever, () -> false);
                assertEquals(List.of(document), result);
            }
        }
        verify(retriever).fetchRequestedOfficialDocument(question, 2_500L, metadata);
        verify(retriever).fetchRequestedOfficialDocument(question, 1_100L, capped);
    }

    @Test
    void lowBudgetSkipsAllSearchWork() {
        var request = request(true, null, false, Map.of());
        var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"),
                query -> fail("analyze"), query -> fail("web"), () -> fail("optional fallback"));
        assertEquals(List.of(), result);
        assertEquals("request_budget_low", TraceStore.get("retrieval.preLlm.heavyRetrieval.skipReason"));
    }

    @Test
    void approvedEmptyResultOwnsWebAndSuppressesFallback() {
        List<Content> approved = List.of();
        var result = ChatWebRetrievalStep.run(request(false, approved, false, Map.of()),
                (q, k, s, m) -> fail("hybrid"), query -> fail("analyze"),
                query -> fail("web"), () -> fail("optional fallback"));
        assertSame(approved, result);
    }

    @Test
    void lightPrefetchRetainsMetadataAndBypassesHybrid() {
        var result = ChatWebRetrievalStep.run(request(false, null, true,
                        Map.of("prefetch.web.snippets", List.of("Evidence https://example.com/source"))),
                (q, k, s, m) -> fail("hybrid"), query -> fail("analyze"),
                query -> fail("web"), () -> fail("optional fallback"));
        assertEquals(1, result.size());
        assertEquals("https://example.com/source", result.get(0).textSegment().metadata().getString("url"));
        assertEquals(true, TraceStore.get("search.mode.lightPrefetch.hybridBypass"));
    }

    @Test
    void matchingStructuredPrefetchReusesUrlTitleAndLaneMetadata() {
        String query = "sensor battery capacity";
        Map<String, Object> segment = Map.of(
                "text", "Sensor battery capacity is 1200 mAh.",
                "metadata", Map.of(
                        "url", "https://example.org/spec",
                        "title", "Sensor specification",
                        "retrieval_lane", "controller_prefetch"));
        var metadata = validPrefetchMetadata(query, List.of(Map.of("textSegment", segment)));
        var result = ChatWebRetrievalStep.run(request(query, false, null, false, metadata),
                (q, k, s, m) -> fail("hybrid"), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertEquals(1, result.size());
        var stored = result.get(0).textSegment().metadata().toMap();
        assertEquals("https://example.org/spec", stored.get("url"));
        assertEquals("Sensor specification", stored.get("title"));
        assertEquals("controller_prefetch", stored.get("retrieval_lane"));
    }

    @Test
    void strictStructuredPrefetchKeepsBodyLocatorAndMetadata() {
        String query = "sensor battery capacity";
        Map<String, Object> structured = Map.of(
                "snippet", "Battery evidence see https://example.net/manual for details.",
                "title", "Battery manual",
                "retrieval_lane", "controller_prefetch");
        var metadata = validPrefetchMetadata(query, List.of(structured));
        metadata.put("webProviders", metadata.get("prefetch.web.providerScope"));
        metadata.put("webFilterScope", metadata.get("prefetch.web.filterScope"));
        var result = ChatWebRetrievalStep.run(request(query, false, null, false, metadata),
                (q, k, s, m) -> fail("hybrid"), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertEquals(1, result.size());
        var stored = result.get(0).textSegment().metadata().toMap();
        assertEquals("https://example.net/manual", stored.get("url"));
        assertEquals("Battery manual", stored.get("title"));
        assertEquals("controller_prefetch", stored.get("retrieval_lane"));
    }

    @Test
    void terminalAttemptSurvivesRealRetrievalAndPreventsRetryAndFanout() {
        for (String lane : List.of("web.naver.filter.runs", "web.brave.attempt.runs",
                "web.openai.attempt.runs", "web.exa.runs")) {
            for (int status : List.of(401, 403, 429)) {
                TraceStore.clear();
                var provider = mock(WebSearchProvider.class);
                var supplemental = mock(com.acme.aicore.adapters.search.CachedWebSearch.class);
                var retriever = new WebSearchRetriever(provider, supplemental, null, null, null, null, null);
                var calls = new AtomicInteger();
                when(provider.search(any(), org.mockito.ArgumentMatchers.anyInt())).thenAnswer(call -> {
                    calls.incrementAndGet();
                    TraceStore.put(lane, List.of(Map.of("httpStatus", status == 403 ? "403" : status)));
                    TraceStore.put("web.await.events.nonOk.count", 1L);
                    return List.of();
                });
                var query = QueryUtils.buildQuery("sensor battery capacity", 42L, null,
                        Map.of("webTopK", 4, "webBudgetMs", 3000));
                assertTrue(retriever.retrieve(query).isEmpty());
                assertEquals(1, calls.get(), lane + " " + status);
                verifyNoInteractions(supplemental);
                assertEquals(status == 429 ? "rate_limit" : "auth_or_config", TraceStore.get("webSearch.failureClass"));
                var contract = new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false);
                assertEquals(ChatWorkflow.LaneOutcome.FAILED,
                        ChatWorkflow.currentRetrievalLaneReceipts(null, contract, List.of()).web());
            }
        }
    }

    @Test
    void terminalReceiptArrivingDuringRetryDecisionStopsTheNextCall() {
        for (int status : List.of(401, 403, 429)) {
            // Deliver another lane's receipt after the post-call check, without timing a real thread.
            TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<String, Object>() {
                @Override
                public Object get(Object key) {
                    Object value = super.get(key);
                    if ("web.await.events.nonOk.count".equals(key) && Long.valueOf(1L).equals(value)) {
                        putIfAbsent("web.exa.runs", List.of(Map.of("httpStatus", status)));
                    }
                    return value;
                }
            });
            var provider = mock(WebSearchProvider.class);
            var calls = new AtomicInteger();
            when(provider.search(any(), org.mockito.ArgumentMatchers.anyInt())).thenAnswer(call -> {
                calls.incrementAndGet();
                TraceStore.put("web.await.events.nonOk.count", 1L);
                return List.of();
            });
            var retriever = new WebSearchRetriever(provider, null, null, null, null, null, null);
            var query = QueryUtils.buildQuery("sensor battery capacity", 42L, null,
                    Map.of("webTopK", 4, "webBudgetMs", 3000));
            assertTrue(retriever.retrieve(query).isEmpty());
            assertTrue(WebSearchRetriever.hasTerminalProviderReceipt());
            assertEquals(1, calls.get(), "HTTP " + status);
            assertEquals(1, TraceStore.getLong("webSearch.providerAttempts"));
            assertEquals(status == 429 ? "rate_limit" : "auth_or_config", TraceStore.get("webSearch.failureClass"));
        }
    }

    @Test
    void earlierTerminalAttemptStopsNewSearchButNotAnIndependentEmptyRequest() {
        var provider = mock(WebSearchProvider.class);
        var retriever = new WebSearchRetriever(provider, null, null, null, null, null, null);
        var query = QueryUtils.buildQuery("sensor battery capacity", 42L, null, Map.of("webTopK", 4));
        TraceStore.put("web.exa.runs", List.of(Map.of("httpStatus", 429)));
        assertTrue(retriever.retrieve(query).isEmpty());
        verifyNoInteractions(provider);
        assertEquals("rate_limit", TraceStore.get("webSearch.failureClass"));

        TraceStore.clear();
        TraceStore.put("web.exa.runs", List.of(Map.of("httpStatus", 200)));
        assertTrue(retriever.retrieve(query).isEmpty());
        verify(provider).search(any(), org.mockito.ArgumentMatchers.anyInt());
        assertEquals("provider_empty", TraceStore.get("webSearch.failureClass"));
    }

    @Test
    void restoredTerminalAttemptReachesReleaseWithoutCallingWebAgain() {
        TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", 429)));
        var request = new ChatWebRetrievalStep.Request("battery", List.of("battery"), 4, 42L,
                Map.of("rag.dynamic.route", DynamicRagRoute.WEB_SEARCH_RAG),
                OrchestrationHints.builder().allowWeb(true).build(), false, null, true, false);
        var hits = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"),
                q -> fail("analyze"), q -> fail("web"), () -> true);
        assertTrue(hits.isEmpty());
        assertEquals("rate_limit", TraceStore.get("webSearch.failureClass"));
        var contract = new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false);
        assertEquals(ChatWorkflow.LaneOutcome.FAILED,
                ChatWorkflow.currentRetrievalLaneReceipts(null, contract, List.of()).web());
    }

    @Test
    void terminalAttemptDoesNotDiscardUsableEvidenceFromTheSameLookup() {
        var provider = mock(WebSearchProvider.class);
        var supplemental = mock(com.acme.aicore.adapters.search.CachedWebSearch.class);
        var retriever = new WebSearchRetriever(provider, supplemental, null, null, null, null, null);
        when(provider.search(any(), org.mockito.ArgumentMatchers.anyInt())).thenAnswer(call -> {
            TraceStore.put("web.naver.filter.runs", List.of(Map.of("httpStatus", 403)));
            return List.of("Sensor battery capacity is 1200 mAh according to its published specifications.\n"
                    + "URL: https://example.org/spec");
        });
        var hits = retriever.retrieve(QueryUtils.buildQuery("sensor battery capacity", 42L, null, Map.of("webTopK", 4)));
        assertEquals(1, hits.size());
        verify(provider).search(any(), org.mockito.ArgumentMatchers.anyInt());
        verifyNoInteractions(supplemental);
        var contract = new ChatWorkflow.RetrievalReleaseContract(true, true, false, true, false, false);
        assertEquals(ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.currentRetrievalLaneReceipts(null, contract, List.of()).web());
    }

    @Test
    void terminalProviderReceiptStopsRemainingBranchesAndRetainsEvidence() {
        String question = "Sensor battery capacity";
        var request = new ChatWebRetrievalStep.Request(question, List.of(question, "Sensor battery voltage"),
                9, 42L, Map.of("rag.dynamic.route", DynamicRagRoute.WEB_SEARCH_RAG),
                OrchestrationHints.builder().allowWeb(true).build(), false, null, true, false);

        for (int status : List.of(200, 401, 403, 429)) {
            TraceStore.clear();
            var calls = new AtomicInteger();
            var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), null, q -> {
                if (calls.incrementAndGet() == 1) {
                    TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", status)));
                    return FOUND;
                }
                return List.of(Content.from("second branch evidence"));
            }, () -> false);

            int expected = status == 200 ? 2 : 1;
            assertEquals(expected, calls.get(), "provider receipt " + status);
            assertEquals(expected, result.size(), "retained result count for receipt " + status);
            assertSame(FOUND.get(0), result.get(0));
        }
    }

    @Test
    void standardSearchOnlyFollowsAnalyzeWhenReceiptIsNonterminal() {
        String question = "Sensor battery capacity";
        var request = new ChatWebRetrievalStep.Request(question, List.of(question), 9, 42L,
                Map.of("rag.dynamic.route", DynamicRagRoute.WEB_SEARCH_RAG, "searchMode", "FORCE_DEEP"),
                OrchestrationHints.builder().allowWeb(true).build(), false, null, true, false);

        for (int status : List.of(200, 401, 403, 429)) {
            TraceStore.clear();
            var standardCalls = new AtomicInteger();
            var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> {
                TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", status)));
                return List.of();
            }, q -> {
                standardCalls.incrementAndGet();
                return FOUND;
            }, () -> false);

            int expected = status == 200 ? 1 : 0;
            assertEquals(expected, standardCalls.get(), "provider receipt " + status);
            assertEquals(expected, result.size());
        }
    }

    @Test
    void logicallyEquivalentButInexactQueryDoesNotReusePrefetch() {
        String prepared = "Sensor   battery capacity";
        var metadata = validPrefetchMetadata(prepared,
                List.of("Sensor battery evidence\nURL: https://example.org/spec"));
        metadata.put("webProviders", metadata.get("prefetch.web.providerScope"));
        metadata.put("webFilterScope", metadata.get("prefetch.web.filterScope"));
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var request = new ChatWebRetrievalStep.Request("sensor battery capacity",
                List.of("sensor battery capacity"), 9, 42L, metadata, hints,
                false, null, false, false);
        var result = ChatWebRetrievalStep.run(request,
                (q, k, s, m) -> List.of(), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertTrue(result.isEmpty());
    }

    @Test
    void providerFilterAndFreshnessScopeMismatchRejectsPrefetchReuse() {
        for (String scope : List.of("provider", "filter", "freshness")) {
            String query = "sensor battery capacity";
            var metadata = validPrefetchMetadata(query,
                    List.of("Sensor battery evidence\nURL: https://example.org/spec"));
            switch (scope) {
                case "provider" -> metadata.put("webProviders", List.of("BRAVE"));
                case "filter" -> metadata.put("webFilterScope", "changing");
                case "freshness" -> metadata.put("webFreshness", "day");
                default -> throw new IllegalArgumentException(scope);
            }
            var result = ChatWebRetrievalStep.run(request(false, null, false, metadata),
                    (q, k, s, m) -> List.of(), queryObj -> fail("analyze"),
                    queryObj -> fail("web"), () -> false);
            assertTrue(result.isEmpty(), scope + " scope mismatch must not reuse prefetch");
            TraceStore.clear();
        }
    }

    @Test
    void allowWebFalseRejectsPrefetchReuse() {
        String query = "query";
        var metadata = validPrefetchMetadata(query,
                List.of("Reusable evidence\nURL: https://example.org/spec"));
        metadata.put("webProviders", metadata.get("prefetch.web.providerScope"));
        metadata.put("webFilterScope", metadata.get("prefetch.web.filterScope"));
        var hints = OrchestrationHints.builder().allowWeb(false).build();
        var request = new ChatWebRetrievalStep.Request(query, List.of(query), 9, 42L, metadata, hints,
                false, null, true, false);
        var result = ChatWebRetrievalStep.run(request,
                (q, k, s, m) -> fail("hybrid"), queryObj -> fail("analyze"),
                queryObj -> fail("web"), () -> false);
        assertTrue(result.isEmpty());
        assertEquals("allowWeb=false", TraceStore.get("retrieval.web.skipped.reason"));
    }

    @Test
    void emptyHybridUsesWebFallbackOnceIfAnswerReserveAllowsIt() {
        var calls = new AtomicInteger();
        var result = ChatWebRetrievalStep.run(request(false, null, false, Map.of()),
                (q, k, s, m) -> {
                    assertEquals(List.of("query"), q);
                    assertEquals(9, k);
                    assertEquals(42L, s);
                    return List.of();
                }, query -> fail("analyze"), query -> {
                    calls.incrementAndGet();
                    assertEquals("query", query.text());
                    return FOUND;
                }, () -> true);
        assertSame(FOUND, result);
        assertEquals(1, calls.get());
    }

    @Test
    void emptyWebOnlyLookupDoesNotRepeatTheSameSearch() {
        var calls = new AtomicInteger();
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var request = new ChatWebRetrievalStep.Request("query", List.of("query"), 9, 42L, Map.of(), hints,
                false, null, true, false);
        var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"),
                query -> fail("analyze"), query -> {
                    calls.incrementAndGet();
                    assertEquals("query", query.text());
                    return List.of();
                }, () -> true);
        assertEquals(List.of(), result);
        assertEquals(1, calls.get());
    }

    @Test
    void comparisonWithSeveralSameSidePrefetchHitsSearchesTheMissingSide() {
        assertComparisonRetrieval(3, 4, false);
    }

    @Test
    void complementaryResultSurvivesAFullPrefetchPool() {
        assertComparisonRetrieval(2, 2, false);
    }

    @Test
    void complementaryResultKeepsTheCoveredOperandBeforeAnUnrelatedPrefetchHit() {
        assertComparisonRetrieval(2, 2, true);
    }

    private static void assertComparisonRetrieval(int prefetchCount, int limit, boolean firstHitUnrelated) {
        String query = "원신에서 스커크가 좋냐? 베스나가 좋냐?";
        String missingSide = "원신 베스나";
        var snippets = java.util.stream.IntStream.range(0, prefetchCount)
                .mapToObj(i -> Map.of("snippet", firstHitUnrelated && i == 0 ? "원신 전투와 추천 장비 안내입니다."
                                : "원신에서 스커크가 활약하는 조건과 팀 구성입니다.",
                        "url", "https://example.org/first-" + i)).toList();
        var metadata = validPrefetchMetadata(query, snippets);
        metadata.put("rag.dynamic.route", DynamicRagRoute.WEB_SEARCH_RAG);
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var request = new ChatWebRetrievalStep.Request(query, List.of(query, missingSide), limit, 42L, metadata,
                hints, false, null, true, false);
        var fresh = Content.from(TextSegment.from("원신에서 베스나 이름을 확인할 조사 자료입니다.",
                Metadata.from(Map.of("url", "https://example.org/second"))));
        var queries = new java.util.ArrayList<String>();

        var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"), q -> {
            queries.add(q.text());
            return List.of(fresh);
        }, () -> false);

        assertEquals(List.of(missingSide), queries);
        assertEquals(limit, docs.size());
        assertTrue(docs.contains(fresh));
        assertTrue(docs.stream().anyMatch(doc -> doc.textSegment().text().contains("스커크")));
    }

    @Test
    void singlePlannedComparisonSearchesOnlyTheMissingOperand() {
        var request = singlePlannedComparison(false, false, null, false);
        TimeBudgetContext.set(new TimeBudget(20_000L));
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(request.query()));
        var calls = new AtomicInteger();
        var fresh = comparisonComplement();
        var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"), q -> {
            calls.incrementAndGet();
            assertEquals("원신 베스나", q.text());
            assertEquals(42L, QueryUtils.sessionId(q));
            assertEquals(1_200L, QueryUtils.metadata(q).get("webBudgetMs"));
            return List.of(fresh);
        }, () -> true);

        assertEquals(1, calls.get());
        assertEquals(2, docs.size());
        assertTrue(docs.get(0).textSegment().text().contains("스커크"));
        assertSame(fresh, docs.get(1));
        assertEquals("recovered", TraceStore.get("rag.dynamic.comparisonGapSearch"));
    }

    @Test
    void firstSearchWithOneComparisonOperandSearchesOnlyForTheOther() {
        var request = singlePlannedComparison(false, false, null, false);
        request.metadata().remove("prefetch.web.snippets");
        var first = webPassage("원신에서 스커크의 기술을 설명합니다.", "https://example.org/first");
        var second = comparisonComplement();
        var queries = new java.util.ArrayList<String>();
        TimeBudgetContext.set(new TimeBudget(20_000L));
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(request.query()));

        var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"), q -> {
            queries.add(q.text());
            return List.of(queries.size() == 1 ? first : second);
        }, () -> true);

        assertEquals(List.of(request.query(), "원신 베스나"), queries);
        assertEquals(List.of(first, second), docs);
        assertEquals("recovered", TraceStore.get("rag.dynamic.comparisonGapSearch"));
    }

    @Test
    void firstSearchDoesNotSupplementOneOperandAfterTerminalProviderReceipt() {
        for (int status : List.of(401, 403, 429)) {
            var request = singlePlannedComparison(false, false, null, false);
            request.metadata().remove("prefetch.web.snippets");
            var first = webPassage("원신에서 스커크의 기술을 설명합니다.", "https://example.org/first");
            TimeBudgetContext.set(new TimeBudget(20_000L));
            SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);

            var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"), q -> {
                assertEquals(request.query(), q.text());
                TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", status)));
                return List.of(first);
            }, () -> true);

            assertEquals(List.of(first), docs);
            clearTrace();
        }
    }

    @Test
    void firstAnalyzeSearchKeepsPartialEvidenceWithoutReplayingTerminalFailures() {
        for (String stage : List.of("plannedSearch", "partialSearch", "fallbackSearch")) {
            for (String failure : List.of("auth_failure", "rate_limited")) {
                var request = singlePlannedComparison(false, false, null, false);
                request.metadata().remove("prefetch.web.snippets");
                request.metadata().put("enableAnalyze", true);
                var first = webPassage("원신에서 스커크의 기술을 설명합니다.", "https://example.org/first");
                TimeBudgetContext.set(new TimeBudget(20_000L));
                SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);

                var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> {
                    assertEquals(request.query(), q.text());
                    TraceStore.put("web.analyze." + stage + ".failureReason", failure);
                    return List.of(first);
                }, q -> fail("Terminal Analyze receipt must stop the supplemental search"), () -> true);

                assertEquals(List.of(first), docs);
                assertEquals("search_policy", TraceStore.get("rag.dynamic.comparisonGapSearch"));
                clearTrace();
            }
        }
    }

    @Test
    void singlePlannedComparisonKeepsEvidenceWhenOptionalSearchReturnsNothing() {
        var request = singlePlannedComparison(false, false, null, false);
        TimeBudgetContext.set(new TimeBudget(20_000L));
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        var calls = new AtomicInteger();

        var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"), q -> {
            calls.incrementAndGet();
            return List.of();
        }, () -> true);

        assertEquals(1, calls.get());
        assertEquals(2, docs.size());
        assertEquals("no_complement", TraceStore.get("rag.dynamic.comparisonGapSearch"));
    }

    @Test
    void singlePlannedComparisonPreservesPrefetchWithoutOptionalOrViableBudget() {
        for (String reason : List.of("complete", "optional", "deadline", "low_budget", "light", "strict", "strike",
                "pinned", "rate_limit")) {
            TimeBudgetContext.set(new TimeBudget("deadline".equals(reason) ? 5_100L : 20_000L));
            SelfAskSearchBudget.beginRequest("strike".equals(reason) ? ExecutionMode.STRIKE : ExecutionMode.AUTO);
            if ("strict".equals(reason)) {
                var guard = GuardContext.defaultContext();
                guard.setOfficialOnly(true);
                GuardContextHolder.set(guard);
            }
            if ("rate_limit".equals(reason)) TraceStore.put("web.hardDown", true);
            var request = singlePlannedComparison("low_budget".equals(reason), "light".equals(reason), null,
                    "complete".equals(reason));
            if ("pinned".equals(reason)) {
                request.metadata().put("webProviders", List.of("BRAVE"));
                request.metadata().put("prefetch.web.providerScope", "brave");
            }

            var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"),
                    q -> fail(reason + " made an extra search"), () -> !"optional".equals(reason));

            assertEquals(2, docs.size(), reason);
            clearTrace();
        }
    }

    @Test
    void singlePlannedComparisonDoesNotSupplementAnApprovedOrForeignSupplier() {
        TimeBudgetContext.set(new TimeBudget(20_000L));
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        var approved = List.of(comparisonComplement());
        var request = singlePlannedComparison(false, false, approved, false);
        var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"),
                q -> fail("approved source changed"), () -> fail("optional fallback"));
        assertSame(approved, docs);

        var foreign = singlePlannedComparison(false, false, null, false);
        foreign.metadata().put("prefetch.web.providerScope", "brave");
        var queries = new java.util.ArrayList<String>();
        var foreignDocs = ChatWebRetrievalStep.run(foreign, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"), q -> {
            queries.add(q.text());
            return FOUND;
        }, () -> fail("optional fallback"));
        assertEquals(List.of(foreign.query()), queries);
        assertEquals(FOUND, foreignDocs);
    }

    @Test
    void authorityGapRecoversOneExactOfficialOperandAndKeepsTheOther() {
        assertComparisonAuthorityRecovery(true, true, true, true, false, null);
    }

    @Test
    void authorityGapCanRecoverAfterAnActualPrimarySearch() {
        assertComparisonAuthorityRecovery(true, true, true, true, true, null);
    }

    @Test
    void authorityGapRejectsNonOfficialSupplement() {
        assertComparisonAuthorityRecovery(true, false, true, true, false, null);
    }

    @Test
    void authorityGapDoesNotSearchAfterAuthenticationOrRateLimit() {
        for (int status : List.of(401, 403, 429)) {
            assertComparisonAuthorityRecovery(false, true, true, true, false, status);
            clearTrace();
        }
    }

    @Test
    void authorityGapRequiresSpeculationSignalAndOptionalBudget() {
        assertComparisonAuthorityRecovery(false, true, false, true, false, null);
        clearTrace();
        assertComparisonAuthorityRecovery(false, true, true, false, false, null);
    }

    private static void assertComparisonAuthorityRecovery(boolean shouldSearch, boolean officialResult,
            boolean uncertain, boolean optional, boolean useFreshPrimary, Integer terminalHttpStatus) {
        var request = singlePlannedComparison(false, false, null, true);
        String officialSkirk = "https://genshin.hoyoverse.com/m/ko/news/detail/100001";
        String officialVesna = "https://genshin.hoyoverse.com/m/ko/news/detail/100002";
        var primary = List.of(webPassage("원신에서 스커크의 전투 기록입니다.", officialSkirk),
                webPassage("원신에서 베스나의 성능은 아직 루머에 머물러 있습니다.", "https://example.org/rumor"));
        if (useFreshPrimary) {
            request.metadata().remove("prefetch.web.snippets");
        } else {
            request.metadata().put("prefetch.web.snippets", primary);
        }
        if (terminalHttpStatus != null) {
            TraceStore.put("web.brave.httpStatus", terminalHttpStatus);
        }
        TimeBudgetContext.set(new TimeBudget(20_000L));
        SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        var calls = new AtomicInteger();
        var fresh = webPassage("원신에서 베스나의 기술을 소개한 자료입니다.",
                officialResult ? officialVesna : "https://example.org/result");
        var retriever = mock(WebSearchRetriever.class);
        when(retriever.retrieve(any())).thenReturn(primary);
        when(retriever.comparisonSourcesUncertain(any())).thenReturn(uncertain);
        when(retriever.isCleanOfficialComparisonSource(any())).thenAnswer(call -> List.of(officialSkirk, officialVesna)
                .contains(RagEvidenceAttributionService.publicContentSourceUrl(call.getArgument(0))));
        when(retriever.retrieveComparisonAuthority(any())).thenAnswer(call -> {
            calls.incrementAndGet();
            dev.langchain4j.rag.query.Query query = call.getArgument(0);
            assertEquals("원신 베스나 공식 자료", query.text());
            assertEquals(42L, QueryUtils.sessionId(query));
            return List.of(fresh);
        });
        var docs = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("hybrid"), q -> fail("analyze"),
                retriever, () -> optional);

        assertEquals(shouldSearch ? 1 : 0, calls.get());
        assertEquals(2, docs.size());
        assertTrue(docs.get(0).textSegment().text().contains("스커크"));
        assertTrue(docs.get(1).textSegment().text().contains("베스나"));
        assertEquals(shouldSearch && officialResult, docs.contains(fresh));
        if (shouldSearch) {
            assertEquals(officialResult ? "authority_recovered" : "authority_not_found",
                    TraceStore.get("rag.dynamic.comparisonGapSearch"));
        }
    }

    @Test
    void authorityGapUsesOneProviderMethodAndKeepsTheReturnedLocator() {
        var naver = mock(NaverSearchService.class);
        var brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        String query = "원신 베스나 공식 자료";
        String url = "https://genshin.hoyoverse.com/m/ko/news/detail/100002";
        when(brave.searchWithMeta(query, 8)).thenAnswer(call -> {
            assertEquals(true, TraceStore.get("web.boundedRoute"));
            return BraveSearchResult.ok(List.of("베스나 기술 소개 " + url), 2);
        });
        var provider = new HybridWebSearchProvider(naver, brave);
        var retriever = new WebSearchRetriever(provider, null, null, null, null, null, null);
        TimeBudgetContext.set(new TimeBudget(20_000L));
        var result = retriever.retrieveComparisonAuthority(QueryUtils.buildQuery(query, 42L, null, Map.of("webTopK", 8)));
        assertEquals(1, result.size());
        assertEquals(url, RagEvidenceAttributionService.publicContentSourceUrl(result.get(0)));
        verify(brave).searchWithMeta(query, 8);
        verifyNoInteractions(naver);
        assertEquals("brave", TraceStore.get("rag.dynamic.comparisonAuthorityProvider"));
        assertEquals(true, TraceStore.get("rag.dynamic.comparisonAuthorityProviderMethodObserved"));
        assertEquals("NONE", TraceStore.get("rag.dynamic.comparisonAuthorityProviderOutcome"));
        assertEquals(null, TraceStore.get("web.boundedRoute"));
    }

    @Test
    void authorityGapNaverUsesOneBoundedMethodWhenBraveIsUnavailable() {
        var naver = mock(NaverSearchService.class);
        var brave = mock(BraveSearchService.class);
        when(naver.isEnabled()).thenReturn(true);
        String query = "원신 베스나 공식 자료";
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "TRUE_ZERO";
        when(naver.searchWithTraceSync(eq(query), eq(8), any(java.time.Duration.class))).thenAnswer(call -> {
            assertEquals(true, TraceStore.get("web.boundedRoute"));
            return new NaverSearchService.SearchResult(List.of(), trace);
        });
        TimeBudgetContext.set(new TimeBudget(20_000L));
        TraceStore.putInternal("web.boundedRoute", false);
        var result = new HybridWebSearchProvider(naver, brave).searchComparisonAuthority(query, 8);
        assertTrue(result.snippets().isEmpty());
        verify(naver).searchWithTraceSync(eq(query), eq(8), any(java.time.Duration.class));
        assertEquals("naver", TraceStore.get("rag.dynamic.comparisonAuthorityProvider"));
        assertEquals(false, TraceStore.get("web.boundedRoute"));
    }

    @Test
    void authorityGapDoesNotSwitchProvidersAfterTerminalReply() {
        for (int status : List.of(401, 403, 429)) {
            var naver = mock(NaverSearchService.class);
            var brave = mock(BraveSearchService.class);
            when(brave.isEnabled()).thenReturn(true);
            String query = "원신 베스나 공식 자료";
            when(brave.searchWithMeta(query, 8)).thenReturn(new BraveSearchResult(List.of(),
                    BraveSearchResult.Status.HTTP_ERROR, status, 0, null, 1));
            TimeBudgetContext.set(new TimeBudget(20_000L));
            var result = new HybridWebSearchProvider(naver, brave).searchComparisonAuthority(query, 8);
            assertTrue(result.snippets().isEmpty());
            verify(brave).searchWithMeta(query, 8);
            verifyNoInteractions(naver);
            assertEquals(status == 429 ? "RATE_LIMIT" : "AUTH_OR_CONFIG",
                    TraceStore.get("rag.dynamic.comparisonAuthorityProviderOutcome"));
            clearTrace();
        }
    }

    private static Content webPassage(String text, String url) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url))));
    }

    private static ChatWebRetrievalStep.Request singlePlannedComparison(boolean lowBudget, boolean light,
                                                                        List<Content> approved, boolean complete) {
        String query = "원신에서 스커크가 좋냐? 베스나가 좋냐?";
        var metadata = validPrefetchMetadata(query, List.of(
                Map.of("snippet", "원신에서 스커크가 활약하는 조건과 팀 구성입니다.", "url", "https://example.org/first"),
                Map.of("snippet", complete ? "원신에서 베스나가 활약하는 조건과 팀 구성입니다."
                        : "원신에서 스커크의 활용 방법을 다룬 자료입니다.", "url", "https://example.org/other")));
        metadata.keySet().removeAll(List.of("prefetch.web.providerScope", "webProviders", "prefetch.web.filterScope",
                "webFilterScope", "prefetch.web.freshness", "webFreshness"));
        metadata.put("rag.dynamic.route", DynamicRagRoute.WEB_SEARCH_RAG);
        return new ChatWebRetrievalStep.Request(query, List.of(query), 2, 42L, metadata,
                OrchestrationHints.builder().allowWeb(true).webBudgetMs(1_200L).build(), lowBudget, approved, true, light);
    }

    private static Content comparisonComplement() {
        return Content.from(TextSegment.from("원신에서 베스나 이름을 확인할 조사 자료입니다.",
                Metadata.from(Map.of("url", "https://example.org/second"))));
    }


    private static Map<String, Object> validPrefetchMetadata(String query, List<?> snippets) {
        Map<String, Object> metadata = new HashMap<>();
        metadata.put("rag.dynamic.route", DynamicRagRoute.LITE_RAG);
        metadata.put("prefetch.web.query", query);
        metadata.put("prefetch.web.queryHash", SafeRedactor.hashValue(query));
        metadata.put("web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query.trim()));
        metadata.put("prefetch.web.snippets", snippets);
        metadata.put("prefetch.web.providerScope", "naver,brave");
        metadata.put("webProviders", List.of("BRAVE", "NAVER"));
        metadata.put("prefetch.web.filterScope", List.of("official", "kr"));
        metadata.put("webFilterScope", "kr,official");
        metadata.put("prefetch.web.freshness", "week");
        metadata.put("webFreshness", "week");
        return metadata;
    }

    private static ChatWebRetrievalStep.Request request(boolean lowBudget, List<Content> approved,
                                                        boolean lightMode, Map<String, Object> metadata) {
        return request("query", lowBudget, approved, lightMode, metadata);
    }

    private static ChatWebRetrievalStep.Request request(String query, boolean lowBudget, List<Content> approved,
                                                        boolean lightMode, Map<String, Object> metadata) {
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        return new ChatWebRetrievalStep.Request(query, List.of(query), 9, 42L, metadata, hints,
                lowBudget, approved, false, lightMode);
    }

    @Test
    void additionalSearchFailureKeepsOnlyBoundBaseEvidenceWithoutRetry() {
        var query = "orbital period";
        var metadata = validPrefetchMetadata(query, List.of("Bound evidence https://example.com/orbit"));
        metadata.remove("rag.dynamic.route");
        var budget = SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
        assertTrue(budget.tryQuery(query));
        assertTrue(budget.tryDistinctExpansion(query, "orbital period proof"));
        var calls = new AtomicInteger();
        ChatWebRetrievalStep.HybridLookup failed = (q, k, s, m) -> {
            calls.incrementAndGet();
            throw new IllegalStateException("unavailable");
        };
        var result = ChatWebRetrievalStep.run(request(query, false, null, false, metadata),
                failed, null, q -> fail("must not replay"), () -> false);
        assertEquals(1, calls.get());
        assertEquals(1, result.size());
        assertTrue(result.get(0).textSegment().text().contains("Bound evidence"));
        assertEquals("SELF_ASK", TraceStore.get("executionMode.requested"));
        assertEquals("AUTO", TraceStore.get("executionMode.effective"));
        assertEquals("hybrid-failed-prefetch", TraceStore.get("executionMode.reason"));
        assertEquals(false, TraceStore.get("executionMode.expanded"));
        assertEquals(0, TraceStore.get("executionMode.httpAttempts"));

        metadata.put("webFreshness", "day");
        org.junit.jupiter.api.Assertions.assertThrows(IllegalStateException.class, () ->
                ChatWebRetrievalStep.run(request(query, false, null, false, metadata),
                        failed, null, null, () -> false));
    }

    @Test
    void failedHybridRejectsPrefetchWithAnUnboundPinnedScope() {
        for (String field : List.of("providerScope", "filterScope", "freshness", "searchMode")) {
            var metadata = validPrefetchMetadata("query", List.of("Evidence https://example.com/orbit"));
            metadata.remove("rag.dynamic.route");
            metadata.put("prefetch.web.searchMode", "WEB");
            metadata.put("searchMode", "WEB");
            metadata.remove("prefetch.web." + field);
            SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
            org.junit.jupiter.api.Assertions.assertThrows(IllegalStateException.class,
                    () -> ChatWebRetrievalStep.run(request(false, null, false, metadata),
                            (q, k, s, m) -> { throw new IllegalStateException("unavailable"); },
                            null, null, () -> false), field);
        }
    }

    @Test
    void additionalSearchFallbackPropagatesCancellationEvenWithBoundBaseEvidence() {
        var metadata = validPrefetchMetadata("query", List.of("Bound evidence https://example.com/orbit"));
        metadata.remove("rag.dynamic.route");
        SelfAskSearchBudget.beginRequest(ExecutionMode.SELF_ASK);
        org.junit.jupiter.api.Assertions.assertThrows(java.util.concurrent.CancellationException.class,
                () -> ChatWebRetrievalStep.run(request(false, null, false, metadata),
                        (q, k, s, m) -> { throw new java.util.concurrent.CancellationException(); },
                        null, null, () -> false));
    }

    @Test
    void standardWebFailureFailsSoftWithoutBlockingAutoTurn() {
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var req = new ChatWebRetrievalStep.Request("재귀 함수가 뭐야?", List.of("재귀 함수가 뭐야?"), 4, 42L,
                Map.of("rag.dynamic.route", DynamicRagRoute.LITE_RAG), hints, false, null, true, true);
        var failing = (dev.langchain4j.rag.content.retriever.ContentRetriever) q -> {
            throw new IllegalStateException("search timeout");
        };
        var out = ChatWebRetrievalStep.run(req, (q, k, s, m) -> List.of(), null, failing, () -> false);
        assertEquals(List.of(), out);
        assertEquals(Boolean.TRUE, TraceStore.get("retrieval.web.failedSoftly"));
    }

    @Test
    void applyFallbackSkipsSecondarySearchOnTerminalProviderReceiptAndPropagatesCancellation() {
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var req = new ChatWebRetrievalStep.Request("PostgreSQL MVCC", List.of("PostgreSQL MVCC"), 4, 42L,
                new HashMap<>(Map.of("rag.dynamic.route", DynamicRagRoute.GRAPH_RAG, "searchMode", "FORCE_DEEP")),
                hints, false, null, false, false);

        // 1) Terminal 429 receipt recorded during primary/analyze prevents fallback cascade
        TraceStore.clear();
        TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", 429)));
        var fallbackCalls = new AtomicInteger();
        var out429 = ChatWebRetrievalStep.run(req, (q, k, s, m) -> List.of(),
                q -> { fallbackCalls.incrementAndGet(); return FOUND; },
                q -> { fallbackCalls.incrementAndGet(); return FOUND; },
                () -> true);
        assertEquals(List.of(), out429);
        assertEquals(0, fallbackCalls.get());
        assertEquals("terminalProviderReceipt", TraceStore.get("fallback.webOnly.skipped.reason"));

        // 2) CancellationException inside fallback propagates instead of being swallowed
        TraceStore.clear();
        var cancel = new java.util.concurrent.CancellationException("request cancelled");
        org.junit.jupiter.api.Assertions.assertSame(cancel,
                org.junit.jupiter.api.Assertions.assertThrows(java.util.concurrent.CancellationException.class,
                        () -> ChatWebRetrievalStep.run(req, (q, k, s, m) -> List.of(),
                                null, q -> { throw cancel; }, () -> true)));
    }
}
