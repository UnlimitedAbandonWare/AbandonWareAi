package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.extract.PageContentScraper;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.FactVerificationStatus;
import com.example.lms.service.verification.SourceAnalyzerService;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

class FactVerifierOrdinarySourceHydrationTest {
    private static final String QUESTION = "What is the maximum chamber pressure?";
    private static final String FIRST_URL = "https://authority.example/spec";
    private static final String SECOND_URL = "https://evidence.example/inspection";
    private static final String THIRD_URL = "https://third.example/notes";
    private static final String SNIPPET = "A short snippet without the answer.";
    private static final String ORIGINAL = "The maximum chamber pressure is 40 kilopascals.";

    private final List<String> events = new ArrayList<>();
    private final List<String> metaPrompts = new ArrayList<>();
    private final List<String> claimPrompts = new ArrayList<>();
    private PageContentScraper scraper;
    private SourceAnalyzerService analyzer;

    @BeforeEach
    void setUp() {
        scraper = mock(PageContentScraper.class);
        analyzer = mock(SourceAnalyzerService.class);
        TimeBudgetContext.set(new TimeBudget(10_000));
    }

    @AfterEach
    void clear() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void fetchesTwoLeadingDocumentsBeforeMetaAndUsesTheSamePassageForExactCitation() {
        String secondOriginal = "An independent inspection confirms the same pressure limit.";
        when(scraper.fetchEvidencePage(eq(FIRST_URL), eq(1_000), eq(false))).thenAnswer(invocation -> {
            events.add("fetch1");
            return new PageContentScraper.EvidencePage("Unrelated introduction.\n\n" + ORIGINAL, false);
        });
        when(scraper.fetchEvidencePage(eq(SECOND_URL), eq(1_000), eq(false))).thenAnswer(invocation -> {
            events.add("fetch2");
            return new PageContentScraper.EvidencePage(secondOriginal, false);
        });
        FactVerifierService service = service(true);
        String context = context(SNIPPET, "snippet two", "snippet three");
        String draft = ORIGINAL + " [W1]";

        var result = service.verifyOrdinaryWebSubset(QUESTION, context, "", draft, "answer-model", false,
                passages(), true);

        assertTrue(result.attributedRepairAccepted());
        assertEquals("partial", result.status());
        assertTrue(result.answer().contains("[W1](" + FIRST_URL + ")"));
        assertEquals(List.of("fetch1", "fetch2", "meta"), events);
        assertEquals(1, claimPrompts.size());
        assertTrue(metaPrompts.get(0).contains(ORIGINAL));
        assertFalse(metaPrompts.get(0).contains(SNIPPET));
        assertTrue(claimPrompts.get(0).contains(ORIGINAL));
        assertFalse(claimPrompts.get(0).contains(SNIPPET));
        verify(scraper).fetchEvidencePage(FIRST_URL, 1_000, false);
        verify(scraper).fetchEvidencePage(SECOND_URL, 1_000, false);
        verify(scraper, never()).fetchEvidencePage(eq(THIRD_URL), anyInt(), anyBoolean());
        assertEquals(2, TraceStore.get("factVerifier.ordinaryOrigin.attempts"));
        assertEquals(2, TraceStore.get("factVerifier.ordinaryOrigin.successes"));
        assertEquals(2, TraceStore.get("factVerifier.ordinaryOrigin.applied"));
    }

