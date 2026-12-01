package com.example.lms.service.rag.handler;

import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.LangChainRAGService;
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
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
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
