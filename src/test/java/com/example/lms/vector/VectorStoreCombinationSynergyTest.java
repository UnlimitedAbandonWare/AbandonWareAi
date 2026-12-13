package com.example.lms.vector;

import com.abandonware.ai.addons.budget.TimeBudget;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.VectorMetaKeys;
import com.example.lms.service.embedding.DecoratingEmbeddingModel;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.rag.LangChainRAGService;
import com.example.lms.service.rag.QueryUtils;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.vector.DocumentChunkingService;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.EmbeddingMatch;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.EmbeddingSearchResult;
import dev.langchain4j.store.embedding.EmbeddingStore;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class VectorStoreCombinationSynergyTest {

    private static final EmbeddingFingerprint TEST_FP =
            EmbeddingFingerprint.laneView("openai", "text-embedding-3-small", 4, null);
    private static final EmbeddingFingerprint OTHER_FP =
            EmbeddingFingerprint.laneView("ollama", "qwen3-embedding:4b", 4, null);

    @AfterEach
    void cleanup() {
        TraceStore.clear();
        TimeBudgetContext.clear();
    }

    @Test
    void tiedResultsFollowStoreOrderEvenWhenTheSecondStoreFinishesFirst() {
        var vector = Embedding.from(new float[] {1, 0, 0, 0});
        var primary = new InMemoryEmbeddingStore<TextSegment>();
        var secondary = new InMemoryEmbeddingStore<TextSegment>();
        primary.add(vector, TextSegment.from("primary passage"));
        secondary.add(vector, TextSegment.from("secondary passage"));
        for (long delay : List.of(0L, 80L)) {
            var store = new FederatedEmbeddingStore(List.of(
                    new FederatedEmbeddingStore.NamedStore("z", new DelayedStore(primary, delay, new AtomicInteger())),
                    new FederatedEmbeddingStore.NamedStore("a", new DelayedStore(secondary, 80L - delay, new AtomicInteger()))),
                    new TopicRoutingSettings(Map.of("default", Map.of("z", 1.0d, "a", 1.0d)), 1), 2_000L, 2);
            try {
                var hits = store.search(EmbeddingSearchRequest.builder()
                        .queryEmbedding(vector).maxResults(2).minScore(0.0).build()).matches();
                assertEquals(List.of("primary passage", "secondary passage"),
                        hits.stream().map(hit -> hit.embedded().text()).toList());
            } finally {
                store.shutdownPool();
            }
        }
    }

    @Test
    void stagedFilterRelaxationRecoversLegacySegmentsThroughFederatedStoreWithoutSemaphoreSelfCollision() {
        AtomicInteger searchCalls = new AtomicInteger();
        var rawStore = new InMemoryEmbeddingStore<TextSegment>();
        EmbeddingStore<TextSegment> delayedStore = new DelayedStore(rawStore, 15L, searchCalls);
        var fpStore = new FingerprintAwareEmbeddingStore(delayedStore, TEST_FP);
        var federated = new FederatedEmbeddingStore(
                List.of(new FederatedEmbeddingStore.NamedStore("primary", fpStore)),
                new TopicRoutingSettings(Map.of("default", Map.of("primary", 1.0d)), 1),
                2_000L,
                2);
        try {
            var model = new DecoratingEmbeddingModel(fixedModel(TEST_FP), null, Duration.ofMinutes(5), TEST_FP);
            var rag = newRagService(model, federated);

            // Seed legacy segments whose doc_type is OUTSIDE allowed KB,MEMORY,LEGACY so strict filter finds 0,
            // requiring docType relaxation while keeping sid isolation.
            fpStore.add(
                    new FingerprintedEmbedding(new float[] { 1, 0, 0, 0 }, TEST_FP),
                    TextSegment.from("Legacy vector note alpha", Metadata.from(Map.of(
                            VectorMetaKeys.META_SID, "__PRIVATE__",
                            VectorMetaKeys.META_DOC_TYPE, "ARCHIVE",
                            "source_url", "https://docs.example.org/legacy-alpha"))));
            fpStore.add(
                    new FingerprintedEmbedding(new float[] { 0.98f, 0.02f, 0, 0 }, TEST_FP),
                    TextSegment.from("Legacy vector note beta", Metadata.from(Map.of(
                            VectorMetaKeys.META_SID, "__PRIVATE__",
                            VectorMetaKeys.META_DOC_TYPE, "ARCHIVE",
                            "source_url", "https://docs.example.org/legacy-beta"))));

            var query = QueryUtils.buildQuery("legacy vector note", Map.of(
                    LangChainRAGService.META_SID, "__PRIVATE__",
                    "vecTopK", 2,
                    "vecBudgetMs", 2_000L));
            List<Content> contents = rag.asContentRetriever("default").retrieve(query);

            assertEquals(2, contents.size());
            assertEquals(Boolean.TRUE, TraceStore.get("vector.docTypeFilter.relaxed"));
            assertEquals(2, searchCalls.get(), "expected 1 strict + 1 relaxed query without self-collision");
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> executions =
                    (List<Map<String, Object>>) TraceStore.get("vector.retrieval.executions.v1");
            assertEquals(1, executions.size());
            assertEquals("OK", executions.get(0).get("outcome"));
            assertNull(TraceStore.get("vector.budget.exceeded"));
        } finally {
            federated.shutdownPool();
        }
    }

    @Test
    void primaryFilterSufficiencyShortCircuitsRedundantRelaxationStoreCalls() {
        AtomicInteger searchCalls = new AtomicInteger();
        var rawStore = new InMemoryEmbeddingStore<TextSegment>();
        EmbeddingStore<TextSegment> delayedStore = new DelayedStore(rawStore, 10L, searchCalls);
        var fpStore = new FingerprintAwareEmbeddingStore(delayedStore, TEST_FP);
        var federated = new FederatedEmbeddingStore(
                List.of(new FederatedEmbeddingStore.NamedStore("primary", fpStore)),
                new TopicRoutingSettings(Map.of("default", Map.of("primary", 1.0d)), 1),
                2_000L,
                2);
        try {
            var model = new DecoratingEmbeddingModel(fixedModel(TEST_FP), null, Duration.ofMinutes(5), TEST_FP);
            var rag = newRagService(model, federated);

            for (int i = 1; i <= 2; i++) {
                fpStore.add(
                        new FingerprintedEmbedding(new float[] { 1, 0, 0, 0 }, TEST_FP),
                        TextSegment.from("KB vector passage " + i, Metadata.from(Map.of(
                                VectorMetaKeys.META_SID, "__PRIVATE__",
                                VectorMetaKeys.META_DOC_TYPE, "KB",
                                "url", "https://docs.example.org/kb-" + i))));
            }

            var query = QueryUtils.buildQuery("kb vector passage", Map.of(
                    LangChainRAGService.META_SID, "__PRIVATE__",
                    "vecTopK", 2,
                    "vecBudgetMs", 2_000L));
            List<Content> contents = rag.asContentRetriever("default").retrieve(query);

            assertEquals(2, contents.size());
            assertEquals(1, searchCalls.get(), "sufficient strict hits must short-circuit relaxation");
            assertEquals(Boolean.FALSE, TraceStore.get("vector.retrieval.docTypeFilterRelaxed"));
            assertEquals(1, TraceStore.get("vector.relax.shortCircuitedCount"));
        } finally {
            federated.shutdownPool();
        }
    }

    @Test
    void parentDocDiversityUnlocksMultiSourceCitationPromotionWhilePreservingSingleDocBackfill() {
        var rawStore = new InMemoryEmbeddingStore<TextSegment>();
        var fpStore = new FingerprintAwareEmbeddingStore(rawStore, TEST_FP);
        var federated = new FederatedEmbeddingStore(
                List.of(new FederatedEmbeddingStore.NamedStore("primary", fpStore)),
                new TopicRoutingSettings(Map.of("default", Map.of("primary", 1.0d)), 1),
                2_000L,
                2);
        try {
            var model = new DecoratingEmbeddingModel(fixedModel(TEST_FP), null, Duration.ofMinutes(5), TEST_FP);
            var rag = newRagService(model, federated);
            var chunker = new DocumentChunkingService();
            ReflectionTestUtils.setField(chunker, "enabled", true);
            ReflectionTestUtils.setField(chunker, "chunkSizeChars", 140);
            ReflectionTestUtils.setField(chunker, "overlapChars", 20);
            ReflectionTestUtils.setField(chunker, "minSplitChars", 140);

            String docAText = "Alpha architecture guide sentence one explains federated vector stores. "
                    + "Alpha architecture guide sentence two describes score calibration. "
                    + "Alpha architecture guide sentence three details staged relaxation. "
                    + "Alpha architecture guide sentence four covers citation projection.";
            List<DocumentChunkingService.Chunk> chunksA = chunker.split(docAText, Map.of(
                    VectorMetaKeys.META_DOC_ID, "doc-a",
                    VectorMetaKeys.META_SID, "__PRIVATE__",
                    VectorMetaKeys.META_DOC_TYPE, "KB",
                    "source_url", "https://docs.example.org/alpha"));
            assertTrue(chunksA.size() >= 3);
            for (var chunk : chunksA) {
                fpStore.add(
                        new FingerprintedEmbedding(new float[] { 1.0f, 0.0f, 0.0f, 0.0f }, TEST_FP),
                        TextSegment.from(chunk.text(), Metadata.from(chunk.metadata())));
            }

            // Seed two slightly lower-scoring chunks from Document B (still >= minScore 0.6)
            for (int i = 1; i <= 2; i++) {
                fpStore.add(
                        new FingerprintedEmbedding(new float[] { 0.85f, 0.52f, 0.0f, 0.0f }, TEST_FP),
                        TextSegment.from("Beta guide chunk " + i + " complements Alpha architecture.", Metadata.from(Map.of(
                                VectorMetaKeys.META_DOC_ID, "doc-b",
                                VectorMetaKeys.META_SID, "__PRIVATE__",
                                VectorMetaKeys.META_DOC_TYPE, "KB",
                                "source_url", "https://docs.example.org/beta"))));
            }

            // Multi-source k=4: cap=2 prevents Doc A from monopolizing all 4 slots, letting Doc B surface!
            var multiQuery = QueryUtils.buildQuery("architecture guide", Map.of(
                    LangChainRAGService.META_SID, "__PRIVATE__",
                    "vecTopK", 4));
            List<Content> selected = rag.asContentRetriever("default").retrieve(multiQuery);
            assertEquals(4, selected.size());
            assertEquals(2, TraceStore.get("vector.retrieval.distinctDocCount"));
            assertTrue(selected.stream().allMatch(c ->
                    c.textSegment().metadata().getString("url") != null
                            && c.textSegment().metadata().getString("url").startsWith("https://docs.example.org/")));

            var attribution = new RagEvidenceAttributionService(null, new CitationGate(false), null);
            var promotion = attribution.promoteForPromptDetailed(
                    "architecture guide", List.of(), selected, List.of(), QueryDomain.GENERAL, false);
            assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, promotion.status());
            assertTrue(promotion.vectorCitableLocatorCount() >= 2);

            // Single-doc backfill regression check: when only Doc A exists in another SID, Pass 2 fills all k=3 slots
            TraceStore.clear();
            for (int i = 0; i < Math.min(3, chunksA.size()); i++) {
                var c = chunksA.get(i);
                var md = new java.util.LinkedHashMap<>(c.metadata());
                md.put(VectorMetaKeys.META_SID, "single-doc-sid");
                fpStore.add(
                        new FingerprintedEmbedding(new float[] { 1.0f, 0.0f, 0.0f, 0.0f }, TEST_FP),
                        TextSegment.from(c.text(), Metadata.from(md)));
            }
            var singleQuery = QueryUtils.buildQuery("architecture guide", Map.of(
                    LangChainRAGService.META_SID, "single-doc-sid",
                    "vecTopK", 3));
            List<Content> backfilled = rag.asContentRetriever("default").retrieve(singleQuery);
            assertEquals(Math.min(3, chunksA.size()), backfilled.size());
        } finally {
            federated.shutdownPool();
        }
    }

    @Test
    void concurrentChatRequestsDoNotDeadlockFourSlotVectorBudgetExecutor() throws Exception {
        AtomicInteger searchCalls = new AtomicInteger();
        var rawStore = new InMemoryEmbeddingStore<TextSegment>();
        EmbeddingStore<TextSegment> delayedStore = new DelayedStore(rawStore, 15L, searchCalls);
        var fpStore = new FingerprintAwareEmbeddingStore(delayedStore, TEST_FP);
        var federated = new FederatedEmbeddingStore(
                List.of(new FederatedEmbeddingStore.NamedStore("primary", fpStore)),
                new TopicRoutingSettings(Map.of("default", Map.of("primary", 1.0d)), 1),
                2_000L,
                4);
        ExecutorService callers = Executors.newFixedThreadPool(4);
        try {
            var model = new DecoratingEmbeddingModel(fixedModel(TEST_FP), null, Duration.ofMinutes(5), TEST_FP);
            var rag = newRagService(model, federated);
            fpStore.add(
                    new FingerprintedEmbedding(new float[] { 1, 0, 0, 0 }, TEST_FP),
                    TextSegment.from("Concurrent shared passage", Metadata.from(Map.of(
                            VectorMetaKeys.META_SID, "__PRIVATE__",
                            VectorMetaKeys.META_DOC_TYPE, "ARCHIVE",
                            "url", "https://docs.example.org/concurrent"))));

            List<Callable<Integer>> tasks = new ArrayList<>();
            for (int i = 0; i < 4; i++) {
                final int idx = i;
                tasks.add(() -> {
                    TraceStore.clear();
                    TimeBudgetContext.set(new TimeBudget(2_000L));
                    try {
                        var query = QueryUtils.buildQuery("concurrent query " + idx, Map.of(
                                LangChainRAGService.META_SID, "__PRIVATE__",
                                "vecTopK", 2,
                                "vecBudgetMs", 1_500L));
                        return rag.asContentRetriever("default").retrieve(query).size();
                    } finally {
                        TraceStore.clear();
                        TimeBudgetContext.clear();
                    }
                });
            }
            List<Future<Integer>> futures = callers.invokeAll(tasks);
            for (Future<Integer> future : futures) {
                assertEquals(1, future.get());
            }
        } finally {
            callers.shutdownNow();
            federated.shutdownPool();
        }
    }

    @Test
    void fingerprintSpaceIsolationBlocksCrossModelContamination() {
        var rawStore = new InMemoryEmbeddingStore<TextSegment>();
        var writerFpStore = new FingerprintAwareEmbeddingStore(rawStore, OTHER_FP);
        writerFpStore.add(
                new FingerprintedEmbedding(new float[] { 1, 0, 0, 0 }, OTHER_FP),
                TextSegment.from("Mismatched vector space passage", Metadata.from(Map.of(
                        VectorMetaKeys.META_SID, "__PRIVATE__",
                        VectorMetaKeys.META_DOC_TYPE, "KB",
                        "url", "https://docs.example.org/mismatch"))));

        var readerFpStore = new FingerprintAwareEmbeddingStore(rawStore, TEST_FP);
        var federated = new FederatedEmbeddingStore(
                List.of(new FederatedEmbeddingStore.NamedStore("primary", readerFpStore)),
                new TopicRoutingSettings(Map.of("default", Map.of("primary", 1.0d)), 1),
                2_000L,
                1);
        try {
            var model = new DecoratingEmbeddingModel(fixedModel(TEST_FP), null, Duration.ofMinutes(5), TEST_FP);
            var rag = newRagService(model, federated);
            var query = QueryUtils.buildQuery("mismatched vector space", Map.of(
                    LangChainRAGService.META_SID, "__PRIVATE__",
                    "vecTopK", 2));
            List<Content> contents = rag.asContentRetriever("default").retrieve(query);
            assertTrue(contents.isEmpty());
        } finally {
            federated.shutdownPool();
        }
    }

    @Test
    void genericKbSourceDoesNotBlockSourceUrlCitationProjectionAndAttachmentStaysPrivate() {
        var rawStore = new InMemoryEmbeddingStore<TextSegment>();
        var fpStore = new FingerprintAwareEmbeddingStore(rawStore, TEST_FP);
        var federated = new FederatedEmbeddingStore(
                List.of(new FederatedEmbeddingStore.NamedStore("primary", fpStore)),
                new TopicRoutingSettings(Map.of("default", Map.of("primary", 1.0d)), 1),
                2_000L,
                2);
        try {
            var model = new DecoratingEmbeddingModel(fixedModel(TEST_FP), null, Duration.ofMinutes(5), TEST_FP);
            var rag = newRagService(model, federated);

            fpStore.add(
                    new FingerprintedEmbedding(new float[] { 1.0f, 0, 0, 0 }, TEST_FP),
                    TextSegment.from("KB generic source passage alpha", Metadata.from(Map.of(
                            VectorMetaKeys.META_SID, "__PRIVATE__",
                            VectorMetaKeys.META_DOC_TYPE, "KB",
                            VectorMetaKeys.META_DOC_ID, "kb-doc-1",
                            "source", "KB",
                            "source_url", "https://docs.example.org/kb-generic-alpha"))));
            fpStore.add(
                    new FingerprintedEmbedding(new float[] { 0.99f, 0.05f, 0, 0 }, TEST_FP),
                    TextSegment.from("KB generic source passage beta", Metadata.from(Map.of(
                            VectorMetaKeys.META_SID, "__PRIVATE__",
                            VectorMetaKeys.META_DOC_TYPE, "KB",
                            VectorMetaKeys.META_DOC_ID, "kb-doc-2",
                            "source", "KB",
                            "source_url", "https://docs.example.org/kb-generic-beta"))));
            fpStore.add(
                    new FingerprintedEmbedding(new float[] { 0.98f, 0.08f, 0, 0 }, TEST_FP),
                    TextSegment.from("Private attachment passage", Metadata.from(Map.of(
                            VectorMetaKeys.META_SID, "__PRIVATE__",
                            VectorMetaKeys.META_DOC_TYPE, "KB",
                            VectorMetaKeys.META_DOC_ID, "att-1",
                            "source", "attachment",
                            "source_url", "https://private.example.org/should-not-project"))));

            var query = QueryUtils.buildQuery("generic source passage", Map.of(
                    LangChainRAGService.META_SID, "__PRIVATE__",
                    "vecTopK", 3));
            List<Content> selected = rag.asContentRetriever("default").retrieve(query);
            assertEquals(3, selected.size());
            var kbDocs = selected.stream()
                    .filter(c -> "KB".equals(c.textSegment().metadata().getString("source")))
                    .toList();
            assertEquals(2, kbDocs.size());
            assertTrue(kbDocs.stream().allMatch(c ->
                    c.textSegment().metadata().getString("url") != null
                            && c.textSegment().metadata().getString("url").startsWith("https://docs.example.org/kb-generic-")));

            var attDocs = selected.stream()
                    .filter(c -> "attachment".equals(c.textSegment().metadata().getString("source")))
                    .toList();
            assertEquals(1, attDocs.size());
            assertNull(attDocs.get(0).textSegment().metadata().getString("url"));

            var attribution = new RagEvidenceAttributionService(null, new CitationGate(false), null);
            var promotion = attribution.promoteForPromptDetailed(
                    "generic source passage", List.of(), selected, List.of(), QueryDomain.GENERAL, false);
            assertEquals(RagEvidenceAttributionService.PromotionStatus.PROMOTED, promotion.status());
            assertEquals(2, promotion.vectorCitableLocatorCount());
        } finally {
            federated.shutdownPool();
        }
    }

    private static LangChainRAGService newRagService(DecoratingEmbeddingModel model, FederatedEmbeddingStore store) {
        var rag = new LangChainRAGService(model, store);
        ReflectionTestUtils.setField(rag, "bootstrapOnEmptyEnabled", false);
        ReflectionTestUtils.setField(rag, "docTypeFilterEnabled", true);
        ReflectionTestUtils.setField(rag, "docTypeAllowedCsv", "KB,MEMORY,LEGACY");
        ReflectionTestUtils.setField(rag, "docTypeFilterMinMatches", 2);
        ReflectionTestUtils.setField(rag, "scopeFilterEnabled", false);
        ReflectionTestUtils.setField(rag, "scopeFilterMinMatches", 1);
        ReflectionTestUtils.setField(rag, "vectorParallelEnabled", true);
        ReflectionTestUtils.setField(rag, "vectorBudgetMs", 1_500L);
        ReflectionTestUtils.setField(rag, "vectorZeroDedupMs", 30_000L);
        ReflectionTestUtils.setField(rag, "maxChunksPerDoc", 2);
        return rag;
    }

    private static EmbeddingModel fixedModel(EmbeddingFingerprint fp) {
        return segments -> Response.from(segments.stream()
                .map(s -> (Embedding) new FingerprintedEmbedding(new float[] { 1, 0, 0, 0 }, fp))
                .toList());
    }

    private static final class DelayedStore implements EmbeddingStore<TextSegment> {
        private final EmbeddingStore<TextSegment> delegate;
        private final long delayMs;
        private final AtomicInteger searchCalls;

        private DelayedStore(EmbeddingStore<TextSegment> delegate, long delayMs, AtomicInteger searchCalls) {
            this.delegate = delegate;
            this.delayMs = delayMs;
            this.searchCalls = searchCalls;
        }

        @Override public String add(Embedding embedding) { return delegate.add(embedding); }
        @Override public void add(String id, Embedding embedding) { delegate.add(id, embedding); }
        @Override public String add(Embedding embedding, TextSegment embedded) { return delegate.add(embedding, embedded); }
        @Override public List<String> addAll(List<Embedding> embeddings) { return delegate.addAll(embeddings); }
        @Override public List<String> addAll(List<Embedding> embeddings, List<TextSegment> embedded) { return delegate.addAll(embeddings, embedded); }
        @Override public void addAll(List<String> ids, List<Embedding> embeddings, List<TextSegment> embedded) { delegate.addAll(ids, embeddings, embedded); }

        @Override
        public EmbeddingSearchResult<TextSegment> search(EmbeddingSearchRequest request) {
            searchCalls.incrementAndGet();
            try {
                Thread.sleep(delayMs);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            return delegate.search(request);
        }
    }
}
