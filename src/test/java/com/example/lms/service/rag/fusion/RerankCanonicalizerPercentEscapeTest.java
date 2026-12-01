package com.example.lms.service.rag.fusion;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.net.URI;
import java.util.List;
import java.util.Map;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;

class RerankCanonicalizerPercentEscapeTest {
    @AfterEach void clearTrace() { TraceStore.clear(); }

    @Test void encodedKoreanPathCaseHasOneIdentity() {
        String lower = "https://docs.example/%ea%b0%80";
        String upper = "https://docs.example/%EA%B0%80";
        assertEquals(URI.create(lower), URI.create(upper), "JDK URI identity must establish equivalence");
        assertEquals(RerankCanonicalizer.canonicalKey(lower), RerankCanonicalizer.canonicalKey(upper),
                "equivalent encoded paths must share a fusion key");
    }

    @Test void queryEscapeCaseHasOneIdentity() {
        String lower = "https://docs.example/search?q=%ea%b0%80%2fGuide";
        String upper = "https://docs.example/search?q=%EA%B0%80%2FGuide";
        assertEquals(URI.create(lower), URI.create(upper), "JDK URI identity must establish equivalence");
        assertEquals(RerankCanonicalizer.canonicalKey(lower), RerankCanonicalizer.canonicalKey(upper),
                "equivalent query escapes must share a fusion key");
    }

    @Test void equivalentUrlsPoolSupportAtDefaultK() {
        Content rival = content("rival evidence", "https://docs.example/other");
        Content first = content("first copy", "https://docs.example/%ea%b0%80");
        Content second = content("second copy", "https://docs.example/%EA%B0%80");
        var fuser = new WeightedReciprocalRankFuser(60, null, "");
        var sources = List.of(List.of(rival, first), List.of(second));
        assertEquals(List.of(first), fuser.fuse(sources, 1),
                "two equivalent URL votes must beat one rival vote at default k60");
        assertEquals(2, fuser.fuse(sources, 10).size(), "the same resource must occupy one result slot");
    }

    @Test void semanticCaseAndReservedEncodingsRemainDistinct() {
        assertNotEquals(RerankCanonicalizer.canonicalKey("https://docs.example/Guide"),
                RerankCanonicalizer.canonicalKey("https://docs.example/guide"), "path case remains significant");
        assertNotEquals(RerankCanonicalizer.canonicalKey("https://docs.example/?q=Guide"),
                RerankCanonicalizer.canonicalKey("https://docs.example/?q=guide"), "query case remains significant");
        assertNotEquals(RerankCanonicalizer.canonicalKey("https://docs.example/a%2fb"),
                RerankCanonicalizer.canonicalKey("https://docs.example/a/b"), "escaped reserved slash must not be decoded");
        assertEquals("https://docs.example/Guide?q=Keep",
                RerankCanonicalizer.canonicalKey("HTTPS://Docs.Example/Guide?q=Keep&utm_source=news#part"),
                "existing scheme host tracking and fragment handling stays intact");
    }

    private static Content content(String text, String url) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url))));
    }
}
