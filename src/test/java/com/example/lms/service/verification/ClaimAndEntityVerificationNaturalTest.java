package com.example.lms.service.verification;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ClaimAndEntityVerificationNaturalTest {
    private static final String SOURCE = "https://example.org/spec";
    private static final String CITATION = " [W1](" + SOURCE + ")";
    private static final Map<String, ClaimVerifierService.WebPassage> PASSAGES = Map.of(
            "W1", new ClaimVerifierService.WebPassage(SOURCE, "한빛은 600x600을 지원한다."));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {".", "。", "！"})
    void punctuationVariantsStillRejectTheUnsupportedSpan(String terminal) {
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true,false]}");
        String supported = "한빛은 600x600을 지원한다" + terminal + CITATION;
        String unsupported = "Aurora는 v2.5에서 자동으로 작동한다" + terminal + CITATION;
        var result = verifier.verifyAttributedSubset("한빛과 Aurora의 기능은？",
                supported + " " + unsupported, "offline", PASSAGES);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertEquals(supported, result.verifiedAnswer());
        assertEquals(1, result.unsupportedClaims().size());
        assertFalse(result.acceptedForMemory());
    }

    @ParameterizedTest
    @ValueSource(strings = {" ", ""})
    void fullwidthBoundaryCannotBorrowAnAdjacentCitation(String separator) {
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true]}");
        String draft = "한빛은 600x600을 지원한다。" + CITATION + separator + "Aurora는 v2.5에서 자동으로 작동한다。";
        var result = verifier.verifyCompleteDraft("각 기능을 알려줘", draft, "offline", PASSAGES);

        assertEquals(0, calls.get());
        assertFalse(result.outcomeKnown());
        assertTrue(result.releaseBlocked());
        assertFalse(result.acceptedForMemory());
    }

    @ParameterizedTest
    @ValueSource(strings = {"Snapdragon 888은 빠르다。", "Snapdragon   888은 빠르다！", "Snapdragon888은 빠르다"})
    void modelSpacingAndParticlesMatchTheSameIdentifier(String answer) {
        var validator = new NamedEntityValidator();
        assertFalse(validator.validateAnswerEntities(answer, List.of("Snapdragon 888을 검증했다.")).isEntityMismatch());
        assertTrue(validator.validateAnswerEntities(answer, List.of("Snapdragon 8888을 검증했다.")).isEntityMismatch());
    }

    @Test
    void wholeComparisonOperandsMustOccurWithinIndividualExcerpts() {
        var validator = new NamedEntityValidator();
        String answer = "Aurora  Studio，한빛 중 뭐가 더 셈";
        assertFalse(validator.validateAnswerEntities(answer,
                List.of("Aurora Studio는 공개됐다。", "한빛이 더 강력하다.")).isEntityMismatch());
        assertEquals(List.of("Aurora Studio"), validator.findUnsupportedEntities(answer,
                List.of("Aurora", "Studio는 공개됐다.", "한빛이 더 강력하다.")));
        assertEquals(List.of("한빛"), validator.findUnsupportedEntities(answer,
                List.of("Aurora Studio는 공개됐다.", "새한빛이 더 강력하다.")));
    }

    @Test
    void retainedSubjectSpacingStillRequiresAnExactCitedExcerptAndIndependentVerdict() {
        String excerpt = "Aurora  Studio는 공개되었다。";
        String lead = excerpt + CITATION;
        String unsupported = "한빛에게도 같은 기능이 있다。";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(SOURCE, excerpt, true));
        var calls = new AtomicInteger();
        var verifier = verifier(calls, "{\"verdicts\":[true,false],\"standaloneLead\":true}");
        var result = verifier.verifyRetainedElaboration("더 알려줘", lead + "\n\n" + unsupported,
                "offline", passages, "Aurora Studio");
        assertTrue(result.outcomeKnown());
        assertEquals(lead, result.verifiedAnswer());
        assertEquals("approved", TraceStore.get("claimVerifier.standaloneLeadStatus"));
        assertFalse(result.acceptedForMemory());
    }

    private static ClaimVerifierService verifier(AtomicInteger calls, String response) {
        ChatModel judge = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                return ChatResponse.builder().aiMessage(AiMessage.from(response)).build();
            }
        };
        return new ClaimVerifierService(judge, null);
    }
}
