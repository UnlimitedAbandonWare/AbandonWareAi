package com.example.lms.search.provider;

import com.example.lms.search.TraceStore;
import com.example.lms.service.NaverSearchService;
import com.example.lms.service.web.BraveSearchResult;
import com.example.lms.service.web.BraveSearchService;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class LiteSearchProviderIsolationTest {
    private static final String QUERY = "가상 망원경";
    private static final String SOURCE = "가상 망원경 개요\nURL: https://example.org/scope";
    private static final String RETRIEVAL = "hash:333333333333";
    private static final String REQUEST = "hash:222222222222";

    private final NaverSearchService naver = mock(NaverSearchService.class);
    private final BraveSearchService brave = mock(BraveSearchService.class);
    private final HybridWebSearchProvider provider = new HybridWebSearchProvider(naver, brave);

    @BeforeEach
    void beginRequest() {
        TraceStore.clear();
        TraceStore.put("requestId", REQUEST);
        TraceStore.put("retrievalExecutionId", RETRIEVAL);
        TraceStore.putInternal("web.publicLight", true);
        TraceStore.putInternal("web.codex.control", "off");
        when(naver.isEnabled()).thenReturn(true);
        when(brave.isEnabled()).thenReturn(true);
    }

    @AfterEach
    void clearRequest() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(ints = {401, 402, 403, 429, 503})
    void keepsHealthyEvidenceAndDoesNotReplayAFailedProvider(int status) {
        when(brave.searchWithMeta(eq(QUERY), anyInt())).thenReturn(new BraveSearchResult(List.of(),
                BraveSearchResult.Status.HTTP_ERROR, status, 0L, "http-error", 0L));
        when(naver.searchWithTraceSync(eq(QUERY), anyInt(), any(Duration.class))).thenReturn(naverHits());

        assertThat(provider.search(QUERY, 4)).containsExactly(SOURCE);

        verify(brave).searchWithMeta(eq(QUERY), anyInt());
        verify(naver).searchWithTraceSync(eq(QUERY), anyInt(), any(Duration.class));
        assertThat(TraceStore.get("chat.subsystem.legacyWebState")).isEqualTo("PARTIAL_WITH_RESIDUAL_FAILURE");
    }

    @Test
    void timedOutWaitKeepsItsOwnReceiptAndDropsTheLateProviderResult() throws Exception {
        var entered = new CountDownLatch(1);
        var release = new CountDownLatch(1);
        var executor = Executors.newFixedThreadPool(2);
        ReflectionTestUtils.setField(provider, "searchIoExecutor", executor);
        when(naver.searchWithTraceSync(eq(QUERY), anyInt(), any(Duration.class))).thenAnswer(call -> {
            entered.countDown();
            release.await();
            TraceStore.append("web.naver.filter.runs", Map.of("marker", "late"));
            return naverHits();
        });
        when(brave.searchWithMeta(eq(QUERY), anyInt())).thenReturn(BraveSearchResult.ok(List.of(SOURCE), 0L));

        try {
            assertThat(provider.search(QUERY, 4)).containsExactly(SOURCE);
            assertThat(entered.getCount()).isZero();
            var firstRequest = TraceStore.context();
            TraceStore.clear();
            TraceStore.put("requestId", "hash:444444444444");
            release.countDown();
            executor.shutdown();
            assertThat(executor.awaitTermination(5, TimeUnit.SECONDS)).isTrue();

            assertThat(firstRequest.get("web.naver.filter.runs")).isNull();
            assertThat(TraceStore.get("web.naver.filter.runs")).isNull();
            assertThat(waitRows(firstRequest)).anySatisfy(row -> {
                assertThat(row.get("engine")).isEqualTo("naver");
                assertThat(row.get("cause")).isEqualTo("timeout");
                assertThat(row.get("requestId")).isEqualTo(REQUEST);
                assertThat(row.get("retrievalExecutionId")).isEqualTo(RETRIEVAL);
                assertThat(row.get("searchExecutionId")).asString().matches("hash:[a-f0-9]{12}");
                assertThat(row.get("providerAttemptId")).asString().matches("hash:[a-f0-9]{12}");
                assertThat(row.get("waitedMs")).isInstanceOf(Long.class);
                assertThat(row).doesNotContainKey("httpStatus");
            });
        } finally {
            release.countDown();
            executor.shutdownNow();
        }
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> waitRows(Map<String, Object> context) {
        return (List<Map<String, Object>>) context.getOrDefault("web.await.events", List.of());
    }

    private static NaverSearchService.SearchResult naverHits() {
        var trace = new NaverSearchService.SearchTrace();
        trace.outcomeClass = "NONE";
        return new NaverSearchService.SearchResult(List.of(SOURCE), trace);
    }
}
