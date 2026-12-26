package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.auth.DomainProfileLoader;
import com.example.lms.service.rag.auth.DomainWhitelist;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.ClaimVerifierService.WebPassage;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.SourceAnalyzerService;
import dev.langchain4j.model.chat.ChatModel;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

class FactVerifierOfficialPassageSelectionTest {
    private static final String URL = "https://authority.example/spec#pressure";
    private static final String QUESTION = "What is the maximum chamber pressure?";
    private static final String INTRO = "This section lists unrelated installation notes. ".repeat(45);
    private static final String MATCH = "The maximum chamber pressure is 40 kilopascals.";

    private final PageContentScraper scraper = mock(PageContentScraper.class);
    private final FactVerifierService verifier = new FactVerifierService(mock(ChatModel.class),
            mock(FactStatusClassifier.class), mock(SourceAnalyzerService.class),
            mock(ClaimVerifierService.class), mock(EvidenceGate.class), mock(PromptBuilder.class));

    @BeforeEach
    void setUp() {
        var profiles = mock(DomainProfileLoader.class);
        when(profiles.isAllowedByProfile(anyString(), eq("official"))).thenReturn(true);
        ReflectionTestUtils.setField(verifier, "sourcePageScraper", scraper);
        ReflectionTestUtils.setField(verifier, "sourceDomainProfiles", profiles);
        TimeBudgetContext.set(new TimeBudget(10_000));
    }

    @AfterEach
    void clear() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void publishedSectionsBindToTheirOwnNumberedHeadingInsteadOfTheDocumentTitle() {
        String page = "RFC 9110 HTTP Semantics\n" + INTRO
                + "\n15.5.2. 401 Unauthorized\nThe request lacks valid authentication credentials.\n"
                + INTRO + "\n15.5.4. 403 Forbidden\nThe server understands but refuses the request.";
        String question = "HTTP 401과 403의 차이를 RFC 9110으로 확인해 줘.";
        for (String number : java.util.List.of("15.5.2", "15.5.4")) {
            String url = "https://www.rfc-editor.org/rfc/rfc9110.html#section-" + number;
            when(scraper.fetchEvidencePage(url, 1_000, false)).thenReturn(
                    new PageContentScraper.EvidencePage(page, false));
            Map<String, WebPassage> result = ReflectionTestUtils.invokeMethod(verifier, "fetchOfficialRepairSources",
                    Map.of("W1", new WebPassage(url, "summary")), question);
            var passage = result.get("W1");
            assertEquals(url, passage.url());
            boolean unauthorized = "15.5.2".equals(number);
            assertTrue(passage.excerpt().contains(unauthorized ? "401 Unauthorized" : "403 Forbidden"));
            assertTrue(passage.excerpt().contains(unauthorized ? "credentials" : "refuses"));
            assertFalse(passage.excerpt().contains(unauthorized ? "refuses" : "credentials"));
        }
    }

    @Test
    void twoSectionReferencesShareOneReadButNotEachOthersClaims() {
        String document = "https://www.rfc-editor.org/rfc/rfc9110.html#section-";
        String first = document + "15.5.2", other = document + "15.5.4";
        var doc = org.jsoup.Jsoup.parse("""
                <main><nav><a href="#section-15.5.2">Contents</a></nav>
                <section id="section-15.5.2"><h4><a href="#section-15.5.2">15.5.2. </a><a>Authentication</a></h4>
                <p>Valid credentials required.</p><p hidden>refused</p></section>
                <section id="section-15.5.4"><h4>15.5.4. Denial</h4><p>Request refused.</p></section></main>
                """);
        String page = ReflectionTestUtils.invokeMethod(PageContentScraper.class, "numberedStandardBody", doc);
        assertTrue(Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(PageContentScraper.class,
                "isNumberedStandard", first)));
        assertFalse(Boolean.TRUE.equals(ReflectionTestUtils.invokeMethod(PageContentScraper.class,
                "isNumberedStandard", first.replace(".org/", ".org.invalid/"))));
        when(scraper.fetchEvidencePage(first, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(page, false));
        var sources = Map.of("W1", new WebPassage(first, ""), "W2", new WebPassage(other, ""));
        Map<String, WebPassage> result = ReflectionTestUtils.invokeMethod(verifier,
                "fetchOfficialRepairSources", sources, "RFC 9110 원문");
        assertEquals(2, result.size());
        assertTrue(result.get("W1").excerpt().contains("credentials"));
        assertFalse(result.get("W1").excerpt().contains("refused"));
        assertTrue(result.get("W2").excerpt().contains("refused"));
        assertFalse(result.get("W2").excerpt().contains("credentials"));
        org.junit.jupiter.api.Assertions.assertNull(ReflectionTestUtils.invokeMethod(verifier, "numberedSectionExcerpt", document + "15.5.9", page));
        verify(scraper).fetchEvidencePage(first, 1_000, false);
        verifyNoMoreInteractions(scraper);
    }

