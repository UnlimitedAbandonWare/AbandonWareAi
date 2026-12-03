package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.chat.ChatRunRegistry;
import com.example.lms.service.ner.NamedEntityExtractor;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.FactVerificationStatus;
import com.example.lms.service.verification.NamedEntityValidator;
import com.example.lms.service.verification.SourceAnalyzerService;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/**
 * Boundary matrix for the correctiveRegenerate empty-heal recovery spec
 * (data/agent-handoff/devin-mt20-20261125/w17/result.md).
 *
 * Invariants asserted here hold on the current implementation and on the
 * proposed spec diff:
 *  - an unsupported draft is never re-emitted verbatim and is never accepted
 *    for memory, whether the judge is down (exception) or responsive-blank;
 *  - a responsive blank heal on a first turn still resolves to "" with
 *    releaseBlocked, the missingCorrectionNeverRestoresAnUnsupportedDraft
 *    contract;
 *  - a supported follow-up draft keeps its claim-verified answer, with or
 *    without a live judge.
 */
class FactVerifierFollowUpRecoveryTest {

    private static final String CONTEXT =
            "[D1] The records assign identifier TEST-17 and color teal.\n"
            + "[D2] An independent inspection confirms identifier TEST-17 and color teal.";
    private static final String UNSUPPORTED = "The device has a Snapdragon 888.";
    private static final String SUPPORTED = "The records assign identifier TEST-17 and color teal.";
    private static final String QUESTION = "Which identifier and color did the records state?";
    private static final String WRONG_COLOR = "The records assign identifier TEST-17 and color orange.";

    @AfterEach
    void clear() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void conciseCurrentEvidenceIsPassedToTheSameClaimVerifierAsLongEvidence() {
        String answer = "The reported total is 37.";
        String evidence = "Total: 37.";
        for (String context : List.of(evidence, evidence + ".".repeat(69), evidence + ".".repeat(70))) {
            ClaimVerifierService claims = mock(ClaimVerifierService.class);
            when(claims.verifyClaims(anyString(), eq(answer), eq("answer-model")))
                    .thenReturn(new ClaimVerifierService.VerificationResult(answer, List.of(), true, true));
            FactStatusClassifier classifier = mock(FactStatusClassifier.class);
            when(classifier.classify(anyString(), anyString(), eq(answer), anyString()))
                    .thenReturn(FactVerificationStatus.PASS);
            FactVerifierService service = verifier(consistentJudge(), classifier, claims);

            var result = service.verifyDetailed("What is the total?", context, "", answer, "answer-model", false);

            verify(claims).verifyClaims(context, answer, "answer-model");
            assertEquals(answer, result.answer());
            assertTrue(result.outcomeKnown());
            assertTrue(result.acceptedForMemory());
            assertFalse(result.releaseBlocked());
        }
    }

