package com.example.lms.service.rag;

import com.example.lms.domain.enums.ExecutionMode;
import com.acme.aicore.adapters.search.CachedWebSearch;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.guard.GuardContext;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.detector.GameDomainDetector;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.rag.filter.EducationDocClassifier;
import com.example.lms.service.rag.filter.GenericDocClassifier;
import com.example.lms.service.rag.pre.QueryContextPreprocessor;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.test.util.ReflectionTestUtils;
import java.util.List;
import java.util.Map;
import reactor.core.publisher.Mono;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class SearchCitationAliasBoundaryTest {
    private static final String ORIGINAL = "Python official tutorial?";
    private static final String NORMALIZED = "python official tutorial";
    private static final String URL = "https://docs.python.org/3/tutorial/";
    private final WebSearchProvider provider = mock(WebSearchProvider.class);
    private final QueryContextPreprocessor preprocessor = mock(QueryContextPreprocessor.class);
    private final PageContentScraper scraper = mock(PageContentScraper.class);
    private final GameDomainDetector detector = mock(GameDomainDetector.class);
    private final WebSearchRetriever retriever = new WebSearchRetriever(provider, null, scraper,
            mock(AuthorityScorer.class), mock(GenericDocClassifier.class), detector,
            mock(EducationDocClassifier.class));

    @AfterEach void clear() {
        TraceStore.clear();
        GuardContextHolder.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
    }

    private void prepare() {
        ReflectionTestUtils.setField(retriever, "preprocessor", preprocessor);
        when(preprocessor.enrich(anyString(), anyMap())).thenReturn(NORMALIZED);
        when(detector.detect(anyString())).thenReturn("GENERAL");
        when(scraper.fetchText(anyString(), anyInt())).thenReturn("");
        when(provider.search(anyString(), anyInt())).thenAnswer(call -> {
            String query = call.getArgument(0);
            // Same request-admission boundary used by Brave before HTTP dispatch.
            if (!SelfAskSearchBudget.tryQueryAlias(query, query)
                    || !SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), query)) return List.of();
            return List.of("Python official tutorial documentation. " + URL);
        });
    }

    @ParameterizedTest @EnumSource(ExecutionMode.class)
    void normalizedSameLegRetainsCitableSourceWithoutExpandingBudget(ExecutionMode mode) {
        prepare();
        SelfAskSearchBudget budget = SelfAskSearchBudget.beginRequest(mode);
        assertTrue(budget.tryQuery(ORIGINAL));
        GuardContext guard = new GuardContext();
        guard.setOfficialOnly(true);
        GuardContextHolder.set(guard);
        List<Content> result = retriever.retrieve(QueryUtils.buildQuery(ORIGINAL, Map.of()));
        assertEquals(1, result.size(), "normalization of the admitted leg must reach the provider");
        assertEquals(URL, result.get(0).textSegment().metadata().getString("url"));
        assertEquals(URL, result.get(0).textSegment().metadata().getString("source"));
        assertEquals(1, TraceStore.get("executionMode.queryCount"));
        assertEquals(1, TraceStore.get("executionMode.httpAttempts"));
        assertFalse(budget.expansionAllowed());
        assertTrue(GuardContextHolder.get().isOfficialOnly());
        assertFalse(budget.tryQuery("independent extra query"));
    }

    @Test void independentLegCannotUseACollidingNormalization() {
        prepare();
        SelfAskSearchBudget budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(ORIGINAL));
        assertTrue(SelfAskSearchBudget.tryQueryAlias(ORIGINAL, NORMALIZED));
        List<Content> result = retriever.retrieve(QueryUtils.buildQuery("independent extra query", Map.of()));
        assertTrue(result.isEmpty(), "an existing alias cannot authorize an independent logical input");
        assertEquals(0, TraceStore.get("executionMode.httpAttempts"));
        verifyNoInteractions(provider);
        assertEquals("timeout_or_budget", TraceStore.get("webSearch.failureClass"));
        assertNotEquals(true, TraceStore.get("webSearch.providerDisabled"));
    }

    @Test void normalizedSameLegStillHonorsSixHttpAttemptLimit() {
        prepare();
        SelfAskSearchBudget budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(ORIGINAL));
        for (int i = 0; i < 6; i++) assertTrue(SelfAskSearchBudget.tryReserveHttp(TraceStore.context(), ORIGINAL));
        assertTrue(retriever.retrieve(QueryUtils.buildQuery(ORIGINAL, Map.of())).isEmpty());
        assertEquals(6, TraceStore.get("executionMode.httpAttempts"));
        assertEquals(1, TraceStore.get("executionMode.queryCount"));
    }

    @Test void deniedSiteRetryKeepsMatchingCachedEvidenceWithoutAnotherSearch() {
        prepare();
        SelfAskSearchBudget budget = SelfAskSearchBudget.beginRequest(ExecutionMode.AUTO);
        assertTrue(budget.tryQuery(ORIGINAL));
        assertEquals(1, retriever.retrieve(QueryUtils.buildQuery(ORIGINAL, Map.of())).size());
        CachedWebSearch supplemental = mock(CachedWebSearch.class);
        when(supplemental.searchMulti(any(), anyInt())).thenReturn(Mono.empty());
        ReflectionTestUtils.setField(retriever, "multiSearch", supplemental);
        clearInvocations(provider);
        List<Content> result = retriever.retrieve(QueryUtils.buildQuery(
                ORIGINAL + " site:docs.python.org", Map.of("siteFilter.minDocsToSkipSearch", 2,
                        "web.multiSearch.allowWhenPrefetched", true)));
        assertEquals(1, result.size(), "a denied new search must not discard the matching cached seed");
        assertEquals(URL, result.get(0).textSegment().metadata().getString("url"));
        assertEquals(1, TraceStore.get("executionMode.queryCount"));
        assertEquals(1, TraceStore.get("executionMode.httpAttempts"));
        verify(provider, never()).search(anyString(), anyInt());
        verifyNoInteractions(supplemental);
    }
}
