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
    @org.junit.jupiter.api.Test
    void directQualifiedMemberKeepsTheExactSelectedEditionForClaimVerification() {
        String url = "https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Deque.html";
        String q = url + " 이 공식 문서에서 Deque.offerLast의 동작을 확인해 줘. 결과를 출처와 함께 알려 줘.";
        com.example.lms.util.QueryTypeHeuristics.JavaOfficialSource source =
                com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(q);
        assertTrue(source.matches(url));
        assertFalse(source.matches(url.replace("/21/", "/17/")));
        for (String invalid : List.of(q.replace("docs.oracle.com", "manual.example"),
                q.replace("Deque.offerLast", "Queue.offerLast"), q.replace("확인해 줘", "확인하지 마"),
                q.replace("https:", "http:"), q + " Java 17과 비교해 줘.")) {
            Object result = com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(invalid);
            org.junit.jupiter.api.Assertions.assertNull(result);
        }
    }

    @org.junit.jupiter.api.Test
    void directMemberCannotSilentlySwitchToAnotherFragmentOfTheSameDocument() {
        String url = "https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Deque.html";
        String check = " 이 공식 문서에서 Deque.offerLast의 반환값을 확인해 줘.";
        String section = " 이 공식 문서의 Deque.offerLast 설명을 읽어 줘.";
        for (String instruction : List.of(check, section)) {
            var page = URI.create(url);
            var good = url + "#offerLast(E)" + instruction;
            assertEquals(page, com.example.lms.service.rag.extract.RequestedSourceUrl.fromQuery(good));
            assertEquals(page, com.example.lms.service.rag.extract.RequestedSourceUrl.fromQuery(url + "#overview" + instruction));
            assertEquals(page, com.example.lms.service.rag.extract.RequestedSourceUrl.fromQuery(url + "#offerFirst(E)"));
            assertEquals("offerLast", com.example.lms.service.rag.extract.RequestedSourceUrl.requestedMember(page, good));
            assertTrue(com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(good).matches(url));
            for (String anchor : List.of("#offerFirst(E)", "#offerFirst%28E%29", "#offerLastOther(E)")) {
                String bad = url + anchor + instruction;
                org.junit.jupiter.api.Assertions.assertNull(
                        com.example.lms.service.rag.extract.RequestedSourceUrl.fromQuery(bad));
                org.junit.jupiter.api.Assertions.assertNull(
                        com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(bad + " Java 21 Deque 공식 API"));
                org.junit.jupiter.api.Assertions.assertNull(
                        com.example.lms.service.rag.extract.RequestedSourceUrl.verificationSource(bad));
                org.junit.jupiter.api.Assertions.assertNull(
                        com.example.lms.service.rag.extract.RequestedSourceUrl.requestedMember(page, bad));
            }
        }
    }

    @org.junit.jupiter.api.Test
    void qualifiedMethodMustBelongToTheSingleSelectedClass() {
        var page = URI.create("https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/Deque.html");
        String prompt = page + " 이 공식 문서에서 Deque.offerLast의 반환값을 확인해 줘.";
        assertEquals("offerLast", com.example.lms.service.rag.extract.RequestedSourceUrl.requestedMember(page, prompt));
        for (String invalid : List.of(prompt.replace("Deque.offerLast", "List.offerLast"),
                prompt + " Deque.remove도 확인해.", prompt.replace("확인해 줘", "확인하지 마"))) {
            org.junit.jupiter.api.Assertions.assertNull(
                    com.example.lms.service.rag.extract.RequestedSourceUrl.requestedMember(page, invalid));
        }
    }

    @org.junit.jupiter.api.Test
    void namedApiInsertionQuestionTargetsTheAdmissionContract() {
        var page = URI.create("https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/TreeSet.html");
        String q = "Java 21 TreeSet에서 중복 값을 허용하는지 공식 API 근거로 알려 줘.";
        assertEquals("add", com.example.lms.service.rag.extract.RequestedSourceUrl.requestedMember(page, q));
        org.junit.jupiter.api.Assertions.assertNull(com.example.lms.service.rag.extract.RequestedSourceUrl
                .requestedMember(page, q.replace("21", "17")));
        org.junit.jupiter.api.Assertions.assertNull(com.example.lms.service.rag.extract.RequestedSourceUrl
                .requestedMember(page, q.replace("중복 값을 허용하는지", "정렬 방식은 무엇인지")));
    }

    @org.junit.jupiter.api.Test
    void exactApiDocumentSuppliesOnlyTheRequestedPublisherPassage() {
        String query = "Java 21 ArrayDeque의 공식 API 문서를 찾아서 null 허용 여부와 출처를 알려 줘.";
        String url = "https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/ArrayDeque.html";
        var scraper = mock(PageContentScraper.class);
        String body = "ArrayDeque implements Deque. Null elements are prohibited.";
        when(scraper.fetchRequestedPage(eq(URI.create(url)), anyInt())).thenReturn(
                new PageContentScraper.RequestedPage("FETCHED", url, "ArrayDeque", body, 1));
        var retriever = new WebSearchRetriever(null, null, scraper, null, null, null, null);
        var request = new ChatWebRetrievalStep.Request(query, List.of(query), 2, 42L,
                Map.of("searchMode", "AUTO"), OrchestrationHints.builder().allowWeb(true).build(),
                false, null, false, false);
        var result = ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("duplicate lookup"),
                q -> fail("duplicate analysis"), retriever, () -> false);
        assertEquals(1, result.size());
        assertEquals(url, RagEvidenceAttributionService.publicContentSourceUrl(result.get(0)));
        assertTrue(result.get(0).textSegment().text().contains(body));
    }

    @ParameterizedTest
    @ValueSource(strings = {"검색은 하지 말아 주세요.", "웹 검색 없이.", "No need to search the web."})
    void prohibitionReachesDirectReadsAndFallbacks(String veto) {
        String query = "Java 17 TreeMap 공식 API를 확인해 줘. " + veto;
        var scraper = mock(PageContentScraper.class);
        var retriever = new WebSearchRetriever(null, null, scraper, null, null, null, null);
        var request = new ChatWebRetrievalStep.Request(query, List.of(query), 1, 8L,
                Map.of("searchMode", "FORCE_LIGHT"), OrchestrationHints.builder().allowWeb(true).build(),
                false, null, false, true);
        assertTrue(ChatWebRetrievalStep.run(request, (q, k, s, m) -> fail("search forbidden"),
                q -> fail("analysis forbidden"), retriever, () -> true).isEmpty());
        verifyNoInteractions(scraper);
    }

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
        meta.put("prefetch.web.searchMode", mode);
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
