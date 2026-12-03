package com.example.lms.service.verification;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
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

import static org.junit.jupiter.api.Assertions.*;

/**
 * Fail-soft contract for an unavailable auxiliary claim judge (provider outage or
 * local judge timeout): a normal multi-turn draft must be preserved verbatim
 * instead of being replaced by an empty string or a no-information answer.
 */
class ClaimVerifierMultiTurnTimeoutTest {

    private static final String CONTEXT =
            "The records assign identifier TEST-17 and color teal. "
                    + "An independent inspection confirms identifier TEST-17 and color teal.";
    private static final String TURN2_DRAFT =
            "The records still assign identifier TEST-17 the color teal. "
                    + "The follow-up inspection continues to confirm that finding.";
    private static final String CITED_DRAFT =
            "Alpha pairs well with beta under load. [W1](https://example.org/alpha)";
    private static final String QUESTION = "What does the cited passage say about alpha?";

    @AfterEach
    void clear() {
        TimeBudgetContext.clear();
        TraceStore.clear();
    }

    @Test
    void extractionStageJudgeOutageKeepsFollowUpDraft() {
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                throw new RuntimeException("simulated judge outage");
            }
        };
        var result = new ClaimVerifierService(judge, null)
                .verifyClaims(CONTEXT, TURN2_DRAFT, "answer-model");

        assertEquals(1, calls.get());
        assertEquals(TURN2_DRAFT, result.verifiedAnswer());
        assertFalse(result.verifiedAnswer().isBlank());
        assertFalse(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
    }

    @Test
    void judgmentStageJudgeOutageKeepsFollowUpDraft() {
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                if (calls.getAndIncrement() == 0) {
                    return reply("{\"claims\":[\"S0\",\"S1\"]}");
                }
                throw new RuntimeException("simulated judge timeout");
            }
        };
        var result = new ClaimVerifierService(judge, null)
                .verifyClaims(CONTEXT, TURN2_DRAFT, "answer-model");

        assertEquals(2, calls.get());
        assertEquals(TURN2_DRAFT, result.verifiedAnswer());
        assertFalse(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
    }

    @Test
    void slowJudgePastBudgetKeepsFollowUpDraft() {
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                if (calls.getAndIncrement() == 0) {
                    return reply("{\"claims\":[\"S0\",\"S1\"]}");
                }
                try {
                    Thread.sleep(3_000);
                } catch (InterruptedException ex) {
                    Thread.currentThread().interrupt();
                }
                return reply("{\"verdicts\":[true,true]}");
            }
        };
        TimeBudgetContext.set(new TimeBudget(600));
        var result = new ClaimVerifierService(judge, null)
                .verifyClaims(CONTEXT, TURN2_DRAFT, "answer-model");

        assertEquals(2, calls.get());
        assertEquals(TURN2_DRAFT, result.verifiedAnswer());
        assertFalse(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
    }

    @Test
    void emptyOrMissingContextWithJudgeOutageKeepsFollowUpDraft() {
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                throw new RuntimeException("simulated judge outage");
            }
        };
        var service = new ClaimVerifierService(judge, null);

        var blankContext = service.verifyClaims("", TURN2_DRAFT, "answer-model");
        var nullContext = service.verifyClaims(null, TURN2_DRAFT, "answer-model");

        assertEquals(TURN2_DRAFT, blankContext.verifiedAnswer());
        assertFalse(blankContext.outcomeKnown());
        assertEquals(TURN2_DRAFT, nullContext.verifiedAnswer());
        assertFalse(nullContext.outcomeKnown());
    }

    @Test
    void completeDraftJudgeOutageKeepsCitedDraft() {
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                throw new RuntimeException("simulated judge outage");
            }
        };
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(
                "https://example.org/alpha", "Alpha pairs well with beta under load."));
        var result = new ClaimVerifierService(judge, null)
                .verifyCompleteDraft(QUESTION, CITED_DRAFT, "answer-model", passages);

        assertEquals(CITED_DRAFT, result.verifiedAnswer());
        assertFalse(result.outcomeKnown());
        assertFalse(result.acceptedForMemory());
    }

    @Test
    void repeatedCitedOccurrencesReachJudgment() {
        String draft = CITED_DRAFT + "\n" + CITED_DRAFT;
        var passages = Map.of("W1", new ClaimVerifierService.WebPassage(
                "https://example.org/alpha", "Alpha pairs well with beta under load."));
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                return reply("{\"verdicts\":[true,false]}");
            }
        };
        var result = new ClaimVerifierService(judge, null)
                .verifyAttributedSubset(QUESTION, draft, "answer-model", passages);

        assertEquals(1, calls.get());
        assertTrue(result.outcomeKnown());
        assertFalse(result.releaseBlocked());
        assertFalse(result.acceptedForMemory());
        assertFalse(result.verifiedAnswer().contains("Alpha"));
    }

    @Test
    void ordinarySubsetCanRebindAnUnchangedClaimToAnAdmittedSource() {
        String draft = CITED_DRAFT + "\nAlpha uses the insulated assembly. [W1](https://example.org/alpha)";
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                String prompt = messages.toString();
                assertTrue(prompt.contains("ALTERNATE EXCERPTS"));
                assertTrue(prompt.contains("passages conflict"));
                return reply("{\"verdicts\":[true,false],\"replacements\":[null,\"W2\"]}");
            }
        };

        var result = new ClaimVerifierService(judge, null)
                .verifyOrdinaryAttributedSubset(QUESTION, draft, "answer-model", rebindingPassages());

        assertTrue(result.outcomeKnown());
        assertEquals(1, calls.get());
        assertTrue(result.verifiedAnswer().contains(CITED_DRAFT));
        assertTrue(result.verifiedAnswer().contains(
                "Alpha uses the insulated assembly. [W2](https://example.org/assembly)"));
        assertFalse(result.verifiedAnswer().contains("assembly. [W1]"));
        assertEquals(1, TraceStore.get("claimVerifier.reboundSpanCount"));
    }

    @Test
    void ordinarySubsetRejectsUnverifiedReplacementsAndKeepsIndependentSupportedClaim() {
        String draft = CITED_DRAFT + "\nAlpha uses the insulated assembly. [W1](https://example.org/alpha)";
        for (String rejected : List.of("null", "\"W9\"", "\"W1\"", "\"https://example.org/assembly\"")) {
            ChatModel judge = new ChatModel() {
                @Override public ChatResponse chat(List<ChatMessage> messages) {
                    return reply("{\"verdicts\":[true,false],\"replacements\":[null," + rejected + "]}");
                }
            };
            var result = new ClaimVerifierService(judge, null)
                    .verifyOrdinaryAttributedSubset(QUESTION, draft, "answer-model", rebindingPassages());
            assertEquals(CITED_DRAFT, result.verifiedAnswer());
            assertTrue(result.retainedSupportedSubset());
            assertFalse(result.acceptedForMemory());
        }
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void ordinaryPartialListKeepsExactCitationsAtTheirOriginalRanks(boolean overflow) {
        String third = "Alpha uses the insulated assembly. [W2](https://example.org/assembly)";
        String rejected = "Alpha includes a power generator. [W1](https://example.org/alpha)";
        String draft = (overflow ? "General introduction.\n".repeat(17) : "")
                + "1. " + CITED_DRAFT + "\n2. " + rejected + "\n3. " + third;
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                return reply(overflow ? "{\"verdicts\":[true,false,true]}"
                        : "{\"verdicts\":[false,true,false,false,false,true],"
                                + "\"replacements\":[null,null,null,null,null,null]}");
            }
        };

        var result = new ClaimVerifierService(judge, null)
                .verifyOrdinaryAttributedSubset(QUESTION, draft, "answer-model", rebindingPassages());

        assertEquals(1, calls.get());
        assertTrue(result.retainedSupportedSubset());
        assertFalse(result.acceptedForMemory());
        assertEquals("**1.** " + CITED_DRAFT + "\n\n**3.** " + third, result.verifiedAnswer());
    }

    @Test
    void ordinaryPartialListKeepsVerifiedIntroductionAndOriginalRanks() {
        String intro = "Alpha is included in the product lineup. [W1](https://example.org/alpha)";
        String third = "Alpha uses the insulated assembly. [W2](https://example.org/assembly)";
        String rejected = "Alpha includes a power generator. [W1](https://example.org/alpha)";
        String draft = intro + "\n\n1. " + CITED_DRAFT + "\n2. " + rejected + "\n3. " + third;
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                return reply("{\"verdicts\":[true,false,true,false,false,false,true]}");
            }
        };

        var result = new ClaimVerifierService(judge, null)
                .verifyOrdinaryAttributedSubset(QUESTION, draft, "answer-model", rebindingPassages());

        assertTrue(result.retainedSupportedSubset());
        assertFalse(result.acceptedForMemory());
        assertEquals(intro + "\n\n**1.** " + CITED_DRAFT + "\n\n**3.** " + third, result.verifiedAnswer());
    }

    @Test
    void ordinaryPartialListLeavesAmbiguousRepeatedClaimUnranked() {
        String rejected = "Alpha includes a power generator. [W1](https://example.org/alpha)";
        String draft = "1. " + CITED_DRAFT + "\n2. " + rejected + "\n\n" + CITED_DRAFT;
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                return reply("{\"verdicts\":[false,true,false,false,true]}");
            }
        };

        var result = new ClaimVerifierService(judge, null)
                .verifyOrdinaryAttributedSubset(QUESTION, draft, "answer-model", rebindingPassages());

        assertTrue(result.retainedSupportedSubset());
        assertFalse(result.acceptedForMemory());
        assertEquals(CITED_DRAFT + " " + CITED_DRAFT, result.verifiedAnswer());
    }

    @Test
    void ordinarySubsetNeverUsesRebindingToExcuseAForgedOriginalLocator() {
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                return reply("{\"verdicts\":[false],\"replacements\":[\"W2\"]}");
            }
        };
        var result = new ClaimVerifierService(judge, null).verifyOrdinaryAttributedSubset(QUESTION,
                "Alpha uses the insulated assembly. [W1](https://example.org/assembly)",
                "answer-model", rebindingPassages());
        assertEquals(0, calls.get());
        assertFalse(result.outcomeKnown());
        assertTrue(result.releaseBlocked());
    }

    private static Map<String, ClaimVerifierService.WebPassage> rebindingPassages() {
        return Map.of(
                "W1", new ClaimVerifierService.WebPassage("https://example.org/alpha",
                        "Alpha pairs well with beta under load."),
                "W2", new ClaimVerifierService.WebPassage("https://example.org/assembly",
                        "Alpha uses the insulated assembly."));
    }

    @Test
    void completeDraftNullPassagesFailSoftWithoutThrowing() {
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                calls.incrementAndGet();
                return reply("{}");
            }
        };
        var result = assertDoesNotThrow(() -> new ClaimVerifierService(judge, null)
                .verifyCompleteDraft(QUESTION, CITED_DRAFT, "answer-model", null));

        assertEquals(0, calls.get());
        assertEquals(CITED_DRAFT, result.verifiedAnswer());
        assertFalse(result.outcomeKnown());
    }

    @Test
    void knownFalseVerdictsStillReplaceDraft() {
        AtomicInteger calls = new AtomicInteger();
        ChatModel judge = new ChatModel() {
            @Override public ChatResponse chat(List<ChatMessage> messages) {
                return reply(calls.getAndIncrement() == 0
                        ? "{\"claims\":[\"S0\",\"S1\"]}"
                        : "{\"verdicts\":[false,false]}");
            }
        };
        var result = new ClaimVerifierService(judge, null)
                .verifyClaims(CONTEXT, TURN2_DRAFT, "answer-model");

        assertEquals(2, calls.get());
        assertEquals("정보를 찾을 수 없습니다.", result.verifiedAnswer());
        assertTrue(result.outcomeKnown());
    }

    @Test
    void blankDraftStillReturnsNoInfo() {
        var result = new ClaimVerifierService(new ChatModel() {}, null)
                .verifyClaims(CONTEXT, "   ", "answer-model");

        assertEquals("정보 없음", result.verifiedAnswer());
        assertFalse(result.outcomeKnown());
    }

    private static ChatResponse reply(String text) {
        return ChatResponse.builder().aiMessage(AiMessage.from(text)).build();
    }
}
