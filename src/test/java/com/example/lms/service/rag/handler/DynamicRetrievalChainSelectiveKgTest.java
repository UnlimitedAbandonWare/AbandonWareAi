package com.example.lms.service.rag.handler;

import com.example.lms.config.RetrieverChainConfig;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.strategy.RetrievalOrderService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

class DynamicRetrievalChainSelectiveKgTest {
    private final WebSearchRetriever web = mock(WebSearchRetriever.class);
    private final KnowledgeGraphHandler graph = mock(KnowledgeGraphHandler.class);
    private final LangChainRAGService rag = mock(LangChainRAGService.class);
    private final DynamicRetrievalHandlerChain chain = new DynamicRetrievalHandlerChain(
            null, null, null, null, web, null, rag, null, null, graph,
            new RetrievalOrderService(), new WeightedReciprocalRankFuser(60, null, ""), null, null, null);

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void disablesGraphBeforeDynamicAndFixedDelegatesAndStopsAfterIndependentEvidence() {
        var query = QueryUtils.buildQuery("circuit board cooling", Map.of(
                "rag.dynamic.route", "LITE_RAG", "retrieval.kg.enabled", "false",
                "retrieval.earlyStop.enabled", "true", "retrieval.order", List.of("kg", "web", "vector")));
        when(web.retrieve(any())).thenReturn(List.of(
                document("https://example.org/design", "Circuit board cooling uses a passive copper heat sink under the power module."),
                document("https://example.net/air", "Circuit board cooling uses forced air ducts to limit temperatures under load.")));
        chain.handle(query, new ArrayList<>());
        verify(graph, never()).retrieve(any());
        verify(rag, never()).asContentRetriever(any());
        assertThat(TraceStore.get("rag.dynamic.earlyStopped")).isEqualTo(true);
        assertThat(TraceStore.get("rag.dynamic.kgActivated")).isEqualTo(false);
        assertThat(restoredOrders()).isEqualTo(List.of(Map.of(
                "origin", "explicit_override", "plan", List.of("WEB", "VECTOR"),
                "handlerStarts", List.of("WEB"), "earlyStopped", true)));
        new KnowledgeGraphRetrievalHandler(graph).handle(query, new ArrayList<>());
        verify(graph, never()).retrieve(any());
    }

    @Test
    void graphRouteRunsPlannedWebEvenWhenEarlyStopFlagIsTrue() {
        var query = QueryUtils.buildQuery("circuit board cooling", Map.of(
                "rag.dynamic.route", "GRAPH_RAG", "retrieval.kg.enabled", true,
                "retrieval.earlyStop.enabled", true, "retrieval.vector.enabled", false));
        when(graph.retrieve(any())).thenReturn(List.of(
                document("https://example.org/design", "Circuit board cooling uses a passive copper heat sink under the power module."),
                document("https://example.net/air", "Circuit board cooling uses forced air ducts to limit temperatures under load.")));
        chain.handle(query, new ArrayList<>());
        var execution = inOrder(graph, web);
        execution.verify(graph).retrieve(any());
        execution.verify(web).retrieve(any());
        assertThat(TraceStore.get("rag.dynamic.kgActivated")).isEqualTo(true);
        assertThat(TraceStore.get("rag.dynamic.earlyStopped")).isEqualTo(false);
        assertThat(restoredOrders()).isEqualTo(List.of(Map.of(
                "origin", "order_service", "plan", List.of("KG", "WEB"),
                "handlerStarts", List.of("KG", "WEB"), "earlyStopped", false)));
    }

