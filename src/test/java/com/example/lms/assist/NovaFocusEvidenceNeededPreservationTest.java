package com.example.lms.assist;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class NovaFocusEvidenceNeededPreservationTest {
    @Test void leadingLiteralExplanationPreserved() {
        String prose="evidence_needed is a diagnostic marker; preserve this explanation.";
        assertEquals(prose,NovaFocusAnswerService.userAnswerText(prose,true));
    }
    @Test void completeSafetyInstructionPreserved() {
        String safety="evidence_needed: current battery recall not verified.\nIf a battery is swollen, stop charging and keep it away from heat.";
        assertTrue(NovaFocusAnswerService.userAnswerText(safety,true).contains("stop charging"));
    }
    @Test void substantiveAnswerPreserved() {
        String mixed="evidence_needed: current price is unverified.\nA triangle has three sides.";
        assertTrue(NovaFocusAnswerService.userAnswerText(mixed,true).contains("A triangle has three sides."));
    }
    @Test void streamedSafetyInstructionPreserved() {
        String safety="evidence_needed: current battery recall not verified.\nIf a battery is swollen, stop charging and keep it away from heat.";
        assertTrue(NovaFocusAnswerService.userAnswerText(safety,false).contains("stop charging"));
    }
    @Test void followingSafetySentenceOnSameLinePreserved() {
        String safety="evidence_needed: current battery recall not verified. If a battery is swollen, stop charging and keep it away from heat.";
        assertEquals(safety,NovaFocusAnswerService.userAnswerText(safety,true));
        assertEquals(safety,NovaFocusAnswerService.userAnswerText(safety,false));
    }
}
