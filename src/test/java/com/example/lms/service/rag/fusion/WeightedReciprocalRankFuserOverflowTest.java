package com.example.lms.service.rag.fusion;

import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;
import java.util.List;
import static org.junit.jupiter.api.Assertions.assertEquals;

class WeightedReciprocalRankFuserOverflowTest {
    @Test void maximumConfiguredKPreservesCrossSourceSupport() {
        assertSharedWins(Integer.MAX_VALUE);
    }

    @Test void nearMaximumConfiguredKPreservesCrossSourceSupport() {
        assertSharedWins(Integer.MAX_VALUE - 1);
    }

    @Test void ordinaryConfiguredKPreservesCrossSourceSupport() {
        assertSharedWins(60);
    }

    @Test void minimumConfiguredKPreservesCrossSourceSupport() {
        assertSharedWins(1);
    }

    private static void assertSharedWins(int k) {
        Content first = Content.from(TextSegment.from("first evidence"));
        Content shared = Content.from(TextSegment.from("shared evidence"));
        var fuser = new WeightedReciprocalRankFuser(k, null, "");
        var output = fuser.fuse(List.of(List.of(first, shared), List.of(shared)),
                List.of(1.0, 1.0), 1);
        assertEquals(List.of(shared), output,
                "positive RRF contributions from two sources must beat one rank-one contribution");
    }
}
