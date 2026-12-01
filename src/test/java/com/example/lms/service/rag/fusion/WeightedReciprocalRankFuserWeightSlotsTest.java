package com.example.lms.service.rag.fusion;

import com.example.lms.search.TraceStore;
import com.example.lms.service.config.HyperparameterService;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class WeightedReciprocalRankFuserWeightSlotsTest {
    private final Content web = Content.from(TextSegment.from("web evidence"));
    private final Content vector = Content.from(TextSegment.from("vector evidence"));
    private final Content graph = Content.from(TextSegment.from("graph evidence"));
    private final List<List<Content>> sources = List.of(List.of(web), List.of(vector), List.of(graph));

    @AfterEach
    void clearTrace() { TraceStore.clear(); }

    @Test
    void blankMiddleKeyKeepsGraphWeightOnGraphAndSelectsCorrectTopResult() {
        var fuser = fuser("web,,kg");

        assertEquals(List.of(graph, vector, web), fuser.fuse(sources, 3));
        assertEquals(List.of(graph), fuser.fuse(sources, 1));
    }

    @Test
    void emptyWebSourceRetainsItsConfiguredWeightSlot() {
        assertEquals(List.of(graph, vector), fuser("web,,kg").fuse(
                List.of(List.of(), List.of(vector), List.of(graph)), 3));
        assertEquals(List.of(graph, vector), fuser("web,,kg").fuse(
                Arrays.asList(null, List.of(vector), List.of(graph)), 3));
    }

    @Test
    void whitespacePlaceholderKeepsLaterKeysOnTheirDeclaredSources() {
        assertEquals(List.of(graph, vector, web), fuser("web,   ,kg").fuse(sources, 3));
    }

    @Test
    void leadingBlankKeyDoesNotShiftSecondSourceWeightOntoFirst() {
        assertEquals(List.of(graph, web), fuser(",kg").fuse(List.of(List.of(web), List.of(graph)), 2));
    }

    @Test
    void multipleBlankKeysPreserveFourthSourceWeight() {
        Content fourth = Content.from(TextSegment.from("fourth evidence"));

        assertEquals(List.of(fourth, vector, web, graph), fuser("web,,,kg").fuse(
                List.of(List.of(web), List.of(vector), List.of(graph), List.of(fourth)), 4));
    }

    @Test
    void completeAbsentTrailingBlankAndShortKeysKeepExistingFallbacks() {
        assertEquals(List.of(graph, vector, web), fuser("web,bm25,kg").fuse(sources, 3));
        assertEquals(List.of(web, vector, graph), fuser("").fuse(sources, 3));
        assertEquals(List.of(web, vector, graph), fuser("   ").fuse(sources, 3));
        assertEquals(List.of(vector, web, graph), fuser("web,,").fuse(sources, 3));
        assertEquals(List.of(web, vector, graph), fuser(",,").fuse(sources, 3));
        assertEquals(List.of(vector, web, graph), fuser("web").fuse(sources, 3));
    }

    @Test
    void explicitNumericWeightsRetainPrecedenceOverConfiguredKeys() {
        assertEquals(List.of(graph, web, vector), fuser("web,,kg").fuse(
                sources, List.of(1.0, 0.1, 3.0), 3));
        assertEquals(List.of(web, vector, graph), fuser("").fuse(sources, List.of(2.0), 3));
        assertEquals(List.of(graph, web, vector), fuser("web,bm25,kg").fuse(
                sources, Arrays.asList(1.0, null, 3.0), 3));
        assertEquals(List.of(web, vector, graph), fuser("").fuse(sources, null, 3));
    }

    @Test
    void emptyInputsAndDocumentedNonpositiveLimitDefaultRemainUnchanged() {
        var fuser = fuser("web,,kg");

        assertEquals(List.of(), fuser.fuse(List.of(), 3));
        assertEquals(List.of(), fuser.fuse(null, 3));
        assertEquals(List.of(), fuser.fuse(List.of(List.of(), List.of(), List.of()), 3));
        assertEquals(List.of(web), fuser("").fuse(sources, 0));
        assertEquals(List.of(web), fuser("").fuse(sources, -1));
    }

    @Test
    void equalWeightsKeepFirstSeenCandidateAtTopKBoundary() {
        assertEquals(List.of(web), new WeightedReciprocalRankFuser(60, null, "").fuse(sources, 1));
    }

    private static WeightedReciprocalRankFuser fuser(String keys) {
        var hp = mock(HyperparameterService.class);
        when(hp.getDouble(anyString())).thenReturn(Double.NaN);
        when(hp.getDouble("ce")).thenReturn(1.0);
        when(hp.getDouble("bm25")).thenReturn(0.75);
        when(hp.getDouble("sem")).thenReturn(0.25);
        when(hp.getDouble("web")).thenReturn(0.5);
        when(hp.getDouble("kg")).thenReturn(2.0);
        return new WeightedReciprocalRankFuser(60, hp, keys);
    }
}
