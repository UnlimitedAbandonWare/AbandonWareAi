package com.example.lms.service.rag;

import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class HardNegativeShadowLoggerTest {

    @TempDir
    Path tmp;

    private static Content content(String text, String docId) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("docId", docId))));
    }

    @Test
    void disabledWritesNothingAndDoesNotTouchLists() {
        HardNegativeShadowLogger logger =
                new HardNegativeShadowLogger(false, tmp.resolve("mined_shadow.jsonl"), 10, 1);
        List<Content> before = List.of(content("alpha", "d1"), content("beta", "d2"));
        List<Content> after = List.of(content("beta", "d2"), content("alpha", "d1"));

        logger.logDemotions("raw question text", before, after);

        assertFalse(Files.exists(tmp.resolve("mined_shadow.jsonl")));
        assertEquals("alpha", before.get(0).textSegment().text());
        assertEquals("beta", after.get(0).textSegment().text());
    }

    @Test
    void enabledLogsDemotionsWithHashesOnly() throws Exception {
        Path out = tmp.resolve("nested").resolve("mined_shadow.jsonl");
        HardNegativeShadowLogger logger = new HardNegativeShadowLogger(true, out, 10, 1);
        List<Content> before = List.of(
                content("alpha", "d1"), content("beta", "d2"), content("gamma", "d3"));
        List<Content> after = List.of(
                content("gamma", "d3"), content("alpha", "d1"), content("beta", "d2"));

        logger.logDemotions("private raw question", before, after);

        assertTrue(Files.exists(out));
        String body = Files.readString(out);
        assertFalse(body.contains("private raw question"));
        assertFalse(body.contains("alpha"));
        assertTrue(body.contains("queryHash"));
        assertTrue(body.contains("docHash"));
        long lines = body.lines().filter(l -> !l.isBlank()).count();
        assertEquals(2, lines); // d1: 0->1, d2: 1->2 both demoted; d3 promoted 2->0 not logged
        // pure observation: original list order and identity unchanged
        assertEquals("alpha", before.get(0).textSegment().text());
        assertEquals("gamma", after.get(0).textSegment().text());
    }

    @Test
    void evictionFromTopKLoggedAsAfterRankMinusOne() throws Exception {
        Path out = tmp.resolve("mined_shadow.jsonl");
        HardNegativeShadowLogger logger = new HardNegativeShadowLogger(true, out, 2, 1);
        List<Content> before = List.of(content("alpha", "d1"), content("beta", "d2"));
        List<Content> after = List.of(content("beta", "d2")); // d1 evicted entirely

        logger.logDemotions("q", before, after);

        String body = Files.readString(out);
        assertTrue(body.contains("\"afterRank\":-1"));
    }

    @Test
    void noDemotionProducesNoFile() {
        Path out = tmp.resolve("mined_shadow.jsonl");
        HardNegativeShadowLogger logger = new HardNegativeShadowLogger(true, out, 10, 1);
        List<Content> same = List.of(content("alpha", "d1"), content("beta", "d2"));

        logger.logDemotions("q", same, same);

        assertFalse(Files.exists(out));
    }

    @Test
    void minDropSuppressesSmallReorders() throws Exception {
        Path out = tmp.resolve("mined_shadow.jsonl");
        HardNegativeShadowLogger logger = new HardNegativeShadowLogger(true, out, 10, 5);
        List<Content> before = List.of(content("a", "d1"), content("b", "d2"));
        List<Content> after = List.of(content("b", "d2"), content("a", "d1")); // drop of 1 < 5

        logger.logDemotions("q", before, after);

        assertFalse(Files.exists(out));
    }
}
