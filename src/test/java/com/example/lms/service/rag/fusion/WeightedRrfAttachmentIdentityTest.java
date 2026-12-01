package com.example.lms.service.rag.fusion;

import static org.junit.jupiter.api.Assertions.assertEquals;

import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class WeightedRrfAttachmentIdentityTest {
    private final WeightedReciprocalRankFuser fuser = new WeightedReciprocalRankFuser(60, null, "");

    @Test
    void retainsDistinctAttachmentLocationsAndSources() {
        Content first = attachment("attachment:a", 1, "/Title", "first", null);
        Content sameFile = attachment("attachment:a", 1, "/title", "another location", null);
        Content otherFile = attachment("attachment:b", 1, "/Title", "another attachment", null);
        assertEquals(List.of(first, sameFile, otherFile),
                fuser.fuse(List.of(List.of(first, sameFile, otherFile)), List.of(1.0), 10));
    }

    @Test
    void combinesTaggedAndUntaggedRepresentationsOfTheSameUnit() {
        Content original = attachment("attachment:a", 1, "/Title", "original", null);
        Content enriched = attachment("attachment:a", 1, "/Title", "enriched", "existing-doc-id");
        assertEquals(List.of(original),
                fuser.fuse(List.of(List.of(original), List.of(enriched)), List.of(1.0, 1.0), 10));
    }

    @Test
    void retainsDifferentAttachmentRevisions() {
        Content first = attachment("attachment:a", 1, "/Title", "first revision", null);
        Content second = attachment("attachment:a", 2, "/Title", "second revision", null);
        assertEquals(List.of(first, second),
                fuser.fuse(List.of(List.of(first, second)), List.of(1.0), 10));
    }

    @Test
    void continuesToFuseEquivalentUrlKeys() {
        Content first = content("first", Map.of("url", "https://example.invalid/guide"));
        Content duplicate = content("duplicate", Map.of("sourceUrl", "https://example.invalid/guide"));
        assertEquals(List.of(first),
                fuser.fuse(List.of(List.of(first), List.of(duplicate)), List.of(1.0, 1.0), 10));
    }

    private static Content attachment(String source, long revision, String locator, String text, String docId) {
        Map<String, Object> metadata = new HashMap<>(Map.of("source", "attachment", "sourceId", source,
                "sourceRevision", revision, "locator", locator));
        if (docId != null) metadata.put("doc_id", docId);
        return content(text, metadata);
    }

    private static Content content(String text, Map<String, Object> metadata) {
        return Content.from(TextSegment.from(text, new Metadata(metadata)));
    }
}
