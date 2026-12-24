package com.example.lms.api;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.search.TraceStore;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

// 프로젝트에 합칠 때 기존 동일 검사를 먼저 찾으세요. 실제 API와 외부 연결은 사용하지 않습니다.
class ChatLiteTraceContractTest {
    private static final String REASON = "chat.subsystem.legacyReason";
    private static final String POLICY = "timeBudget.policy.";
    private static final List<RagEvidenceMetadata> SOURCES = List.of(
        new RagEvidenceMetadata("W1", "WEB", "회사 소개", "https://example.org/about",
            null, null, null, 1, null, null),
        new RagEvidenceMetadata("W2", "WEB", "제품 소개", "https://example.org/",
            null, null, null, 2, null, null));

    @BeforeEach
    void init() { clear(); }

    @AfterEach
    void clear() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    private static Map<String,Object> roundTrip(Map<String,Object> extra) {
        var values = new LinkedHashMap<String,Object>();
        values.put("chat.subsystem.overallState", "PARTIAL_WITH_RESIDUAL_FAILURE");
        values.put("chat.subsystem.legacyWebState", "EXECUTION_FAILED");
        values.put("chat.subsystem.codexWebState", "VERIFIED_OK");
        values.put("web.codex.rescuedLegacyFailure", true);
        values.put("chat.evidence.deliveryState", "DELIVERED_TO_ANSWER");
        values.put("rag.attribution.contributingLanes", "CODEX_WEB");
        values.put("rag.lineage.retrievedCount", 2);
        values.put("rag.lineage.promptEvidenceCount", 2);
        values.put("prompt.webCount", 2);
        values.put("prompt.ragCount", 0);
        values.put("prompt.citableEvidenceRenderedCount", 2);
        values.put("rag.evidence.promotion.promotedCount", 2);
        values.put("rag.evidence.public", SOURCES);
        values.put("finalAnswer.verificationStatus", "partial");
        values.put("finalAnswer.releaseAllowed", true);
        values.put("finalAnswer.releaseStatus", "UNVERIFIED");
        values.put("finalAnswer.releaseReason", "verification_cited_supported_subset");
        values.putAll(extra);
        var trace = ChatApiController.captureTerminalPublicAnswerTrace(
            values, SOURCES, false, "fixture", true, 63_301L, null);
        var encoded = trace.encode();
        assertNotNull(encoded);
        var restored = AnswerExecutionTrace.decode(encoded);
        assertNotNull(restored);
        assertEquals(trace.facts(), restored.facts());
        return restored.facts();
    }

    @Test
    void partialBodyAndCorrectLineageDoNotProveFullVerification() {
        var facts = roundTrip(Map.of());
        assertEquals(2L, facts.get("finalAnswer.publicEvidenceCount"));
        assertEquals("VERIFIED_END_TO_END", facts.get("rag.lineage.status"));
        assertEquals("UNVERIFIED", facts.get("finalAnswer.releaseStatus"));
        assertEquals("partial", facts.get("finalAnswer.verificationStatus"));
        assertEquals("CODEX_WEB", facts.get("rag.attribution.contributingLanes"));
        assertEquals("EXECUTION_FAILED", facts.get("chat.subsystem.legacyWebState"));
        assertNotEquals("EVIDENCE_READY", facts.get(POLICY + "userNoticeCode"));
        assertNotEquals("sufficient_verified_evidence", facts.get(POLICY + "pivotReason"));
        assertNotEquals("direct_verified_answer", facts.get(POLICY + "pivotReason"));
    }

    @Test
    void missingBudgetDoesNotPublishDerivedValuesAsMeasurements() {
        assertNull(TimeBudgetContext.get());
        var facts = roundTrip(Map.of());
        assertEquals(63_301L, facts.get("serverElapsedMs"));
        for (String field : List.of("budgetMs", "remainingMs", "cumulativeWorkMs")) {
            assertFalse(facts.containsKey(POLICY + field), field);
        }
    }

    @Test
    void timeoutReasonSurvivesAndUnsafeValueDoesNot() {
        assertEquals("TIMEOUT_OR_BUDGET", roundTrip(Map.of(REASON, "TIMEOUT_OR_BUDGET")).get(REASON));
        assertFalse(roundTrip(Map.of(REASON, "UNTRUSTED_INPUT")).containsKey(REASON));
    }

    @Test
    void measuredDecisionSurvivesTheTerminalSnapshot() {
        var facts = roundTrip(Map.of(POLICY + "decision", "RETURN_PARTIAL",
            POLICY + "causeClass", "LOCAL_WAIT_EXPIRED",
            POLICY + "pivotReason", "local_wait_expired_remote_unconfirmed",
            POLICY + "remainingMs", 0L, POLICY + "budgetMs", 12_000L));
        assertEquals("RETURN_PARTIAL", facts.get(POLICY + "decision"));
        assertEquals("LOCAL_WAIT_EXPIRED", facts.get(POLICY + "causeClass"));
        assertEquals("local_wait_expired_remote_unconfirmed", facts.get(POLICY + "pivotReason"));
        assertEquals(0L, facts.get(POLICY + "remainingMs"));
        assertEquals(12_000L, facts.get(POLICY + "budgetMs"));
    }

    @Test
    void expansionAndResponseCountersAreIndependent() {
        var facts = roundTrip(Map.of("chat.llm.oauthTransports", 6,
            "chat.llm.oauthResponses", 5, "chat.llm.oauth.expansion", 1));
        assertEquals(6L, facts.get("chat.llm.oauthTransports"));
        assertEquals(5L, facts.get("chat.llm.oauthResponses"));
        assertEquals(1L, facts.get("chat.llm.oauth.expansion"));
    }
}