    @Test
    void keepsSeparateDispatchReceiptsAndRejectsInvalidOrPrivateTraceFields() {
        var query = QueryUtils.buildQuery("circuit board cooling", Map.of(
                "rag.dynamic.route", "GRAPH_RAG", "retrieval.kg.enabled", true,
                "retrieval.order", List.of("kg", "vector", "web"), "allowWeb", false, "allowRag", false));
        chain.handle(query, new ArrayList<>());
        chain.handle(query, new ArrayList<>());
        TraceStore.append("retrieval.order.executions", Map.of(
                "origin", "order_service", "plan", List.of("WEB", "KG"),
                "handlerStarts", List.of("KG", "WEB"), "earlyStopped", false));
        TraceStore.append("retrieval.order.executions", Map.of(
                "origin", "order_service", "plan", List.of("WEB"),
                "handlerStarts", List.of("WEB"), "earlyStopped", true));
        TraceStore.append("retrieval.order.executions", Map.of(
                "origin", "fixed_chain", "plan", List.of("WEB", "KG", "VECTOR"),
                "handlerStarts", List.of("WEB"), "earlyStopped", true));
        TraceStore.append("retrieval.order.executions", Map.of(
                "origin", "fixed_chain", "plan", List.of("VECTOR"),
                "handlerStarts", List.of("VECTOR"), "earlyStopped", false));
        TraceStore.append("retrieval.order.executions", Map.of(
                "origin", "default_fallback", "plan", List.of("WEB"), "handlerStarts", List.of("WEB"),
                "earlyStopped", false, "privateField", "redacted-only"));
        Map<String, Object> skipped = Map.of("origin", "explicit_override", "plan", List.of(),
                "handlerStarts", List.of(), "earlyStopped", false);
        assertThat(restoredOrders()).isEqualTo(List.of(skipped, skipped, Map.of(
                "origin", "default_fallback", "plan", List.of("WEB"),
                "handlerStarts", List.of("WEB"), "earlyStopped", false)));
        verifyNoInteractions(graph, web, rag);
        TraceStore.clear();
        assertThat(restoredOrders()).isNull();
    }

    @Test
    @SuppressWarnings("unchecked")
    void configuredFixedChainRecordsOnlyEnabledAndAvailableRetrievers() {
        var fixed = new RetrieverChainConfig().retrievalHandler(null, mock(ObjectProvider.class),
                null, null, null, null, web, rag, new EvidenceRepairHandler(web, null, "", ""),
                null, graph, null, null, null, "", 12000, "fixed");
        var vector = mock(dev.langchain4j.rag.content.retriever.ContentRetriever.class);
        when(rag.asContentRetriever("")).thenReturn(vector).thenReturn(null);
        var query = QueryUtils.buildQuery("circuit board cooling", Map.of(
                "rag.dynamic.route", "LITE_RAG", "retrieval.kg.enabled", false,
                "allowWeb", false, "enableSelfAsk", false, "enableAnalyze", false));
        fixed.handle(query, new ArrayList<>());
        fixed.handle(query, new ArrayList<>());
        assertThat(restoredOrders()).isEqualTo(List.of(
                Map.of("origin", "fixed_chain", "plan", List.of("WEB", "KG", "VECTOR"),
                        "handlerStarts", List.of("VECTOR"), "earlyStopped", false),
                Map.of("origin", "fixed_chain", "plan", List.of("WEB", "KG", "VECTOR"),
                        "handlerStarts", List.of(), "earlyStopped", false)));
        verify(vector).retrieve(any());
        verifyNoInteractions(graph, web);
    }

    @Test
    void unavailableDynamicVectorBackendDoesNotCountAsAnInvocation() {
        var query = QueryUtils.buildQuery("circuit board cooling", Map.of(
                "rag.dynamic.route", "LITE_RAG", "retrieval.kg.enabled", false, "allowWeb", false));
        chain.handle(query, new ArrayList<>());
        assertThat(restoredOrders()).isEqualTo(List.of(Map.of(
                "origin", "order_service", "plan", List.of("VECTOR"),
                "handlerStarts", List.of(), "earlyStopped", false)));
        verify(rag).asContentRetriever(any());
        verifyNoInteractions(web, graph);
    }

    private static Object restoredOrders() {
        var receipt = AnswerExecutionTrace.capture(TraceStore.getAll(), null, true, 1L);
        return AnswerExecutionTrace.decode(receipt.encode()).facts().get("retrieval.order.executions");
    }

    private static Content document(String url, String body) {
        return Content.from(TextSegment.from(body, Metadata.from(Map.of("url", url))));
    }
}
