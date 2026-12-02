package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ChatRerankLightBypassTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void liteRouteSmallCandidateSetBypassesRerankerAndPreservesLocators() {
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        Content web = locatedDoc("url", "https://example.org/battery-spec", "WEB",
                "Battery capacity: 4400 mAh");
        Content vector = locatedDoc("source", "local://vector/battery-spec", "VECTOR",
                "Spec sheet capacity section");
        List<Content> fused = List.of(web, vector);

        var result = ChatRerankStep.run("battery capacity details", fused, true, false, 2,
                RerankKnobResolver.resolve(Map.of()), signals(), null, Map.of(),
                (backend, onnx) -> fail("small LITE_RAG candidate sets must bypass the reranker"));

        assertEquals(2, result.keepN());
        assertEquals(fused, result.topDocs());
        assertEquals("skipped_sufficient_lite", TraceStore.get("rerank"));
        assertZeroLocatorLoss(fused, result.topDocs());
    }

    @Test
    void complexMultiSourceRagStillUsesRerankerWhenCandidateSetIsSmall() {
        TraceStore.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        Content web = locatedDoc("url", "https://example.org/supply-chain", "WEB",
                "Supply chain dependency overview");
        Content graph = locatedDoc("uri", "kg://component/interactions", "KG",
                "Component interaction graph passage");
        List<Content> fused = List.of(web, graph);
        AtomicInteger rerankCalls = new AtomicInteger();

        var result = ChatRerankStep.run("supply chain dependency structure", fused, true, false, 2,
                RerankKnobResolver.resolve(Map.of("rerank.backend", "noop")), signals(),
                OrchestrationHints.builder().enableCrossEncoder(true).build(), Map.of(),
                (backend, onnx) -> {
                    assertEquals("noop", backend);
                    return (query, candidates, topN) -> {
                        rerankCalls.incrementAndGet();
                        assertEquals(fused, candidates);
                        assertEquals(2, topN);
                        return List.of(graph, web);
                    };
                });

        assertEquals(1, rerankCalls.get());
        assertEquals(List.of(graph, web), result.topDocs());
        assertZeroLocatorLoss(List.of(graph, web), result.topDocs());
    }

    @Test
    void crossEncoderDisableGateBypassesComplexRagAndPreservesLocatorMetadata() {
        TraceStore.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        Content web = locatedDoc("url", "https://example.org/release-notes", "WEB",
                "Release notes excerpt");
        Content link = locatedDoc("link", "https://example.net/manual", "WEB",
                "Manual excerpt");
        Content graph = locatedDoc("uri", "kg://dependency/manual", "KG",
                "Dependency graph excerpt");
        List<Content> fused = List.of(web, link, graph);
        var hints = OrchestrationHints.builder().enableCrossEncoder(true).build();
        var knobs = RerankKnobResolver.resolve(Map.of("cross_encoder.enabled", false));

        var result = ChatRerankStep.run("release dependency details", fused, true, false, 2,
                knobs, signals(), hints, Map.of(),
                (backend, onnx) -> fail("explicit cross-encoder disable must bypass the reranker"));

        assertEquals(fused.subList(0, 2), result.topDocs());
        assertEquals("skipped_by_plan", TraceStore.get("rerank"));
        assertZeroLocatorLoss(fused.subList(0, 2), result.topDocs());
    }

    private static Content locatedDoc(String locatorKey, String locator, String kind, String body) {
        return Content.from(TextSegment.from(body, Metadata.from(Map.of(
                locatorKey, locator,
                "kind", kind,
                "title", kind + " fixture"))));
    }

    private static void assertZeroLocatorLoss(List<Content> expected, List<Content> actual) {
        assertEquals(expected.size(), actual.size());
        List<String> expectedLocators = expected.stream()
                .map(ChatRerankLightBypassTest::locatorOf)
                .toList();
        List<String> actualLocators = actual.stream()
                .map(ChatRerankLightBypassTest::locatorOf)
                .toList();
        assertTrue(expectedLocators.stream().allMatch(locator -> locator != null && !locator.isBlank()));
        assertEquals(expectedLocators, actualLocators);
        assertEquals(expectedLocators.stream().distinct().count(), actualLocators.stream().distinct().count());
        for (int index = 0; index < expected.size(); index++) {
            assertEquals(expected.get(index).textSegment().metadata().toMap(),
                    actual.get(index).textSegment().metadata().toMap());
        }
    }

    private static String locatorOf(Content document) {
        if (document == null || document.textSegment() == null || document.textSegment().metadata() == null) {
            return null;
        }
        Map<String, Object> metadata = document.textSegment().metadata().toMap();
        for (String key : List.of("url", "link", "source", "uri", "document_url")) {
            Object value = metadata.get(key);
            if (value instanceof String locator && !locator.isBlank()) {
                return locator;
            }
        }
        return null;
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }
}
