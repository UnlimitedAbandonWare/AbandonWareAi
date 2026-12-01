package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.function.BooleanSupplier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.fail;

class ChatVectorRetrievalStepTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void lightModeUsesTheEvidenceAvailableAfterNeedleExpansion() {
        List<Content> postNeedle = List.of(Content.from("Needle matched document"));
        var result = ChatVectorRetrievalStep.run(
                request(postNeedle, false, false, () -> true),
                () -> fail("light mode with web evidence created a vector retriever"));

        assertSame(postNeedle, result.topDocs());
        assertEquals(List.of(), result.documents());
        assertEquals("web_evidence_ready", TraceStore.get("search.mode.lightVector.skipReason"));
        assertEquals(1, TraceStore.get("search.mode.lightVector.webEvidenceCount"));
        var rows = (List<?>) TraceStore.get("vector.retrieval.executions.v1");
        var row = (Map<?, ?>) rows.get(0);
        assertEquals("NOT_RUN", row.get("outcome"));
        assertEquals("web_evidence_ready", row.get("skipReason"));
        assertEquals(0, row.get("storeAttempts"));
        assertEquals(TraceStore.get("vector.retrieval.ownerId"), row.get("ownerId"));
    }

    @Test
    void ragOnlyReuseWinsBeforeTheBudgetCheck() {
        List<Content> scopedDocs = List.of(Content.from("Scoped match"));
        var result = ChatVectorRetrievalStep.run(
                request(scopedDocs, true, false, () -> fail("reused documents checked optional budget")),
                () -> fail("reused documents created a vector retriever"));

        assertSame(scopedDocs, result.documents());
        assertEquals(List.of(), result.topDocs());
        assertEquals(true, TraceStore.get("retrieval.ragOnly.hybrid.reused"));
        assertNull(TraceStore.get("vector.retrieval.executions.v1"));
    }

    @Test
    void lightModeWithNoWebEvidenceCanStillLookUpVectors() {
        List<Content> retrieved = List.of(Content.from("Vector match"));
        var result = ChatVectorRetrievalStep.run(request(List.of(), false, false, () -> true), () -> query -> {
            assertEquals("release notes", query.text());
            assertEquals("__TRANSIENT__", query.metadata().chatMemoryId());
            assertEquals(0.70d, com.example.lms.service.rag.QueryUtils.metadata(query).get("vecMinScore"));
            return retrieved;
        });

        assertSame(retrieved, result.documents());
        assertNull(TraceStore.get("search.mode.lightVector.skipped"));
    }

    private static ChatVectorRetrievalStep.Request request(List<Content> webEvidence,
                                                          boolean ragOnlyCompleted,
                                                          boolean budgetLow,
                                                          BooleanSupplier optionalWorkAllowed) {
        var signals = new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "fixture", false, 0.0, List.of());
        return new ChatVectorRetrievalStep.Request("release notes", true, true, ragOnlyCompleted,
                webEvidence, budgetLow, optionalWorkAllowed, true, () -> null, "software",
                () -> "software", signals,
                com.example.lms.orchestration.OrchestrationHints.builder().vecMinScore(0.70d).build());
    }
}
