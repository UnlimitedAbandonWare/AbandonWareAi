package com.example.lms.dto;

import org.junit.jupiter.api.Test;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

class AnswerExecutionTracePromotionTest {
    private static final String PROMOTION = "rag.evidence.promotion.";

    @Test
    void evidencePromotionDiagnosticsAreTypedAndRemainBoundToTheAnswer() {
        var receipt = AnswerExecutionTrace.capture(Map.of(
                PROMOTION + "citableLocatorCount", 5,
                PROMOTION + "promotedCount", 0,
                PROMOTION + "evidenceGatePassed", true,
                PROMOTION + "citationGateMinPassed", false,
                PROMOTION + "disabledReason", "citation_gate_blocked",
                PROMOTION + "rawPassage", "private-sentinel"), null, true, 20);

        assertEquals(5L, receipt.facts().get(PROMOTION + "citableLocatorCount"));
        assertEquals(0L, receipt.facts().get(PROMOTION + "promotedCount"));
        assertEquals(true, receipt.facts().get(PROMOTION + "evidenceGatePassed"));
        assertEquals(false, receipt.facts().get(PROMOTION + "citationGateMinPassed"));
        assertEquals("citation_gate_blocked", receipt.facts().get(PROMOTION + "disabledReason"));
        assertFalse(receipt.facts().containsKey(PROMOTION + "rawPassage"));
        assertEquals(receipt, AnswerExecutionTrace.decode(receipt.encode()));

        var malformed = AnswerExecutionTrace.capture(Map.of(
                PROMOTION + "citableLocatorCount", "5",
                PROMOTION + "promotedCount", -1,
                PROMOTION + "evidenceGatePassed", 1,
                PROMOTION + "citationGateMinPassed", "false",
                PROMOTION + "disabledReason", "private-sentinel"), null, true, 20);

        assertFalse(malformed.facts().keySet().stream().anyMatch(key -> key.startsWith(PROMOTION)));
    }

    @Test
    void searchGateAndPromptTargetRoundTripWithoutConfusingTargetWithUsage() {
        var receipt = AnswerExecutionTrace.capture(Map.of(
                "prompt.outputDepth", "deep", "prompt.targetOutputTokens", 1500,
                "selfask.safetyGate.detail", "budget_expired",
                "outputTokens", 1800, "rawQuery", "private-sentinel"), null, true, 20);

        assertEquals("deep", receipt.facts().get("prompt.outputDepth"));
        assertEquals(1500L, receipt.facts().get("prompt.targetOutputTokens"));
        assertEquals(1800L, receipt.facts().get("outputTokens"));
        assertEquals("budget_expired", receipt.facts().get("selfask.safetyGate.detail"));
        assertFalse(receipt.facts().containsKey("rawQuery"));
        assertEquals(receipt, AnswerExecutionTrace.decode(receipt.encode()));

        Map<String, Object> malformed = Map.of("prompt.outputDepth", "private-sentinel", "prompt.targetOutputTokens", "1500",
                "selfask.safetyGate.detail", "private-sentinel");
        var filtered = AnswerExecutionTrace.capture(malformed, null, true, 20);
        assertFalse(filtered.facts().keySet().stream().anyMatch(malformed::containsKey));
    }
}
