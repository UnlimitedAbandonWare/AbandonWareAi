package com.example.lms.service.rag.handler;

import com.example.lms.domain.ChatSession;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.strategy.RetrievalOrderService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import dev.langchain4j.rag.query.Query;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class DynamicRetrievalParallelAndDedupeTest {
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
    void graphRouteActivatesKgAndVectorInParallel() {
        ContentRetriever vector = mock(ContentRetriever.class);
        when(rag.asContentRetriever(any())).thenReturn(vector);
        CountDownLatch started = new CountDownLatch(2);
        AtomicBoolean kgOverlapped = new AtomicBoolean(false);
        AtomicBoolean vectorOverlapped = new AtomicBoolean(false);
        when(graph.retrieve(any())).thenAnswer(invocation -> overlappingDocuments(started, kgOverlapped,
                "https://example.org/graph", "Graph evidence connects the power module to the heat sink."));
        when(vector.retrieve(any())).thenAnswer(invocation -> overlappingDocuments(started, vectorOverlapped,
                "https://example.org/vector", "Vector evidence describes thermal limits under load."));

        var query = QueryUtils.buildQuery("multi-hop cooling dependency", Map.of(
                "rag.dynamic.route", "GRAPH_RAG",
                "retrieval.kg.enabled", true,
                "allowWeb", false,
                "enableSelfAsk", false,
                "enableAnalyze", false));
        assertThat(RetrievalOrderService.graphEnabled(QueryUtils.metadata(query))).isTrue();

        chain.handle(query, new ArrayList<>());

        assertThat(kgOverlapped.get()).isTrue();
        assertThat(vectorOverlapped.get()).isTrue();
        verify(graph, times(1)).retrieve(any());
        verify(vector, times(1)).retrieve(any());
        verify(web, never()).retrieve(any());
        assertThat(TraceStore.get("rag.dynamic.kgActivated")).isEqualTo(true);
        assertThat(TraceStore.get("rag.dynamic.kgReason")).isEqualTo("enabled_by_request");
        assertThat(TraceStore.get("rag.dynamic.earlyStopped")).isEqualTo(false);
        assertThat(restoredOrders()).isEqualTo(List.of(Map.of(
                "origin", "order_service",
                "plan", List.of("KG", "VECTOR"),
                "handlerStarts", List.of("KG", "VECTOR"),
                "earlyStopped", false)));
    }

    @Test
    void liteRouteSkipsKgAndStopsAfterSufficientWebEvidence() {
        var query = QueryUtils.buildQuery("circuit board cooling", Map.of(
                "rag.dynamic.route", "LITE_RAG",
                "retrieval.earlyStop.enabled", true,
                "retrieval.order", List.of("kg", "web", "vector"),
                "enableSelfAsk", false,
                "enableAnalyze", false));
        assertThat(RetrievalOrderService.graphEnabled(QueryUtils.metadata(query))).isFalse();
        when(web.retrieve(any())).thenReturn(List.of(
                document("https://example.org/design",
                        "Circuit board cooling uses a passive copper heat sink under the power module."),
                document("https://example.net/air",
                        "Circuit board cooling uses forced air ducts to limit temperatures under load.")));

        chain.handle(query, new ArrayList<>());

        verify(web, times(1)).retrieve(any());
        verify(graph, never()).retrieve(any());
        verify(rag, never()).asContentRetriever(any());
        assertThat(TraceStore.get("rag.dynamic.kgActivated")).isEqualTo(false);
        assertThat(TraceStore.get("rag.dynamic.kgReason")).isEqualTo("disabled_by_request");
        assertThat(TraceStore.get("rag.dynamic.earlyStopped")).isEqualTo(true);
        assertThat(restoredOrders()).isEqualTo(List.of(Map.of(
                "origin", "explicit_override",
                "plan", List.of("WEB", "VECTOR"),
                "handlerStarts", List.of("WEB"),
                "earlyStopped", true)));
    }

    @Test
    void duplicatePlanEntriesInvokeEachSourceHandlerOnce() {
        ContentRetriever vector = mock(ContentRetriever.class);
        when(rag.asContentRetriever(any())).thenReturn(vector);
        when(graph.retrieve(any())).thenReturn(List.of());
        when(web.retrieve(any())).thenReturn(List.of());
        when(vector.retrieve(any())).thenReturn(List.of());

        var query = QueryUtils.buildQuery("deduplicate handler plan", Map.of(
                "rag.dynamic.route", "GRAPH_RAG",
                "retrieval.kg.enabled", true,
                "retrieval.order", List.of("kg", "web", "vector", "kg", "web", "vector"),
                "enableSelfAsk", false,
                "enableAnalyze", false));
        chain.handle(query, new ArrayList<>());

        verify(graph, times(1)).retrieve(any());
        verify(web, times(1)).retrieve(any());
        verify(vector, times(1)).retrieve(any());
        assertThat(restoredOrders()).isEqualTo(List.of(Map.of(
                "origin", "explicit_override",
                "plan", List.of("KG", "WEB", "VECTOR"),
                "handlerStarts", List.of("KG", "WEB", "VECTOR"),
                "earlyStopped", false)));
    }

    @Test
    void duplicateDocumentsAcrossKgAndVectorAreFusedOnce() {
        ReflectionTestUtils.setField(chain, "topK", 5);
        ContentRetriever vector = mock(ContentRetriever.class);
        when(rag.asContentRetriever(any())).thenReturn(vector);
        when(graph.retrieve(any())).thenReturn(List.of(
                document("https://example.org/cooling", "Graph lane shares the same cooling evidence.")));
        when(vector.retrieve(any())).thenReturn(List.of(
                document("https://example.org/cooling", "Vector lane shares the same cooling evidence.")));

        var query = QueryUtils.buildQuery("duplicate evidence across handlers", Map.of(
                "rag.dynamic.route", "GRAPH_RAG",
                "retrieval.kg.enabled", true,
                "allowWeb", false,
                "enableSelfAsk", false,
                "enableAnalyze", false));
        List<Content> accumulator = new ArrayList<>();
        chain.handle(query, accumulator);

        verify(graph, times(1)).retrieve(any());
        verify(vector, times(1)).retrieve(any());
        assertThat(accumulator).hasSize(1);
        assertThat(TraceStore.get("rrf.input.count")).isEqualTo(2);
        assertThat(TraceStore.get("rrf.output.count")).isEqualTo(1);
    }

    @Test
    void graphScopeIsVisibleOnlyToMatchingSessionQueries() {
        ChatSession session = new ChatSession();
        session.setId(5101L);
        session.setOwnerKey("dynamic-chain-scope-owner");
        GeneralGraphScope scope = GeneralGraphScope.authorize(session, null, session.getOwnerKey()).orElseThrow();
        when(graph.retrieve(any())).thenReturn(List.of());

        var matching = scopedGraphQuery("private graph lookup", 5101L, scope);
        var foreign = scopedGraphQuery("private graph lookup", 5202L, scope);
        chain.handle(matching, new ArrayList<>());
        chain.handle(foreign, new ArrayList<>());

        ArgumentCaptor<Query> queries = ArgumentCaptor.forClass(Query.class);
        verify(graph, times(2)).retrieve(queries.capture());
        var matchingScope = QueryUtils.generalGraphScope(queries.getAllValues().get(0));
        assertThat(matchingScope).isPresent();
        assertThat(matchingScope.orElseThrow()).isSameAs(scope);
        assertThat(QueryUtils.generalGraphScope(queries.getAllValues().get(1))).isNotPresent();
    }

    private static Query scopedGraphQuery(String text, long sessionId, GeneralGraphScope scope) {
        return QueryUtils.buildQuery(text, sessionId, null, Map.of(
                GeneralGraphScope.METADATA_KEY, scope,
                "rag.dynamic.route", "GRAPH_RAG",
                "retrieval.kg.enabled", true,
                "allowWeb", false,
                "retrieval.vector.enabled", false,
                "enableSelfAsk", false,
                "enableAnalyze", false));
    }

    private static List<Content> overlappingDocuments(CountDownLatch started, AtomicBoolean overlapped,
                                                      String url, String body) {
        started.countDown();
        try {
            overlapped.set(started.await(2, TimeUnit.SECONDS));
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
        return List.of(document(url, body));
    }

    private static Object restoredOrders() {
        var receipt = AnswerExecutionTrace.capture(TraceStore.getAll(), null, true, 1L);
        return AnswerExecutionTrace.decode(receipt.encode()).facts().get("retrieval.order.executions");
    }

    private static Content document(String url, String body) {
        return Content.from(TextSegment.from(body, Metadata.from(Map.of("url", url))));
    }
}
