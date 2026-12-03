package ai.abandonware.nova.orch.adapters;

import ai.abandonware.nova.config.Zero100EngineProperties;
import ai.abandonware.nova.orch.aop.Zero100WebTimeboxAspect;
import com.example.lms.search.TraceStore;
import com.example.lms.search.policy.SearchPolicyEngine;
import com.example.lms.search.provider.HybridWebSearchProvider;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import com.example.lms.service.routing.plan.RoutingPlanService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import org.apache.lucene.analysis.Analyzer;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.aop.aspectj.annotation.AspectJProxyFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.reactive.function.client.WebClientResponseException;

import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyMap;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

class NovaPlannedEvidenceAdmissionTest {
    @ParameterizedTest
    @ValueSource(ints = {401, 403, 429})
    void sharpProviderRejectionDoesNotRepeatTheSameOriginalQuery(int status) {
        String query = "prepared provider failure";
        var provider = mock(WebSearchProvider.class);
        when(provider.search(query, 2))
                .thenThrow(WebClientResponseException.create(status, "fixture", null, null, null))
                .thenReturn(List.of("Title: Repeated attempt\nURL: https://example.org/repeated"));
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), provider,
                    mock(QueryContextPreprocessor.class), mock(RoutingPlanService.class),
                    mock(SearchPolicyEngine.class), executor, null);
            var contents = retriever.retrieve(QueryUtils.buildQuery(query, Map.of("webTopK", 2,
                    "web.chatWorkflowPreparedQueryHash", com.example.lms.util.HashUtil.sha256(query))));

            verify(provider).search(query, 2);
            assertTrue(contents.isEmpty());
            assertEquals(status == 429 ? "rate_limited" : "auth_failure",
                    TraceStore.get("web.analyze.plannedSearch.failureReason"));
        } finally {
            executor.shutdownNow();
            TraceStore.clear();
        }
    }

    @Test
    void preservesCompletedEvidenceWhenNextPermitIsHeldThroughTheDeadline() {
        var planner = mock(RoutingPlanService.class);
        when(planner.plan(anyString(), isNull(), anyInt())).thenReturn(List.of("fast", "held", "unadmitted"));
        var provider = mock(WebSearchProvider.class);
        when(provider.search("fast", 2)).thenReturn(List.of("Title: Fast evidence\nURL: https://example.org/fast"));
        var release = new CountDownLatch(1);
        when(provider.search("held", 2)).thenAnswer(invocation -> {
            release.await();
            return List.of("Title: Late evidence\nURL: https://example.org/late");
        });
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(anyString(), anyMap())).thenAnswer(invocation -> invocation.getArgument(0));
        var executor = Executors.newSingleThreadExecutor();
        try {
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), provider, preprocessor,
                    planner, mock(SearchPolicyEngine.class), executor, null);
            retriever.setSearchAdmissionLimitForTest(1);
            retriever.configureTimeoutMs(750);

            var contents = retriever.retrieve(QueryUtils.buildQuery("seed", Map.of("webTopK", 2)));

            assertEquals(1, contents.size());
            var metadata = contents.get(0).textSegment().metadata();
            assertEquals("https://example.org/fast", metadata.getString("url"));
            assertEquals("Fast evidence", metadata.getString("title"));
            assertEquals("nova_analyze", metadata.getString("retrieval_lane"));
            verify(provider).search("fast", 2);
            verify(provider).search("held", 2);
            verifyNoMoreInteractions(provider);
        } finally {
            release.countDown();
            executor.shutdownNow();
            TraceStore.clear();
        }
    }

    @ParameterizedTest
    @CsvSource({"401,false", "403,false", "429,false", "401,true", "403,true", "429,true", "504,false", "504,true"})
    void hybridRejectionDoesNotReplayTheOriginalQuery(int status, boolean publicLight) {
        String query = "synthetic provider disposition";
        var brave = mock(BraveSearchService.class);
        when(brave.isEnabled()).thenReturn(true);
        when(brave.searchWithMeta(query, 2)).thenReturn(new BraveSearchResult(
                List.of(), BraveSearchResult.Status.HTTP_ERROR, status, 0L, "fixture", 0L));
        var hybrid = new HybridWebSearchProvider(mock(NaverSearchService.class), brave);
        ReflectionTestUtils.setField(hybrid, "boundedFallbackEnabled", true);
        ReflectionTestUtils.setField(hybrid, "primary", "BRAVE");
        var planner = mock(RoutingPlanService.class);
        when(planner.plan(anyString(), isNull(), anyInt())).thenReturn(List.of(query));
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(anyString(), anyMap())).thenReturn(query);
        var executor = Executors.newSingleThreadExecutor();
        try {
            if (publicLight) {
                TraceStore.put("web.publicLight", true);
                TraceStore.put("web.codex.control", "off");
            }
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), hybrid, preprocessor,
                    planner, mock(SearchPolicyEngine.class), executor, null);

            assertTrue(retriever.retrieve(QueryUtils.buildQuery(query, Map.of("webTopK", 2))).isEmpty());
            verify(brave).searchWithMeta(query, 2);
            assertEquals(true, TraceStore.get("nova.analyze.originalLegRetrySuppressed"));
        } finally {
            executor.shutdownNow();
            TraceStore.clear();
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {true, false})
    @SuppressWarnings("unchecked")
    void zero100TerminationDoesNotReplayTheOriginalQuery(boolean saturated) throws Exception {
        String query = "synthetic outer search termination";
        var hybrid = new HybridWebSearchProvider(mock(NaverSearchService.class), mock(BraveSearchService.class));
        var planner = mock(RoutingPlanService.class);
        when(planner.plan(anyString(), isNull(), anyInt())).thenReturn(List.of(query));
        var preprocessor = mock(QueryContextPreprocessor.class);
        when(preprocessor.enrich(anyString(), anyMap())).thenReturn(query);
        var timeboxExecutor = mock(ExecutorService.class);
        var future = (Future<Object>) mock(Future.class);
        if (saturated) {
            when(timeboxExecutor.submit(any(Callable.class))).thenThrow(new RejectedExecutionException());
        } else {
            when(timeboxExecutor.submit(any(Callable.class))).thenReturn(future);
            when(future.get(anyLong(), eq(TimeUnit.MILLISECONDS))).thenThrow(new TimeoutException());
        }
        var executorProvider = (ObjectProvider<ExecutorService>) mock(ObjectProvider.class);
        when(executorProvider.getIfAvailable()).thenReturn(timeboxExecutor);
        var factory = new AspectJProxyFactory(hybrid);
        factory.addAspect(new Zero100WebTimeboxAspect(new Zero100EngineProperties(), null, executorProvider));
        WebSearchProvider proxy = factory.getProxy();
        var executor = Executors.newSingleThreadExecutor();
        try {
            TraceStore.put("zero100.enabled", true);
            var retriever = new NovaAnalyzeWebSearchRetriever(mock(Analyzer.class), proxy, preprocessor,
                    planner, mock(SearchPolicyEngine.class), executor, null);

            assertTrue(retriever.retrieve(QueryUtils.buildQuery(query, Map.of("webTopK", 2))).isEmpty());
            verify(timeboxExecutor).submit(any(Callable.class));
            if (!saturated) verify(future).cancel(false);
            assertEquals(saturated ? "executor_saturated" : "timeout",
                    TraceStore.get("web.analyze.plannedSearch.failureReason"));
        } finally {
            executor.shutdownNow();
            TraceStore.clear();
        }
    }
}
