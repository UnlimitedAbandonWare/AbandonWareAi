package ai.abandonware.nova.orch.adapters;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import com.example.lms.search.policy.SearchPolicyDecision;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.plan.RoutingPlanService;
import com.example.lms.util.HashUtil;
import dev.langchain4j.rag.content.Content;
import org.apache.lucene.analysis.Analyzer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class NovaAnalyzeWebSearchRetrieverBudgetAndMetadataTest {

    @AfterEach
    void cleanup() {
        TraceStore.clear();
        TimeBudgetContext.clear();
        GuardContextHolder.clear();
    }

    @Test
    void slowRoutingPlanDoesNotStarveFallbackSearchAndPreservesAttributionMetadata() {
        var planner = mock(RoutingPlanService.class);
        var releasePlan = new CountDownLatch(1);
        when(planner.plan(anyString(), isNull(), anyInt())).thenAnswer(inv -> {
            releasePlan.await();
            return List.of("LangChain4j 1.0 release");
        });
        var provider = mock(WebSearchProvider.class);
        when(provider.search(eq("LangChain4j 1.0 공식 특징"), eq(12))).thenReturn(List.of(
                "Title: LangChain4j 1.0 Docs\nURL: https://docs.langchain4j.dev/get-started\n",
                "Release Notes\nURL: https://github.com/langchain4j/langchain4j/releases\n"
        ));
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(anyString(), anyMap())).thenAnswer(inv -> inv.getArgument(0));
        var executor = Executors.newFixedThreadPool(2);
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(
                    mock(Analyzer.class),
                    provider,
                    preprocessor,
                    planner,
                    new SearchPolicyEngine() {
                        @Override
                        public int tuneTopK(int baseTopK, SearchPolicyDecision decision) {
                            return 1;
                        }
                    },
                    executor,
                    null);
            retriever.configureTimeoutMs(1800);
            TimeBudgetContext.set(new TimeBudget(1800L));
            var guard = GuardContext.defaultContext();
            guard.setMinCitations(12);
            GuardContextHolder.set(guard);

            List<Content> contents = retriever.retrieve(QueryUtils.buildQuery(
                    "LangChain4j 1.0 공식 특징",
                    Map.of("minCitations", 3)));

            assertEquals(2, contents.size());
            assertEquals("https://docs.langchain4j.dev/get-started",
                    RagEvidenceAttributionService.publicContentSourceUrl(contents.get(0)));
            assertEquals("nova_analyze",
                    contents.get(0).textSegment().metadata().getString("retrieval_lane"));
            assertEquals("https://docs.langchain4j.dev/get-started",
                    contents.get(0).textSegment().metadata().getString("source"));
            var metadata = contents.get(0).textSegment().metadata();
            assertEquals("https://docs.langchain4j.dev/get-started", metadata.getString("url"));
            assertEquals("LangChain4j 1.0 Docs", metadata.getString("title"));
            assertEquals("original_query", TraceStore.get("nova.analyze.routingPlanFallback"));
            assertEquals(true, TraceStore.get("chat.subsystem.novaAnalyzeTimedOut"));
            assertEquals("routing_plan", TraceStore.get("nova.search.deadline.stage"));
            assertEquals("timeout_hard", TraceStore.get("web.await.cancelSuppressed.reason"));
            verify(provider).search("LangChain4j 1.0 공식 특징", 12);
            verifyNoMoreInteractions(provider);
        } finally {
            releasePlan.countDown();
            executor.shutdownNow();
        }
    }

    @Test
    void minCitationsFloorOverridesUnderSizedPolicyTopK() {
        var planner = mock(RoutingPlanService.class);
        when(planner.plan(anyString(), isNull(), anyInt())).thenReturn(List.of("binary search tree complexity"));
        var provider = mock(WebSearchProvider.class);
        when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                "Overview\nURL: https://en.wikipedia.org/wiki/Binary_search_tree"));
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(anyString(), anyMap())).thenAnswer(inv -> inv.getArgument(0));
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(
                    mock(Analyzer.class),
                    provider,
                    preprocessor,
                    planner,
                    new SearchPolicyEngine() {
                        @Override
                        public int tuneTopK(int baseTopK, SearchPolicyDecision decision) {
                            return 1;
                        }
                    },
                    executor,
                    null);
            retriever.retrieve(QueryUtils.buildQuery(
                    "binary search tree complexity",
                    Map.of("minCitations", 3)));

            ArgumentCaptor<Integer> topKCaptor = ArgumentCaptor.forClass(Integer.class);
            verify(provider, atLeastOnce()).search(anyString(), topKCaptor.capture());
            assertTrue(topKCaptor.getAllValues().stream().allMatch(k -> k == 3));
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void preparedTerminalEmptyLegDoesNotTriggerDuplicateOriginalFallback() {
        String query = "prepared synthetic empty";
        var planner = mock(RoutingPlanService.class);
        var provider = mock(WebSearchProvider.class);
        when(provider.search(eq(query), anyInt())).thenReturn(List.of());
        var preprocessor = mock(QueryContextPreprocessor.class);
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), provider, preprocessor,
                    planner, new SearchPolicyEngine(), executor, null);
            var contents = retriever.retrieve(QueryUtils.buildQuery(query, Map.of(
                    "webTopK", 2,
                    "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query))));

            assertTrue(contents.isEmpty());
            assertEquals(Boolean.TRUE, TraceStore.get("chat.search.queryPlanReused"));
            assertEquals(Boolean.TRUE, TraceStore.get("nova.analyze.preparedLegEmptyRetrySuppressed"));
            verify(provider, times(1)).search(eq(query), eq(2));
            verifyNoMoreInteractions(provider);
            verifyNoInteractions(planner, preprocessor);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void preparedLegFailureKeepsOneBoundedOriginalFallback() {
        String query = "prepared synthetic recoverable failure";
        var planner = mock(RoutingPlanService.class);
        var provider = mock(WebSearchProvider.class);
        when(provider.search(eq(query), eq(2)))
                .thenThrow(new IllegalStateException("synthetic first-leg failure"))
                .thenReturn(List.of("Title: Recovery guide\nURL: https://example.org/recovery"));
        var preprocessor = mock(QueryContextPreprocessor.class);
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), provider, preprocessor,
                    planner, new SearchPolicyEngine(), executor, null);
            var contents = retriever.retrieve(QueryUtils.buildQuery(query, Map.of(
                    "webTopK", 2,
                    "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(query))));

            assertEquals(1, contents.size());
            var metadata = contents.get(0).textSegment().metadata();
            assertEquals("https://example.org/recovery", metadata.getString("url"));
            assertEquals("Recovery guide", metadata.getString("title"));
            assertEquals("nova_analyze", metadata.getString("retrieval_lane"));
            assertNull(TraceStore.get("nova.analyze.preparedLegEmptyRetrySuppressed"));
            verify(provider, times(2)).search(eq(query), eq(2));
            verifyNoMoreInteractions(provider);
            verifyNoInteractions(planner, preprocessor);
        } finally {
            executor.shutdownNow();
        }
    }

    @Test
    void completedPlannedFutureSurvivesWhenAnotherLegExceedsDeadline() {
        String slowQuery = "slow synthetic evidence";
        String fastQuery = "fast synthetic evidence";
        var planner = mock(RoutingPlanService.class);
        when(planner.plan(anyString(), isNull(), anyInt())).thenReturn(List.of(slowQuery, fastQuery));
        var provider = mock(WebSearchProvider.class);
        var slowStarted = new CountDownLatch(1);
        var releaseSlow = new CountDownLatch(1);
        try {
            when(provider.search(eq(slowQuery), anyInt())).thenAnswer(inv -> {
                slowStarted.countDown();
                releaseSlow.await();
                return List.of();
            });
            when(provider.search(eq(fastQuery), anyInt())).thenAnswer(inv -> {
                if (!slowStarted.await(2, TimeUnit.SECONDS)) {
                    return List.of();
                }
                return List.of("Title: Fast evidence\nURL: https://example.org/fast");
            });
            var preprocessor = mock(QueryContextPreprocessor.class);
            when(preprocessor.enrich(anyString(), anyMap())).thenAnswer(inv -> inv.getArgument(0));
            var executor = Executors.newFixedThreadPool(2);
            try {
                var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), provider, preprocessor,
                        planner, new SearchPolicyEngine(), executor, null);
                retriever.configureTimeoutMs(450);
                var contents = retriever.retrieve(QueryUtils.buildQuery("seed query", Map.of("webTopK", 2)));

                assertEquals(1, contents.size());
                var metadata = contents.get(0).textSegment().metadata();
                assertEquals("https://example.org/fast", metadata.getString("url"));
                assertEquals("Fast evidence", metadata.getString("title"));
                assertEquals("nova_analyze", metadata.getString("retrieval_lane"));
                verify(provider, times(1)).search(eq(fastQuery), eq(2));
                verify(provider, times(1)).search(eq(slowQuery), eq(2));
            } finally {
                executor.shutdownNow();
            }
        } finally {
            releaseSlow.countDown();
        }
    }

    @Test
    void sanitizesAttributedLocatorsAndRetainsOnlyCleanTitleMetadata() {
        var planner = mock(RoutingPlanService.class);
        when(planner.plan(anyString(), isNull(), anyInt())).thenReturn(List.of("synthetic term"));
        var provider = mock(WebSearchProvider.class);
        when(provider.search(anyString(), anyInt())).thenReturn(List.of(
                "Title: <b>Public guide</b>\nSource: https://example.org/guide?utm_source=fixture&gclid=fixture#notes",
                "Title: Private guide\nURL: http://127.0.0.1/private"));
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(anyString(), anyMap())).thenAnswer(inv -> inv.getArgument(0));
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), provider, preprocessor,
                    planner, new SearchPolicyEngine(), executor, null);
            var contents = retriever.retrieve(QueryUtils.buildQuery("synthetic term", Map.of("webTopK", 2)));

            assertEquals(2, contents.size());
            var publicMetadata = contents.get(0).textSegment().metadata();
            assertEquals("https://example.org/guide", publicMetadata.getString("url"));
            assertEquals("https://example.org/guide", publicMetadata.getString("source"));
            assertEquals("Public guide", publicMetadata.getString("title"));
            var privateMetadata = contents.get(1).textSegment().metadata();
            assertNull(privateMetadata.getString("url"));
            assertNull(privateMetadata.getString("source"));
            assertEquals("nova_analyze", privateMetadata.getString("retrieval_lane"));
        } finally {
            executor.shutdownNow();
        }
    }
}
