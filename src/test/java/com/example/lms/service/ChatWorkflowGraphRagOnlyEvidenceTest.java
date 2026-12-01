package com.example.lms.service;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.gptsearch.dto.SearchMode;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.HybridRetriever;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChatWorkflowGraphRagOnlyEvidenceTest {
    private static final Content GRAPH = Content.from("Synthetic Aurora supports Borealis through Cedar.");

    @AfterEach void clear() {
        ReflectionTestUtils.invokeMethod(ChatWorkflowFinalVerificationReleaseGateTest.class, "clearWorkflowState");
    }

    @Test void ragOnlyUsesScopedHybridEvidenceAndReranksOnceWithoutWebOrDuplicateVectorRead() {
        ChatWorkflow workflow = workflow();
        var session = new ChatSession("synthetic", "owner", "ANON");
        session.setId(7L);
        var scope = GeneralGraphScope.authorize(session, null, "owner").orElseThrow();
        scope = ReflectionTestUtils.invokeMethod(scope, "withPolicy", 1L, true);
        final var authorizedScope = scope;
        HybridRetriever hybrid = mock(HybridRetriever.class);
        when(hybrid.retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap())).thenAnswer(call -> {
            Map<String, Object> meta = call.getArgument(3);
            assertEquals("false", String.valueOf(meta.get("allowWeb")));
            assertEquals("false", String.valueOf(meta.get("useWebSearch")));
            assertEquals("true", String.valueOf(meta.get("allowRag")));
            assertSame(authorizedScope, meta.get(GeneralGraphScope.METADATA_KEY));
            return List.of(GRAPH);
        });
        ContentRetriever vector = vector(workflow, List.of());
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        AtomicInteger rerankCalls = new AtomicInteger();
        CrossEncoderReranker reranker = (query, candidates, topN) -> {
            rerankCalls.incrementAndGet();
            return candidates.stream().limit(topN).toList();
        };
        ReflectionTestUtils.setField(workflow, "rerankers", Map.of("embeddingCrossEncoderReranker", reranker));
        var promptBuilder = spy(new com.example.lms.prompt.StandardPromptBuilder());
        ReflectionTestUtils.setField(workflow, "promptBuilder", promptBuilder);

        workflow.continueChat(request(true).toBuilder().sessionId(7L).generalGraphScope(scope).build(), ignored -> List.of());

        verify(hybrid, times(1)).retrieveAll(anyList(), anyInt(), eq(7L), anyMap());
        verifyNoInteractions(vector);
        assertEquals(List.of(GRAPH), TraceStore.get("finalVectorTopK"));
        Object web = TraceStore.get("finalWebTopK");
        assertTrue(web == null || web.equals(List.of()));
        assertEquals(1, rerankCalls.get());
        var prompt = org.mockito.ArgumentCaptor.forClass(com.example.lms.prompt.PromptContext.class);
        verify(promptBuilder, atLeastOnce()).build(prompt.capture());
        assertTrue(prompt.getAllValues().stream().anyMatch(ctx -> ctx.rag().contains(GRAPH)));
    }

    @Test void failedHybridFallsBackToExistingVectorEvidence() {
        ChatWorkflow workflow = workflow();
        HybridRetriever hybrid = mock(HybridRetriever.class);
        when(hybrid.retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap()))
                .thenThrow(new IllegalStateException("synthetic graph unavailable"));
        ContentRetriever vector = vector(workflow, List.of(GRAPH));
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        workflow.continueChat(request(true), ignored -> List.of());
        verify(hybrid).retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap());
        verify(vector).retrieve(any());
        assertEquals(List.of(GRAPH), TraceStore.get("finalVectorTopK"));
        assertEquals("hybrid_retrieval_failed", TraceStore.get("retrieval.ragOnly.hybrid.failureClass"));
    }

    @Test void ragOffDoesNotReadGraphOrVector() {
        ChatWorkflow workflow = workflow();
        HybridRetriever hybrid = mock(HybridRetriever.class);
        ContentRetriever vector = vector(workflow, List.of(GRAPH));
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        workflow.continueChat(request(false), ignored -> List.of());
        verifyNoInteractions(hybrid, vector);
    }

    @Test void emptyHybridFallsBackToVectorWithoutDroppingCandidates() {
        ChatWorkflow workflow = workflow();
        HybridRetriever hybrid = mock(HybridRetriever.class);
        when(hybrid.retrieveAll(anyList(), anyInt(), nullable(Long.class), anyMap())).thenReturn(List.of());
        ContentRetriever vector = vector(workflow, List.of(GRAPH));
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        workflow.continueChat(request(true), ignored -> List.of());
        verify(vector).retrieve(any());
        assertEquals(List.of(GRAPH), TraceStore.get("finalVectorTopK"));
    }

    @Test void legacyToggleUsesOnlyExistingVectorRead() {
        ChatWorkflow workflow = workflow();
        ReflectionTestUtils.setField(workflow, "ragOnlyHybridEnabled", false);
        HybridRetriever hybrid = mock(HybridRetriever.class);
        ContentRetriever vector = vector(workflow, List.of(GRAPH));
        ReflectionTestUtils.setField(workflow, "hybridRetriever", hybrid);
        workflow.continueChat(request(true), ignored -> List.of());
        verifyNoInteractions(hybrid);
        verify(vector).retrieve(any());
    }

    private static ChatWorkflow workflow() {
        Object fixture = ReflectionTestUtils.invokeMethod(ChatWorkflowFinalVerificationReleaseGateTest.class, "memoryHoldFixture");
        ChatWorkflow workflow = ReflectionTestUtils.invokeMethod(fixture, "workflow");
        ReflectionTestUtils.setField(workflow, "hybridTopK", 5);
        ReflectionTestUtils.setField(workflow, "ragOnlyHybridEnabled", true);
        ReflectionTestUtils.setField(workflow, "cancelFlags", new java.util.concurrent.ConcurrentHashMap<>());
        ReflectionTestUtils.setField(workflow, "disambiguationService", mock(com.example.lms.service.disambiguation.QueryDisambiguationService.class));
        ReflectionTestUtils.setField(workflow, "env", new org.springframework.mock.env.MockEnvironment());
        ReflectionTestUtils.setField(workflow, "rerankers", Map.of());
        for (String name : List.of("keepNBrief", "keepNStd", "keepNDeep", "keepNUltra"))
            ReflectionTestUtils.setField(workflow, name, 5);
        ReflectionTestUtils.setField(workflow, "rerankBackend", "embedding-model");
        return workflow;
    }

    private static ContentRetriever vector(ChatWorkflow workflow, List<Content> docs) {
        LangChainRAGService rag = mock(LangChainRAGService.class);
        ContentRetriever vector = mock(ContentRetriever.class);
        when(vector.retrieve(any())).thenReturn(docs);
        when(rag.asContentRetriever(nullable(String.class))).thenReturn(vector);
        ReflectionTestUtils.setField(workflow, "ragSvc", rag);
        return vector;
    }

    private static ChatRequestDto request(boolean rag) {
        return ChatRequestDto.builder().message("What relationship connects Aurora and Cedar in the supplied records?")
                .model("release-gate-recording-fake").maxTokens(256).mode("FACT").memoryMode("EPHEMERAL")
                .searchMode(SearchMode.AUTO).useWebSearch(false).useRag(rag).useVerification(false)
                .retrievalRequestIntent(new ChatRequestDto.RetrievalRequestIntent(false, rag)).build();
    }
}
