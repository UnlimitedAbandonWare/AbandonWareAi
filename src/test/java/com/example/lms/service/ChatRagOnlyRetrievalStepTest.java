package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.config.RetrieverChainConfig;
import com.example.lms.domain.ChatSession;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.AnalyzeWebSearchRetriever;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.SelfAskWebSearchRetriever;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.handler.EvidenceRepairHandler;
import com.example.lms.service.rag.handler.KnowledgeGraphHandler;
import dev.langchain4j.rag.content.Content;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;

import static org.junit.jupiter.api.Assertions.assertAll;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.fail;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class ChatRagOnlyRetrievalStepTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void distinguishesZeroResultsFromBudgetSkip() {
        var lookup = mock(ChatWebRetrievalStep.HybridLookup.class);
        when(lookup.retrieve(any(), anyInt(), any(), any())).thenReturn(List.of());

        var empty = ChatRagOnlyRetrievalStep.run("calibration rotor dimensions", 2, null, "technical", null,
                () -> {}, lookup);
        assertEquals(List.of(), empty.documents());
        assertEquals(0, TraceStore.get("retrieval.ragOnly.hybrid.count"),
                "An admitted lookup that returns no documents records a confirmed zero");
        assertNull(TraceStore.get("retrieval.ragOnly.hybrid.failureClass"));
        verify(lookup).retrieve(any(), anyInt(), any(), any());

        TraceStore.clear();
        TimeBudgetContext.set(TimeBudget.exhausted());
        var skippedLookup = mock(ChatWebRetrievalStep.HybridLookup.class);
        when(skippedLookup.retrieve(any(), anyInt(), any(), any())).thenReturn(List.of());
        var skipped = ChatRagOnlyRetrievalStep.run("calibration rotor dimensions", 2, null, "technical", null,
                () -> {}, skippedLookup);
        assertEquals(List.of(), skipped.documents());
        assertFalse(skipped.completed());
        assertAll(
                () -> verifyNoInteractions(skippedLookup),
                () -> assertNull(TraceStore.get("retrieval.ragOnly.hybrid.count"),
                        "An exhausted stage must not report a confirmed zero"));
    }

    @Test
    void forwardsMatchingScopeAndForcesWebOff() {
        var session = new ChatSession();
        session.setId(13L);
        session.setOwnerKey("fixture-owner-scope-proof");
        var scope = GeneralGraphScope.authorize(session, null, session.getOwnerKey()).orElseThrow();
        var source = Content.from("fixture evidence");

        var result = ChatRagOnlyRetrievalStep.run("fixture query", 0, 13L, "fixture-domain", scope, () -> {},
                (queries, limit, sessionId, metadata) -> {
                    assertEquals(List.of("fixture query"), queries);
                    assertEquals(1, limit);
                    assertEquals(13L, sessionId);
                    assertEquals("false", metadata.get("allowWeb"));
                    assertEquals("false", metadata.get("useWebSearch"));
                    assertEquals("true", metadata.get("allowRag"));
                    assertEquals("fixture-domain", metadata.get("intent.domain"));
                    assertSame(scope, metadata.get(GeneralGraphScope.METADATA_KEY));
                    return List.of(source);
                });

        assertTrue(result.completed());
        assertEquals(List.of(source), result.documents());
        assertEquals(1, TraceStore.get("retrieval.ragOnly.hybrid.count"));

        var otherSession = ChatRagOnlyRetrievalStep.run("fixture query", 1, 14L, null, scope, () -> {},
                (queries, limit, sessionId, metadata) -> List.of());
        assertFalse(otherSession.metadata().containsKey(GeneralGraphScope.METADATA_KEY));
    }

    @Test
    @SuppressWarnings("unchecked")
    void internalHomepageLookupDispatchesGraphWhileClosingWebHandlers() {
        var selfAsk = mock(SelfAskWebSearchRetriever.class);
        var analyze = mock(AnalyzeWebSearchRetriever.class);
        var web = mock(WebSearchRetriever.class);
        var graph = mock(KnowledgeGraphHandler.class);
        var vector = mock(LangChainRAGService.class);
        when(vector.asContentRetriever(anyString())).thenReturn(query -> List.of());
        var graphEvidence = Content.from("Synthetic internal relation");
        when(graph.retrieve(any())).thenReturn(List.of(graphEvidence));

        var chain = new RetrieverChainConfig().retrievalHandler(null, mock(ObjectProvider.class), null,
                selfAsk, analyze, null, web, vector, new EvidenceRepairHandler(web, null, "", ""),
                null, graph, null, null, null, "", 12000, "fixed");

        String question = "이 홈페이지에서는 GraphRAG가 어떻게 작동해?";
        var result = ChatRagOnlyRetrievalStep.run(question, 6, null, "technical", null, () -> {},
                (queries, limit, session, metadata) -> {
                    assertEquals(List.of(question), queries);
                    var docs = new ArrayList<Content>();
                    chain.handle(QueryUtils.buildQuery(queries.get(0), metadata), docs);
                    return docs;
                });

        assertTrue(result.completed());
        assertEquals(List.of(graphEvidence), result.documents());
        verify(graph).retrieve(any());
        verifyNoInteractions(selfAsk, analyze, web);

        var webEvidence = Content.from("Synthetic web result");
        when(web.retrieve(any())).thenReturn(List.of(webEvidence));
        var control = new ArrayList<Content>();
        chain.handle(QueryUtils.buildQuery("ordinary web lookup", Map.of("allowWeb", true,
                "retrieval.kg.enabled", false, "enableSelfAsk", false, "enableAnalyze", false)), control);
        verify(web).retrieve(any());
        assertEquals(List.of(webEvidence), control);
    }

    @Test
    void preservesFailSoftResultAndFailureReason() {
        var result = ChatRagOnlyRetrievalStep.run("fixture query", 2, null, null, null, () -> {},
                (queries, limit, sessionId, metadata) -> {
                    throw new IllegalStateException("synthetic retrieval failure");
                });

        assertFalse(result.completed());
        assertEquals(List.of(), result.documents());
        assertEquals("hybrid_retrieval_failed", TraceStore.get("retrieval.ragOnly.hybrid.failureClass"));
    }

    @Test
    void cancellationSkipsTheLookupAndPropagates() {
        var cancellation = new CancellationException("fixture cancellation");

        assertSame(cancellation, assertThrows(CancellationException.class,
                () -> ChatRagOnlyRetrievalStep.run("fixture query", 2, null, null, null,
                        () -> { throw cancellation; },
                        (queries, limit, sessionId, metadata) -> fail("lookup after cancellation"))));
    }

    @Test
    void preservesDynamicHintsWhileClampingWebOffEvenIfHintsAskForWeb() {
        var dynamicHints = Map.<String, Object>of(
                "rag.dynamic.route", "GRAPH_RAG",
                "retrieval.kg.enabled", true,
                "retrieval.earlyStop.enabled", false,
                "retrieval.order", "KG,VECTOR",
                "allowWeb", "true",
                "useWebSearch", "true"
        );
        var source = Content.from("verified relation evidence");
        var rag = new ChatInitialEvidencePipeline.RagOnlyRequest(
                4, null, "technical", null, 0.65d, dynamicHints);
        var request = new ChatInitialEvidencePipeline.Request(
                "엔티티 관계 설명", false, false, null, rag, List.of(),
                Map.of(), new com.example.lms.orchestration.OrchestrationSignals(
                        false, false, false, false, false, false, false, false, "test", false, 0.0, List.of()),
                null, true);

        var result = ChatInitialEvidencePipeline.run(
                request,
                new ChatInitialEvidencePipeline.RetrievalAccess(
                        (queries, limit, sessionId, metadata) -> {
                            assertEquals("GRAPH_RAG", metadata.get("rag.dynamic.route"));
                            assertEquals(Boolean.TRUE, metadata.get("retrieval.kg.enabled"));
                            assertEquals(Boolean.FALSE, metadata.get("retrieval.earlyStop.enabled"));
                            assertEquals("KG,VECTOR", metadata.get("retrieval.order"));
                            assertEquals("false", metadata.get("allowWeb"));
                            assertEquals("false", metadata.get("useWebSearch"));
                            assertEquals("true", metadata.get("allowRag"));
                            return List.of(source);
                        }, null, null, () -> fail("web fallback must never run")),
                () -> {},
                q -> Map.of(),
                () -> 4,
                (b, o) -> null);

        assertTrue(result.ragOnlyCompleted());
        assertEquals(List.of(source), result.topDocs());
    }
}
