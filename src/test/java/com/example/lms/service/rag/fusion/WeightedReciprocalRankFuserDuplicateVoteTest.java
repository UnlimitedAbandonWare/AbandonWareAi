package com.example.lms.service.rag.fusion;

import com.example.lms.search.TraceStore;
import com.nova.protocol.fusion.NovaNextFusionService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class WeightedReciprocalRankFuserDuplicateVoteTest {
    private final WeightedReciprocalRankFuser fuser = new WeightedReciprocalRankFuser(60, null, "");

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void repeatedCanonicalUrlCannotOutvoteHigherRankedDocumentInSameSource() {
        Content higher = content("higher", "https://docs.example/b");
        Content first = content("first excerpt", "https://docs.example/a");
        Content duplicate = content("another excerpt", "https://docs.example/a?utm_source=test#part");

        assertEquals(List.of(higher, first), fuser.fuse(
                List.of(List.of(higher, first, duplicate)), List.of(1.0), 2));
        assertEquals(List.of(higher), fuser.fuse(
                List.of(List.of(higher, first, duplicate)), List.of(1.0), 1));
    }

    @Test
    void duplicateConsumesOriginalRankSlotWithoutCompactingLaterResults() {
        Content first = content("first", "https://docs.example/a");
        Content duplicate = content("duplicate", "https://docs.example/a");
        Content later = content("later", "https://docs.example/b");
        Content other = content("other source", "https://docs.example/c");

        // 0.98/61 is between 1/62 and 1/63: rank compaction would reverse B/C.
        assertEquals(List.of(first, other, later), fuser.fuse(
                List.of(List.of(first, duplicate, later), List.of(other)), List.of(1.0, 0.98), 3));
    }

    @Test
    void independentSourcesStillAccumulateAndRetainFirstRepresentative() {
        Content higher = content("higher", "https://docs.example/b");
        Content first = content("first excerpt", "https://docs.example/a");
        Content otherSource = content("independent excerpt", "https://docs.example/a");

        List<Content> result = fuser.fuse(
                List.of(List.of(higher, first), List.of(otherSource)), List.of(1.0, 1.0), 2);

        assertEquals(List.of(first, higher), result);
        assertSame(first, result.get(0));
    }

    @Test
    void grandasSourceCountAndScoresReflectIndependentSourcesOnly() {
        NovaNextFusionService service = mock(NovaNextFusionService.class);
        AtomicReference<List<NovaNextFusionService.ScoredResult>> captured = new AtomicReference<>();
        when(service.fuse(anyList())).thenAnswer(invocation -> {
            List<NovaNextFusionService.ScoredResult> input = invocation.getArgument(0);
            captured.set(input);
            return input;
        });
        ReflectionTestUtils.setField(fuser, "novaNextFusionService", service);
        Content first = content("first excerpt", "https://docs.example/a");
        Content duplicate = content("same source excerpt", "https://docs.example/a");
        Content independent = content("independent excerpt", "https://docs.example/a");

        fuser.fuse(List.of(List.of(first, duplicate), List.of(independent)), List.of(1.0, 0.5), 2);

        var scored = captured.get().get(0);
        assertEquals(2, scored.getSourceCount());
        assertEquals(List.of(1.0 / 61, 0.5 / 61), scored.getSourceScores());
        assertEquals(1.5 / 61, scored.getBaseScore(), 1e-12);
        assertEquals(3, TraceStore.get("rrf.input.count"));
        assertEquals(1, TraceStore.get("rrf.output.count"));
    }

    private static Content content(String text, String url) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url))));
    }

    @Test
    void defaultFuserRepeatedNormalizedTextCannotOutvoteHigherRankedDocument() {
        Content higher = Content.from(TextSegment.from("higher"));
        Content first = Content.from(TextSegment.from("same excerpt"));
        Content duplicate = Content.from(TextSegment.from("same   excerpt"));
        var standard = new ReciprocalRankFuser(60);

        assertEquals(List.of(higher, first), standard.fuse(
                List.of(List.of(higher, first, duplicate)), 2));
        assertEquals(List.of(higher), standard.fuse(
                List.of(List.of(higher, first, duplicate)), 1));
    }

    @Test
    void defaultFuserKeepsOriginalRankSlotsAndIndependentSourceVotes() {
        Content first = Content.from(TextSegment.from("first"));
        Content duplicate = Content.from(TextSegment.from("first"));
        Content later = Content.from(TextSegment.from("later"));
        Content other = Content.from(TextSegment.from("other"));
        var standard = new ReciprocalRankFuser(60);

        assertEquals(List.of(first, other, later), standard.fuse(
                List.of(List.of(first, duplicate, later), List.of(other)), 3));
        assertSame(first, standard.fuse(
                List.of(List.of(other, first), List.of(duplicate)), 2).get(0));
    }
}
