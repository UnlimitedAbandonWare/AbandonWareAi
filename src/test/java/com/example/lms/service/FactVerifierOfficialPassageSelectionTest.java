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
    private static final String CALCULATION = "첨부의 규칙으로, 처음 값 8에 3을 더한 뒤 2를 더할 때 "
            + "마지막 반환값과 최종 상태를 before=값, after=숫자 형식으로 출처와 함께 알려 줘.";
    private static final String DATA = "[D1] rule.txt — USER_ATTACHMENT; rev 1; line 1; DATA_ONLY\n"
            + "더하기는 직전 값을 반환하고 상태에 입력을 더한다.";

    @Test
    void localCalculationUsesTheQuestionAndTheBoundRuleWithoutShowingTheCandidateToTheJudge() {
        String correct = "before=11, after=13 [D1]";
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        var judge = calculationJudge(calls);
        var result = judge.verifyAttachmentClaims(CALCULATION, DATA, correct, "test");
        assertTrue(result.acceptedForMemory() && result.outcomeKnown());
        assertEquals(correct, result.verifiedAnswer());
        assertFalse(result.releaseBlocked());
        assertFalse(judge.verifyAttachmentClaims(CALCULATION, DATA,
                "before=13, after=11 [D1]", "test").acceptedForMemory());
        assertEquals(2, calls.get());
    }

    @Test
    void mismatchedOrAmbiguousAttachmentCannotAuthorizeADerivedAnswer() {
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        var judge = calculationJudge(calls);
        String draft = "before=11, after=13 [D1]";
        for (String invalid : java.util.List.of(draft.replace("[D1]", "[D2]"), draft + "[W1]",
                draft + "(https://example.org)", draft.replace("13", "13kg"), draft.replace("after", "other"))) {
            assertFalse(judge.verifyAttachmentClaims(CALCULATION, DATA, invalid, "test").acceptedForMemory());
        }
        assertFalse(judge.verifyAttachmentClaims(CALCULATION, DATA + "\n" + DATA.replace("[D1]", "[D2]"),
                draft, "test").acceptedForMemory());
        assertEquals(0, calls.get());
    }

    @Test
    void literalAttachmentFieldsStayOnTheOrdinaryClaimPath() {
        var judge = mock(ClaimVerifierService.class);
        String draft = "amount=20, code=BLUE [D1]";
        String question = "첨부의 계산 결과를 amount=숫자, code=값 형식으로 그대로 옮겨 줘.";
        String data = DATA.replace("더하기는 직전 값을 반환하고 상태에 입력을 더한다.", "amount=20, code=BLUE");
        when(judge.verifyClaims(data, draft, "test")).thenReturn(
                new ClaimVerifierService.VerificationResult(draft, java.util.List.of(), true, true, false));
        for (String request : java.util.List.of(question, "첨부의 값을 amount=숫자, code=값 형식으로 옮겨 줘.")) {
            var result = localService(judge).verifyDetailed(request, data, "", draft, "test", false,
                    Map.of(), false, false, false);
            assertTrue(result.acceptedForMemory());
        }
        verify(judge, org.mockito.Mockito.times(2)).verifyClaims(data, draft, "test");
        verifyNoMoreInteractions(judge);
    }

    @Test
    void missingDerivedValuesRequireIndependentVerificationBeforeRegeneration() {
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        var service = localService(calculationJudge(calls));
        ReflectionTestUtils.setField(service, "entityExtractor",
                (com.example.lms.service.ner.NamedEntityExtractor) text -> java.util.List.of("11", "13"));
        String draft = "before=11, after=13 [D1]";
        var result = service.verifyDetailed(CALCULATION, DATA, "", draft, "test", false,
                Map.of(), false, false, false);
        assertEquals("MISSING", TraceStore.get("factVerifier.entityCoverage"));
        assertTrue(result.acceptedForMemory() && result.outcomeKnown() && !result.releaseBlocked());
        assertEquals(draft, result.answer());
        assertEquals(1, calls.get());
        verify(serviceModel).chat(org.mockito.ArgumentMatchers.<dev.langchain4j.data.message.ChatMessage>anyList());
    }

    private final ChatModel serviceModel = mock(ChatModel.class);

    private FactVerifierService localService(ClaimVerifierService judge) {
        TraceStore.installContext(new java.util.concurrent.ConcurrentHashMap<>());
        when(serviceModel.chat(org.mockito.ArgumentMatchers.<dev.langchain4j.data.message.ChatMessage>anyList()))
                .thenReturn(dev.langchain4j.model.chat.response.ChatResponse.builder()
                        .aiMessage(dev.langchain4j.data.message.AiMessage.from("CONSISTENT")).build());
        var classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(com.example.lms.service.verification.FactVerificationStatus.PASS);
        var gate = mock(EvidenceGate.class);
        when(gate.hasSufficientCoverage(anyString(), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyBoolean())).thenReturn(true);
        var sources = mock(SourceAnalyzerService.class);
        when(sources.analyze(anyString(), anyString())).thenReturn(com.example.lms.domain.enums.SourceCredibility.OFFICIAL);
        var builder = mock(PromptBuilder.class);
        when(builder.build(org.mockito.ArgumentMatchers.any(com.example.lms.prompt.PromptContext.class)))
                .thenAnswer(i -> ((com.example.lms.prompt.PromptContext) i.getArgument(0)).userQuery());
        return new FactVerifierService(serviceModel, classifier, sources, judge, gate, builder);
    }

    @Test
    void missingInputsOrAmbiguousJudgeRepliesCannotReleaseTheTuple() {
        var calls = new java.util.concurrent.atomic.AtomicInteger();
        for (String reply : java.util.List.of("{\"claims\":[]}", "{\"claims\":[\"11\"]}",
                "{\"claims\":[],\"claims\":[\"11\",\"13\"]}", "{\"claims\":[\"11\",\"13\"],\"extra\":1}")) {
            var result = calculationJudge(calls, reply).verifyAttachmentClaims(
                    CALCULATION, DATA, "before=11, after=13 [D1]", "test");
            assertFalse(result.acceptedForMemory());
        }
        assertEquals(4, calls.get());
    }

    private static ClaimVerifierService calculationJudge(java.util.concurrent.atomic.AtomicInteger calls) {
        return calculationJudge(calls, "{\"claims\":[\"11\",\"13\"]}");
    }

    private static ClaimVerifierService calculationJudge(java.util.concurrent.atomic.AtomicInteger calls, String reply) {
        return new ClaimVerifierService(new ChatModel() {
            @Override
            public dev.langchain4j.model.chat.response.ChatResponse chat(
                    java.util.List<dev.langchain4j.data.message.ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(messages.size() - 1)).singleText();
                assertTrue(prompt.contains(CALCULATION) && prompt.contains("직전 값을 반환"));
                assertFalse(prompt.contains("before=11") || prompt.contains("before=13"));
                calls.incrementAndGet();
                return dev.langchain4j.model.chat.response.ChatResponse.builder()
                        .aiMessage(dev.langchain4j.data.message.AiMessage.from(reply))
                        .build();
            }
        }, null);
    }
    @Test
    void entityInputSeparatesOnlyRequestedKeysAndTerminalMarkersFromActualValues() {
        String question = "첨부로 계산한 값을 total=숫자, code=값 형식으로 표시해 줘.";
        String answer = "total=37, code=Ghost-91 [D1]";
        String input = FactVerifierService.entityInput(question, answer);
        assertFalse(input.contains("total") || input.contains("code") || input.contains("[D1]"));
        assertTrue(input.contains("37") && input.contains("Ghost-91"));
        String other = FactVerifierService.entityInput(question,
                "origin=Phantom, the code=Lyra [W1](https://authority.example/spec)");
        assertTrue(other.contains("origin=Phantom") && other.contains("code=Lyra"));
        assertFalse(other.contains("authority.example"));
        String literal = FactVerifierService.entityInput("설명해 줘.",
                "code=Lyra and `[D1]`");
        assertEquals("code=Lyra and `[D1]`", literal);
    }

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
    void strictAnswerReadsOnlyPromotedStandardSectionsAndStillRequiresEachMarker() {
        String question = "RFC 9110 sections 15.5.2 and 15.5.4. Explain both responses.";
        String first = "https://www.rfc-editor.org/rfc/rfc9110.html#section-15.5.2";
        String other = first.replace("15.5.2", "15.5.4");
        var sources = new java.util.LinkedHashMap<String, WebPassage>();
        sources.put("W1", new WebPassage(first, "First snippet"));
        sources.put("W2", new WebPassage(other, "Second snippet"));
        when(scraper.fetchEvidencePage(first, 1_000, false))
                .thenReturn(new PageContentScraper.EvidencePage(null, false));
        var decision = verifier.verifyDetailed(question, "", "", "Unsupported draft.", "test", false,
                sources, true, true, false);
        verify(scraper).fetchEvidencePage(first, 1_000, false);
        assertFalse(decision.acceptedForMemory());

        String a = "Credentials required. [W1](" + first + ")";
        String b = "Request refused. [W2](" + other + ")";
        assertTrue(FactVerifierService.coversStandardSections(sources, a + "\n" + b));
        assertFalse(FactVerifierService.coversStandardSections(sources, a));
        assertFalse(FactVerifierService.coversStandardSections(sources, a + "\n" + a));
        assertFalse(FactVerifierService.coversStandardSections(sources, a.replace(first, other) + "\n" + b));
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
