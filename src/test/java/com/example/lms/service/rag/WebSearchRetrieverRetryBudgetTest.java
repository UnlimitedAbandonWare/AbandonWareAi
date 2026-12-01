package com.example.lms.service.rag;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.detector.GameDomainDetector;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.rag.filter.EducationDocClassifier;
import com.example.lms.service.rag.filter.GenericDocClassifier;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * Retry tail-budget waste: when the remaining web budget minus the next
 * backoff is smaller than the minimum useful attempt time (~300ms), the
 * retriever must stop immediately instead of sleeping away the tail and/or
 * launching a doomed attempt that overshoots the deadline. All provider
 * calls are stubbed — no external APIs.
 */
class WebSearchRetrieverRetryBudgetTest {

    private final WebSearchProvider provider = mock(WebSearchProvider.class);
    private final PageContentScraper scraper = mock(PageContentScraper.class);
    private final GameDomainDetector domainDetector = mock(GameDomainDetector.class);
    private final WebSearchRetriever retriever = new WebSearchRetriever(
            provider, null, scraper,
            mock(AuthorityScorer.class),
            mock(GenericDocClassifier.class),
            domainDetector,
            mock(EducationDocClassifier.class));

    @AfterEach
    void cleanup() {
        TimeBudgetContext.clear();
        TraceStore.context().clear();
    }

    private Query query(Map<String, Object> meta) {
        when(domainDetector.detect(anyString())).thenReturn("GENERAL");
        return QueryUtils.buildQuery("alpha beta", meta);
    }

    @Test
    void skipsBackoffWhenTailBudgetCannotFundAttempt() {
        // webBudgetMs=2500 -> maxAttempts=2; first call eats ~2000ms so at the
        // backoff decision remain~=480ms while backoff(attempt1)=250ms.
        // remain-backoff (~230) < 300 -> must break without sleeping; the old
        // code slept 250ms then started attempt 2 with ~230ms left.
        TraceStore.inc("web.await.events.timeout.count"); // transient -> retry-eligible
        AtomicInteger calls = new AtomicInteger();
        when(provider.search(anyString(), anyInt())).thenAnswer(inv -> {
            Thread.sleep(calls.incrementAndGet() == 1 ? 2_000L : 300L);
            return List.of();
        });

        long t0 = System.nanoTime();
        List<Content> out = retriever.retrieve(
                query(Map.of("webTopK", 2, "webBudgetMs", 2_500L)));
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;

        assertTrue(out.isEmpty());
        verify(provider, times(1)).search(anyString(), anyInt());
        assertTrue(elapsedMs < 2_400L,
                "retry slept then launched a doomed tail attempt: elapsedMs=" + elapsedMs);
    }

    @Test
    void doesNotSleepAwayRemainingBudget() {
        // First call eats ~2350ms of the 2500ms budget -> remain~=140ms at the
        // backoff decision, smaller than backoff(250ms). The old code slept the
        // whole tail then hit the deadline (or worse, started another attempt);
        // the fix must break immediately without sleeping.
        TraceStore.inc("web.await.events.timeout.count"); // transient -> retry-eligible
        when(provider.search(anyString(), anyInt())).thenAnswer(inv -> {
            Thread.sleep(2_350L);
            return List.of();
        });

        long t0 = System.nanoTime();
        List<Content> out = retriever.retrieve(
                query(Map.of("webTopK", 2, "webBudgetMs", 2_500L)));
        long elapsedMs = (System.nanoTime() - t0) / 1_000_000L;

        assertTrue(out.isEmpty());
        verify(provider, times(1)).search(anyString(), anyInt());
        assertTrue(elapsedMs < 2_450L,
                "retry slept away the remaining budget: elapsedMs=" + elapsedMs);
    }
}
