package com.example.lms.service.rag.handler;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.WebSearchRetriever;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.service.rag.retriever.OcrRetriever;
import com.example.lms.strategy.RetrievalOrderService;
import com.example.lms.strategy.RetrievalOrderService.Source;
import com.example.lms.uaw.thumbnail.UawThumbnailProperties;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class DynamicRetrievalStageFocusedTest {
    private final Query query = Query.from("synthetic evidence");
    private final Content webHit = Content.from("web candidate");
    private final Content thumbnailHit = Content.from("thumbnail candidate");
    private final Content vectorHit = Content.from("vector candidate");

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void optionalFailureIsCorrelatedWithoutMarkingCoreVectorFailed() {
        var events = retrieve(false);
        assertThat(events.get(0)).containsEntry("stageName", "web").containsEntry("status", "completed");
        assertThat(events.get(2)).containsEntry("stageName", "kg").containsEntry("status", "skipped");
        assertThat(events.get(1)).containsEntry("stageName", "vector").containsEntry("status", "completed")
                .containsEntry("outCount", 2).containsEntry("auxiliaryFailures", List.of("ocr"));
        assertThat(TraceStore.get("chain.steps.failed")).isNull();
    }

    @Test
    void coreFailureKeepsThumbnailAndOneFailedTerminalEvent() {
        var event = retrieve(true).get(1);
        assertThat(event).containsEntry("stageName", "vector").containsEntry("status", "failed")
                .containsEntry("outCount", 1).containsEntry("auxiliaryFailures", List.of("ocr"));
        assertThat(TraceStore.get("chain.steps.failed")).isEqualTo(1L);
    }

    @Test
    void startsCurrentHybridWebBeforeLocalEvidenceCompletes() {
        runHybrid(true);
    }

    @Test
    void blocksHybridWebWhenRequestDisallowsIt() {
        runHybrid(false);
    }

    private void runHybrid(boolean allowWeb) {
        var started = new CountDownLatch(1);
        var bothLocalSawWeb = new CountDownLatch(2);
        var web = mock(WebSearchRetriever.class);
        when(web.retrieve(any(Query.class))).thenAnswer(call -> {
            started.countDown();
            return List.of(webHit);
        });
        var rag = mock(LangChainRAGService.class);
        when(rag.asContentRetriever("synthetic")).thenReturn(ignored -> {
            if (sawWebStart(started, allowWeb)) bothLocalSawWeb.countDown();
            return List.of(vectorHit);
        });
        var kg = mock(KnowledgeGraphHandler.class);
        when(kg.retrieve(any(Query.class))).thenAnswer(call -> {
            if (sawWebStart(started, allowWeb)) bothLocalSawWeb.countDown();
            return List.of(Content.from("graph candidate"));
        });
        var chain = new DynamicRetrievalHandlerChain(null, null, null, null, web, null, rag, null,
                null, kg, new RetrievalOrderService(), new WeightedReciprocalRankFuser(60, null, ""), null, null, null);
        ReflectionTestUtils.setField(chain, "topK", 8);
        ReflectionTestUtils.setField(chain, "pineconeIndexName", "synthetic");
        var query = QueryUtils.buildQuery("Find the latest official evidence and verify each dependency between Alpha, Beta, and Gamma.",
                1L, List.of(), Map.of("rag.dynamic.route", "HYBRID_AGENTIC_RAG", "allowWeb", allowWeb,
                        "enableSelfAsk", false, "enableAnalyze", false));
        var contents = new ArrayList<Content>();
        chain.handle(query, contents);
        assertThat(contents).hasSize(allowWeb ? 3 : 2);
        if (allowWeb) {
            verify(web).retrieve(any(Query.class));
            assertThat(bothLocalSawWeb.getCount()).isZero();
        } else {
            verify(web, never()).retrieve(any(Query.class));
        }
    }

    private static boolean sawWebStart(CountDownLatch started, boolean allowWeb) {
        if (!allowWeb) return false;
        try {
            return started.await(250, TimeUnit.MILLISECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new java.util.concurrent.CancellationException();
        }
    }

    private List<Map<String, Object>> retrieve(boolean coreFails) {
        var order = mock(RetrievalOrderService.class);
        when(order.decideOrder(query.text())).thenReturn(List.of(Source.WEB, Source.VECTOR, Source.KG));
        var web = mock(WebSearchRetriever.class);
        when(web.retrieve(any(Query.class))).thenReturn(List.of(webHit));
        var rag = mock(LangChainRAGService.class);
        var thumbnail = new UawThumbnailProperties();
        thumbnail.setRecallEnabled(true);
        thumbnail.setRecallTopK(1);
        when(rag.retrieveGlobalKbDomain(query, thumbnail.getKnowledgeDomain(), thumbnail.getRecallTopK(),
                thumbnail.getRecallMinScore(), thumbnail.getRecallPoolK())).thenReturn(List.of(thumbnailHit));
        when(rag.asContentRetriever("synthetic")).thenReturn(ignored -> {
            if (coreFails) throw new IllegalStateException("synthetic vector failure");
            return List.of(vectorHit);
        });
        var ocr = mock(OcrRetriever.class);
        when(ocr.retrieve(any(Query.class))).thenThrow(new IllegalStateException("synthetic OCR failure"));
        var fuser = mock(WeightedReciprocalRankFuser.class);
        var vectors = coreFails ? List.of(thumbnailHit) : List.of(thumbnailHit, vectorHit);
        List<List<Content>> inputs = List.of(List.of(webHit), vectors, List.of());
        when(fuser.fuse(inputs, 4)).thenReturn(vectors);
        var chain = new DynamicRetrievalHandlerChain(null, null, null, null, web, null,
                rag, null, null, null, order, fuser, null, null, thumbnail);
        ReflectionTestUtils.setField(chain, "topK", 4);
        ReflectionTestUtils.setField(chain, "pineconeIndexName", "synthetic");
        ReflectionTestUtils.setField(chain, "ocrEnabled", true);
        ReflectionTestUtils.setField(chain, "ocrRetriever", ocr);

        List<Content> accumulator = new ArrayList<>();
        chain.handle(query, accumulator);

        verify(fuser).fuse(inputs, 4);
        assertThat(accumulator).containsExactlyElementsOf(vectors);
        @SuppressWarnings("unchecked")
        var events = (List<Map<String, Object>>) TraceStore.get("retrieval.stage.events");
        assertThat(events).hasSize(3);
        return events;
    }
}
