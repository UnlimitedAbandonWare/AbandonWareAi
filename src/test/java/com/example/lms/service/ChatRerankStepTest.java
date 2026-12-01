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

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.fail;

class ChatRerankStepTest {
    private final List<Content> documents = List.of(
            Content.from("first"), Content.from("second"), Content.from("third"),
            Content.from("fourth"), Content.from("fifth"));

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void plannedLimitIsClampedInCompressionAndCandidateLimitKeepsEnoughDocuments() {
        var result = ChatRerankStep.run("query", documents, true, false, 4,
                RerankKnobResolver.resolve(Map.of("rerank.topK", 5, "rerank.ce.topK", 1, "rerank.backend", "noop")),
                signals(true), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    assertEquals("noop", backend);
                    assertEquals(3, keep);
                    assertEquals(documents.subList(0, 3), candidates);
                    return List.of(candidates.get(2));
                });

        assertEquals(3, result.keepN());
        assertEquals(List.of(documents.get(2)), result.topDocs());
    }

    @Test
    void reusedWebEvidenceKeepsInputOrderAndSkipsReranker() {
        var result = ChatRerankStep.run("query", documents, true, true, 2,
                RerankKnobResolver.resolve(Map.of()), signals(false), null, Map.of(),
                (backend, onnx) -> fail("Prior web evidence must bypass the reranker"));

        assertEquals(documents.subList(0, 2), result.topDocs());
        assertEquals("skipped_by_plate", TraceStore.get("rerank"));
    }

    @Test
    void explicitPlanDisableOverridesAnEnabledStageHint() {
        var hints = OrchestrationHints.builder().enableCrossEncoder(true).build();
        var knobs = RerankKnobResolver.resolve(Map.of("rerank.crossEncoder.enabled", false));
        var result = ChatRerankStep.run("query", documents, true, false, 2,
                knobs, signals(false), hints, Map.of(),
                (backend, onnx) -> fail("explicit disable must bypass the reranker"));

        assertEquals(documents.subList(0, 2), result.topDocs());
        assertEquals("skipped_by_plan", TraceStore.get("rerank"));
    }

    @Test
    void emptyAndFailedRerankBothRetainOriginalCandidatesInOrder() {
        var knobs = RerankKnobResolver.resolve(Map.of());
        var empty = ChatRerankStep.run("query", documents, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> List.of());
        assertEquals(documents.subList(0, 2), empty.topDocs());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));

        TraceStore.clear();
        var failed = ChatRerankStep.run("query", documents, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    throw new IllegalStateException("synthetic");
                });
        assertEquals(documents.subList(0, 2), failed.topDocs());
        assertEquals("exception", TraceStore.get("rerank.fallback.reason"));
    }

    @Test
    void unqualifiedNameQueryPreservesTitledWebIdentityThroughEmptyAndFailedRerank() {
        Content noiseA = Content.from("unrelated forum noise about seasonal gardening");
        Content noiseB = Content.from("noisy changelog excerpt for an unrelated library");
        Content rovexa = titledWebDoc("Rovexa", "https://rovexa.example/profile",
                "Rovexa profile hub - releases, tour dates, press kit and contact.");
        List<Content> fused = List.of(noiseA, noiseB, rovexa);
        var knobs = RerankKnobResolver.resolve(Map.of());

        var empty = ChatRerankStep.run("Rovexa 뭐야", fused, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> List.of());
        assertEquals(List.of(noiseA, rovexa), empty.topDocs());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));

        TraceStore.clear();
        var failed = ChatRerankStep.run("Rovexa 뭐야", fused, true, false, 2, knobs,
                signals(false), null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    throw new IllegalStateException("synthetic");
                });
        assertEquals(List.of(noiseA, rovexa), failed.topDocs());
        assertEquals("exception", TraceStore.get("rerank.fallback.reason"));
    }

    @Test
    void scopedMultiwordQueryKeepsOriginalOrderWithoutIdentityPromotion() {
        Content noiseA = Content.from("unrelated forum noise about seasonal gardening");
        Content noiseB = Content.from("noisy changelog excerpt for an unrelated library");
        Content rovexa = titledWebDoc("Rovexa", "https://rovexa.example/profile",
                "Rovexa profile hub - releases, tour dates, press kit and contact.");
        List<Content> fused = List.of(noiseA, noiseB, rovexa);

        var result = ChatRerankStep.run("포럼에서 Rovexa 뭐야", fused, true, false, 2,
                RerankKnobResolver.resolve(Map.of()), signals(false), null, Map.of(),
                (backend, onnx) -> (query, candidates, keep) -> List.of());

        assertEquals(List.of(noiseA, noiseB), result.topDocs());
        assertEquals("empty", TraceStore.get("rerank.fallback.reason"));
    }

    @Test
    void reusedWebEvidenceKeepsOriginalOrderWithoutIdentityPromotion() {
        Content noiseA = Content.from("unrelated forum noise about seasonal gardening");
        Content noiseB = Content.from("noisy changelog excerpt for an unrelated library");
        Content rovexa = titledWebDoc("Rovexa", "https://rovexa.example/profile",
                "Rovexa profile hub - releases, tour dates, press kit and contact.");
        List<Content> fused = List.of(noiseA, noiseB, rovexa);

        var result = ChatRerankStep.run("Rovexa 뭐야", fused, true, true, 2,
                RerankKnobResolver.resolve(Map.of()), signals(false), null, Map.of(),
                (backend, onnx) -> fail("Prior web evidence must bypass the reranker"));

        assertEquals(List.of(noiseA, noiseB), result.topDocs());
        assertEquals("skipped_by_plate", TraceStore.get("rerank"));
    }

    private static Content titledWebDoc(String title, String url, String body) {
        return Content.from(TextSegment.from(body, new Metadata(Map.of("title", title, "url", url))));
    }

    private static OrchestrationSignals signals(boolean compression) {
        return new OrchestrationSignals(false, false, false, false, compression, false, false,
                false, "test", false, 0.0, List.of());
    }
}
