package com.example.lms.service.rag.handler;

import com.example.lms.search.TraceStore;
import com.example.lms.service.config.HyperparameterService;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.strategy.RetrievalOrderService;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;
import dev.langchain4j.rag.query.Query;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.ArrayList;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

class DynamicRetrievalSourceWeightsTest {
    @AfterEach void clearTrace() { TraceStore.clear(); }

    @Test void emptyWebDoesNotMoveVectorOrGraphWeightSlots() {
        var hp = mock(HyperparameterService.class);
        when(hp.getDouble("ce")).thenReturn(3.0);
        when(hp.getDouble("bm25")).thenReturn(0.2);
        when(hp.getDouble("sem")).thenReturn(1.0);
        var realFuser = new WeightedReciprocalRankFuser(60, hp, "");
        var fuser = spy(realFuser);
        var vector = Content.from(TextSegment.from("synthetic vector evidence"));
        var graph = Content.from(TextSegment.from("synthetic graph evidence"));
        var rag = mock(LangChainRAGService.class);
        var retriever = mock(ContentRetriever.class);
        when(rag.asContentRetriever(anyString())).thenReturn(retriever);
        when(retriever.retrieve(any())).thenReturn(List.of(vector));
        var kg = mock(KnowledgeGraphHandler.class);
        when(kg.retrieve(any())).thenReturn(List.of(graph));
        var order = mock(RetrievalOrderService.class);
        when(order.decideOrder(anyString())).thenReturn(List.of(
                RetrievalOrderService.Source.WEB, RetrievalOrderService.Source.VECTOR,
                RetrievalOrderService.Source.KG));
        var chain = new DynamicRetrievalHandlerChain(null, null, null, null, null,
                null, null, null, null, null, null, null, null, null, null);
        ReflectionTestUtils.setField(chain, "rag", rag);
        ReflectionTestUtils.setField(chain, "kg", kg);
        ReflectionTestUtils.setField(chain, "orderService", order);
        ReflectionTestUtils.setField(chain, "fuser", fuser);
        ReflectionTestUtils.setField(chain, "pineconeIndexName", "synthetic");
        ReflectionTestUtils.setField(chain, "topK", 10);
        ReflectionTestUtils.setField(chain, "diversityEnabled", false);
        chain.handle(Query.from("synthetic retrieval question"), new ArrayList<>());

        @SuppressWarnings({"unchecked", "rawtypes"})
        var lists = (org.mockito.ArgumentCaptor<List<List<Content>>>) (Object)
                org.mockito.ArgumentCaptor.forClass(List.class);
        verify(fuser, atLeastOnce()).fuse(lists.capture(), eq(10));
        var input = lists.getAllValues().get(0);
        assertEquals(List.of(List.of(), List.of(vector), List.of(graph)), input,
                "Empty WEB must retain its positional weight slot");
        assertEquals(List.of(graph, vector), realFuser.fuse(input, 10),
                "KG sem=1 must outrank VECTOR bm25=0.2 even when WEB is empty");
    }
}
