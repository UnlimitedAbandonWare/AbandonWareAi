package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import com.example.lms.service.embedding.DecoratingEmbeddingModel;
import com.example.lms.service.guard.VectorPoisonGuard;
import com.example.lms.vector.EmbeddingFingerprint;
import com.example.lms.vector.FingerprintedEmbedding;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.query.Query;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.boot.test.util.TestPropertyValues;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;

class LocalRetrievalQueryInstructionTest {
    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void cosineRerankReusesInstructedRetrievalQueryAndKeepsTheRelevantPassageFirst() {
        String query = "적용 중인 정책은 무엇인가요?";
        String instructed = "Instruct: Retrieve relevant passages\nQuery:" + query;
        String current = "현재 정책";
        String retired = "폐기된 정책";
        Embedding relevant = Embedding.from(new float[]{1, 0});
        Embedding relatedButRetired = Embedding.from(new float[]{0.6f, 0.8f});
        var requests = new ArrayList<List<String>>();
        EmbeddingModel delegate = segments -> {
            var texts = segments.stream().map(TextSegment::text).toList();
            requests.add(texts);
            return Response.from(texts.stream()
                    .map(text -> text.equals(instructed) || text.equals(current) ? relevant : relatedButRetired).toList());
        };
        var fp = EmbeddingFingerprint.laneView("ollama", "fixture-test", 2, null);
        EmbeddingModel model = new DecoratingEmbeddingModel(delegate, null, null, fp);
        var store = new InMemoryEmbeddingStore<TextSegment>();
        var metadata = Metadata.from(Map.of("sid", "fixture-session", "doc_type", "KB"));
        store.add(relevant, TextSegment.from(current, metadata));
        store.add(relatedButRetired, TextSegment.from(retired, metadata));
        try (var context = new AnnotationConfigApplicationContext()) {
            TestPropertyValues.of("embedding.provider=ollama", "embedding.api-lane.enabled=false",
                    "embedding.fallback.enabled=false", "embedding.ollama.retrieval-query-instruction=Retrieve relevant passages")
                    .applyTo(context);
            context.registerBean(LangChainRAGService.class, () -> new LangChainRAGService(model, store));
            context.registerBean(BiEncoderReranker.class, () -> newReranker(model));
            context.register(RetrievalQueryEmbedding.class, VectorPoisonGuard.class);
            context.refresh();
            var hits = context.getBean(LangChainRAGService.class).asContentRetriever("test")
                    .retrieve(QueryUtils.buildQuery(query, "fixture-session", List.of()));
            assertEquals(List.of(current, retired), hits.stream().map(c -> c.textSegment().text()).toList());
            var ranked = context.getBean(BiEncoderReranker.class).rerank(" " + query + " ", hits, 2);
            assertEquals(List.of(current, retired), ranked.stream().map(c -> c.textSegment().text()).toList());
        }
        assertEquals(List.of(List.of(instructed), List.of(current, retired)), requests);
    }

    @Test
    void differentProducersAtSameDimensionKeepTheRetrievalOrder() {
        var ollama = EmbeddingFingerprint.laneView("ollama", "fixture-local", 2, null);
        var openAi = EmbeddingFingerprint.laneView("openai", "fixture-api", 2, null);
        EmbeddingModel model = segments -> Response.from(segments.stream().<Embedding>map(segment -> {
            if (segment.text().equals("original first")) return new FingerprintedEmbedding(new float[]{0, 1}, openAi);
            if (segment.text().equals("original second")) return new FingerprintedEmbedding(new float[]{1, 0}, openAi);
            return new FingerprintedEmbedding(new float[]{1, 0}, ollama);
        }).toList());
        var candidates = List.of(Content.from("original first"), Content.from("original second"));
        assertEquals(candidates, newReranker(model).rerank("query", candidates, 2));
        assertEquals("embedding_space_mismatch", TraceStore.get("rerank.local.skipReason"));
    }

    private static BiEncoderReranker newReranker(EmbeddingModel model) {
        return new BiEncoderReranker(model, null, null, null, null, null, null, null);
    }

