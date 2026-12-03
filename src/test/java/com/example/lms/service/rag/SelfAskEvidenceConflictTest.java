package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.energy.ContradictionScorer;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

class SelfAskEvidenceConflictTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void comparableCitationsWithAConflictingValueKeepTheExistingSearchGapOpen() {
        String query = "What is the official QuartzRelay threshold?";
        var manual = passage("manual", "QuartzRelay threshold is 14 units.");
        var updated = passage("notice", "QuartzRelay threshold is 27 units.");
        var confirmed = passage("confirmation", "QuartzRelay threshold is 14 units.");
        var scorer = new ContradictionScorer();

        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(manual, updated)));
        assertTrue(SelfAskSearchBudget.needsExpansion(query, List.of(manual, confirmed, updated), scorer::scoreLocalOnly));
        assertEquals(Boolean.TRUE, TraceStore.get("selfAsk.conflict.possible"));
        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(manual, confirmed), scorer::scoreLocalOnly));
        assertEquals(Boolean.FALSE, TraceStore.get("selfAsk.conflict.possible"));
    }

    @Test
    void unrelatedAndSameCitationPassagesDoNotTriggerAdditionalComparisons() {
        String query = "What is the official QuartzRelay threshold?";
        var manual = passage("manual", "QuartzRelay threshold is 14 units.");
        var duplicateOrigin = passage("manual", "QuartzRelay threshold is 27 units.");
        var unrelated = passage("news", "CopperBeacon restart occurred last Monday.");
        assertFalse(SelfAskSearchBudget.needsExpansion(query, List.of(manual, duplicateOrigin, unrelated),
                (left, right) -> fail("No independent comparable evidence was available")));
        assertEquals(0, TraceStore.get("selfAsk.conflict.comparedPairs"));
        assertFalse(SelfAskSearchBudget.needsExpansion("Hello", List.of(), (left, right) -> fail()));
    }

    private static Content passage(String path, String text) {
        return Content.from(TextSegment.from(text,
                Metadata.from(Map.of("url", "https://synthetic-evidence.go.kr/" + path))));
    }
}
