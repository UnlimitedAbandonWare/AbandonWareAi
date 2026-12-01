package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.EmbeddingStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * Parallel + budgeted vector retrieval fan-out (nova.retrieval.vector.*).
 * Fake slow store: 3 x 400 ms relax-candidates must overlap inside the budget.
 */
class LangChainRAGServiceVectorParallelTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    private static void setQuiet(Object target, String field, Object value) {
        try {
            org.springframework.test.util.ReflectionTestUtils.setField(target, field, value);
        } catch (IllegalArgumentException missingField) {
            // RED baseline: flag does not exist yet -> keep legacy defaults.
        }
    }

    private static LangChainRAGService newService(EmbeddingModel model, EmbeddingStore<TextSegment> store,
            boolean parallel, long budgetMs, long dedupMs) {
        LangChainRAGService service = new LangChainRAGService(model, store);
        org.springframework.test.util.ReflectionTestUtils.setField(service, "docTypeFilterEnabled", true);
        org.springframework.test.util.ReflectionTestUtils.setField(service, "docTypeAllowedCsv", "KB,MEMORY,LEGACY");
        org.springframework.test.util.ReflectionTestUtils.setField(service, "docTypeFilterMinMatches", 1);
        org.springframework.test.util.ReflectionTestUtils.setField(service, "scopeFilterEnabled", true);
        org.springframework.test.util.ReflectionTestUtils.setField(service, "scopeFilterMinMatches", 1);
        setQuiet(service, "vectorParallelEnabled", parallel);
        setQuiet(service, "vectorBudgetMs", budgetMs);
        setQuiet(service, "vectorZeroDedupMs", dedupMs);
        return service;
    }

    private static Query scopedQuery(String text) {
        Map<String, Object> meta = new LinkedHashMap<>();
        meta.put("sid", "synthetic-session");
        meta.put("scope_anchor_key", "alpha");
        return QueryUtils.buildQuery(text, meta);
    }

    @Test
    void parallelFanOutBoundsElapsedWithinBudget() throws Exception {
        EmbeddingModel model = mock(EmbeddingModel.class);
        when(model.embed(anyString())).thenReturn(Response.from(Embedding.from(new float[] {1.0f})));
        @SuppressWarnings("unchecked")
        EmbeddingStore<TextSegment> store = mock(EmbeddingStore.class);
        AtomicInteger calls = new AtomicInteger();
        when(store.search(any(EmbeddingSearchRequest.class))).thenAnswer(inv -> {
            calls.incrementAndGet();
            Thread.sleep(400);
            return new EmbeddingSearchResult<TextSegment>(List.of());
        });
        LangChainRAGService service = newService(model, store, true, 800L, 0L);

        long began = System.nanoTime();
        List<Content> out = service.asContentRetriever("test-index").retrieve(scopedQuery("synthetic parallel"));
        long elapsedMs = (System.nanoTime() - began) / 1_000_000;

        System.out.printf("TBL07_VECTOR_PARALLEL elapsedMs=%d calls=%d%n", elapsedMs, calls.get());
        assertTrue(out.isEmpty());
        assertEquals(3, calls.get(), "primary + scope-relax + docType-relax candidates");
        assertTrue(elapsedMs <= 900L, "parallel fan-out must finish within budget+100ms; serial was >=1200ms (actual=" + elapsedMs + ")");
    }

    @Test
    void zeroResultRequeryForSameTopicKeyIsSkipped() throws Exception {
        EmbeddingModel model = mock(EmbeddingModel.class);
        when(model.embed(anyString())).thenReturn(Response.from(Embedding.from(new float[] {1.0f})));
        @SuppressWarnings("unchecked")
        EmbeddingStore<TextSegment> store = mock(EmbeddingStore.class);
        AtomicInteger calls = new AtomicInteger();
        when(store.search(any(EmbeddingSearchRequest.class))).thenAnswer(inv -> {
            calls.incrementAndGet();
            return new EmbeddingSearchResult<TextSegment>(List.of());
        });
        LangChainRAGService service = newService(model, store, true, 800L, 60000L);

        List<Content> first = service.asContentRetriever("test-index").retrieve(scopedQuery("synthetic dedup"));
        List<Content> second = service.asContentRetriever("test-index").retrieve(scopedQuery("synthetic dedup"));

        assertTrue(first.isEmpty());
        assertTrue(second.isEmpty());
        assertEquals(3, calls.get(), "second identical turn must dedup all three zero-result candidates");
        assertEquals(3, TraceStore.get("vector.retrieval.zeroDedup.skipped"));
    }

    @Test
    void budgetExpiryReturnsPartialAndMarksTrace() throws Exception {
        EmbeddingModel model = mock(EmbeddingModel.class);
        var embedding = Embedding.from(new float[] {1.0f});
        when(model.embed(anyString())).thenReturn(Response.from(embedding));
        @SuppressWarnings("unchecked")
        EmbeddingStore<TextSegment> store = mock(EmbeddingStore.class);
        AtomicInteger calls = new AtomicInteger();
        AtomicBoolean fast = new AtomicBoolean(true);
        when(store.search(any(EmbeddingSearchRequest.class))).thenAnswer(inv -> {
            calls.incrementAndGet();
            if (fast.compareAndSet(true, false)) {
                Thread.sleep(50);
                return new EmbeddingSearchResult<>(List.of(new EmbeddingMatch<>(
                        0.9d, "synthetic-match", embedding, TextSegment.from("synthetic evidence"))));
            }
            Thread.sleep(1500);
            return new EmbeddingSearchResult<TextSegment>(List.of());
        });
        LangChainRAGService service = newService(model, store, true, 500L, 0L);

        long began = System.nanoTime();
        List<Content> out = service.asContentRetriever("test-index").retrieve(scopedQuery("synthetic budget"));
        long elapsedMs = (System.nanoTime() - began) / 1_000_000;

        System.out.printf("TBL07_VECTOR_BUDGET_CAP elapsedMs=%d calls=%d%n", elapsedMs, calls.get());
        assertEquals(3, calls.get());
        assertEquals(1, out.size(), "completed candidate result must survive the deadline");
        assertEquals(Boolean.TRUE, TraceStore.get("vector.budget.exceeded"));
        assertTrue(elapsedMs <= 600L, "caller wait bounded by budget+100ms (actual=" + elapsedMs + ")");
    }

    @Test
    void serialFallbackWhenParallelDisabledKeepsBlockingChain() throws Exception {
        EmbeddingModel model = mock(EmbeddingModel.class);
        when(model.embed(anyString())).thenReturn(Response.from(Embedding.from(new float[] {1.0f})));
        @SuppressWarnings("unchecked")
        EmbeddingStore<TextSegment> store = mock(EmbeddingStore.class);
        AtomicInteger calls = new AtomicInteger();
        when(store.search(any(EmbeddingSearchRequest.class))).thenAnswer(inv -> {
            calls.incrementAndGet();
            Thread.sleep(400);
            return new EmbeddingSearchResult<TextSegment>(List.of());
        });
        LangChainRAGService service = newService(model, store, false, 800L, 0L);

        long began = System.nanoTime();
        List<Content> out = service.asContentRetriever("test-index").retrieve(scopedQuery("synthetic serial"));
        long elapsedMs = (System.nanoTime() - began) / 1_000_000;

        System.out.printf("TBL07_VECTOR_SERIAL elapsedMs=%d calls=%d%n", elapsedMs, calls.get());
        assertTrue(out.isEmpty());
        assertEquals(3, calls.get());
        assertTrue(elapsedMs >= 1100L, "flag-off path must keep legacy serial blocking (actual=" + elapsedMs + ")");
    }
}