    @ParameterizedTest
    @CsvSource({"false, false, false, false, true", "true, false, false, false, false",
            "false, true, false, false, false", "false, false, true, false, false",
            "false, false, false, true, false"})
    void sharesOnlyTheExactLocalQueryWithoutFallback(boolean apiLane, boolean backup,
            boolean portFallback, boolean crossGpuFallback, boolean shares) {
        var formatter = new RetrievalQueryEmbedding("Retrieve evidence", "ollama", "",
                apiLane, backup, portFallback, crossGpuFallback);
        var inputs = new ArrayList<String>();
        EmbeddingModel model = new DecoratingEmbeddingModel(segments -> {
            inputs.addAll(segments.stream().map(TextSegment::text).toList());
            return Response.from(segments.stream().map(segment -> Embedding.from(new float[]{1, 0})).toList());
        }, null, null, EmbeddingFingerprint.laneView("ollama", "fixture-test", 2, null));
        String query = "원문 질의";
        String formatted = "Instruct: Retrieve evidence\nQuery:" + query;
        formatter.forRetrieval(model, query);
        formatter.forRetrieval(model, query);
        formatter.forRerank(model, query);
        assertEquals(shares ? List.of(formatted) : List.of(apiLane || backup ? query : formatted, query), inputs);
    }

    @Test
    void treatsLiteralInstructionTextAsPartOfTheRawQuery() {
        var formatter = new RetrievalQueryEmbedding("Retrieve evidence", "ollama", "", false, false, false, false);
        var inputs = new ArrayList<String>();
        EmbeddingModel model = segments -> {
            inputs.addAll(segments.stream().map(TextSegment::text).toList());
            return Response.from(List.of(Embedding.from(new float[]{1, 0})));
        };
        String prefix = "Instruct: Retrieve evidence\nQuery:";
        formatter.forRetrieval(model, prefix + "literal text");
        assertEquals(List.of(prefix + prefix + "literal text"), inputs);
    }

    @Test
    void localQueryCacheDistinguishesDifferentBytes() {
        var inputs = new ArrayList<String>();
        EmbeddingModel model = new DecoratingEmbeddingModel(segments -> {
            inputs.addAll(segments.stream().map(TextSegment::text).toList());
            return Response.from(List.of(Embedding.from(new float[]{1, 0})));
        }, null, null, EmbeddingFingerprint.laneView("ollama", "fixture-test", 2, null));
        model.embed("literal text");
        model.embed("literal text ");
        model.embed("literal text ");
        assertEquals(List.of("literal text", "literal text "), inputs);
    }

    @ParameterizedTest
    @CsvSource({"ollama, '', false, false, true", "ollama, '', true, false, false",
            "ollama, '', false, true, false", "openai, '', false, false, false",
            "'', ollama, false, false, true", "'', openai, false, false, false"})
    void appliesInstructionToLocalOnlyRetrievalQuery(String provider, String legacyProvider,
            boolean apiLane, boolean backup, boolean instructed) {
        String query = "Which passage explains the fixture?";
        String instruction = "Retrieve relevant passages";
        var inputs = new ArrayList<String>();
        Embedding vector = Embedding.from(new float[]{1f, 0f});
        EmbeddingModel model = segments -> Response.from(segments.stream().map(segment -> {
            inputs.add(segment.text());
            return vector;
        }).toList());
        var store = new InMemoryEmbeddingStore<TextSegment>();
        store.add(vector, TextSegment.from("Fixture passage"));
        try (var context = new AnnotationConfigApplicationContext()) {
            TestPropertyValues.of("embedding.provider=" + provider, "embeddings.provider=" + legacyProvider,
                    "embedding.api-lane.enabled=" + apiLane,
                    "embedding.fallback.enabled=" + backup, "embedding.ollama.retrieval-query-instruction=" + instruction)
                    .applyTo(context);
            context.registerBean(LangChainRAGService.class, () -> new LangChainRAGService(model, store));
            context.register(RetrievalQueryEmbedding.class);
            context.refresh();
            context.getBean(LangChainRAGService.class).asContentRetriever("test").retrieve(Query.from(query));
            model.embed(TextSegment.from("Fixture passage"));
        }
        assertEquals(instructed ? "Instruct: " + instruction + "\nQuery:" + query : query, inputs.get(0));
        assertEquals("Fixture passage", inputs.get(1));
    }
}
