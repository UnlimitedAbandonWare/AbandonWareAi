package com.example.lms.service.rag.fusion;

import static org.junit.jupiter.api.Assertions.*;

import com.example.lms.dto.ChatStreamEvent;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class RrfScoreBreakdownTest {
    private final Content a = Content.from(TextSegment.from("synthetic first"));
    private final Content b = Content.from(TextSegment.from("synthetic second"));
    private final List<List<Content>> lists = List.of(List.of(a, a, b), List.of(b, a));

    @Test
    void rrfCapturesTheTermsUsedByTheRanker() {
        var fuser = new ReciprocalRankFuser(60);
        var receipt = new AtomicReference<RrfScoreBreakdown>();
        assertEquals(fuser.fuseWithSourceProvenance(lists, 2),
                fuser.fuseWithSourceProvenance(lists, 2, receipt::set));
        var second = receipt.get().rows().get(1);
        assertEquals(List.of(new RrfScoreBreakdown.Term(1, 3, 1.0 / 63),
                new RrfScoreBreakdown.Term(2, 1, 1.0 / 61)), second.terms());
        assertEquals(1.0 / 63 + 1.0 / 61, second.baseScore(), 1e-15);
        assertEquals(second.baseScore(), second.finalScore());
    }

    @Test
    void weightedRrfPublishesNumericTermsWithoutDocumentIdentity() throws Exception {
        var fuser = new WeightedReciprocalRankFuser(60, null, "");
        var receipt = new AtomicReference<RrfScoreBreakdown>();
        var weights = List.of(2.0, 1.0);
        assertEquals(fuser.fuse(lists, weights, 2), fuser.fuse(lists, weights, 2, receipt::set));
        var row = receipt.get().rows().get(0);
        assertEquals(List.of(new RrfScoreBreakdown.Term(1, 1, 2.0 / 61),
                new RrfScoreBreakdown.Term(2, 2, 1.0 / 62)), row.terms());
        assertEquals(2.0 / 61 + 1.0 / 62, row.baseScore(), 1e-15);
        var mapper = new ObjectMapper();
        var json = mapper.valueToTree(new ChatStreamEvent.RetrievalFusionSnapshot(
                "WEIGHTED_RRF", 2, 2, receipt.get().rows()));
        assertEquals(2, json.path("scoreBreakdown").size());
        assertFalse(json.toString().contains("synthetic"));
        assertFalse(mapper.valueToTree(new ChatStreamEvent.RetrievalFusionSnapshot(
                "SOFTMAX", 2, 2)).has("scoreBreakdown"));
    }
}
