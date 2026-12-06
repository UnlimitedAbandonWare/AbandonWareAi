package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.domain.enums.SourceCredibility;
import com.example.lms.gptsearch.decision.DynamicRagRoutePolicy.DynamicRagRoute;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.auth.DomainProfileLoader;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.verification.SourceAnalyzerService;
import com.example.lms.trace.SafeRedactor;
import com.example.lms.util.HashUtil;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.net.URI;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class R5OfficialOriginRetrievalTest {
    private static final String URL = "https://docs.example.org/releases/atlas-server-2-1-9/";
    private static final String QUESTION =
            "Atlas Server 2.1.x 오픈소스 지원을 마무리한 릴리스 버전과 권장 업그레이드 라인을 알려 주세요.";
    private static final String INDEX_BODY = "Atlas Server 2.1.9 maintenance release is available.";
    private static final String FACTS = "Atlas Server 2.1.9 ends open source support for Atlas Server 2.1.x. "
            + "Upgrade to Atlas Server 2.2.x or 2.3.x.";
    private static final String PAGE_BODY = INDEX_BODY + "\n" + "Release information describes resolved issues. ".repeat(13)
            + "\n" + FACTS;

    @AfterEach
    void clearState() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {"AUTO", "FORCE_LIGHT"})
    void matchedPrefetchUsesExactPublisherBodyWithoutAnotherSearch(String mode) {
        var scraper = mock(PageContentScraper.class);
        when(scraper.fetchRequestedPage(eq(URI.create(URL)), anyInt()))
                .thenReturn(new PageContentScraper.RequestedPage("FETCHED", URL, "Atlas Server", PAGE_BODY, 1));
        var result = run(mode, scraper, true);
        assertEquals(URL, RagEvidenceAttributionService.publicContentSourceUrl(result));
        assertTrue(result.textSegment().text().contains(FACTS));
        assertEquals("brave", result.textSegment().metadata().getString("provider"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"wrong_document", "unofficial", "provider_429", "no_budget"})
    void unverifiedOrUnavailableOriginKeepsOnlyIndexedText(String reason) {
        var scraper = mock(PageContentScraper.class);
        when(scraper.fetchRequestedPage(eq(URI.create(URL)), anyInt())).thenReturn(
                new PageContentScraper.RequestedPage("FETCHED", "https://docs.example.org/other", "Atlas", PAGE_BODY, 1));
        if (reason.equals("provider_429")) {
            TraceStore.put("web.brave.attempt.runs", List.of(Map.of("httpStatus", 429)));
        }
        if (reason.equals("no_budget")) TimeBudgetContext.set(new TimeBudget(100));
        var result = run("AUTO", scraper, !reason.equals("unofficial"));
        assertFalse(result.textSegment().text().contains(FACTS));
        assertTrue(result.textSegment().text().contains(INDEX_BODY));
        if (!reason.equals("wrong_document")) verifyNoInteractions(scraper);
    }

    @org.junit.jupiter.api.Test
    void onlyCurrentFetchedOriginDefinesTheExplicitDocumentQuestion() {
        var answerSource = new com.example.lms.service.verification.ClaimVerifierService.WebPassage(URL, FACTS);
        var selected = Map.of("W1", answerSource);
        org.junit.jupiter.api.Assertions.assertNull(ChatWorkflow.scopedOriginQuestion(URL, selected));

        TraceStore.put("web.origin.fetchOutcome", "FETCHED");
        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256("https://docs.example.org/other"));
        org.junit.jupiter.api.Assertions.assertNull(ChatWorkflow.scopedOriginQuestion(URL, selected));
        TraceStore.putInternal("web.origin.boundLocator", HashUtil.sha256(URL));
        org.junit.jupiter.api.Assertions.assertNull(ChatWorkflow.scopedOriginQuestion("What happened?", selected));
        org.junit.jupiter.api.Assertions.assertNull(
                ChatWorkflow.scopedOriginQuestion(URL, Map.of("W1", answerSource, "W2", answerSource)));
        assertTrue(ChatWorkflow.scopedOriginQuestion(URL, selected).startsWith(URL));
        assertTrue(ChatWorkflow.scopedOriginQuestion(URL, selected).contains("unconfirmed"));
        assertTrue(ChatWorkflow.scopedOriginQuestion(URL, selected).contains("title and explicitly stated purpose"));
        assertFalse(ChatWorkflow.scopedOriginQuestion(URL + " 분석해 줘.", selected)
                .contains("title and explicitly stated purpose"));
    }

    @org.junit.jupiter.api.Test
    void onlyTheCurrentlyHydratedPublisherUsesTheOriginalCoverageQuestion() {
        String rewritten = "Atlas 2 maintenance expansion for another product line.";
        var plain = Metadata.from(Map.of("url", URL));
        var hydrated = Metadata.from(Map.of("url", URL, "publisherOriginExcerpt", "true"));
        var indexed = Content.from(TextSegment.from(INDEX_BODY, plain));
        var original = Content.from(TextSegment.from(PAGE_BODY, hydrated));
        assertEquals(rewritten, ChatWorkflow.publisherCoverageQuestion(QUESTION, rewritten, List.of(original)));

        TraceStore.put("web.origin.publisherHydrated", true);
        assertEquals(rewritten, ChatWorkflow.publisherCoverageQuestion(QUESTION, rewritten, List.of(indexed)));
        assertEquals(QUESTION, ChatWorkflow.publisherCoverageQuestion(QUESTION, rewritten, List.of(original)));
    }

    private static Content run(String mode, PageContentScraper scraper, boolean official) {
        var source = Content.from(TextSegment.from(INDEX_BODY, Metadata.from(Map.of(
                "url", URL, "source", URL, "title", "Atlas Server", "provider", "brave"))));
        var retriever = new WebSearchRetriever(null, null, scraper, null, null, null, null);
        var profiles = mock(DomainProfileLoader.class);
        var analyzer = mock(SourceAnalyzerService.class);
        when(profiles.isAllowedByProfile(URL, "official")).thenReturn(official);
        when(analyzer.analyze(eq(""), org.mockito.ArgumentMatchers.anyString())).thenReturn(SourceCredibility.OFFICIAL);
        ReflectionTestUtils.setField(retriever, "comparisonSourceProfiles", profiles);
        ReflectionTestUtils.setField(retriever, "comparisonSourceAnalyzer", analyzer);
        var meta = new HashMap<String, Object>();
        meta.put("searchMode", mode);
        meta.put("rag.dynamic.route", DynamicRagRoute.LITE_RAG);
        meta.put("prefetch.web.query", QUESTION);
        meta.put("prefetch.web.queryHash", SafeRedactor.hashValue(QUESTION));
        meta.put("web.chatWorkflowPreparedQueryHash", HashUtil.sha256(QUESTION));
        meta.put("prefetch.web.snippets", List.of(source));
        var hints = OrchestrationHints.builder().allowWeb(true).build();
        var request = new ChatWebRetrievalStep.Request(QUESTION, List.of(QUESTION), 2, 42L,
                meta, hints, false, null, true, mode.equals("FORCE_LIGHT"));
        var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("duplicate search"),
                q -> fail("duplicate analyzed search"), retriever, () -> false);
        assertEquals(1, result.size());
        return result.get(0);
    }
}
