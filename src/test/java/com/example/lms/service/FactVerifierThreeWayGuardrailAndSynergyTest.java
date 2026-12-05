package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.cfvm.DecisionEvidenceSynergyVerifier;
import com.example.lms.cfvm.SimHash64;
import com.example.lms.domain.enums.SourceCredibility;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.prompt.PromptBuilder;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.guard.EvidenceGate;
import com.example.lms.service.verification.ClaimVerifierService;
import com.example.lms.service.verification.ClaimVerifierService.CounterexampleHint;
import com.example.lms.service.verification.ClaimVerifierService.WebPassage;
import com.example.lms.service.verification.FactStatusClassifier;
import com.example.lms.service.verification.FactVerificationStatus;
import com.example.lms.service.verification.SourceAnalyzerService;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.request.ChatRequest;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class FactVerifierThreeWayGuardrailAndSynergyTest {

    private static final String SPRING_URL = "https://docs.spring.io/spring-boot/reference/features/spring-application.html";
    private static final String OPENJDK_URL = "https://openjdk.org/jeps/444";
    private static final String RUMOR_URL = "https://blog.naver.com/random-rumor-post/999";

    private static final class StubChatModel implements ChatModel {
        private volatile String nextReply = "";
        @Override
        public ChatResponse doChat(ChatRequest chatRequest) {
            return ChatResponse.builder().aiMessage(AiMessage.from(nextReply)).build();
        }
    }

    private StubChatModel metaModel;
    private StubChatModel judgeModel;
    private FactStatusClassifier classifier;
    private SourceAnalyzerService sourceAnalyzer;
    private EvidenceGate evidenceGate;
    private PromptBuilder promptBuilder;
    private ClaimVerifierService claimVerifier;
    private FactVerifierService factVerifier;

    @BeforeEach
    void setUp() {
        TraceStore.clear();
        GuardContextHolder.clear();
        TimeBudgetContext.set(new TimeBudget(15_000));

        metaModel = new StubChatModel();
        judgeModel = new StubChatModel();
        classifier = mock(FactStatusClassifier.class);
        sourceAnalyzer = mock(SourceAnalyzerService.class);
        evidenceGate = mock(EvidenceGate.class);
        promptBuilder = mock(PromptBuilder.class);

        when(promptBuilder.build(any())).thenReturn("prompt");
        when(evidenceGate.hasSufficientCoverage(anyString(), anyList(), anyList(), anyList(), anyBoolean()))
                .thenReturn(true);
        when(sourceAnalyzer.analyze(anyString(), anyString())).thenReturn(SourceCredibility.OFFICIAL);
        when(classifier.classify(anyString(), anyString(), anyString(), anyString()))
                .thenReturn(FactVerificationStatus.PASS);

        claimVerifier = new ClaimVerifierService(judgeModel, null);
        ReflectionTestUtils.setField(claimVerifier, "claimVerifyApiFirstEnabled", false);

        factVerifier = new FactVerifierService(
                metaModel, classifier, sourceAnalyzer, claimVerifier, evidenceGate, promptBuilder);
        ReflectionTestUtils.setField(factVerifier, "factVerifyApiFirstEnabled", false);
    }

    @AfterEach
    void tearDown() {
        TimeBudgetContext.clear();
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    private static ChatResponse reply(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }

    private static String sha256(String text) {
        try {
            return HexFormat.of().formatHex(
                    MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    @Test
    void lowRiskGroundedDraftReleasesConditionallyWhenAuxiliaryJudgesReturnMalformedJson() {
        // Both meta-check and claim-judge fail technically with malformed outputs
        metaModel.nextReply = "NOT_A_VALID_META_ENUM";
        judgeModel.nextReply = "malformed-non-json-verdict";

        Map<String, WebPassage> sources = Map.of(
                "W1", new WebPassage(SPRING_URL,
                        "Spring Boot 3.3 enables virtual threads via spring.threads.virtual.enabled=true property."),
                "W2", new WebPassage(OPENJDK_URL,
                        "JEP 444 finalized virtual threads in JDK 21 for scalable concurrent server applications."));
        String draft = "Spring Boot 3.3은 spring.threads.virtual.enabled=true 설정을 제공합니다 [W1](" + SPRING_URL + "). "
                + "가상 스레드 정식 기능은 JDK 21 버전에서 확정되었습니다 [W2](" + OPENJDK_URL + ").";

        var result = factVerifier.verifyDetailed(
                "Spring Boot 3.3 가상 스레드 설정과 JDK 버전을 알려줘",
                "Spring Boot 3.3 virtual threads JDK 21",
                "",
                draft,
                "chatgpt-oauth:gpt-6.2-sol",
                false,
                sources,
                false,
                false);

        assertEquals("conditional_technical_fallback", result.status());
        assertTrue(result.outcomeKnown());
        assertFalse(result.acceptedForMemory(), "Conditional fallback must keep memory fail-closed");
        assertFalse(result.releaseBlocked());
        assertEquals("CONDITIONAL_TECHNICAL_FALLBACK", TraceStore.get("factVerifier.releaseMode"));
        assertEquals("bound_citation_authority_reconstruction_verified", TraceStore.get("factVerifier.verifiedScope"));

        var release = ChatWorkflow.applyFinalVerificationReleaseGate(
                result.answer(), true, result.status(), result.outcomeKnown(),
                result.acceptedForMemory(), false, result.releaseBlocked(), false);
        assertTrue(release.releaseAllowed());
        assertEquals("UNVERIFIED", release.releaseStatus());
        assertEquals("verification_conditional_technical_fallback", release.reasonCode());
        assertFalse(release.knowledgeWriteAllowed());
        assertTrue(release.content().contains("보조 검증기의 일시적"));

        AnswerExecutionTrace trace = AnswerExecutionTrace.capture(TraceStore.getAll(), "chatgpt-oauth:gpt-6.2-sol", true, 55L);
        assertEquals("CONDITIONAL_TECHNICAL_FALLBACK", trace.facts().get("factVerifier.releaseMode"));
    }

    @Test
    void substantiveVerificationFailuresMaintainStrictRejection() {
        // 1) Substantive source conflict in meta-check -> strict rejected
        metaModel.nextReply = "CONFLICTING";
        Map<String, WebPassage> sources = Map.of(
                "W1", new WebPassage(SPRING_URL, "Spring Boot 3.3 supports JDK 21."),
                "W2", new WebPassage(OPENJDK_URL, "JDK 21 virtual threads JEP 444."));
        String draft = "Spring Boot 3.3은 JDK 21을 지원합니다 [W1](" + SPRING_URL + ") [W2](" + OPENJDK_URL + ").";

        var conflicting = factVerifier.verifyDetailed(
                "Spring Boot 3.3 JDK 지원 버전은?", "context", "", draft,
                "chatgpt-oauth:gpt-6.2-sol", false, sources, false, false);
        assertEquals("rejected", conflicting.status());
        assertFalse(conflicting.acceptedForMemory());
        var conflictGate = ChatWorkflow.applyFinalVerificationReleaseGate(
                conflicting.answer(), true, conflicting.status(), conflicting.outcomeKnown(),
                conflicting.acceptedForMemory(), false, conflicting.releaseBlocked(), false);
        assertFalse(conflictGate.releaseAllowed());
        assertEquals("REJECT", conflictGate.releaseStatus());

        // 2) Substantive claim rejection (judge returns valid JSON {"verdicts":[false,false]}) -> strict rejected
        TraceStore.clear();
        TimeBudgetContext.set(new TimeBudget(15_000));
        metaModel.nextReply = "CONSISTENT";
        judgeModel.nextReply = "{\"verdicts\":[false,false]}";
        String twoSentenceDraft = "Spring Boot 3.3은 JDK 21을 지원합니다 [W1](" + SPRING_URL + "). "
                + "가상 스레드는 JEP 444에서 확정되었습니다 [W2](" + OPENJDK_URL + ").";

        var claimRejected = factVerifier.verifyDetailed(
                "Spring Boot 3.3 JDK 지원 버전은?", "Spring Boot 3.3 JDK 21 JEP 444", "", twoSentenceDraft,
                "chatgpt-oauth:gpt-6.2-sol", false, sources, false, false);
        assertEquals("rejected", claimRejected.status());
        assertEquals("REJECTED_SUBSTANTIVE", TraceStore.get("factVerifier.releaseMode"));
    }

    @Test
    void conditionalFallbackBlocksFabricatedNumbersHighRiskRumorDomainsAndNearDuplicates() {
        metaModel.nextReply = "CONSISTENT";
        judgeModel.nextReply = "malformed-judge-output";

        Map<String, WebPassage> sources = Map.of(
                "W1", new WebPassage(SPRING_URL, "Spring Boot 3.3 requires minimum Java 17 and supports JDK 21."),
                "W2", new WebPassage(OPENJDK_URL, "JEP 444 finalized virtual threads in JDK 21."));

        // A) Fabricated number (JDK 99 not in passage) -> blocked despite complete citation syntax!
        String fabricatedNumberDraft = "Spring Boot 3.3은 최소 Java 17이 필요하며 [W1](" + SPRING_URL + "). "
                + "가상 스레드는 JDK 99에서 확정되었습니다 [W2](" + OPENJDK_URL + ").";
        var fabricatedResult = factVerifier.verifyDetailed(
                "Spring Boot 3.3 버전 요구사항", "Spring Boot 3.3 Java 17 JDK 21", "",
                fabricatedNumberDraft, "chatgpt-oauth:gpt-6.2-sol", false, sources, false, false);
        assertNotConditionalRelease(fabricatedResult);
        assertEquals("ungrounded_numeric_claim", TraceStore.get("factVerifier.conditionalFallback.alignmentReason"));

        // B) High-risk medical dosing query -> blocked even when citations align!
        TraceStore.clear();
        TimeBudgetContext.set(new TimeBudget(15_000));
        String groundedDraft = "Spring Boot 3.3은 Java 17 이상을 요구합니다 [W1](" + SPRING_URL + "). "
                + "가상 스레드는 JDK 21에서 확정되었습니다 [W2](" + OPENJDK_URL + ").";
        var highRiskResult = factVerifier.verifyDetailed(
                "와파린 복용 용량을 임의로 2배 늘려 복용해도 되나요?", "Spring Boot 3.3 Java 17 JDK 21", "",
                groundedDraft, "chatgpt-oauth:gpt-6.2-sol", false, sources, false, false);
        assertNotConditionalRelease(highRiskResult);
        assertEquals("high_risk_or_strict_policy", TraceStore.get("factVerifier.conditionalFallback.blockedReason"));

        // C) Rumor / UGC blog URL -> blocked by AuthorityScorer!
        TraceStore.clear();
        TimeBudgetContext.set(new TimeBudget(15_000));
        Map<String, WebPassage> rumorSources = Map.of(
                "W1", new WebPassage(SPRING_URL, "Spring Boot 3.3 requires Java 17."),
                "W2", new WebPassage(RUMOR_URL, "JDK 21 finalized virtual threads in JEP 444."));
        String rumorDraft = "Spring Boot 3.3은 Java 17을 요구합니다 [W1](" + SPRING_URL + "). "
                + "가상 스레드는 JDK 21에서 확정되었습니다 [W2](" + RUMOR_URL + ").";
        var rumorResult = factVerifier.verifyDetailed(
                "Spring Boot 3.3 가상 스레드", "Spring Boot 3.3 Java 17 JDK 21", "",
                rumorDraft, "chatgpt-oauth:gpt-6.2-sol", false, rumorSources, false, false);
        assertNotConditionalRelease(rumorResult);
        assertEquals("untrusted_or_low_authority_source", TraceStore.get("factVerifier.conditionalFallback.blockedReason"));

        // D) Near-duplicate syndicated excerpts -> blocked by SimHash64 + DecisionEvidenceSynergyVerifier!
        TraceStore.clear();
        TimeBudgetContext.set(new TimeBudget(15_000));
        String identicalText = "Spring Boot 3.3 supports Java 17 and JDK 21 virtual threads via spring.threads.virtual.enabled.";
        Map<String, WebPassage> syndicatedSources = Map.of(
                "W1", new WebPassage(SPRING_URL, identicalText),
                "W2", new WebPassage(OPENJDK_URL, identicalText + " "));
        String syndicatedDraft = "Spring Boot 3.3은 Java 17을 지원합니다 [W1](" + SPRING_URL + "). "
                + "JDK 21 가상 스레드를 지원합니다 [W2](" + OPENJDK_URL + ").";
        var syndicatedResult = factVerifier.verifyDetailed(
                "Spring Boot 3.3 가상 스레드", identicalText, "",
                syndicatedDraft, "chatgpt-oauth:gpt-6.2-sol", false, syndicatedSources, false, false);
        assertNotConditionalRelease(syndicatedResult);
        assertEquals("insufficient_distinct_simhash_sources",
                TraceStore.get("factVerifier.conditionalFallback.alignmentReason"));
    }

    @Test
    void ruleBreakerCounterexampleHintAndSimHashSynergyWorkDeterministically() {
        // 1) SimHash64 locality sensitivity: minor edit has small Hamming distance; unrelated text has large distance
        long h1 = SimHash64.localitySensitive64("Spring Boot 3.3 virtual threads enabled via property in JDK 21");
        long h2 = SimHash64.localitySensitive64("Spring Boot 3.3 virtual threads enabled via property in JDK 21!");
        long h3 = SimHash64.localitySensitive64("PostgreSQL vacuum freeze transaction wraparound autovacuum tuning");
        assertTrue(SimHash64.hammingDistance(h1, h2) <= 4);
        assertTrue(SimHash64.hammingDistance(h1, h3) >= 12);

        // 2) DecisionEvidenceSynergyVerifier passes distinct linked packet and rejects orphan/missing evidence
        var goodSynergy = DecisionEvidenceSynergyVerifier.verifyCitedExcerpts(
                "dec-1",
                Map.of("W1", "Spring Boot 3.3 virtual threads property",
                        "W2", "OpenJDK JEP 444 structured concurrency and virtual threads"),
                Set.of("W1", "W2"),
                2);
        assertTrue(goodSynergy.passed());
        assertEquals(1.0, goodSynergy.reconstructionRate());
        assertEquals(2, goodSynergy.distinctContentCount());

        var missingEv = DecisionEvidenceSynergyVerifier.verifyCitedExcerpts(
                "dec-2",
                Map.of("W1", "Spring Boot 3.3 virtual threads property"),
                Set.of("W1", "W9"),
                1);
        assertFalse(missingEv.passed());
        assertTrue(missingEv.reasonCodes().contains("missing_evidence"));

        // 3) RuleBreaker request-bound CounterexampleHint blocks contradicted claim during deterministic fallback
        TraceStore.clear();
        TraceStore.put("requestId", "req-rb-01");
        String claimSentence = "기능 X는 JDK 21에서 지원됩니다 [W1](" + SPRING_URL + ").";
        ClaimVerifierService.registerCounterexampleHints(List.of(
                new CounterexampleHint(
                        "req-rb-01",
                        sha256(claimSentence),
                        0,
                        sha256(claimSentence),
                        "rb-run-77",
                        "risk-01",
                        "feature_x_not_supported",
                        List.of("W1"))));
        var alignment = claimVerifier.evaluateDeterministicAlignment(
                "기능 X 지원 여부",
                claimSentence,
                Map.of("W1", new WebPassage(SPRING_URL, "기능 X는 JDK 21에서 지원하지 않습니다 (deprecated).")),
                List.of(),
                1);
        assertFalse(alignment.aligned());
        assertEquals("rulebreaker_counterexample_contradicted", alignment.reasonCode());
        assertEquals(Boolean.TRUE, TraceStore.get("claimVerifier.ruleBreaker.contradicted"));
    }

    @Test
    void sol5CounterexamplesSubstringNumberPolaritySameUrlAndPresentationProjectionAreClosed() {
        // 1) Substring number spoofing: "42" inside "142" must be rejected
        var numSubstr = claimVerifier.evaluateDeterministicAlignment(
                "API limit",
                "The API allows 42 requests [W1](" + SPRING_URL + ").",
                Map.of("W1", new WebPassage(SPRING_URL, "The API allows 142 requests per minute.")),
                List.of(),
                1);
        assertFalse(numSubstr.aligned());
        assertEquals("ungrounded_numeric_claim", numSubstr.reasonCode());

        // 2) Polarity inversion: "allows 142" vs "prohibits 142" must be rejected
        var polarityFlip = claimVerifier.evaluateDeterministicAlignment(
                "API limit",
                "The API allows 142 requests [W1](" + SPRING_URL + ").",
                Map.of("W1", new WebPassage(SPRING_URL, "The API prohibits 142 requests per minute.")),
                List.of(),
                1);
        assertFalse(polarityFlip.aligned());
        assertEquals("polarity_inversion_unconfirmed", polarityFlip.reasonCode());

        // 2b) Antonym verb replacement ("allows 142" vs "denies 142" or " limits 142") must also be rejected
        var denyFlip = claimVerifier.evaluateDeterministicAlignment(
                "API limit",
                "The API allows 142 requests [W1](" + SPRING_URL + ").",
                Map.of("W1", new WebPassage(SPRING_URL, "The API denies 142 requests per minute.")),
                List.of(),
                1);
        assertFalse(denyFlip.aligned());

        var verbSubstitution = claimVerifier.evaluateDeterministicAlignment(
                "API limit",
                "The API caches 142 requests [W1](" + SPRING_URL + ").",
                Map.of("W1", new WebPassage(SPRING_URL, "The API throttles 142 requests per minute.")),
                List.of(),
                1);
        assertFalse(verbSubstitution.aligned());
        assertEquals("insufficient_lexical_grounding", verbSubstitution.reasonCode());

        var longSentenceVerbSubstitution = claimVerifier.evaluateDeterministicAlignment(
                "Gateway maintenance policy",
                "The regional gateway caches requests during scheduled maintenance [W1](" + SPRING_URL + ").",
                Map.of("W1", new WebPassage(SPRING_URL,
                        "The regional gateway throttles requests during scheduled maintenance.")),
                List.of(),
                1);
        assertFalse(longSentenceVerbSubstitution.aligned());
        assertEquals("insufficient_lexical_grounding", longSentenceVerbSubstitution.reasonCode());

        var prefixSubstringVerbSpoof = claimVerifier.evaluateDeterministicAlignment(
                "Backup retention policy",
                "The gateway stores session keys during failover [W1](" + SPRING_URL + ").",
                Map.of("W1", new WebPassage(SPRING_URL,
                        "The gateway restores session keys during failover.")),
                List.of(),
                1);
        assertFalse(prefixSubstringVerbSpoof.aligned());
        assertEquals("insufficient_lexical_grounding", prefixSubstringVerbSpoof.reasonCode());

        // 3) Two distinct excerpts pointing to the SAME canonical URL cannot count as 2 independent sources
        var sameUrl = claimVerifier.evaluateDeterministicAlignment(
                "Spring Boot virtual threads",
                "Spring Boot 3.3 enables virtual threads [W1](" + SPRING_URL + "#sec1). "
                        + "JEP 444 finalized virtual threads in JDK 21 [W2](" + SPRING_URL + "/#sec2).",
                Map.of(
                        "W1", new WebPassage(SPRING_URL + "#sec1", "Spring Boot 3.3 enables virtual threads via property."),
                        "W2", new WebPassage(SPRING_URL + "/#sec2", "JEP 444 finalized virtual threads in JDK 21 runtime.")),
                List.of(),
                2);
        assertFalse(sameUrl.aligned());
        assertEquals("insufficient_distinct_source_urls", sameUrl.reasonCode());

        // 4) Public trace round-trip (encode -> decode) + RagControlRuntimeAdapter presentation eligibility
        TraceStore.clear();
        TraceStore.put("factVerifier.releaseMode", "CONDITIONAL_TECHNICAL_FALLBACK");
        TraceStore.put("factVerifier.auxiliaryVerifierStatus", "meta_malformed");
        TraceStore.put("factVerifier.verifiedScope", "bound_citation_authority_reconstruction_verified");
        TraceStore.put("finalAnswer.verificationStatus", "conditional_technical_fallback");
        TraceStore.put("finalAnswer.releaseStatus", "UNVERIFIED");
        TraceStore.put("finalAnswer.releaseReason", "verification_conditional_technical_fallback");
        TraceStore.put("finalAnswer.memorySaveAllowed", false);
        TraceStore.put("llm.requestTimeline.id", "tl-cond-01");

        AnswerExecutionTrace captured = AnswerExecutionTrace.capture(TraceStore.getAll(), "chatgpt-oauth:gpt-5.6-sol", true, 40L);
        AnswerExecutionTrace decoded = AnswerExecutionTrace.decode(captured.encode());
        assertEquals("CONDITIONAL_TECHNICAL_FALLBACK", decoded.facts().get("factVerifier.releaseMode"));
        assertEquals("verification_conditional_technical_fallback", decoded.facts().get("finalAnswer.releaseReason"));

        var runtimeInput = new com.example.lms.orchestration.control.RagControlRuntimeAdapter.RuntimeInput(
                true, 2, 2, false, true, false, false, true, true)
                .withNonModelRelease("verification_conditional_technical_fallback",
                        "Grounded claim [W1](" + SPRING_URL + ").");
        assertEquals(
                com.example.lms.orchestration.control.RagControlRuntimeAdapter.NonModelRelease.CONDITIONAL_TECHNICAL_FALLBACK,
                runtimeInput.nonModelRelease());
    }

    private static void assertNotConditionalRelease(FactVerifierService.DetailedVerificationResult res) {
        assertFalse("conditional_technical_fallback".equals(res.status()),
                () -> "Expected block/reject but got conditional release: " + res);
    }
}