    @Test
    void conciseIrrelevantEvidenceReceivesNoVerificationOrMemoryCredit() {
        String answer = "The reported total is 37.";
        String evidence = "Weather: clear.";
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), eq(answer), eq("answer-model")))
                .thenReturn(new ClaimVerifierService.VerificationResult("No supported answer.", List.of(answer), true, false, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), eq(answer), anyString()))
                .thenReturn(FactVerificationStatus.INSUFFICIENT);
        FactVerifierService service = verifier(consistentJudge(), classifier, claims);

        var result = service.verifyDetailed("What is the total?", evidence, "", answer, "answer-model", false);

        verify(claims).verifyClaims(evidence, answer, "answer-model");
        assertEquals("No supported answer.", result.answer());
        assertFalse(result.acceptedForMemory());
        assertTrue(result.releaseBlocked());
    }

    @Test
    void incompatibleDatesCannotBePublishedAsASupportedSubset() {
        String first = "The project's public launch date is January 5 under the current release plan.";
        String second = "The project's public launch date is March 5 under the current release plan.";
        String context = "[W1] " + first + "\n[W2] " + second;
        String draft = first + " [W1]";
        ChatModel judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(reply("{\"verdict\":\"CONFLICTING\"}"));
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), anyString(), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(draft, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        FactVerifierService service = verifier(judge, classifier, claims);

        var result = service.verifyDetailed("When is the project's public launch?", context, "", draft,
                "answer-model", false);
        var release = ChatWorkflow.applyFinalVerificationReleaseGate(result.answer(), true, result.status(),
                result.outcomeKnown(), result.acceptedForMemory(), false, result.releaseBlocked());

        assertEquals("CONFLICTING", TraceStore.get("factVerifier.meta.status"));
        assertEquals("rejected", result.status());
        assertTrue(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
        assertFalse(release.releaseAllowed());
        assertEquals("verification_rejected", release.reasonCode());
        assertFalse(release.content().contains("January 5"));
        verifyNoInteractions(classifier, claims);
    }

    private static ChatModel consistentJudge() {
        ChatModel judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(reply("{\"verdict\":\"CONSISTENT\"}"));
        return judge;
    }

    @Test
    void comparisonEntityRejectionRepairsFromTheBoundSourceAndRequiresTheFullClaimJudgment() throws Exception {
        String sourceUrl = "https://example.org/tools/pricing";
        var questions = List.of(
                "Compare the per-call prices of Aurora Lookup and Boreal Index using their official price table.",
                "공식 자료 " + sourceUrl + " 에서 Aurora Lookup과 Boreal Index의 1,000회당 도구 호출 비용을 비교하고 인용해 줘.");
        String evidence = "Aurora Lookup costs $10. Boreal Index costs $5.";
        String draft = "Nova Catalog costs $10, and Boreal Index costs $5.";
        String correction = "Aurora Lookup costs $10 and Boreal Index costs $5. [W1]";
        String fullyBound = correction + "(" + sourceUrl + ")";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(sourceUrl, evidence));
        var correctionJson = new com.fasterxml.jackson.databind.ObjectMapper().writeValueAsString(
                Map.of("status", "CORRECTED", "content", correction));
        for (var question : questions) {
            assertComparisonRepair(question, evidence, draft, fullyBound, passages, correctionJson, "CONSISTENT", true);
            assertComparisonRepair(question, evidence, draft, fullyBound, passages, correctionJson, "INSUFFICIENT", false);
            assertComparisonRepair(question, evidence, draft, fullyBound, passages, correctionJson, "INSUFFICIENT", true);
        }
    }

    private void assertComparisonRepair(String question, String evidence, String draft, String fullyBound,
            Map<String, ClaimVerifierService.WebPassage> passages, String correctionJson, String metaVerdict,
            boolean accepted) throws Exception {
        clear();
        ChatModel judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(reply("{\"verdict\":\"" + metaVerdict + "\"}"), reply(correctionJson));
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyCompleteDraft(question, fullyBound, "answer-model", passages))
                .thenReturn(new ClaimVerifierService.VerificationResult(accepted ? fullyBound : "",
                        accepted ? List.of() : List.of(fullyBound), true, accepted));
        var service = verifier(judge, mock(FactStatusClassifier.class), claims);
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());

        var result = service.verifyExternalFact(question, evidence, "", draft, "answer-model", false, passages);

        verify(claims, only()).verifyCompleteDraft(question, fullyBound, "answer-model", passages);
        assertEquals(accepted, result.attributedRepairAccepted());
        assertEquals(!accepted, result.releaseBlocked());
        assertFalse(result.answer().contains("Nova Catalog"));
        assertEquals("unsupported_entity", TraceStore.get("factVerifier.corrective.firstReason"));
    }

    @Test
    void comparisonCorrectionKeepsKnownInsufficiencyWhenNeitherClaimCanBeReturned() throws Exception {
        String query = "Compare Aurora Lookup and Boreal Index official prices.";
        String evidence = "Aurora Lookup is a tool. Boreal Index is a tool.";
        var source = new ClaimVerifierService.WebPassage("https://example.org/tools/pricing", evidence);
        ChatModel judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(reply("{\"verdict\":\"INSUFFICIENT\"}"),
                reply("{\"status\":\"INSUFFICIENT\",\"content\":\"Insufficient evidence\"}"));
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        var service = verifier(judge, mock(FactStatusClassifier.class), claims);
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());

        var result = service.verifyExternalFact(query, evidence, "", "Nova Catalog costs $10.", "answer-model", false,
                Map.of("W1", source));

        assertEquals("insufficient", result.status());
        assertTrue(result.outcomeKnown());
        assertTrue(result.releaseBlocked());
        assertFalse(result.attributedRepairAccepted());
        assertEquals("정보 없음", result.answer());
        verifyNoInteractions(claims);
    }

    @Test
    void ordinaryComparisonKeepsACitedClaimWhenTheRequestedOtherNameIsUnresolved() {
        assertPartialComparison("INSUFFICIENT", false, true);
    }

    @Test
    void ordinaryComparisonDoesNotReopenAConflictedClaimOrANegativeSourceBinding() {
        assertPartialComparison("CONFLICTING", false, false);
        TraceStore.clear();
        assertPartialComparison("INSUFFICIENT", true, false);
    }

    @Test
    void ordinaryComparisonRebuildsTwoVerifiedOperandsFromTheirOwnCitations() {
        assertExactComparisonRepair("CONSISTENT", false, true);
    }

    @Test
    void ordinaryComparisonCannotRecoverWithSwappedCitationsOrConflictingEvidence() {
        assertExactComparisonRepair("CONSISTENT", true, false);
        TraceStore.clear();
        assertExactComparisonRepair("CONFLICTING", false, false);
        TraceStore.clear();
        assertExactComparisonRepair("MISMATCH", false, false);
    }

    @Test
    void insufficientComparisonKeepsIndependentlyVerifiedCitations() {
        assertInsufficientComparison("W1", "true,true", true, true);
        TraceStore.clear();
        assertInsufficientComparison("W1", "true,false", true, false);
    }

    @Test
    void insufficientComparisonRejectsSwappedCitationOrUnavailableClaimJudge() {
        assertInsufficientComparison("W2", "true,true", false, false);
        TraceStore.clear();
        assertInsufficientComparison("W1", "unknown", false, false);
    }

    @Test
    void comparisonRepairReportsWhenSourceTrustVetoesRecovery() {
        assertComparisonRepairVeto(false, "source_trust_uncertain");
    }

    @Test
    void comparisonRepairDistinguishesSourceAnalysisFailureFromDistrust() {
        assertComparisonRepairVeto(true, "outcome_unknown");
    }

    @Test
    void comparisonTrustTraceDistinguishesProfileAbsenceFromAnExcludedExcerpt() {
        assertComparisonRepairVeto(false, "source_trust_uncertain");
        assertEquals("profile_unavailable", TraceStore.get("factVerifier.comparisonTrust"));
        TraceStore.clear();

        assertMixedComparisonSubset(false, "INSUFFICIENT", "INSUFFICIENT", "W1", true, 1, 1);
        assertEquals("evidence:2:2:2:2:1", TraceStore.get("factVerifier.comparisonTrust"));
    }

    @Test
    void mixedComparisonKeepsOnlyTheExactlyCitedCleanOfficialOperand() {
        assertMixedComparisonSubset(false, "INSUFFICIENT", "INSUFFICIENT", "W1", true, 1, 1);
    }

    @Test
    void mixedComparisonRejectsAnExcludedCitation() {
        assertMixedComparisonSubset(false, "INSUFFICIENT", "INSUFFICIENT", "W2", false, 1, 1);
    }

    @Test
    void mixedComparisonKeepsGlobalAndScopedConflictsHeld() {
        assertMixedComparisonSubset(false, "CONFLICTING", "CONSISTENT", "W1", false, 0, 0);
        TraceStore.clear();
        assertMixedComparisonSubset(false, "INSUFFICIENT", "CONFLICTING", "W1", false, 1, 0);
    }

    @Test
    void mixedComparisonDoesNotReachTheScopedJudgeForHighRisk() {
        assertMixedComparisonSubset(true, "INSUFFICIENT", "CONSISTENT", "W1", false, 0, 0);
    }

    private static void assertMixedComparisonSubset(boolean highRisk, String globalMeta, String scopedMeta,
            String claimMarker, boolean accept, int scopedCalls, int corrections) {
        String question = (highRisk ? "투자에서 " : "테스트에서 ") + "한빛이 좋냐? 새별이 좋냐?";
        String first = "한빛은 최대 12시간 동안 작동합니다.";
        String second = "새별이 최대 8시간 동안 작동한다는 유출 정보가 있습니다.";
        String firstUrl = "https://example.org/a";
        String secondUrl = "https://example.net/b";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(firstUrl, first),
                "W2", new ClaimVerifierService.WebPassage(secondUrl, second));
        var source = mock(SourceAnalyzerService.class);
        when(source.analyze(anyString(), anyString())).thenAnswer(call ->
                ((String) call.getArgument(1)).contains("유출")
                        ? com.example.lms.domain.enums.SourceCredibility.FAN_MADE_SPECULATION
                        : com.example.lms.domain.enums.SourceCredibility.OFFICIAL);
        var profiles = mock(com.example.lms.service.rag.auth.DomainProfileLoader.class);
        when(profiles.isAllowedByProfile(anyString(), eq("official"))).thenReturn(true);
        var scoped = new java.util.concurrent.atomic.AtomicInteger();
        var repaired = new java.util.concurrent.atomic.AtomicInteger();
        ChatModel corrector = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                if (prompt.contains("You are a meta fact-checker")) {
                    if (prompt.contains("유출")) return reply("{\"verdict\":\"" + globalMeta + "\"}");
                    scoped.incrementAndGet();
                    assertTrue(prompt.contains(first));
                    assertFalse(prompt.contains(secondUrl));
                    return reply("{\"verdict\":\"" + scopedMeta + "\"}");
                }
                if (highRisk && !prompt.contains("Write one independent factual sentence")) {
                    return reply("{\"status\":\"INSUFFICIENT\",\"content\":\"Insufficient evidence\"}");
                }
                repaired.incrementAndGet();
                assertTrue(prompt.contains(firstUrl));
                assertFalse(prompt.contains(secondUrl));
                assertFalse(prompt.contains(UNSUPPORTED));
                return reply("{\"status\":\"PARTIAL\",\"content\":\"" + first + " [" + claimMarker + "]\"}");
            }
        };
        var judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(reply("{\"verdicts\":[true]}"));
        var service = verifier(corrector, mock(FactStatusClassifier.class), new ClaimVerifierService(judge, null));
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());
        ReflectionTestUtils.setField(service, "sourceAnalyzer", source);
        ReflectionTestUtils.setField(service, "sourceDomainProfiles", profiles);

        var result = service.verifyOrdinaryWebSubset(question,
                "[W1] " + firstUrl + "\n" + first + "\n[W2] " + secondUrl + "\n" + second,
                "", UNSUPPORTED, "answer-model", false, passages);

        assertEquals(scopedCalls, scoped.get());
        assertEquals(corrections, repaired.get());
        assertFalse(result.acceptedForMemory());
        assertEquals(accept, result.attributedRepairAccepted());
        assertEquals(accept, result.answer().contains(first + " [W1](" + firstUrl + ")"));
        assertFalse(result.answer().contains(secondUrl));
        if (accept) {
            assertEquals("partial", result.status());
            assertTrue(result.answer().contains("다른 대상의 비교에 필요한 사실"));
            verify(judge, times(1)).chat(anyList());
        } else {
            verifyNoInteractions(judge);
        }
    }

    private static void assertComparisonRepairVeto(boolean analysisUnavailable, String expectedReason) {
        String question = "테스트에서 한빛이 좋냐? 새별이 좋냐?";
        String first = "한빛은 최대 12시간 동안 작동합니다.";
        String second = "새별은 최대 8시간 동안 작동합니다.";
        String context = "[W1] " + first + "\n[W2] " + second;
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage("https://example.org/a", first),
                "W2", new ClaimVerifierService.WebPassage("https://example.net/b", second));
        var analyzer = mock(SourceAnalyzerService.class);
        if (analysisUnavailable) {
            when(analyzer.analyze(anyString(), anyString())).thenThrow(new IllegalStateException("fixture unavailable"));
        } else {
            when(analyzer.analyze(anyString(), anyString())).thenReturn(
                    com.example.lms.domain.enums.SourceCredibility.FAN_MADE_SPECULATION);
        }
        var model = mock(ChatModel.class);
        when(model.chat(anyList())).thenReturn(reply("{\"verdict\":\"INSUFFICIENT\"}"));
        var claims = mock(ClaimVerifierService.class);
        var service = verifier(model, mock(FactStatusClassifier.class), claims);
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());
        ReflectionTestUtils.setField(service, "sourceAnalyzer", analyzer);

        var result = service.verifyOrdinaryWebSubset(question, context, "", UNSUPPORTED,
                "answer-model", false, passages);

        assertEquals("both_operands_admitted", TraceStore.get("factVerifier.comparisonRecovery"));
        assertEquals("INSUFFICIENT", TraceStore.get("factVerifier.meta.status"));
        assertEquals(0, TraceStore.get("factVerifier.corrective.attempts"));
        verify(model, times(1)).chat(anyList());
        verifyNoInteractions(claims);
        assertTrue(!result.attributedRepairAccepted() && !result.acceptedForMemory());
        assertEquals("rejected", result.status());
        assertEquals(expectedReason, TraceStore.get("factVerifier.corrective.stopReason"));
        var trace = AnswerExecutionTrace.capture(TraceStore.getAll(), null, true, 20L);
        assertEquals(expectedReason, AnswerExecutionTrace.decode(trace.encode()).facts()
                .get("factVerifier.corrective.stopReason"));
    }

    private static void assertInsufficientComparison(String firstMarker, String verdicts,
            boolean releaseFirst, boolean releaseSecond) {
        String question = "테스트에서 한빛이 좋냐? 새별이 좋냐?";
        String first = "한빛은 최대 12시간 동안 작동합니다.";
        String second = "새별은 최대 8시간 동안 작동합니다.";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage("https://example.org/a", first),
                "W2", new ClaimVerifierService.WebPassage("https://example.net/b", second));
        ChatModel corrector = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                if (prompt.contains("You are a meta fact-checker")) return reply("{\"verdict\":\"INSUFFICIENT\"}");
                assertFalse(prompt.contains(UNSUPPORTED));
                assertTrue(prompt.contains("\"status\":\"PARTIAL\""));
                return reply("{\"status\":\"PARTIAL\",\"content\":\"" + first + " [" + firstMarker + "]\\n\\n"
                        + second + " [W2]\"}");
            }
        };
        ChatModel claimJudge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                assertTrue(prompt.contains("depends on another claim"));
                assertFalse(prompt.contains("ALTERNATE EXCERPTS"));
                return reply("{\"verdicts\":[" + verdicts + "]}");
            }
        };
        var service = verifier(corrector, mock(FactStatusClassifier.class), new ClaimVerifierService(claimJudge, null));
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());

        var result = service.verifyOrdinaryWebSubset(question, "[W1] " + first + "\n[W2] " + second,
                "", UNSUPPORTED, "answer-model", false, passages);

        assertEquals("INSUFFICIENT", TraceStore.get("factVerifier.meta.status"));
        assertEquals(1, TraceStore.get("factVerifier.corrective.attempts"));
        assertEquals(releaseFirst, result.attributedRepairAccepted());
        assertFalse(result.acceptedForMemory());
        assertFalse(result.answer().contains(UNSUPPORTED));
        assertEquals(releaseFirst, result.answer().contains(first + " [W1](https://example.org/a)"));
        assertEquals(releaseSecond, result.answer().contains(second + " [W2](https://example.net/b)"));
        assertEquals(releaseSecond, result.answer().contains("https://example.net/b"));
        if (releaseFirst) {
            assertEquals("partial", result.status());
            assertFalse(result.releaseBlocked());
            var firstCitation = new RagEvidenceMetadata("W1", "WEB", "A", passages.get("W1").url(),
                    null, null, null, null, null, null);
            var secondCitation = new RagEvidenceMetadata("W2", "WEB", "B", passages.get("W2").url(),
                    null, null, null, null, null, null);
            var published = ChatWorkflow.retainVerifiedSubsetCitations(result.answer(), result.answer(),
                    List.of(firstCitation, secondCitation));
            assertEquals(releaseSecond ? List.of(firstCitation, secondCitation) : List.of(firstCitation), published);
        } else {
            assertEquals("rejected", result.status());
            var release = ChatWorkflow.applyFinalVerificationReleaseGate(result.answer(), true, result.status(),
                    result.outcomeKnown(), result.acceptedForMemory(), false, result.releaseBlocked(),
                    result.attributedRepairAccepted());
            assertFalse(release.releaseAllowed());
            assertFalse(release.content().contains(first));
            assertEquals("verification_rejected", release.reasonCode());
            assertEquals("unknown".equals(verdicts) ? "source_recheck_judge_unknown" : "source_recheck_citation_invalid",
                    TraceStore.get("factVerifier.corrective.stopReason"));
        }
    }

    private static void assertExactComparisonRepair(String verdict, boolean swapCitations, boolean allowed) {
        String question = "테스트에서 한빛이 좋냐? 새별이 좋냐?";
        String first = "한빛은 최대 12시간 동안 작동합니다.";
        String second = "새별은 최대 8시간 동안 작동합니다.";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage("https://example.org/a", first),
                "W2", new ClaimVerifierService.WebPassage("https://example.net/b", second));
        String firstMarker = swapCitations ? "W2" : "W1";
        String secondMarker = swapCitations ? "W1" : "W2";
        String firstLine = first + " [" + firstMarker + "]";
        String secondLine = second + " [" + secondMarker + "]";
        String exact = firstLine + "(" + passages.get(firstMarker).url() + ")\n\n"
                + secondLine + "(" + passages.get(secondMarker).url() + ")";
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                if (prompt.contains("You are a meta fact-checker")) {
                    return reply("{\"verdict\":\"" + verdict + "\"}");
                }
                assertFalse(prompt.contains(UNSUPPORTED));
                return reply("{\"status\":\"CORRECTED\",\"content\":\"" + firstLine + "\\n\\n" + secondLine + "\"}");
            }
        };
        var claims = mock(ClaimVerifierService.class);
        when(claims.verifyCompleteDraft(eq(question), eq(exact), eq("answer-model"), eq(passages)))
                .thenReturn(new ClaimVerifierService.VerificationResult(exact, List.of(), true, true));
        var service = verifier(judge, mock(FactStatusClassifier.class), claims);
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());
        var result = service.verifyOrdinaryWebSubset(question, "[W1] " + first + "\n[W2] " + second,
                "", UNSUPPORTED, "answer-model", false, passages);
        var release = ChatWorkflow.applyFinalVerificationReleaseGate(result.answer(), true, result.status(),
                result.outcomeKnown(), result.acceptedForMemory(), false, result.releaseBlocked(),
                result.attributedRepairAccepted());

        assertEquals(verdict, TraceStore.get("factVerifier.meta.status"));
        assertEquals(allowed, result.attributedRepairAccepted());
        assertFalse(result.acceptedForMemory());
        if (allowed) {
            assertEquals(exact, result.answer());
            assertEquals("partial", result.status());
            assertFalse(result.releaseBlocked());
            var firstCitation = new RagEvidenceMetadata("W1", "WEB", "A", passages.get("W1").url(),
                    null, null, null, null, null, null);
            var secondCitation = new RagEvidenceMetadata("W2", "WEB", "B", passages.get("W2").url(),
                    null, null, null, null, null, null);
            var unusedCitation = new RagEvidenceMetadata("W3", "WEB", "C", "https://example.org/unused",
                    null, null, null, null, null, null);
            assertEquals(List.of(firstCitation, secondCitation), ChatWorkflow.retainVerifiedSubsetCitations(exact,
                    result.answer(), List.of(firstCitation, secondCitation, unusedCitation)));
        } else {
            assertFalse(result.answer().contains(first));
            assertFalse(release.releaseAllowed());
            assertEquals("verification_rejected", release.reasonCode());
            assertFalse(release.content().contains(UNSUPPORTED));
            assertFalse(release.content().contains("https://"));
        }
        if ("CONFLICTING".equals(verdict) || "MISMATCH".equals(verdict)) verifyNoInteractions(claims);
    }

    private static void assertPartialComparison(String metaStatus, boolean rejectCitation, boolean expectedRelease) {
        String question = "테스트에서 한빛이 좋냐? 새별이 좋냐?";
        String evidence = "한빛은 최대 12시간 동안 작동합니다.";
        String url = "https://example.org/reference";
        String supported = evidence + " [W1](" + url + ")";
        String uncertainty = "새별은 정확한 이름을 확인하지 못했습니다.";
        String draft = supported + "\n\n" + uncertainty;
        var sources = Map.of("W1", new ClaimVerifierService.WebPassage(url, evidence));
        ChatModel judge = mock(ChatModel.class);
        when(judge.chat(anyList())).thenReturn(reply(metaStatus));
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyOrdinaryAttributedSubset(eq(question), eq(draft), eq("answer-model"), eq(sources)))
                .thenReturn(new ClaimVerifierService.VerificationResult(supported,
                        List.of(uncertainty), true, false, rejectCitation, !rejectCitation));
        FactVerifierService service = verifier(judge, mock(FactStatusClassifier.class), claims);
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());
        ReflectionTestUtils.setField(service, "entityExtractor", (NamedEntityExtractor) ignored -> List.of());

        var result = service.verifyOrdinaryWebSubset(question, "[W1] " + evidence, "", draft,
                "answer-model", false, sources);
        assertEquals(metaStatus, TraceStore.get("factVerifier.meta.status"));
        assertFalse(result.acceptedForMemory());
        assertEquals(expectedRelease, result.attributedRepairAccepted());
        if (expectedRelease) {
            assertEquals("partial", result.status());
            assertTrue(result.outcomeKnown());
            assertFalse(result.releaseBlocked());
            assertTrue(result.answer().startsWith(supported));
            assertTrue(result.answer().contains("다른 비교 대상은 확보한 근거에서 식별되지 않았습니다"));
            assertFalse(result.answer().contains(uncertainty));
        } else {
            assertFalse(result.answer().contains(supported));
        }
        if ("CONFLICTING".equals(metaStatus)) verifyNoInteractions(claims);
    }

    @Test
    void repairsSameEntityWithAnUnsupportedSemanticClaim() {
        assertSemanticRepair(FactVerificationStatus.PASS);
    }

    @Test
    void repairsUnsupportedClaimInTheCorrectedCandidate() {
        assertSemanticRepair(FactVerificationStatus.CORRECTED);
    }

    private static void assertSemanticRepair(FactVerificationStatus initialStatus) {
        var initial = new ClaimVerifierService.VerificationResult(
                "No supported answer.", List.of(WRONG_COLOR), true, false);
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(CONTEXT, WRONG_COLOR, "answer-model")).thenReturn(initial);
        when(claims.verifyClaims(CONTEXT, SUPPORTED, "answer-model"))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), eq(WRONG_COLOR), anyString())).thenReturn(initialStatus);
        when(classifier.classify(anyString(), anyString(), eq(SUPPORTED), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        List<String> capturedPrompts = new java.util.concurrent.CopyOnWriteArrayList<>();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                capturedPrompts.add(prompt);
                if (prompt.contains("REJECTED CLAIMS")) return reply(SUPPORTED);
                if (prompt.contains("senior investigative journalist")) {
                    return reply("{\"status\":\"CORRECTED\",\"content\":\"" + WRONG_COLOR + "\"}");
                }
                return reply("{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactVerifierService service = verifier(judge, classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("TEST-17"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, "", WRONG_COLOR, "answer-model", false);

        assertEquals(SUPPORTED, result.answer());
        assertTrue(result.acceptedForMemory());
        verify(claims).verifyClaims(CONTEXT, WRONG_COLOR, "answer-model");
        verify(claims).verifyClaims(CONTEXT, SUPPORTED, "answer-model");
        String repairPrompt = capturedPrompts.stream().filter(p -> p.contains("REJECTED CLAIMS"))
                .findFirst().orElseThrow();
        assertTrue(repairPrompt.contains(CONTEXT));
        assertTrue(repairPrompt.substring(repairPrompt.indexOf("REJECTED CLAIMS")).contains(WRONG_COLOR));
        assertEquals(1, capturedPrompts.stream().filter(p -> p.contains("REJECTED CLAIMS")).count());
        assertEquals(1, TraceStore.get("factVerifier.corrective.attempts"));
        assertEquals("rejected", TraceStore.get("factVerifier.corrective.firstReason"));
    }

    @Test
    void retainedSubsetCanBeRegeneratedAndIndependentlyReverified() {
        assertPartialRecovery(true);
    }

    @Test
    void unknownReverificationKeepsOnlyThePreviouslyVerifiedSubset() {
        assertPartialRecovery(false);
    }

    @Test
    void retainedEvidenceCanRepairAnInsufficientMetaVerdictOnce() {
        assertRetainedTopicMetaRepair(true, true, true, "corrected", 1);
    }

    @Test
    void pureElaborationKeepsAnIndependentlyVerifiedCitedDetail() {
        assertRetainedElaborationReview("teal", "retained", true);
        assertRetainedElaborationReview("orange", "retained", false);
        assertRetainedElaborationReview("teal", "unbound", false);
        assertRetainedElaborationReview("teal", "unbound-span", false);
    }

    @Test
    void attributedRepairDistinguishesTimedBlankReplyFromUnavailableJudge() {
        assertTimedCorrectionFailure("", "source_recheck_correction_empty");
        assertTimedCorrectionFailure("malformed payload", "source_recheck_correction_invalid");
        assertTimedCorrectionFailure(null, "source_recheck_correction_unavailable");
    }

    private static void assertTimedCorrectionFailure(String correction, String expectedReason) {
        TraceStore.clear();
        TimeBudgetContext.set(new TimeBudget(5_000));
        var sources = Map.of("W1", new ClaimVerifierService.WebPassage("https://example.org/record", SUPPORTED),
                "W2", new ClaimVerifierService.WebPassage("https://example.net/inspection", CONTEXT));
        ChatModel model = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                if (!prompt.contains("retained excerpts")) return reply("{\"verdict\":\"INSUFFICIENT\"}");
                if (correction == null) throw new IllegalStateException("fixture unavailable");
                return correction.isEmpty() ? null : reply(correction);
            }
        };
        var claims = mock(ClaimVerifierService.class);
        var result = verifier(model, mock(FactStatusClassifier.class), claims)
                .verifyDetailed("TEST-17 자세히 설명해 줘.", CONTEXT, "", WRONG_COLOR, "answer-model", true, sources,
                        false, false, false, true);
        assertTrue(result.releaseBlocked());
        assertEquals(expectedReason, TraceStore.get("factVerifier.attributedRepair.stopReason"));
        verifyNoInteractions(claims);
    }

    private static void assertRetainedElaborationReview(String color, String citedSource, boolean accepted) {
        TraceStore.clear();
        String question = "TEST-17 자세히 설명해 줘.";
        String url = "https://example.org/record";
        var sources = Map.of("W1", new ClaimVerifierService.WebPassage(url, SUPPORTED),
                "W2", new ClaimVerifierService.WebPassage("https://example.net/inspection", CONTEXT));
        String marker = "unbound".equals(citedSource) ? "W9" : "W1";
        String sentence = ("unbound-span".equals(citedSource) ? "This record won first prize.\\n" : "")
                + "The record assigns color " + color + " [" + marker + "]";
        var judgmentCalls = new java.util.concurrent.atomic.AtomicInteger();
        ChatModel independentJudge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                judgmentCalls.incrementAndGet();
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                assertTrue(prompt.contains(question));
                assertTrue(prompt.contains(SUPPORTED));
                assertTrue(prompt.contains("[W1](" + url + ")"));
                boolean questionCoverageAcceptsAnOpenEndedDetail = prompt.contains("open-ended elaboration");
                return reply("{\"verdicts\":[" + (questionCoverageAcceptsAnOpenEndedDetail && "teal".equals(color)) + "]}");
            }
        };
        ChatModel repairModel = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                return reply(prompt.contains("TEST-17 자세히") && prompt.contains("retained excerpts")
                        ? "{\"status\":\"CORRECTED\",\"content\":\"" + sentence + "\"}"
                        : "{\"verdict\":\"INSUFFICIENT\"}");
            }
        };
        var result = verifier(repairModel, mock(FactStatusClassifier.class), new ClaimVerifierService(independentJudge, null))
                .verifyDetailed(question, CONTEXT, "", WRONG_COLOR, "answer-model", true, sources,
                        false, false, false, true);
        assertEquals(accepted, result.attributedRepairAccepted());
        assertEquals(!accepted, result.releaseBlocked());
        assertEquals("retained".equals(citedSource) ? 1 : 0, judgmentCalls.get());
        assertTrue(TraceStore.get("factVerifier.meta.elapsedMs") instanceof Number);
        assertTrue(TraceStore.get("factVerifier.correction.elapsedMs") instanceof Number);
        if ("retained".equals(citedSource)) {
            assertEquals(1, TraceStore.get("claimVerifier.boundSpanCount"));
            assertEquals(accepted ? 1 : 0, TraceStore.get("claimVerifier.supportedSpanCount"));
            assertEquals(accepted ? 0 : 1, TraceStore.get("claimVerifier.rejectedSpanCount"));
            assertTrue(TraceStore.get("claimVerifier.judgmentElapsedMs") instanceof Number);
        } else {
            assertNull(TraceStore.get("claimVerifier.judgmentElapsedMs"));
            if ("unbound-span".equals(citedSource)) assertEquals(0, TraceStore.get("claimVerifier.boundSpanCount"));
        }
        var trace = TraceStore.getAll();
        trace.put("rag.pipeline.preparation.prompt_build.latencyMs", 4L);
        trace.put("rag.pipeline.preparation.evidence_assembly.latencyMs", "untrusted-value");
        var receipt = AnswerExecutionTrace.capture(trace, null, true, 20L);
        var restored = AnswerExecutionTrace.decode(receipt.encode());
        assertNotNull(restored);
        assertEquals(receipt.facts(), restored.facts());
        assertEquals(4L, restored.facts().get("rag.pipeline.preparation.prompt_build.latencyMs"));
        assertFalse(restored.facts().containsKey("rag.pipeline.preparation.evidence_assembly.latencyMs"));
        String stopped = !"retained".equals(citedSource) ? "source_recheck_citation_invalid"
                : accepted ? "source_recheck_accepted" : "source_recheck_claim_rejected";
        assertEquals(stopped, restored.facts().get("factVerifier.attributedRepair.stopReason"));
    }

    @Test
    void oauthRetainedFollowUpUsesOneCorrectionAndTheRetainedElaborationClaimCheck() throws Exception {
        var registry = new ChatRunRegistry();
        ReflectionTestUtils.setField(registry, "replayCapacity", 16);
        var run = registry.beginOrJoin(42L).context();
        run.requireChatOAuth("a".repeat(64), "chatgpt-oauth:fixture");
        try (var ignored = ChatRunExecutionContext.bind(run)) {
            assertRetainedTopicMetaRepair(true, true, true, "corrected", 1);
            assertEquals("not_run", TraceStore.get("factVerifier.meta.status"));
            assertEquals("retained_evidence", TraceStore.get("factVerifier.corrective.firstReason"));
        } finally {
            ReflectionTestUtils.invokeMethod(registry, "shutdown");
        }
    }

    @Test
    void insufficientMetaRepairCannotReleaseAnIndependentlyRejectedClaim() {
        assertRetainedTopicMetaRepair(true, true, false, "rejected", 1);
    }

    @Test
    void insufficientMetaRemainsTerminalWithoutEligibleDistinctPriorSources() {
        assertRetainedTopicMetaRepair(false, true, true, "insufficient", 0);
        assertRetainedTopicMetaRepair(true, false, true, "insufficient", 0);
    }

    private static void assertRetainedTopicMetaRepair(boolean eligible, boolean distinct, boolean accepted,
            String expectedStatus, int attempts) {
        String url = "https://example.org/record";
        String secondUrl = distinct ? "https://example.net/inspection" : url;
        var sources = Map.of("W1", new ClaimVerifierService.WebPassage(url, SUPPORTED),
                "W2", new ClaimVerifierService.WebPassage(secondUrl, CONTEXT));
        String cited = "The records assign identifier TEST-17 and color teal. [W1](" + url + ")";
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyRetainedElaboration(QUESTION, cited, "answer-model", sources)).thenReturn(
                new ClaimVerifierService.VerificationResult(accepted ? cited : "Not supported.",
                        accepted ? List.of() : List.of(cited), true, accepted, !accepted));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                return reply(prompt.contains("Explain concrete details")
                        ? "{\"status\":\"CORRECTED\",\"content\":\"" + cited + "\"}"
                        : "{\"verdict\":\"INSUFFICIENT\"}");
            }
        };

        var result = verifier(judge, classifier, claims).verifyDetailed(QUESTION, CONTEXT, "", WRONG_COLOR,
                "answer-model", true, sources, false, false, false, eligible);

        assertEquals(expectedStatus, result.status());
        assertEquals(attempts, TraceStore.get("factVerifier.corrective.attempts"));
        assertEquals(attempts == 1 && accepted, result.attributedRepairAccepted());
        verify(claims, times(attempts)).verifyRetainedElaboration(QUESTION, cited, "answer-model", sources);
        verifyNoInteractions(classifier);
    }

    private static void assertPartialRecovery(boolean correctionVerified) {
        String retained = "The records assign identifier TEST-17.";
        String draft = retained + " " + WRONG_COLOR;
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(CONTEXT, draft, "answer-model")).thenReturn(
                new ClaimVerifierService.VerificationResult(retained, List.of(WRONG_COLOR),
                        true, false, false, true));
        when(claims.verifyClaims(CONTEXT, SUPPORTED, "answer-model")).thenReturn(
                new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(),
                        correctionVerified, correctionVerified));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                return reply(prompt.contains("REJECTED CLAIMS") ? SUPPORTED : "{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactVerifierService service = verifier(judge, classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("TEST-17"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, "", draft, "answer-model", false,
                java.util.Map.of(), false, false, true);

        verify(claims).verifyClaims(CONTEXT, SUPPORTED, "answer-model");
        assertEquals(correctionVerified ? SUPPORTED : retained, result.answer());
        assertEquals("partial", result.status());
        assertFalse(result.acceptedForMemory());
        assertEquals(1, TraceStore.get("factVerifier.corrective.attempts"));
        assertEquals("claim_verification", TraceStore.get("factVerifier.corrective.firstStage"));
        assertEquals("partial_claim_coverage", TraceStore.get("factVerifier.corrective.firstReason"));
        assertEquals(correctionVerified ? "reverification_accepted_subset" : "reverification_unknown",
                TraceStore.get("factVerifier.corrective.stopReason"));
    }

    @Test
    void unknownOrUnboundClaimsDoNotStartCorrectiveGeneration() {
        assertClaimRepairStops(false, false, "", 0, "outcome_unknown");
        assertClaimRepairStops(true, true, "", 0, "source_binding_unresolved");
    }

    @Test
    void blankOrUnchangedCorrectionKeepsKnownRejection() {
        assertClaimRepairStops(true, false, "", 1, "blank");
        assertClaimRepairStops(true, false, " " + WRONG_COLOR + " ", 1, "unchanged");
    }

    private static void assertClaimRepairStops(boolean known, boolean blocked, String correction,
            int expectedAttempts, String expectedStop) {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(CONTEXT, WRONG_COLOR, "answer-model")).thenReturn(
                new ClaimVerifierService.VerificationResult("No supported answer.",
                        List.of(WRONG_COLOR), known, false, blocked));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                return reply(prompt.contains("REJECTED CLAIMS") ? correction : "{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactVerifierService service = verifier(judge, classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("TEST-17"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, "", WRONG_COLOR, "answer-model", false);

        assertEquals(known ? "rejected" : "unknown", result.status());
        assertEquals(blocked, result.releaseBlocked());
        assertFalse(result.acceptedForMemory());
        assertEquals("claim_verification", TraceStore.get("factVerifier.terminalStage"));
        assertEquals(expectedAttempts, TraceStore.get("factVerifier.corrective.attempts"));
        assertEquals(expectedStop, TraceStore.get("factVerifier.corrective.stopReason"));
        verify(claims, only()).verifyClaims(CONTEXT, WRONG_COLOR, "answer-model");
    }

    @Test
    void changedCorrectionWithUnknownVerdictRetainsThePriorRejection() {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(CONTEXT, WRONG_COLOR, "answer-model")).thenReturn(
                new ClaimVerifierService.VerificationResult("No supported answer.",
                        List.of(WRONG_COLOR), true, false));
        when(claims.verifyClaims(CONTEXT, SUPPORTED, "answer-model")).thenReturn(
                new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), false, false));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                return reply(prompt.contains("REJECTED CLAIMS") ? SUPPORTED : "{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactVerifierService service = verifier(judge, classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("TEST-17"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, "", WRONG_COLOR, "answer-model", false);

        verify(claims).verifyClaims(CONTEXT, SUPPORTED, "answer-model");
        assertEquals("No supported answer.", result.answer());
        assertEquals("rejected", result.status());
        assertTrue(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
        assertEquals("reverification_unknown", TraceStore.get("factVerifier.corrective.stopReason"));
    }

    @Test
    void twoDistinctButStillUnsupportedCorrectionsStopAtTheExistingLimit() {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(eq(CONTEXT), anyString(), eq("answer-model"))).thenAnswer(call ->
                new ClaimVerifierService.VerificationResult("No supported answer.",
                        List.of(call.<String>getArgument(1)), true, false));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        var replies = new java.util.concurrent.atomic.AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                return reply(prompt.contains("REJECTED CLAIMS") ? WRONG_COLOR + " " + replies.incrementAndGet()
                        : "{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactVerifierService service = verifier(judge, classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("TEST-17"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, "", WRONG_COLOR, "answer-model", false);

        assertEquals("rejected", result.status());
        assertFalse(result.acceptedForMemory());
        assertEquals(2, replies.get());
        assertEquals(2, TraceStore.get("factVerifier.corrective.attempts"));
        assertEquals("retry_limit_reached", TraceStore.get("factVerifier.corrective.stopReason"));
        verify(claims, times(3)).verifyClaims(eq(CONTEXT), anyString(), eq("answer-model"));
    }

    @Test
    void unsupportedFollowUpDraftNeverReemittedWhenJudgeDown() {
        FactVerifierService service = healingVerifier(judgeDown());
        var result = service.verifyDetailed(QUESTION, CONTEXT, "", UNSUPPORTED, "answer-model", true);

        assertDraftNeverReleased(result);
        assertEquals(true, TraceStore.get("factVerifier.judgeUnavailable"));
        assertEquals(true, TraceStore.get("factVerifier.corrective.empty"));
    }

    @Test
    void unsupportedFirstTurnDraftNeverReemittedWhenJudgeDown() {
        FactVerifierService service = healingVerifier(judgeDown());
        var result = service.verifyDetailed(QUESTION, CONTEXT, "", UNSUPPORTED, "answer-model", false);

        assertDraftNeverReleased(result);
        assertEquals(true, TraceStore.get("factVerifier.judgeUnavailable"));
        assertEquals(true, TraceStore.get("factVerifier.corrective.empty"));
    }

    @Test
    void correctsTheNameTheEntityValidatorRejected() {
        String rejectedHeading = "REJECTED CLAIMS OR UNSUPPORTED NAMES:";
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                int findings = prompt.indexOf(rejectedHeading);
                if (findings < 0) return reply("{\"verdict\":\"CONSISTENT\"}");
                var names = prompt.substring(findings + rejectedHeading.length()).strip().lines().toList();
                return reply(names.equals(List.of("Snapdragon 888", "Snapdragon")) ? SUPPORTED : UNSUPPORTED);
            }
        };
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), eq(SUPPORTED), eq("answer-model")))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), eq(SUPPORTED), eq("answer-model")))
                .thenReturn(FactVerificationStatus.PASS);
        FactVerifierService service = verifier(judge, classifier, claims);
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());
        ReflectionTestUtils.setField(service, "entityExtractor", (NamedEntityExtractor) text ->
                UNSUPPORTED.equals(text) ? List.of("device") : List.of());

        var result = service.verifyDetailed(QUESTION, CONTEXT, "", UNSUPPORTED, "answer-model", false);

        assertEquals(SUPPORTED, result.answer());
        assertEquals("unsupported_entity", TraceStore.get("factVerifier.corrective.firstReason"));
        verify(claims).verifyClaims(anyString(), eq(SUPPORTED), eq("answer-model"));
    }

    @Test
    void responsiveBlankHealStillBlocksUnsupportedFirstTurnDraft() {
        // Contract twin of missingCorrectionNeverRestoresAnUnsupportedDraft:
        // a blank reply from a reachable judge is an "unrepairable" verdict,
        // not an outage; the draft is wiped and the release stays blocked.
        FactVerifierService service = healingVerifier(mock(ChatModel.class));
        var result = service.verifyDetailed(QUESTION, CONTEXT, "", UNSUPPORTED, "answer-model", false);

        assertEquals("", result.answer());
        assertTrue(result.releaseBlocked());
        assertFalse(result.acceptedForMemory());
        assertEquals(true, TraceStore.get("factVerifier.corrective.empty"));
    }

    @Test
    void unsupportedFollowUpDraftNeverReemittedWhenJudgeBlank() {
        FactVerifierService service = healingVerifier(mock(ChatModel.class));
        var result = service.verifyDetailed(QUESTION, CONTEXT, "", UNSUPPORTED, "answer-model", true);

        assertDraftNeverReleased(result);
        assertEquals(true, TraceStore.get("factVerifier.corrective.empty"));
    }

    @Test
    void supportedFollowUpDraftKeepsClaimVerifiedAnswer() {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), anyString(), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                return reply("{\"verdict\":\"CONSISTENT\"}");
            }
        };
        var result = verifier(judge, classifier, claims)
                .verifyDetailed(QUESTION, CONTEXT, "", SUPPORTED, "answer-model", true);

        assertEquals(SUPPORTED, result.answer());
        assertTrue(result.acceptedForMemory());
    }

    @Test
    void supportedFollowUpDraftKeepsClaimVerifiedAnswerWhenJudgeDown() {
        // The claim-verifier lane already preserves a supported draft under a
        // judge outage today; the corrective spec extends the same rule.
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), anyString(), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        var result = verifier(judgeDown(), classifier, claims)
                .verifyDetailed(QUESTION, CONTEXT, "", SUPPORTED, "answer-model", true);

        assertEquals(SUPPORTED, result.answer());
        assertFalse(result.acceptedForMemory());
        assertEquals(true, TraceStore.get("factVerifier.judgeUnavailable"));
    }

    @Test
    void validFollowUpPassDraftSurvivesCorrectiveJudgeOutageWhenValidatorAllowsIt() {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), anyString(), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        // Simulate namedEntityValidator passing (null validator) while entityExtractor
        // flags a secondary entity not repeated verbatim in the sparse snippet.
        FactVerifierService service = verifier(judgeDown(), classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("Vesna"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, CONTEXT, SUPPORTED, "answer-model", true);

        assertEquals(SUPPORTED, result.answer());
        assertFalse(result.acceptedForMemory());
        assertEquals(true, TraceStore.get("factVerifier.judgeUnavailable"));
    }

    @Test
    void assistantHistoryCannotVerifyItsOwnClaim() {
        String claim = "The device received the Orchid-17 certification.";
        String priorAnswer = "Assistant: " + claim;
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), eq(claim), eq("answer-model")))
                .thenAnswer(call -> ((String) call.getArgument(0)).contains(claim)
                        ? new ClaimVerifierService.VerificationResult(claim, List.of(), true, true)
                        : new ClaimVerifierService.VerificationResult("정보 없음", List.of(claim), true, false));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                return reply("{\"verdict\":\"CONSISTENT\"}");
            }
        };
        FactVerifierService service = verifier(judge, classifier, claims);

        var unsupported = service.verifyDetailed(QUESTION, CONTEXT, priorAnswer, claim, "answer-model", true);
        assertFalse(unsupported.acceptedForMemory());
        verify(claims).verifyClaims(CONTEXT, claim, "answer-model");

        String sourceContext = "[D3] " + claim;
        var supported = service.verifyDetailed(QUESTION, sourceContext, priorAnswer, claim, "answer-model", true);
        assertEquals(claim, supported.answer());
        assertTrue(supported.acceptedForMemory());
        verify(claims).verifyClaims(sourceContext, claim, "answer-model");
    }

    @Test
    void followUpEntityInMemoryDoesNotFillSourceCoverage() {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), anyString(), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        String turn1Memory = "Turn 1 confirmed Core Ultra 285K pairing notes and identifier TEST-17 teal.";
        FactVerifierService service = verifier(judgeDown(), classifier, claims);
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("Core Ultra 285K"));

        var result = service.verifyDetailed(QUESTION, CONTEXT, turn1Memory, SUPPORTED, "answer-model", true);

        assertEquals("MISSING", TraceStore.get("factVerifier.entityCoverage"));
        assertEquals(SUPPORTED, result.answer());
        assertFalse(result.acceptedForMemory());
    }

    @Test
    void followUpMetaCheckAndClassifierUseOnlyRetrievedContext() {
        ClaimVerifierService claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), anyString(), anyString()))
                .thenReturn(new ClaimVerifierService.VerificationResult(SUPPORTED, List.of(), true, true));
        FactStatusClassifier classifier = mock(FactStatusClassifier.class);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);
        List<String> capturedPrompts = new java.util.ArrayList<>();
        ChatModel recordingJudge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                capturedPrompts.add(messages.get(messages.size() - 1).toString());
                return reply("{\"verdict\":\"CONSISTENT\"}");
            }
        };
        String turn1Memory = "Turn 1 established NVIDIA RTX 3090 TDP 350W and PCIe power rails.";
        var result = verifier(recordingJudge, classifier, claims)
                .verifyDetailed(QUESTION, CONTEXT, turn1Memory, SUPPORTED, "answer-model", true);

        assertEquals(SUPPORTED, result.answer());
        assertTrue(capturedPrompts.stream().anyMatch(p -> p.contains("TEST-17")));
        assertTrue(capturedPrompts.stream().noneMatch(p -> p.contains("RTX 3090 TDP 350W")));
        verify(classifier).classify(QUESTION, CONTEXT, SUPPORTED, "answer-model");
    }

    private static void assertDraftNeverReleased(FactVerifierService.DetailedVerificationResult result) {
        assertNotEquals(UNSUPPORTED, result.answer());
        assertFalse(result.answer() != null && result.answer().contains("Snapdragon 888"));
        assertFalse(result.acceptedForMemory());
    }

    /** Judge outage analogue: every provider call throws (TPD/quota/timeout). */
    private static ChatModel judgeDown() {
        return new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                throw new IllegalStateException("simulated judge outage");
            }
        };
    }

    /** Unsupported-entity rig identical to the runtime contract test fixture. */
    private static FactVerifierService healingVerifier(ChatModel judge) {
        FactVerifierService service = verifier(judge,
                mock(FactStatusClassifier.class), mock(ClaimVerifierService.class));
        ReflectionTestUtils.setField(service, "namedEntityValidator", new NamedEntityValidator());
        ReflectionTestUtils.setField(service, "entityExtractor",
                (NamedEntityExtractor) ignored -> List.of("Snapdragon 888"));
        return service;
    }

    private static FactVerifierService verifier(ChatModel judge, FactStatusClassifier classifier,
            ClaimVerifierService claims) {
        PromptBuilder prompts = mock(PromptBuilder.class);
        when(prompts.build(any(PromptContext.class)))
                .thenAnswer(i -> ((PromptContext) i.getArgument(0)).userQuery());
        EvidenceGate evidence = mock(EvidenceGate.class);
        when(evidence.hasSufficientCoverage(anyString(), any(), any(), any(), anyBoolean())).thenReturn(true);
        SourceAnalyzerService sources = mock(SourceAnalyzerService.class);
        FactVerifierService service = new FactVerifierService(judge, classifier, sources, claims, evidence, prompts);
        ReflectionTestUtils.setField(service, "factVerifyApiFirstEnabled", false);
        return service;
    }

    @Test
    void officialHydrationUsesThirdDocumentAfterEmptyBody() {
        assertOfficialHydration(false, List.of("W2", "W3"));
    }

    @Test
    void officialHydrationStopsOnAccessFailure() {
        assertOfficialHydration(true, List.of());
    }

    @Test
    void mixedRumorDoesNotBlockTwoCleanVerifiedOfficialSources() {
        assertMixedOfficialRecovery(false, true, false, false, true);
    }

    @Test
    void mixedRumorDoesNotAuthorizeSpeculativeOfficialPage() {
        assertMixedOfficialRecovery(true, true, false, false, false);
    }

    @Test
    void mixedRumorDoesNotAuthorizeFetchWhenSearchWasForbidden() {
        assertMixedOfficialRecovery(false, false, false, false, false);
    }

    @Test
    void mixedRumorDoesNotTreatTwoFragmentsAsIndependentDocuments() {
        assertMixedOfficialRecovery(false, true, true, false, false);
    }

    @Test
    void mixedRumorDoesNotTreatVendorCommunityAsAnOfficialDocument() {
        assertMixedOfficialRecovery(false, true, false, true, false);
    }

    @Test
    void retainedPairWithUnboundDraftStructureRepairsOnceBeforeJudgment() throws Exception {
        String first = "https://www.nasa.gov/example/records";
        String second = "https://www.noaa.gov/example/inspection";
        String repaired = SUPPORTED + " [W1](" + first + ")\n\n"
                + "The independent inspection confirms color teal. [W2](" + second + ")";
        String draft = "Here is a summary of the two documents.\n\n" + repaired;
        assertFalse(ClaimVerifierService.canVerifyAttributedSubset(draft));
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(first, SUPPORTED),
                "W2", new ClaimVerifierService.WebPassage(second, "The independent inspection confirms color teal."));
        var claims = mock(ClaimVerifierService.class);
        when(claims.verifyCompleteDraft(QUESTION, draft, "answer-model", passages))
                .thenReturn(new ClaimVerifierService.VerificationResult(draft, List.of(), false, false, true));
        when(claims.verifyCompleteDraft(QUESTION, repaired, "answer-model", passages))
                .thenReturn(new ClaimVerifierService.VerificationResult(repaired, List.of(), true, true));
        var judge = mock(ChatModel.class);
        String response = new com.fasterxml.jackson.databind.ObjectMapper().writeValueAsString(
                Map.of("status", "CORRECTED", "content", repaired));
        when(judge.chat(anyList())).thenReturn(reply(response));
        var service = verifier(judge, mock(FactStatusClassifier.class), claims);
        var analyzer = mock(SourceAnalyzerService.class);
        when(analyzer.analyze(eq(""), anyString())).thenReturn(
                com.example.lms.domain.enums.SourceCredibility.OFFICIAL);
        ReflectionTestUtils.setField(service, "sourceAnalyzer", analyzer);
        var scraper = mock(com.example.lms.service.rag.extract.PageContentScraper.class);
        ReflectionTestUtils.setField(service, "sourcePageScraper", scraper);
        var profiles = mock(com.example.lms.service.rag.auth.DomainProfileLoader.class);
        when(profiles.isAllowedByProfile(anyString(), eq("official"))).thenReturn(true);
        ReflectionTestUtils.setField(service, "sourceDomainProfiles", profiles);

        var result = service.verifyRetainedOfficialPair(QUESTION, draft, "answer-model", passages);

        assertTrue(result.attributedRepairAccepted());
        assertFalse(result.releaseBlocked());
        assertEquals(repaired, result.answer());
        verify(claims, only()).verifyCompleteDraft(QUESTION, repaired, "answer-model", passages);
        verify(judge).chat(anyList());
        verifyNoInteractions(scraper);
    }

    private static void assertMixedOfficialRecovery(boolean secondPageSpeculates, boolean allowFetch,
            boolean duplicateDocument, boolean communityLocator, boolean accepted) {
        assertMixedOfficialRecovery(secondPageSpeculates, allowFetch, duplicateDocument,
                communityLocator, accepted, "INSUFFICIENT");
    }

    @Test
    void snippetMismatchCanRecoverThroughTwoVerifiedOfficialDocuments() {
        assertMixedOfficialRecovery(false, true, false, false, true, "MISMATCH");
    }

    @Test
    void bindsTwoOfficialMarkersToTheSameSupportedSentence() {
        assertMixedOfficialRecovery(false, true, false, false, true, "MISMATCH", " [W1] [W2]");
        assertMixedOfficialRecovery(false, true, false, false, true, "INSUFFICIENT", " [W1] [W2]");
    }

    @Test
    void keepsTheTwoDocumentFloorAndRejectsUnknownOfficialMarkers() {
        assertMixedOfficialRecovery(false, true, false, false, false, "MISMATCH", " [W1]");
        assertMixedOfficialRecovery(false, true, false, false, false, "MISMATCH", " [W1] [W1]");
        assertMixedOfficialRecovery(false, true, false, false, false, "MISMATCH", " [W1] [W99]");
    }

    @Test
    void snippetMismatchStillRejectsWithoutAnIndependentOfficialPair() {
        assertMixedOfficialRecovery(false, true, true, false, false, "MISMATCH");
        assertMixedOfficialRecovery(false, true, false, true, false, "MISMATCH");
        assertMixedOfficialRecovery(false, false, false, false, false, "MISMATCH");
    }

    @Test
    void snippetMismatchStillRejectsWhenAnOfficialPageDoesNotSupportTheClaim() {
        assertMixedOfficialRecovery(true, true, false, false, false, "MISMATCH");
    }

    private static void assertMixedOfficialRecovery(boolean secondPageSpeculates, boolean allowFetch,
            boolean duplicateDocument, boolean communityLocator, boolean accepted, String metaVerdict) {
        assertMixedOfficialRecovery(secondPageSpeculates, allowFetch, duplicateDocument, communityLocator,
                accepted, metaVerdict, null);
    }

    private static void assertMixedOfficialRecovery(boolean secondPageSpeculates, boolean allowFetch,
            boolean duplicateDocument, boolean communityLocator, boolean accepted, String metaVerdict,
            String markerSuffix) {
        String first = "https://www.nasa.gov/example/records";
        String second = duplicateDocument ? first + "#second" : communityLocator
                ? "https://community.openai.com/t/example/123" : "https://www.noaa.gov/example/inspection";
        String rumor = "https://www.reddit.com/r/example/comments/123/";
        String speculation = "An unconfirmed leak assigns identifier TEST-99.";
        String secondFact = markerSuffix == null ? "The independent inspection confirms color teal." : SUPPORTED;
        String draft = SUPPORTED + " [W1](" + first + ")"
                + (markerSuffix == null ? "\n\n" + secondFact : "") + " [W2](" + second + ")";
        String initialDraft = markerSuffix == null ? draft : SUPPORTED;
        String context = CONTEXT + "\n" + first + "\n" + second + "\n[W3] " + speculation + " " + rumor;

        var claims = mock(ClaimVerifierService.class);
        when(claims.verifyClaims(anyString(), eq(initialDraft), eq("answer-model")))
                .thenReturn(new ClaimVerifierService.VerificationResult(initialDraft, List.of(), true, true));
        when(claims.verifyCompleteDraft(eq(QUESTION), eq(draft), eq("answer-model"), anyMap()))
                .thenReturn(new ClaimVerifierService.VerificationResult(draft, List.of(), true, true));
        String corrected = new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(
                Map.of("status", "CORRECTED", "content", markerSuffix == null ? draft : SUPPORTED + markerSuffix)).toString();
        var judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                String prompt = ((dev.langchain4j.data.message.UserMessage) messages.get(0)).singleText();
                if (("MISMATCH".equals(metaVerdict) || markerSuffix != null)
                        && prompt.contains("Cover each requested fact.")) {
                    if (markerSuffix != null) {
                        assertTrue(prompt.contains("Cite both distinct documents"));
                        assertTrue(prompt.contains("A single sentence may end with both markers"));
                    }
                    return reply(corrected);
                }
                return reply("{\"verdict\":\"" + metaVerdict + "\"}");
            }
        };
        var service = verifier(judge, mock(FactStatusClassifier.class), claims);
        var scorer = mock(com.example.lms.service.rag.auth.AuthorityScorer.class);
        when(scorer.weightFor(first)).thenReturn(1.0);
        when(scorer.weightFor(second)).thenReturn(communityLocator ? 0.25 : 1.0);
        var beans = new org.springframework.beans.factory.support.StaticListableBeanFactory();
        beans.addBean("authorityScorer", scorer);
        ReflectionTestUtils.setField(service, "sourceAnalyzer", new SourceAnalyzerService(
                beans.getBeanProvider(com.example.lms.service.rag.auth.AuthorityScorer.class)));
        var scraper = mock(com.example.lms.service.rag.extract.PageContentScraper.class);
        var profiles = mock(com.example.lms.service.rag.auth.DomainProfileLoader.class);
        ReflectionTestUtils.setField(service, "sourcePageScraper", scraper);
        ReflectionTestUtils.setField(service, "sourceDomainProfiles", profiles);
        when(profiles.isAllowedByProfile(first, "official")).thenReturn(true);
        when(profiles.isAllowedByProfile(second, "official")).thenReturn(true);
        when(scraper.fetchEvidencePage(first, 1_000, false)).thenReturn(
                new com.example.lms.service.rag.extract.PageContentScraper.EvidencePage(SUPPORTED, false));
        when(scraper.fetchEvidencePage(second, 1_000, false)).thenReturn(
                new com.example.lms.service.rag.extract.PageContentScraper.EvidencePage(
                        secondPageSpeculates ? speculation : secondFact, false));

        var result = service.verifyDetailed(QUESTION, context, "", initialDraft, "answer-model", false, Map.of(
                "W1", new ClaimVerifierService.WebPassage(first, SUPPORTED),
                "W2", new ClaimVerifierService.WebPassage(second, "An independent inspection confirms color teal."),
                "W3", new ClaimVerifierService.WebPassage(rumor, speculation)), allowFetch, true);

        assertEquals(accepted, result.acceptedForMemory());
        assertEquals(accepted, result.attributedRepairAccepted());
        var verifiedPassages = result.verifiedOfficialPassages();
        assertEquals(accepted ? 2 : 0, verifiedPassages.size());
        verify(scraper, never()).fetchEvidencePage(eq(rumor), anyInt(), anyBoolean());
        if (!allowFetch || duplicateDocument || communityLocator) verifyNoInteractions(scraper);
        if (accepted) {
            assertFalse(result.releaseBlocked());
            assertEquals(draft, result.answer());
            assertEquals(SUPPORTED, verifiedPassages.get("W1").excerpt());
            clearInvocations(scraper, claims);
            var recap = service.verifyRetainedOfficialPair(QUESTION, draft, "answer-model", verifiedPassages);
            assertEquals(draft, recap.answer());
            assertTrue(recap.attributedRepairAccepted());
            verifyNoInteractions(scraper);
            verify(claims).verifyCompleteDraft(eq(QUESTION), eq(draft), eq("answer-model"), argThat(
                    sources -> sources.keySet().equals(java.util.Set.of("W1", "W2"))));
            when(claims.verifyCompleteDraft(eq(QUESTION), eq(draft), eq("answer-model"), anyMap()))
                    .thenReturn(new ClaimVerifierService.VerificationResult(draft, List.of(UNSUPPORTED), true, false));
            var rejected = service.verifyRetainedOfficialPair(QUESTION, draft, "answer-model", verifiedPassages);
            assertFalse(rejected.attributedRepairAccepted());
            assertTrue(rejected.releaseBlocked());
            assertTrue(rejected.verifiedOfficialPassages().isEmpty());
            verifyNoInteractions(scraper);
        } else {
            verify(claims, never()).verifyCompleteDraft(anyString(), anyString(), anyString(), anyMap());
            if ("MISMATCH".equals(metaVerdict)) {
                assertEquals("rejected", result.status());
                assertEquals("정보 없음", result.answer());
            }
        }
    }

    private static void assertOfficialHydration(boolean accessFailure, List<String> expected) {
        var scraper = mock(com.example.lms.service.rag.extract.PageContentScraper.class);
        var profiles = mock(com.example.lms.service.rag.auth.DomainProfileLoader.class);
        var service = verifier(mock(ChatModel.class), mock(FactStatusClassifier.class), mock(ClaimVerifierService.class));
        ReflectionTestUtils.setField(service, "sourcePageScraper", scraper);
        ReflectionTestUtils.setField(service, "sourceDomainProfiles", profiles);
        when(profiles.isAllowedByProfile(anyString(), eq("official"))).thenReturn(true);
        String first = "https://example.org/first";
        String second = "https://example.org/second";
        String third = "https://example.org/third";
        when(scraper.fetchEvidencePage(first, 1_000, false)).thenReturn(
                new com.example.lms.service.rag.extract.PageContentScraper.EvidencePage("", accessFailure));
        if (!accessFailure) {
            when(scraper.fetchEvidencePage(second, 1_000, false)).thenReturn(
                    new com.example.lms.service.rag.extract.PageContentScraper.EvidencePage("Second supporting body.", false));
            when(scraper.fetchEvidencePage(third, 1_000, false)).thenReturn(
                    new com.example.lms.service.rag.extract.PageContentScraper.EvidencePage("Third supporting body.", false));
        }
        TimeBudgetContext.set(new TimeBudget(6_000));
        Map<String, ClaimVerifierService.WebPassage> hydrated = ReflectionTestUtils.invokeMethod(
                service, "fetchOfficialRepairSources", Map.of(
                        "W1", new ClaimVerifierService.WebPassage(first, "old first"),
                        "W2", new ClaimVerifierService.WebPassage(second, "old second"),
                        "W3", new ClaimVerifierService.WebPassage(third, "old third")));
        assertNotNull(hydrated);
        assertEquals(expected, List.copyOf(hydrated.keySet()));
        verify(scraper).fetchEvidencePage(first, 1_000, false);
        if (!accessFailure) {
            verify(scraper).fetchEvidencePage(second, 1_000, false);
            verify(scraper).fetchEvidencePage(third, 1_000, false);
        }
        verifyNoMoreInteractions(scraper);
    }

    private static ChatResponse reply(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }
}
