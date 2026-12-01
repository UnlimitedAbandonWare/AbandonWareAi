package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;

class ChatInitialEvidencePipelineTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @ParameterizedTest
    @ValueSource(booleans = {true, false})
    void reusedEvidenceSkipsBothRetrievalAndReranker(boolean webEnabled) {
        var evidence = List.of(Content.from("previous answer evidence"));
        var request = new ChatInitialEvidencePipeline.Request("compare previous evidence", webEnabled, true,
                null, null, evidence, null, signals(), null, false);

        var result = ChatInitialEvidencePipeline.run(request, unusedRetrievers(), () -> {},
                query -> Map.of(), () -> 1, (backend, onnx) -> fail("reranker called on prior evidence"));

        assertSame(evidence, result.fused());
        assertEquals(evidence, result.topDocs());
        assertFalse(result.ragOnlyCompleted());
    }

    @Test
    void ragOnlyRetrievalFeedsTheSameMetadataIntoRanking() {
        var calls = new ArrayList<String>();
        var evidence = List.of(Content.from("scoped document"));
        var rag = new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "fixture", null, 0.70d);
        var request = new ChatInitialEvidencePipeline.Request("rank this document", false, false,
                null, rag, List.of(), null, signals(), null, false);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> {
                    calls.add("retrieve");
                    assertEquals("false", metadata.get("allowWeb"));
                    assertEquals(0.70d, metadata.get("vecMinScore"));
                    metadata.put("rerank.topK", 1);
                    return evidence;
                }, null, null, () -> fail("RAG-only request asked for web fallback"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> calls.add("cancel-check"),
                query -> {
                    calls.add("rules");
                    return Map.of();
                }, () -> {
                    calls.add("default-keep");
                    return 4;
                }, (backend, onnx) -> {
                    calls.add("select-reranker");
                    return (query, documents, limit) -> documents;
                });

        assertEquals(List.of("cancel-check", "retrieve", "cancel-check", "rules", "default-keep", "select-reranker"),
                calls);
        assertTrue(result.ragOnlyCompleted());
        assertEquals(1, result.keepN());
        assertEquals(evidence, result.topDocs());
        assertEquals(1, result.metadata().get("rerank.topK"));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void ragOnlyRetrievalPreservesAnExplicitRerankVeto(boolean planDisable) {
        var evidence = List.of(Content.from("first evidence"), Content.from("second evidence"));
        var rag = new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "fixture", null);
        var request = new ChatInitialEvidencePipeline.Request("rank this document", false, false,
                null, rag, List.of(), planDisable ? null : Map.of("rerank.crossEncoder.enabled", false),
                signals(), null, planDisable);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> evidence,
                null, null, () -> fail("RAG-only request asked for web fallback"));

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {},
                query -> Map.of(), () -> 1,
                (backend, onnx) -> fail("explicit disable must bypass the reranker"));

        assertTrue(result.ragOnlyCompleted());
        assertEquals(evidence.subList(0, 1), result.topDocs());
        assertEquals(Boolean.FALSE, result.rerankKnobs().crossEncoderEnabled());
    }

    @Test
    void cancellationBetweenRetrievalAndRankingDoesNotRunRulesOrReranker() {
        var cancellation = new CancellationException("pipeline cancelled");
        var metadata = new HashMap<String, Object>();
        var request = new ChatInitialEvidencePipeline.Request("fixture", false, false,
                null, null, List.of(), metadata, null, null, false);

        assertSame(cancellation, assertThrows(CancellationException.class,
                () -> ChatInitialEvidencePipeline.run(request, unusedRetrievers(), () -> { throw cancellation; },
                        query -> fail("rules called for a cancelled request"),
                        () -> fail("ranking options called for a cancelled request"),
                        (backend, onnx) -> fail("reranker called for a cancelled request"))));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void identityReservationAppliesOnlyToFreshWebEvidence(boolean webEnabled) {
        String question = "Rovexa가 뭐냐?";
        Content first = Content.from("First general document");
        Content second = Content.from("Second general document");
        Content discussion = Content.from(TextSegment.from("Rovexa가 논란의 대상이 됐다는 게시물",
                Metadata.from(Map.of("title", "Rovexa 논란", "url", "https://forum.example/thread"))));
        Content profile = Content.from(TextSegment.from("Rovexa is a synthetic project.",
                Metadata.from(Map.of("title", "Rovexa", "url", "https://rovexa.example/profile"))));
        List<Content> evidence = List.of(first, second, discussion, profile);
        Map<String, Object> metadata = new HashMap<>(Map.of("rerank.ce.topK", 2));
        var web = webEnabled
                ? new ChatWebRetrievalStep.Request(question, List.of(question), 4, 17L,
                        metadata, null, false, evidence, false, false)
                : null;
        var rag = webEnabled ? null
                : new ChatInitialEvidencePipeline.RagOnlyRequest(4, 17L, "fixture", null);
        var request = new ChatInitialEvidencePipeline.Request(question, webEnabled, false, web, rag,
                List.of(), metadata, signals(), null, false);
        var retrieval = new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, session, hints) -> {
                    hints.put("rerank.ce.topK", 2);
                    return evidence;
                },
                null, null, () -> fail("Optional web fallback must not be needed"));
        List<Content> expected = List.of(first, webEnabled ? profile : second);

        var result = ChatInitialEvidencePipeline.run(request, retrieval, () -> {}, ignored -> Map.of(), () -> 2,
                (backend, onnx) -> (query, candidates, limit) -> {
                    assertEquals(expected, candidates);
                    return List.of();
                });

        assertEquals(expected, result.topDocs());
    }

    private static OrchestrationSignals signals() {
        return new OrchestrationSignals(false, false, false, false, false, false, false,
                false, "test", false, 0.0, List.of());
    }

    private static ChatInitialEvidencePipeline.RetrievalAccess unusedRetrievers() {
        return new ChatInitialEvidencePipeline.RetrievalAccess(
                (queries, limit, sessionId, metadata) -> fail("retrieval unexpectedly invoked"),
                null, null, () -> fail("web fallback unexpectedly invoked"));
    }
}
