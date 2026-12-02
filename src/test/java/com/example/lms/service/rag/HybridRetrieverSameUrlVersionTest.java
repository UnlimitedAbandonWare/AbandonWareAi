package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.search.provider.SameUrlEvidenceReconciler;
import com.example.lms.service.config.HyperparameterService;
import com.example.lms.service.rag.fusion.UrlCanonicalKey;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.Mockito.mock;

class HybridRetrieverSameUrlVersionTest {
    private static final String URL = "https://example.org/releases";
    private static final String VARIANT = "http://www.example.org/releases/?utm_source=test";

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void adoptedVersionReplacesStaleContentAtItsOriginalSlotEvenAtCapacity() {
        Content stale = web(URL, "Current version: 1.", Map.of());
        Content other = Content.from("Independent evidence");
        Content updated = web(VARIANT, "Current version: 2.", Map.of("provider", "codex_auth"));
        TraceStore.putInternal("web.codex.adoptedContentKeys", Set.of(key(updated)));

        List<Content> slots = new ArrayList<>(List.of(stale, other));
        HybridRetriever.mergeVersionAware(slots, List.of(updated), 2);
        assertEquals(List.of(updated, other), slots);
        assertEquals(List.of(updated, other), finalizeByUrl(List.of(stale, other, updated)));
    }

    @Test
    void conflictingVersionsSurviveMergeAndUrlFinalization() {
        Content incumbent = web(URL, "Current price: 10 USD.", Map.of());
        Content challenger = web(VARIANT, "Current price: 20 USD.", Map.of());
        TraceStore.putInternal("web.reconcile.conflictContentKeys", Set.of(key(challenger)));

        assertEquals(List.of(incumbent, challenger), merge(incumbent, challenger));
        assertEquals(List.of(incumbent, challenger), finalizeByUrl(List.of(incumbent, challenger)));
    }

    @Test
    void identicalVersionsCollapseAndKeepTheRicherEntry() {
        Content plain = web(URL, "Current version: 2.", Map.of());
        Content enriched = web(VARIANT, "Current version: 2.", Map.of("provider", "codex_auth"));
        assertEquals(List.of(enriched), merge(plain, enriched));
        assertEquals(List.of(enriched), finalizeByUrl(List.of(plain, enriched)));
    }

    private static List<Content> merge(Content... documents) {
        List<Content> slots = new ArrayList<>();
        HybridRetriever.mergeVersionAware(slots, List.of(documents), Integer.MAX_VALUE);
        return slots;
    }

    private static List<Content> finalizeByUrl(List<Content> documents) {
        var retriever = new HybridRetriever(null, null, null, null, null, null, null,
                mock(RelevanceScoringService.class), mock(HyperparameterService.class),
                null, null, null, null, null, null, null, null, null, null, null, null, null);
        ReflectionTestUtils.setField(retriever, "topK", 5);
        ReflectionTestUtils.setField(retriever, "minRelatedness", 0.0);
        return ReflectionTestUtils.invokeMethod(retriever, "finalizeResults", documents, "url", List.of(),
                "Current release details", Map.of("enableCrossEncoder", false));
    }

    private static String key(Content content) {
        return SameUrlEvidenceReconciler.evidenceContentKey(
                UrlCanonicalKey.ofContent(content), content.textSegment().text());
    }

    private static Content web(String url, String body, Map<String, Object> attributes) {
        Map<String, Object> metadata = new HashMap<>(attributes);
        metadata.put("url", url);
        return Content.from(TextSegment.from(body, Metadata.from(metadata)));
    }
}
