package com.example.lms.service.rag.fusion;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertTrue;

import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

/**
 * Canonical URL dedupe for the HybridRetriever merge seams.
 * Same-document URL variants (utm_*, fbclid, scheme, www, trailing slash,
 * fragment) must collapse to one canonical key; semantic query params stay.
 */
class UrlCanonicalKeyTest {

    private static Content contentWithUrl(String url, String text) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url))));
    }

    @Test
    void trackingSchemeWwwSlashFragmentVariantsShareKey() {
        String k1 = UrlCanonicalKey.of("a.com/x?utm_source=1");
        String k2 = UrlCanonicalKey.of("https://www.a.com/x/");
        String k3 = UrlCanonicalKey.of("a.com/x#f");
        assertEquals(k1, k2);
        assertEquals(k2, k3);
    }

    @Test
    void semanticQueryParamChangesKey() {
        assertNotEquals(UrlCanonicalKey.of("a.com/x"), UrlCanonicalKey.of("a.com/x?id=2"));
    }

    @Test
    void fbclidAndGclidStripped() {
        assertEquals(UrlCanonicalKey.of("http://a.com/p"),
                UrlCanonicalKey.of("https://a.com/p?fbclid=AbC123&gclid=zz&utm_medium=cpc"));
    }

    @Test
    void queryParamsSorted() {
        assertEquals(UrlCanonicalKey.of("a.com/x?b=2&a=1"), UrlCanonicalKey.of("a.com/x?a=1&b=2"));
    }

    @Test
    void hostCaseInsensitive() {
        assertEquals(UrlCanonicalKey.of("https://A.COM/X"), UrlCanonicalKey.of("a.com/X"));
    }

    @Test
    void nonUrlFallsBackToTextHash() {
        String k = UrlCanonicalKey.of("plain body text, no url");
        assertTrue(k.startsWith("txt:"));
        assertEquals(k, UrlCanonicalKey.of("plain body text, no url"));
        assertNotEquals(k, UrlCanonicalKey.of("different body"));
        assertEquals("", UrlCanonicalKey.of(null));
        assertEquals("", UrlCanonicalKey.of("   "));
    }

    @Test
    void mergeDedupeSetDropsUrlVariantsFirstWins() {
        Set<Content> merged = UrlCanonicalKey.newContentDedupeSet();
        Content first = contentWithUrl("https://www.a.com/x?utm_source=naver", "doc body");
        Content variant = contentWithUrl("http://a.com/x/#frag", "same doc via other provider");
        Content other = contentWithUrl("https://b.org/y?id=2", "other doc");
        merged.add(first);
        merged.add(variant);
        merged.add(other);
        assertEquals(2, merged.size());
        assertSame(first, merged.iterator().next());
    }

    @Test
    void mergeDedupeSetKeepsNoUrlContentsByText() {
        Set<Content> merged = UrlCanonicalKey.newContentDedupeSet();
        merged.add(Content.from("identical text"));
        merged.add(Content.from("identical text"));
        merged.add(Content.from("other text"));
        assertEquals(2, merged.size());
    }

    // Control documenting the pre-fix defect: Content.equals compares full
    // metadata, so URL variants both survive a plain LinkedHashSet merge.
    @Test
    void plainLinkedHashSetKeepsBothUrlVariants() {
        Set<Content> s = new LinkedHashSet<>(List.of(
                contentWithUrl("https://a.com/x?utm_source=1", "same body"),
                contentWithUrl("https://www.a.com/x/", "same body")));
        assertEquals(2, s.size());
    }
}
