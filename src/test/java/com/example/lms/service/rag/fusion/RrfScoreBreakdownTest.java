package com.example.lms.service.rag.fusion;

import static org.junit.jupiter.api.Assertions.*;

import com.example.lms.dto.ChatStreamEvent;
import com.example.lms.service.config.HyperparameterService;
import com.example.lms.service.rag.HybridRetriever;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.test.util.ReflectionTestUtils;

class RrfScoreBreakdownTest {
    private final Content a = Content.from(TextSegment.from("synthetic first"));
    private final Content b = Content.from(TextSegment.from("synthetic second"));
    private final List<List<Content>> lists = List.of(List.of(a, a, b), List.of(b, a));

    @Test
    void zeroDisablesVotesAndCannotSupplyTheRepresentative() {
        var fuser = new WeightedReciprocalRankFuser(60, null, "");
        var receipt = new AtomicReference<RrfScoreBreakdown>();
        var copy = Content.from("synthetic first");
        var result = fuser.fuse(List.of(List.of(a, b), List.of(copy, copy)), List.of(0d, 2d), 3, receipt::set);
        assertEquals(1, result.size());
        assertSame(copy, result.get(0));
        assertEquals(List.of(new RrfScoreBreakdown.Term(2, 1, 2d / 61)), receipt.get().rows().get(0).terms());
        assertTrue(fuser.fuse(lists, List.of(0d, 0d), 2).isEmpty());
        for (var invalid : List.of(-1d, Double.NaN, Double.POSITIVE_INFINITY)) {
            fuser.fuse(lists, List.of(invalid, 1d), 2, receipt::set);
            assertEquals(1d / 61 + 1d / 62, receipt.get().rows().get(0).baseScore(), 1e-15);
        }
    }

    @Test
    void configuredKeysOverrideNamedDefaultsWithoutMovingEmptySlots() {
        var hp = Mockito.mock(HyperparameterService.class);
        Mockito.when(hp.getDouble(Mockito.anyString())).thenReturn(Double.NaN);
        Mockito.when(hp.getDouble("disabledWeb")).thenReturn(0d);
        Mockito.when(hp.getDouble("vector")).thenReturn(2d);
        Mockito.when(hp.getDouble("boost")).thenReturn(3d);
        var fuser = new WeightedReciprocalRankFuser(60, hp, "disabledWeb,,boost");
        var weights = fuser.retrievalWeights();
        assertEquals(List.of(0d, 2d, 3d), weights);
        var receipt = new AtomicReference<RrfScoreBreakdown>();
        assertEquals(List.of(b), fuser.fuse(List.of(List.of(a), List.of(), List.of(b)),
                weights, 2, receipt::set));
        assertEquals(List.of(new RrfScoreBreakdown.Term(3, 1, 3d / 61)), receipt.get().rows().get(0).terms());
    }

    @Test
    void mixedQueryBranchesDoNotInheritRankerWeights() {
        var hp = Mockito.mock(HyperparameterService.class);
        Mockito.when(hp.getDouble(Mockito.anyString())).thenReturn(Double.NaN);
        Mockito.when(hp.getDouble("bm25")).thenReturn(25d);
        var hybrid = Mockito.mock(HybridRetriever.class, Mockito.CALLS_REAL_METHODS);
        ReflectionTestUtils.setField(hybrid, "weightedFuser", new WeightedReciprocalRankFuser(60, hp, ""));
        ReflectionTestUtils.setField(hybrid, "fusionMode", "weighted-rrf");
        Object mode = ReflectionTestUtils.invokeMethod(hybrid, "selectFusionMode");
        var receipt = new AtomicReference<RrfScoreBreakdown>();
        java.util.function.Consumer<RrfScoreBreakdown> capture = receipt::set;
        ReflectionTestUtils.invokeMethod(hybrid, "fuseByModeWithProvenance", mode, lists, 2, "", capture);
        assertEquals(1d / 61 + 1d / 62, receipt.get().rows().get(0).baseScore(), 1e-15);
        Mockito.verify(hp, Mockito.never()).getDouble("bm25");
    }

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
