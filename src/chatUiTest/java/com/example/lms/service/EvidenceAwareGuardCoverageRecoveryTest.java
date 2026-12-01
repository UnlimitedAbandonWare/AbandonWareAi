package com.example.lms.service;

import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.EvidenceAwareGuard;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

class EvidenceAwareGuardCoverageRecoveryTest {
    @Test
    void keepsTheWeakDraftOutOfTheEvidenceListBeforeTheFinalGuard() {
        EvidenceAwareGuard guard = new EvidenceAwareGuard();
        ReflectionTestUtils.setField(guard, "degradeWeakDraftInsteadOfEscalate", true);
        ReflectionTestUtils.setField(guard, "degradeWeakDraftMinEvidenceQuality", 0.75);
        String draft = "The mechanism is quite involved.";
        String unrelated = "Celestial maps record coordinates and viewing conditions. ".repeat(2);
        var docs = List.of(
                new EvidenceAwareGuard.EvidenceDoc("https://example.org/a", "Astronomy catalog", unrelated),
                new EvidenceAwareGuard.EvidenceDoc("https://example.org/b", "Star guide", unrelated),
                new EvidenceAwareGuard.EvidenceDoc("https://example.org/c", "Sky atlas", unrelated));
        TraceStore.clear();
        try {
            var deferred = guard.ensureCoverage(draft, docs, null, null, 2, true);
            assertTrue(deferred.weakDraftDeferred());
            assertFalse(deferred.escalated());
            assertEquals(draft, deferred.regeneratedText());
            assertEquals("weak_draft_high_evidence", TraceStore.get("guard.coverage.recoveryReason"));
            assertNull(TraceStore.get("guard.degradedToEvidence"));

            var legacy = guard.ensureCoverage(draft, docs, null, null, 2);
            assertFalse(legacy.weakDraftDeferred());
            assertEquals("DEGRADE_EVIDENCE_LIST", TraceStore.get("guard.final.action"));
        } finally {
            TraceStore.clear();
        }
    }
}