    @Test
    void recognizesNodeOfficialPublicationHostWithoutTrustingLookalikes() {
        var profiles = new DomainProfileLoader(new DomainWhitelist());
        profiles.load();

        assertTrue(profiles.isAllowedByProfile("https://nodejs.org/en/download", "official"));
        assertTrue(profiles.isAllowedByProfile("https://nodejs.org/en/blog/release/", "official"));
        assertFalse(profiles.isAllowedByProfile("https://nodejs.org.example.com/en/download", "official"));
        assertFalse(profiles.isAllowedByProfile("https://community.nodejs.org/en/download", "official"));
    }

    @Test
    void choosesWholeLatePassageAndFetchesEquivalentDocumentOnce() {
        String duplicate = "https://authority.example/spec/#other";
        String passage = MATCH + " This limit applies during operation.";
        when(scraper.fetchEvidencePage(URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(INTRO + "\n\n" + passage + "\n\nOther notes.", false));

        Map<String, WebPassage> result = fetch(Map.of(
                "W1", new WebPassage(URL, "summary"), "W2", new WebPassage(duplicate, "same document")));

        assertEquals(Map.of("W1", new WebPassage(URL, passage)), result);
        verify(scraper).fetchEvidencePage(URL, 1_000, false);
        verifyNoMoreInteractions(scraper);
    }

    @Test
    void preservesMatchingHeadingAndFollowingAnswerBody() {
        String heading = "Return policy";
        String answer = "30 days from delivery.";
        String document = INTRO + "\n\n" + heading + "\n\n" + answer;
        when(scraper.fetchEvidencePage(URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(document, false));

        Map<String, WebPassage> result = ReflectionTestUtils.invokeMethod(verifier, "fetchOfficialRepairSources",
                Map.of("W1", new WebPassage(URL, "summary")), "What is the return policy?");

        assertEquals(new WebPassage(URL, heading + "\n\n" + answer), result.get("W1"));
    }

    @Test
    void choosesWholeSentenceFromFlattenedBody() {
        when(scraper.fetchEvidencePage(URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(INTRO + MATCH + " Further details are in the appendix.", false));

        assertEquals(Map.of("W1", new WebPassage(URL, MATCH)),
                fetch(Map.of("W1", new WebPassage(URL, "summary"))));
    }

    @Test
    void keepsQuestionAnchorsFromAdjacentSentencesAtStartOfFlattenedArticle() {
        String lead = "Node.js is released regularly. This is the current LTS. Version 26.14.0 is available. ";
        String question = "Node.js의 최신 LTS 버전은 무엇인가요? 공식 출처 링크를 알려 주세요.";
        when(scraper.fetchEvidencePage(URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(lead + INTRO, false));

        Map<String, WebPassage> sources = ReflectionTestUtils.invokeMethod(verifier, "fetchOfficialRepairSources",
                Map.of("W1", new WebPassage(URL, "summary")), question);

        String excerpt = sources.get("W1").excerpt();
        assertTrue(excerpt.startsWith(lead));
        assertTrue(excerpt.codePointCount(0, excerpt.length()) <= 1_600);
    }

    @Test
    void preservesBoundedLeadingExcerptWhenThereIsNoMatch() {
        String unrelated = "🧪".repeat(1_601);
        when(scraper.fetchEvidencePage(URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(unrelated, false));

        assertEquals(new WebPassage(URL, "🧪".repeat(1_600)),
                fetch(Map.of("W1", new WebPassage(URL, "summary"))).get("W1"));
    }

    private Map<String, WebPassage> fetch(Map<String, WebPassage> sources) {
        return ReflectionTestUtils.invokeMethod(verifier, "fetchOfficialRepairSources", sources, QUESTION);
    }
}
