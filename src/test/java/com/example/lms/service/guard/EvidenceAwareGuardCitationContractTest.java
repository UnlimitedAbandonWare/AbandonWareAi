package com.example.lms.service.guard;

import com.example.lms.search.TraceStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

class EvidenceAwareGuardCitationContractTest {
    private static final String ANSWER = "The official schedule lists the first observation for Tuesday morning.";
    private static final EvidenceAwareGuard.EvidenceDoc SOURCE =
            new EvidenceAwareGuard.EvidenceDoc("https://example.org/schedule", "Official schedule", ANSWER);

    @AfterEach
    void clearContext() {
        GuardContextHolder.clear();
        TraceStore.clear();
    }

    @Test
    void oneSourceCanReleaseProseButDoesNotMeetExplicitMinimumTwo() {
        var decision = evaluate(2, false);
        assertEquals(EvidenceAwareGuard.GuardAction.ALLOW_NO_MEMORY, decision.action());
        assertEquals(2, TraceStore.get("guard.minCitations.required"));
        assertEquals(1, TraceStore.get("guard.minCitations.actual"));
        assertEquals(false, TraceStore.get("guard.citationApproval"));
        assertEquals(true, TraceStore.get("guard.partialProseRelease"));
        assertEquals("ALLOW_PARTIAL_CITATIONS", TraceStore.get("guard.final.action"));
    }

    @Test
    void highRiskShortfallRetainsDetourAndCannotReleasePartialProse() {
        var decision = evaluate(2, true);
        assertEquals(EvidenceAwareGuard.GuardAction.ALLOW_NO_MEMORY, decision.action());
        assertEquals(true, decision.degradedToEvidence());
        assertEquals(EvidenceAwareGuard.DraftQuality.WEAK, decision.draftQuality());
        assertNotEquals(ANSWER, decision.finalDraft());
        assertEquals("DEGRADE_EVIDENCE_LIST", TraceStore.get("guard.final.action"));
        assertEquals("insufficient_citations", TraceStore.get("guard.detour"));
        assertEquals(false, TraceStore.get("guard.citationApproval"));
        assertEquals(false, TraceStore.get("guard.partialProseRelease"));
    }

    @Test
    void sufficientSourceDoesNotEmitShortfallReceipts() {
        evaluate(1, false);
        assertNull(TraceStore.get("guard.citationApproval"));
        assertNull(TraceStore.get("guard.partialProseRelease"));
    }

    private static EvidenceAwareGuard.GuardDecision evaluate(int minimum, boolean highRisk) {
        GuardContext ctx = new GuardContext();
        ctx.setMinCitations(minimum);
        ctx.setHighRiskQuery(highRisk);
        GuardContextHolder.set(ctx);
        return new EvidenceAwareGuard().guardWithEvidence(ANSWER, List.of(SOURCE), 1);
    }
}
