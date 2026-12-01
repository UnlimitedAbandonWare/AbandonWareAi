package com.example.lms.service.rag;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import dev.langchain4j.rag.content.Content;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

/**
 * Boundary contract for {@link HybridRetrieverMetadata#addCapped}: a destination
 * already at or above a positive cap must not gain further items.
 * RED on base: dst.add runs before the size guard, so a full dst grows by one
 * per call.
 */
class HybridRetrieverMetadataCapTest {

    private static Content c(String s) {
        return Content.from(s);
    }

    private static LinkedHashSet<Content> dstOf(String... texts) {
        LinkedHashSet<Content> s = new LinkedHashSet<>();
        for (String t : texts) {
            s.add(c(t));
        }
        return s;
    }

    private static Set<String> texts(Set<Content> s) {
        Set<String> out = new LinkedHashSet<>();
        for (Content c : s) {
            out.add(c.textSegment() == null ? null : c.textSegment().text());
        }
        return out;
    }

    // ---- defect cases (RED on base) ----

    @Test
    void fullDstDoesNotOverfill() {
        LinkedHashSet<Content> dst = dstOf("a", "b", "c");
        HybridRetrieverMetadata.addCapped(dst, List.of(c("d"), c("e")), 3);
        assertEquals(3, dst.size());
        assertFalse(texts(dst).contains("d"));
    }

    @Test
    void overCapDstDoesNotGrow() {
        LinkedHashSet<Content> dst = dstOf("a", "b", "c", "d");
        HybridRetrieverMetadata.addCapped(dst, List.of(c("e"), c("f")), 3);
        assertEquals(4, dst.size());
    }

    // ---- controls (must pass on base AND patched) ----

    @Test
    void underCapFillsToCap() {
        LinkedHashSet<Content> dst = dstOf("a");
        HybridRetrieverMetadata.addCapped(dst, List.of(c("b"), c("c"), c("d")), 3);
        assertEquals(3, dst.size());
        assertFalse(texts(dst).contains("d"));
    }

    @Test
    void exactlyFullStopsAtCap() {
        LinkedHashSet<Content> dst = new LinkedHashSet<>();
        HybridRetrieverMetadata.addCapped(dst, List.of(c("a"), c("b"), c("c")), 2);
        assertEquals(2, dst.size());
    }

    @Test
    void overfullInputPreservedNotTrimmed() {
        LinkedHashSet<Content> dst = dstOf("a", "b", "c", "d");
        List<Content> original = new ArrayList<>(dst);
        HybridRetrieverMetadata.addCapped(dst, List.of(c("e")), 3);
        assertTrue(dst.size() >= original.size());
        assertTrue(texts(dst).containsAll(texts(new LinkedHashSet<>(original))));
    }

    @Test
    void duplicatesDoNotConsumeCap() {
        LinkedHashSet<Content> dst = dstOf("a");
        HybridRetrieverMetadata.addCapped(dst, List.of(c("a"), c("b"), c("c")), 2);
        assertEquals(2, dst.size());
        assertTrue(texts(dst).contains("b"));
        assertFalse(texts(dst).contains("c"));
    }

    @Test
    void nullItemsSkipped() {
        LinkedHashSet<Content> dst = dstOf("a");
        HybridRetrieverMetadata.addCapped(dst, Arrays.asList(null, c("b"), null, c("c")), 5);
        assertEquals(3, dst.size());
    }

    @Test
    void nullAndEmptySourceNoOp() {
        LinkedHashSet<Content> dst = dstOf("a");
        HybridRetrieverMetadata.addCapped(dst, null, 5);
        HybridRetrieverMetadata.addCapped(dst, List.of(), 5);
        assertEquals(1, dst.size());
        HybridRetrieverMetadata.addCapped(null, List.of(c("x")), 5);
    }

    @Test
    void nonPositiveCapUnbounded() {
        LinkedHashSet<Content> dst = new LinkedHashSet<>();
        HybridRetrieverMetadata.addCapped(dst, List.of(c("a"), c("b"), c("c")), 0);
        assertEquals(3, dst.size());
        LinkedHashSet<Content> dst2 = new LinkedHashSet<>();
        HybridRetrieverMetadata.addCapped(dst2, List.of(c("a"), c("b"), c("c")), -5);
        assertEquals(3, dst2.size());
    }

    @Test
    void maxValueCapUnbounded() {
        LinkedHashSet<Content> dst = new LinkedHashSet<>();
        HybridRetrieverMetadata.addCapped(dst, List.of(c("a"), c("b"), c("c")), Integer.MAX_VALUE);
        assertEquals(3, dst.size());
    }

    @Test
    void deterministicInsertionOrderWithLinkedHashSet() {
        LinkedHashSet<Content> dst = new LinkedHashSet<>();
        HybridRetrieverMetadata.addCapped(dst, List.of(c("x"), c("y"), c("z"), c("w")), 3);
        List<String> order = new ArrayList<>();
        for (Content c : dst) {
            order.add(c.textSegment().text());
        }
        assertEquals(List.of("x", "y", "z"), order);
    }
}
