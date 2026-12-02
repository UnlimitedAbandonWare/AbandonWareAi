package com.example.lms.service;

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
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ChatRerankSameUrlSurvivalTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void rescuesUpdatedEvidenceAndBothConflictVersionsBeyondTheRerankCap() {
        List<Content> noise = List.of(Content.from("First distraction"), Content.from("Second distraction"),
                Content.from("Third distraction"));
        Content updated = web("releases", "Release version 2", "sameUrlUpdated");
        Content incumbent = web("prices", "Price is 10 USD", "sameUrlConflict");
        Content challenger = web("prices", "Price is 20 USD", "sameUrlConflict");
        var result = ChatRerankStep.run("latest release and price details",
                List.of(noise.get(0), noise.get(1), noise.get(2), updated, incumbent, challenger),
                true, false, 3, RerankKnobResolver.resolve(Map.of("rerank.ce.topK", 3)), signals(),
                null, Map.of(), (backend, onnx) -> (query, candidates, keep) -> {
                    assertEquals(noise, candidates);
                    return noise;
                });

        assertEquals(3, result.keepN());
        assertEquals(3, result.topDocs().size());
        assertTrue(result.topDocs().containsAll(List.of(updated, incumbent, challenger)));
    }

    @Test
    void liteRagBypassesRerankerWhenTheEvidenceFits() {
        TraceStore.put("rag.dynamic.route", "LITE_RAG");
        List<Content> fused = List.of(web("prices", "Price is 10 USD", "sameUrlConflict"),
                web("prices", "Price is 20 USD", "sameUrlConflict"));
        var result = ChatRerankStep.run("price details", fused, true, false, 2,
                RerankKnobResolver.resolve(Map.of()), signals(), null, Map.of(),
                (backend, onnx) -> fail("LITE_RAG should bypass the reranker"));

        assertEquals(fused, result.topDocs());
        assertEquals("skipped_sufficient_lite", TraceStore.get("rerank"));
    }

    @Test
    void protectsIdentityAndStaysWithinKeepNWhenEvidenceCompetesForSlots() {
        Content noise = Content.from("Unrelated gardening notes");
        Content identity = Content.from(TextSegment.from("Rovexa profile hub",
                Metadata.from(Map.of("url", "https://rovexa.example/profile", "title", "Rovexa"))));
        Content updated = web("release", "New release evidence", "sameUrlUpdated");
        Content conflict = web("price", "Conflicting price evidence", "sameUrlConflict");
        var result = ChatRerankStep.run("Rovexa \uBB50\uC57C", List.of(noise, updated, conflict, identity),
                true, false, 2, RerankKnobResolver.resolve(Map.of()), signals(), null, Map.of(),
                (backend, onnx) -> (query, candidates, keep) -> List.of(noise));

        assertEquals(List.of(updated, identity), result.topDocs());
        assertEquals(result.keepN(), result.topDocs().size());
    }

    private static Content web(String path, String body, String flag) {
        return Content.from(TextSegment.from(body,
                Metadata.from(Map.of("url", "https://example.org/" + path, flag, "true"))));
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }
}
