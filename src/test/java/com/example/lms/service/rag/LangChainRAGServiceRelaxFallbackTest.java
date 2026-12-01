package com.example.lms.service.rag;

import com.example.lms.search.TraceStore;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.EmbeddingStore;
import dev.langchain4j.store.embedding.filter.Filter;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Arrays;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import static dev.langchain4j.store.embedding.filter.MetadataFilterBuilder.metadataKey;
import static org.junit.jupiter.api.Assertions.assertEquals;

class LangChainRAGServiceRelaxFallbackTest {
    @AfterEach void clearTrace() { TraceStore.clear(); }

    @Test void parallelEmptyDocRelaxationKeepsStrictEvidence() throws Exception {
        var strict = List.of(match("strict"));
        assertEquals(strict, execute(true, false, strict, List.of()), "empty doc relaxation must not erase strict evidence");
    }

    @Test void serialEmptyDocRelaxationKeepsStrictEvidence() throws Exception {
        var strict = List.of(match("strict"));
        assertEquals(strict, execute(false, false, strict, List.of()), "serial doc relaxation must retain strict evidence");
    }

    @Test void parallelEmptyScopeRelaxationKeepsStrictEvidence() throws Exception {
        var strict = List.of(match("strict"));
        assertEquals(strict, execute(true, true, strict, List.of()), "empty scope relaxation must not erase strict evidence");
    }

    @Test void serialEmptyScopeRelaxationKeepsStrictEvidence() throws Exception {
        var strict = List.of(match("strict"));
        assertEquals(strict, execute(false, true, strict, List.of()), "serial scope relaxation must retain strict evidence");
    }

    @Test void nonemptyRelaxationStillReplacesEarlierMatchesInOrder() throws Exception {
        var strict = List.of(match("strict"));
        var relaxed = List.of(match("broader-first"), match("broader-second"));
        for (boolean parallel : List.of(false, true)) {
            assertEquals(relaxed, execute(parallel, false, strict, relaxed), "nonempty relaxation order is preserved");
        }
    }

    @Test void emptyPrimaryAndRelaxationRemainEmpty() throws Exception {
        for (boolean parallel : List.of(false, true)) {
            assertEquals(List.of(), execute(parallel, false, List.of(), List.of()), "genuinely empty search stays empty");
        }
    }

    @Test void emptyPrimaryCanUseNonemptyRelaxation() throws Exception {
        var relaxed = List.of(match("recovered"));
        for (boolean parallel : List.of(false, true)) {
            assertEquals(relaxed, execute(parallel, false, List.of(), relaxed), "normal recovery remains enabled");
        }
    }

    @SuppressWarnings("unchecked")
    private static List<EmbeddingMatch<TextSegment>> execute(boolean parallel, boolean scope,
            List<EmbeddingMatch<TextSegment>> strictMatches, List<EmbeddingMatch<TextSegment>> relaxedMatches) throws Exception {
        Embedding embedding = Embedding.from(new float[] {1.0f});
        Filter sid = metadataKey("sid").isEqualTo("synthetic-session");
        Filter typed = sid.and(metadataKey("doc_type").isEqualTo("KB"));
        Filter strictFilter = scope ? typed.and(metadataKey("scope_anchor_key").isEqualTo("alpha")) : typed;
        var strict = EmbeddingSearchRequest.builder().queryEmbedding(embedding).maxResults(5).minScore(0.6).filter(strictFilter).build();
        var relaxed = EmbeddingSearchRequest.builder().queryEmbedding(embedding).maxResults(5).minScore(0.6).filter(scope ? typed : sid).build();
        var responses = new IdentityHashMap<EmbeddingSearchRequest, EmbeddingSearchResult<TextSegment>>();
        responses.put(strict, new EmbeddingSearchResult<>(strictMatches));
        responses.put(relaxed, new EmbeddingSearchResult<>(relaxedMatches));
        AtomicInteger calls = new AtomicInteger();
        EmbeddingStore<TextSegment> store = (EmbeddingStore<TextSegment>) Proxy.newProxyInstance(
                EmbeddingStore.class.getClassLoader(), new Class<?>[] {EmbeddingStore.class}, (proxy, method, args) -> {
                    if (method.getName().equals("search")) {
                        calls.incrementAndGet();
                        return responses.get((EmbeddingSearchRequest) args[0]);
                    }
                    throw new UnsupportedOperationException("focused search-only store");
                });
        LangChainRAGService service = new LangChainRAGService(null, store);
        set(service, "docTypeFilterMinMatches", 2);
        set(service, "scopeFilterMinMatches", 2);
        set(service, "vectorBudgetMs", 800L);
        set(service, "vectorZeroDedupMs", 30000L);
        try {
            String name = parallel ? "searchVectorCandidates" : "searchVectorCandidatesSerial";
            Method search = Arrays.stream(LangChainRAGService.class.getDeclaredMethods())
                    .filter(method -> method.getName().equals(name)).findFirst().orElseThrow();
            search.setAccessible(true);
            var observationType = Arrays.stream(LangChainRAGService.class.getDeclaredClasses())
                    .filter(type -> type.getSimpleName().equals("VectorRetrievalObservation")).findFirst().orElseThrow();
            var observationConstructor = observationType.getDeclaredConstructor();
            observationConstructor.setAccessible(true);
            Object observation = observationConstructor.newInstance();
            var output = (List<EmbeddingMatch<TextSegment>>) search.invoke(service, strict,
                    scope ? relaxed : null, scope ? null : relaxed, null, observation);
            assertEquals(2, calls.get(), "primary and one requested relaxation must execute");
            return output;
        } finally {
            service.shutdownVectorBudgetExecutor();
        }
    }

    private static void set(Object target, String name, Object value) throws Exception {
        var field = target.getClass().getDeclaredField(name);
        field.setAccessible(true);
        field.set(target, value);
    }

    private static EmbeddingMatch<TextSegment> match(String id) {
        return new EmbeddingMatch<>(0.9d, id, null, TextSegment.from("synthetic " + id + " evidence"));
    }
}