    @Test
    void emptyAndUnavailableBodiesKeepTheAdmissibleSnippetWithoutOriginApplication() {
        when(scraper.fetchEvidencePage(FIRST_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage("", false));
        when(scraper.fetchEvidencePage(SECOND_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(null, false));
        FactVerifierService service = service(true);
        String draft = "A short snippet without the answer. [W1]";

        var result = service.verifyOrdinaryWebSubset(QUESTION, context(SNIPPET, "second snippet", "third snippet"),
                "", draft, "answer-model", false, passages(), true);

        assertTrue(result.attributedRepairAccepted());
        assertEquals(2, TraceStore.get("factVerifier.ordinaryOrigin.attempts"));
        assertEquals(0, TraceStore.get("factVerifier.ordinaryOrigin.successes"));
        assertEquals(0, TraceStore.get("factVerifier.ordinaryOrigin.applied"));
        assertEquals(0, TraceStore.get("factVerifier.ordinaryOrigin.appliedCodePoints"));
        assertTrue(claimPrompts.get(0).contains(SNIPPET));
        verify(scraper, never()).fetchEvidencePage(eq(THIRD_URL), anyInt(), anyBoolean());
    }

    @Test
    void distantQualifiedFactsShareOneBoundedExcerptForMetaAndExactBinding() {
        String question = "What are the chamber pressure and valve temperature limits?";
        String first = "The chamber pressure may reach 40 kilopascals during calibration only.";
        String second = "The valve temperature must stay below 18 degrees while the pump is idle.";
        String distractor = "The exterior coating comes in blue and white.";
        when(scraper.fetchEvidencePage(FIRST_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(first + "\n\n" + (distractor + "\n").repeat(50) + second, false));
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        AtomicReference<Map<String, ClaimVerifierService.WebPassage>> bound = new AtomicReference<>();
        when(claims.verifyOrdinaryAttributedSubset(eq(question), anyString(), eq("answer-model"), anyMap()))
                .thenAnswer(invocation -> {
                    bound.set(invocation.getArgument(3));
                    return new ClaimVerifierService.VerificationResult(invocation.getArgument(1), List.of(), true, true);
                });

        var result = service(claims).verifyOrdinaryWebSubset(question,
                context(SNIPPET, "second snippet", "third snippet"), "", first + " [W1] " + second + " [W1]",
                "answer-model", false, passages(), true);

        assertTrue(result.attributedRepairAccepted());
        String excerpt = bound.get().get("W1").excerpt();
        assertEquals(first + "\n\n" + second, excerpt);
        assertEquals(FIRST_URL, bound.get().get("W1").url());
        assertTrue(metaPrompts.get(0).contains(excerpt));
        assertFalse(metaPrompts.get(0).contains(distractor));
        assertEquals(excerpt.codePointCount(0, excerpt.length()),
                TraceStore.get("factVerifier.ordinaryOrigin.appliedCodePoints"));
    }

    @Test
    void accessFailureStopsTheOptionalFetchPassWithoutAnotherDocument() {
        when(scraper.fetchEvidencePage(FIRST_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(null, true));
        FactVerifierService service = service(true);

        service.verifyOrdinaryWebSubset(QUESTION, context(SNIPPET, "second snippet", "third snippet"), "",
                "A short snippet without the answer. [W1]", "answer-model", false,
                passages(), true);

        verify(scraper).fetchEvidencePage(FIRST_URL, 1_000, false);
        verify(scraper, never()).fetchEvidencePage(eq(SECOND_URL), anyInt(), anyBoolean());
        verify(scraper, never()).fetchEvidencePage(eq(THIRD_URL), anyInt(), anyBoolean());
        assertEquals(1, TraceStore.get("factVerifier.ordinaryOrigin.attempts"));
    }

    @Test
    void speculativeOriginalsCannotAuthorizeTheContrarySnippetCitation() {
        assertUntrustedOriginalCannotAuthorizeCitation(
                com.example.lms.domain.enums.SourceCredibility.FAN_MADE_SPECULATION);
    }

    @Test
    void conflictingOriginalsCannotAuthorizeTheContrarySnippetCitation() {
        assertUntrustedOriginalCannotAuthorizeCitation(
                com.example.lms.domain.enums.SourceCredibility.CONFLICTING);
    }

    @Test
    void missingCitationMarkersCannotBecomePublishedClaimCitations() {
        FactVerifierService service = service(false);

        var result = service.verifyOrdinaryWebSubset(QUESTION, context(SNIPPET, "second snippet", "third snippet"), "",
                ORIGINAL + " [W9]", "answer-model", false, passages(), true);

        assertFalse(result.attributedRepairAccepted());
        assertFalse(result.answer().contains("[W9]("));
        assertTrue(claimPrompts.isEmpty());
    }

    private void assertUntrustedOriginalCannotAuthorizeCitation(
            com.example.lms.domain.enums.SourceCredibility credibility) {
        String untrusted = "Unconfirmed rumors speculate about a pressure limit.";
        when(scraper.fetchEvidencePage(FIRST_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(untrusted, false));
        when(analyzer.analyze(QUESTION, untrusted)).thenReturn(credibility);
        FactVerifierService service = service(false);

        var result = service.verifyOrdinaryWebSubset(QUESTION, context(SNIPPET, "second snippet", "third snippet"), "",
                ORIGINAL + " [W1]", "answer-model", false, passages(), true);

        assertFalse(result.attributedRepairAccepted());
        assertFalse(result.answer().contains("[W1](" + FIRST_URL + ")"));
        assertTrue(result.releaseBlocked());
        assertTrue(claimPrompts.isEmpty());
        assertEquals(1, TraceStore.get("factVerifier.ordinaryOrigin.successes"));
        assertEquals(0, TraceStore.get("factVerifier.ordinaryOrigin.applied"));
    }

    @Test
    void hydrationPreservesCompleteRetainedExcerptMetadata() {
        when(scraper.fetchEvidencePage(FIRST_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(ORIGINAL, false));
        var withCompleteFlag = passages();
        withCompleteFlag.put("W1", new ClaimVerifierService.WebPassage(FIRST_URL, SNIPPET, true));
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        AtomicReference<Map<String, ClaimVerifierService.WebPassage>> exactPassages = new AtomicReference<>();
        when(claims.verifyOrdinaryAttributedSubset(eq(QUESTION), anyString(), eq("answer-model"), anyMap()))
                .thenAnswer(invocation -> {
                    exactPassages.set(invocation.getArgument(3));
                    return new ClaimVerifierService.VerificationResult(invocation.getArgument(1), List.of(), true, true);
                });
        FactVerifierService service = service(claims);

        var result = service.verifyOrdinaryWebSubset(QUESTION, context(SNIPPET, "second snippet", "third snippet"), "",
                ORIGINAL + " [W1]", "answer-model", false, withCompleteFlag, true);

        assertTrue(result.attributedRepairAccepted());
        assertEquals(ORIGINAL, exactPassages.get().get("W1").excerpt());
        assertTrue(exactPassages.get().get("W1").completeRetainedExcerpt());
    }

    @Test
    void duplicateDocumentEntriesAreNotFetchedAgain() {
        String duplicate = FIRST_URL + "#fragment";
        var duplicatePassages = new LinkedHashMap<String, ClaimVerifierService.WebPassage>();
        duplicatePassages.put("W1", new ClaimVerifierService.WebPassage(FIRST_URL, SNIPPET));
        duplicatePassages.put("W2", new ClaimVerifierService.WebPassage(duplicate, "duplicate snippet"));
        duplicatePassages.put("W3", new ClaimVerifierService.WebPassage(THIRD_URL, "third snippet"));
        when(scraper.fetchEvidencePage(FIRST_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage(ORIGINAL, false));
        when(scraper.fetchEvidencePage(THIRD_URL, 1_000, false)).thenReturn(
                new PageContentScraper.EvidencePage("A distinct third document.", false));
        FactVerifierService service = service(true);

        service.verifyOrdinaryWebSubset(QUESTION, context(SNIPPET, "duplicate snippet", "third snippet"), "",
                ORIGINAL + " [W1]", "answer-model", false, duplicatePassages, true);

        verify(scraper).fetchEvidencePage(FIRST_URL, 1_000, false);
        verify(scraper).fetchEvidencePage(THIRD_URL, 1_000, false);
        verify(scraper, never()).fetchEvidencePage(eq(duplicate), anyInt(), anyBoolean());
        verify(scraper, never()).fetchEvidencePage(eq(SECOND_URL), anyInt(), anyBoolean());
        assertEquals(2, TraceStore.get("factVerifier.ordinaryOrigin.attempts"));
    }

    @Test
    void followUpHighRiskAndDeniedFetchDoNotStartOriginalReads() {
        FactVerifierService service = service(true);
        var passages = passages();
        String draft = "A short snippet without the answer. [W1]";
        String context = context(SNIPPET, "second snippet", "third snippet");

        service.verifyOrdinaryWebSubset(QUESTION, context, "Earlier established topic memory with enough length.",
                draft, "answer-model", true, passages, true);
        service.verifyOrdinaryWebSubset("약 복용량은?", context, "", draft, "answer-model", false, passages, true);
        service.verifyOrdinaryWebSubset(QUESTION, context, "", draft, "answer-model", false, passages, false);

        verifyNoInteractions(scraper);
        assertEquals(0, TraceStore.get("factVerifier.ordinaryOrigin.attempts"));
    }

    private FactVerifierService service(boolean acceptingJudge) {
        ChatModel meta = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                events.add("meta");
                String prompt = ((UserMessage) messages.get(0)).singleText();
                metaPrompts.add(prompt);
                return reply("{\"verdict\":\"CONSISTENT\"}");
            }
        };
        ChatModel claimJudge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((UserMessage) messages.get(0)).singleText();
                claimPrompts.add(prompt);
                return reply("{\"verdicts\":[" + acceptingJudge + "]}");
            }
        };
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString())).thenReturn(FactVerificationStatus.PASS);
        ClaimVerifierService claims = acceptingJudge
                ? new ClaimVerifierService(claimJudge, null)
                : mock(ClaimVerifierService.class);
        if (!acceptingJudge) {
            when(claims.verifyClaims(anyString(), anyString(), anyString())).thenReturn(
                    new ClaimVerifierService.VerificationResult("정보 없음", List.of("unsupported"), true, false));
        }
        return service(meta, classifier, claims);
    }

    private FactVerifierService service(ClaimVerifierService claims) {
        ChatModel meta = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                events.add("meta");
                String prompt = ((UserMessage) messages.get(0)).singleText();
                metaPrompts.add(prompt);
                return reply("{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString())).thenReturn(FactVerificationStatus.PASS);
        return service(meta, classifier, claims);
    }

    private FactVerifierService service(ChatModel meta, FactStatusClassifier classifier, ClaimVerifierService claims) {
        PromptBuilder prompts = mock(PromptBuilder.class);
        when(prompts.build(any(PromptContext.class))).thenAnswer(i -> ((PromptContext) i.getArgument(0)).userQuery());
        EvidenceGate evidence = mock(EvidenceGate.class);
        when(evidence.hasSufficientCoverage(anyString(), any(), any(), any(), anyBoolean())).thenReturn(true);
        FactVerifierService service = new FactVerifierService(meta, classifier, analyzer, claims, evidence, prompts);
        ReflectionTestUtils.setField(service, "factVerifyApiFirstEnabled", false);
        ReflectionTestUtils.setField(service, "sourcePageScraper", scraper);
        return service;
    }

    private static Map<String, ClaimVerifierService.WebPassage> passages() {
        var passages = new LinkedHashMap<String, ClaimVerifierService.WebPassage>();
        passages.put("W1", new ClaimVerifierService.WebPassage(FIRST_URL, SNIPPET));
        passages.put("W2", new ClaimVerifierService.WebPassage(SECOND_URL, "second snippet"));
        passages.put("W3", new ClaimVerifierService.WebPassage(THIRD_URL, "third snippet"));
        return passages;
    }

    private static String context(String first, String second, String third) {
        return "[W1] " + FIRST_URL + "\n" + first + "\n"
                + "[W2] " + SECOND_URL + "\n" + second + "\n"
                + "[W3] " + THIRD_URL + "\n" + third;
    }

    private static ChatResponse reply(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }
}
