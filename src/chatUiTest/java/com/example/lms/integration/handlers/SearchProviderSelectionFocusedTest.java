package com.example.lms.integration.handlers;

import com.example.lms.gptsearch.decision.SearchDecisionService;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.gptsearch.web.ProviderId;
import com.example.lms.gptsearch.web.WebSearchProvider;
import com.example.lms.gptsearch.web.dto.WebSearchQuery;
import com.example.lms.gptsearch.web.dto.WebSearchResult;
import com.example.lms.service.rag.QueryUtils;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class SearchProviderSelectionFocusedTest {
    private final SearchDecisionService decisions = new SearchDecisionService();
    private final List<ProviderId> calls = new ArrayList<>();
    private final AdaptiveWebSearchHandler handler = new AdaptiveWebSearchHandler(
            decisions, List.of(provider(ProviderId.NAVER), provider(ProviderId.TAVILY), provider(ProviderId.SERPAPI)),
            null, null, null);

    @Test
    void unknownExplicitSelectionDoesNotUseDefaultProviders() {
        var decision = decisions.decide("project documentation", SearchMode.FORCE_LIGHT, List.of("retired-search"), 5);
        assertThat(decision.providers()).isEmpty();
        assertThat(decision.shouldSearch()).isFalse();

        search("project documentation", Map.of("webProviders", List.of("retired-search")));
        assertThat(calls).isEmpty();
    }

    @Test
    void mixedExplicitSelectionKeepsOnlyRecognizedProvidersInOrder() {
        search("project documentation", Map.of("providers", "naver, retired-search, tavily"));
        assertThat(calls).containsExactly(ProviderId.NAVER, ProviderId.TAVILY);
    }

    @Test
    void omittedSelectionUsesLanguageOrder() {
        search("project documentation", Map.of());
        assertThat(calls).containsExactly(ProviderId.TAVILY, ProviderId.NAVER);

        calls.clear();
        search("프로젝트 문서", Map.of());
        assertThat(calls).containsExactly(ProviderId.NAVER, ProviderId.TAVILY);
    }

    private void search(String text, Map<String, Object> hints) {
        var metadata = new java.util.HashMap<>(hints);
        metadata.put("useWebSearch", true);
        metadata.put("searchMode", "FORCE_LIGHT");
        handler.doHandle(QueryUtils.buildQuery(text, metadata), new ArrayList<>());
    }

    private WebSearchProvider provider(ProviderId id) {
        return new WebSearchProvider() {
            @Override
            public WebSearchResult search(WebSearchQuery query) {
                calls.add(id);
                return new WebSearchResult(id.name(), List.of());
            }

            @Override
            public ProviderId id() {
                return id;
            }
        };
    }
}
