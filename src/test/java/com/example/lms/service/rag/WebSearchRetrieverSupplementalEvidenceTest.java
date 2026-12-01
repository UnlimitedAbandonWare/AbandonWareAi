package com.example.lms.service.rag;

import com.acme.aicore.adapters.search.CachedWebSearch;
import com.acme.aicore.domain.model.SearchBundle;
import com.acme.aicore.domain.model.WebSearchQuery;
import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.WebSearchProvider;
import com.example.lms.service.rag.auth.AuthorityScorer;
import com.example.lms.service.rag.detector.GameDomainDetector;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.rag.filter.EducationDocClassifier;
import com.example.lms.service.rag.filter.GenericDocClassifier;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import reactor.core.publisher.Mono;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class WebSearchRetrieverSupplementalEvidenceTest {
    private final WebSearchProvider primary = mock(WebSearchProvider.class);
    private final CachedWebSearch supplemental = mock(CachedWebSearch.class);
    private final PageContentScraper scraper = mock(PageContentScraper.class);
    private final AuthorityScorer authority = mock(AuthorityScorer.class);
    private final GameDomainDetector detector = mock(GameDomainDetector.class);
    private final WebSearchRetriever retriever = new WebSearchRetriever(primary, supplemental, scraper,
            authority, mock(GenericDocClassifier.class), detector, mock(EducationDocClassifier.class));

    @AfterEach
    void clearRequestState() {
        TraceStore.clear();
        com.abandonware.ai.addons.budget.TimeBudgetContext.clear();
        com.example.lms.service.guard.GuardContextHolder.clear();
    }

    @Test
    void supplementalResultRetainsSourceUrlForEvidenceAndScraping() {
        String url = "https://docs.example/supplemental";
        List<Content> out = retrieve(List.of(doc("one", url)), Map.of());

        assertEquals(1, out.size());
        assertEquals(url, out.get(0).textSegment().metadata().getString("url"));
        assertEquals(url, out.get(0).textSegment().metadata().getString("source"));
        assertTrue(out.get(0).textSegment().text().contains("Synthetic title - Synthetic evidence"));
        verify(scraper).fetchText(eq(url), anyInt());
    }

    @Test
    void equalSupplementalTextFromDifferentUrlsKeepsBothSources() {
        String first = "https://docs.example/one";
        String second = "https://docs.example/two";
        List<Content> out = retrieve(List.of(doc("one", first), doc("two", second)), Map.of());

        assertEquals(2, out.size(), "different source URLs must not collapse because title/snippet match");
        assertEquals(java.util.Set.of(first, second), out.stream()
                .map(c -> c.textSegment().metadata().getString("url"))
                .collect(java.util.stream.Collectors.toSet()));
    }

    @Test
    void strictAuthorityFilterCanUseSupplementalSourceUrl() {
        String url = "https://docs.example/authority";
        when(authority.weightFor(url)).thenReturn(1.0);
        List<Content> out = retrieve(List.of(doc("one", url)),
                Map.of("web.authorityMin", 0.5, "web.authorityMin.strict", true));

        assertEquals(1, out.size(), "known authoritative supplemental evidence must survive the URL filter");
        assertEquals(url, out.get(0).textSegment().metadata().getString("url"));
    }

    @Test
    void supplementalResultWithoutUrlDoesNotInventOne() {
        List<Content> out = retrieve(List.of(doc("one", null)), Map.of());
        assertEquals(1, out.size());
        assertNull(out.get(0).textSegment().metadata().getString("url"));
        verifyNoInteractions(scraper);
    }

    private List<Content> retrieve(List<SearchBundle.Doc> docs, Map<String, Object> settings) {
        when(primary.search(anyString(), anyInt())).thenReturn(List.of());
        when(detector.detect(anyString())).thenReturn("GENERAL");
        when(scraper.fetchText(anyString(), anyInt())).thenReturn("");
        when(supplemental.searchMulti(any(WebSearchQuery.class), eq(2)))
                .thenReturn(Mono.just(new SearchBundle("web", docs)));
        return retriever.retrieve(QueryUtils.buildQuery("Synthetic evidence", settings));
    }

    private static SearchBundle.Doc doc(String id, String url) {
        return new SearchBundle.Doc(id, "Synthetic title", "Synthetic evidence", url, null);
    }
}
