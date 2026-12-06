package com.example.lms.service.verification;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.message.AiMessage;
import dev.langchain4j.data.message.ChatMessage;
import dev.langchain4j.data.message.UserMessage;
import dev.langchain4j.model.chat.ChatModel;
import dev.langchain4j.model.chat.response.ChatResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ClaimVerifierDefinitionResponseTest {
    private static final String SUBJECT = "Northpoint Archive";
    private static final String QUESTION = "What is the Northpoint Archive?";
    private static final String SOURCE = "https://example.org/archive/northpoint";
    private static final String OTHER_SOURCE = "https://example.org/archive/southpoint";
    private static final String CLAIM = "The Northpoint Archive preserves regional maps.";
    private static final String IDENTITY_STATUS = "claimVerifier.definition.identityStatus";
    private static final String ANSWER = CLAIM + " [W1](" + SOURCE + ")";
    private static final Map<String, ClaimVerifierService.WebPassage> PASSAGES = Map.of(
            "W1", new ClaimVerifierService.WebPassage(SOURCE, CLAIM, true),
            "W2", new ClaimVerifierService.WebPassage(OTHER_SOURCE,
                    "The Southpoint Archive preserves municipal correspondence.", true));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "{\"identityResolved\":false,\"verdicts\":\"bad\"}",
        "{\"identityResolved\":false}",
        "{\"identityResolved\":false,\"verdicts\":[false,false]}",
        "{\"identityResolved\":true,\"verdicts\":[\"false\"]}"
    })
    void malformedJudgmentStaysUnknownEvenWithAnExplicitNegativeIdentity(String response) {
        var calls = new AtomicInteger();
        var result = judge(response, calls).verifyDefinition(QUESTION, ANSWER, "offline", PASSAGES, SUBJECT);

        assertEquals(1, calls.get());
        assertEquals(1, TraceStore.get("claimVerifier.boundSpanCount"));
        assertEquals("judgment_unknown", TraceStore.get(IDENTITY_STATUS));
        assertFalse(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
    }

    @Test
    void validNegativeIdentityRejectsEvenAClaimMarkedSupported() {
        var calls = new AtomicInteger();
        var result = judge("{\"identityResolved\":false,\"verdicts\":[true]}", calls)
                .verifyDefinition(QUESTION, ANSWER, "offline", PASSAGES, SUBJECT);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
        assertEquals(1, TraceStore.get("claimVerifier.rejectedSpanCount"));
        assertEquals("unresolved", TraceStore.get(IDENTITY_STATUS));
    }

    @Test
    void knownIdentityAndSupportAcceptTheExactCitedClaim() {
        var calls = new AtomicInteger();
        var result = judge("{\"identityResolved\":true,\"verdicts\":[true]}", calls)
                .verifyDefinition(QUESTION, ANSWER, "offline", PASSAGES, SUBJECT);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertTrue(result.acceptedForMemory());
        assertEquals(ANSWER, result.verifiedAnswer());
        assertEquals("resolved", TraceStore.get(IDENTITY_STATUS));
    }

    @Test
    void knownIdentityDoesNotRescueAnUnsupportedClaim() {
        var calls = new AtomicInteger();
        var result = judge("{\"identityResolved\":true,\"verdicts\":[false]}", calls)
                .verifyDefinition(QUESTION, ANSWER, "offline", PASSAGES, SUBJECT);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
        assertEquals(1, TraceStore.get("claimVerifier.rejectedSpanCount"));
        assertEquals("resolved", TraceStore.get(IDENTITY_STATUS));
    }

    @Test
    void aMarkerBoundToTheWrongUrlNeverReachesTheJudge() {
        var calls = new AtomicInteger();
        var result = judge("{\"identityResolved\":true,\"verdicts\":[true]}", calls)
                .verifyDefinition(QUESTION, ANSWER.replace(SOURCE, OTHER_SOURCE), "offline", PASSAGES, SUBJECT);

        assertEquals(0, calls.get());
        assertEquals(0, TraceStore.get("claimVerifier.boundSpanCount"));
        assertFalse(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
        assertEquals("not_evaluated", TraceStore.get(IDENTITY_STATUS));
    }

    @Test
    void resolvedDefinitionCanRejectStandalonePublicationIndependently() {
        String exactParagraph = SUBJECT + " preserves regional maps.";
        String secondClaim = SUBJECT + " opened in 1992.";
        String draft = exactParagraph + " [W1](" + SOURCE + ")\n\n" + secondClaim + " [W1](" + SOURCE + ")";
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(SOURCE, exactParagraph, true));
        var calls = new AtomicInteger();
        var result = judge("{\"identityResolved\":true,\"standaloneLead\":false,\"verdicts\":[true,false]}", calls,
                prompt -> {
                    assertTrue(prompt.contains("Treat that claim as the entire public answer"));
                    assertTrue(prompt.contains("Judge identity separately from standaloneLead"));
                    assertTrue(prompt.contains("only when the excerpts establish that they refer to the same entity"));
                }).verifyDefinition(QUESTION, draft, "offline", passages, SUBJECT);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
        assertEquals("resolved", TraceStore.get(IDENTITY_STATUS));
        assertEquals("independence_rejected", TraceStore.get("claimVerifier.standaloneLeadStatus"));
    }

    private static ClaimVerifierService judge(String response, AtomicInteger calls) {
        return judge(response, calls, ignored -> {});
    }

    private static ClaimVerifierService judge(String response, AtomicInteger calls, Consumer<String> checkPrompt) {
        ChatModel model = new ChatModel() {
            @Override
            public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                checkPrompt.accept(((UserMessage) messages.get(messages.size() - 1)).singleText());
                return ChatResponse.builder().aiMessage(AiMessage.from(response)).build();
            }
        };
        return new ClaimVerifierService(model, null);
    }
}
