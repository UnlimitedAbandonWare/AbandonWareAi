package com.example.lms.service;

import ai.abandonware.nova.config.NovaOrchestrationProperties;
import ai.abandonware.nova.orch.compress.DynamicContextCompressor;
import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.dto.AnswerExecutionTrace;
import com.example.lms.dto.ChatRequestDto;
import com.example.lms.dto.RagEvidenceMetadata;
import com.example.lms.prompt.PromptContext;
import com.example.lms.prompt.StandardPromptBuilder;
import com.example.lms.rag.model.QueryDomain;
import com.example.lms.search.TraceStore;
import com.example.lms.service.guard.CitationGate;
import com.example.lms.service.guard.GuardContextHolder;
import com.example.lms.service.rag.BiEncoderReranker;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.trace.TraceContext;
import com.example.lms.util.HashUtil;
import com.example.lms.vector.FederatedEmbeddingStore;
import com.example.lms.vector.TopicRoutingSettings;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.embedding.Embedding;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.model.embedding.EmbeddingModel;
import dev.langchain4j.model.output.Response;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.store.embedding.EmbeddingSearchRequest;
import dev.langchain4j.store.embedding.inmemory.InMemoryEmbeddingStore;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

class SearchRerankRagLineageTest {
    private static final String QUERY = "AX120 pump rotor";
    private static final String WEB_URL = "https://manual.example.org/pump";
    private static final String VECTOR_URL = "https://manual.example.net/parts";
    private static final String WEB_TEXT = "The AX120 pump rotor is made of copper.";
    private static final String VECTOR_TEXT = "The AX120 pump rotor seats inside the service housing.";

    @AfterEach
    void clearRequestState() {
        TraceStore.clear();
        GuardContextHolder.clear();
        TimeBudgetContext.clear();
        TraceContext.cleanupCurrentThread();
    }

    @Test
    void carriesSearchAndVectorLocatorsThroughOneAnswerExecution() {
        assertAnswerLineage(Content.from(TextSegment.from(VECTOR_TEXT, Metadata.from(Map.of(
                "url", VECTOR_URL, "title", "Parts diagram", "graphPath", "rotor -> housing")))), "KG");
    }

    @Test
    void federatedTieKeepsTheSameLocatorThroughRerankAndRelease() {
        var first = new InMemoryEmbeddingStore<TextSegment>();
        var second = new InMemoryEmbeddingStore<TextSegment>();
        var query = vector(1, 0);
        first.add(query, TextSegment.from(VECTOR_TEXT, Metadata.from(Map.of(
                "url", VECTOR_URL, "title", "Parts diagram"))));
        second.add(query, TextSegment.from("Unrelated timetable"));
        @SuppressWarnings("unchecked")
        ObjectProvider<List<FederatedEmbeddingStore.NamedStore>> stores = mock(ObjectProvider.class);
        when(stores.getIfAvailable(any())).thenReturn(List.of(
                new FederatedEmbeddingStore.NamedStore("z", first),
                new FederatedEmbeddingStore.NamedStore("a", second)));
        var store = new FederatedEmbeddingStore(stores, new TopicRoutingSettings(
                Map.of("default", Map.of("z", 1.0d, "a", 1.0d)), 1), 2_000L, 2);
        try {
            var hits = store.search(EmbeddingSearchRequest.builder()
                    .queryEmbedding(query).maxResults(2).minScore(0.0).build()).matches();
            assertThat(hits).extracting(hit -> hit.embedded().text())
                    .containsExactly(VECTOR_TEXT, "Unrelated timetable");
            assertAnswerLineage(Content.from(hits.get(0).embedded()), "VECTOR");
        } finally {
            ReflectionTestUtils.invokeMethod(store, "shutdownPool");
        }
    }

    private static void assertAnswerLineage(Content candidate, String kind) {
        var webCandidates = ChatWebRetrievalStep.matchingPrefetchedWebContents(Map.of(
                "prefetch.web.query", QUERY, "web.chatWorkflowPreparedQueryHash", HashUtil.sha256(QUERY),
                "prefetch.web.snippets", List.of(
                        Map.of("url", "https://example.org/unrelated", "snippet", "Airline timetables"),
                        Map.of("url", WEB_URL, "title", "Pump manual", "snippet", WEB_TEXT))), QUERY, 2);
        assertThat(webCandidates).hasSize(2);
        var ranked = rerank(webCandidates, candidate);
        assertThat(ranked).containsExactly(candidate, webCandidates.get(1));

        var attribution = new RagEvidenceAttributionService(null, new CitationGate(false), null);
        var web = List.of(ranked.get(1));
        var vectors = List.of(ranked.get(0));
        var promotion = attribution.promoteForPromptDetailed(
                QUERY, web, vectors, List.of(), QueryDomain.GENERAL, false);
        assertThat(promotion.status()).isEqualTo(RagEvidenceAttributionService.PromotionStatus.PROMOTED);
        assertThat(promotion.evidence()).extracting(RagEvidenceMetadata::marker).containsExactly("W1", "V1");
        assertThat(promotion.evidence()).extracting(RagEvidenceMetadata::source).containsExactly(WEB_URL, VECTOR_URL);

        var properties = new NovaOrchestrationProperties();
        properties.getRagCompressor().setAblationPressureThreshold(0.0d);
        properties.getRagCompressor().setAnchorProbeEnabled(false);
        properties.getRagCompressor().setDynamicGateEnabled(false);
        var composed = new DynamicContextCompressor(properties).composeForPrompt(QUERY, web, vectors);
        assertThat(composed.web()).hasSize(1);
        assertThat(composed.rag()).hasSize(1);
        var metadata = composed.rag().get(0).textSegment().metadata().toMap();
        assertThat(metadata).containsEntry("url", VECTOR_URL);
        if ("KG".equals(kind)) assertThat(metadata).containsEntry("graphPath", "rotor -> housing");
        String prompt = new StandardPromptBuilder().build(PromptContext.builder().userQuery(QUERY)
                .web(composed.web()).rag(composed.rag()).evidence(promotion.evidence()).build());
        assertThat(prompt).contains("CITABLE EVIDENCE METADATA", "[W1] kind=WEB", "[V1] kind=" + kind,
                WEB_URL, VECTOR_URL, WEB_TEXT, VECTOR_TEXT).doesNotContain("Airline timetables");

        String draft = "The copper rotor sits inside the service housing [W1][V1].";
        var contract = ChatWorkflow.buildRetrievalReleaseContract(new ChatRequestDto(),
                new ChatRequestDto.RetrievalRequestIntent(true, true), true, true, true);
        var receipts = new ChatWorkflow.RetrievalLaneReceipts(ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE,
                ChatWorkflow.LaneOutcome.EVIDENCE_AVAILABLE, ChatWorkflow.LaneOutcome.NOT_REQUESTED);
        var state = ChatWorkflow.deriveEvidenceReleaseState(
                promotion, promotion.evidence(), false, contract, receipts, false, true);
        var verified = new ChatWorkflow.FinalVerificationReleaseDecision(
                draft, "APPROVE", "verification_accepted", true, false, true, promotion.evidence());
        var release = ChatWorkflow.applyEvidenceReleasePolicy(
                verified, state, true, false, false, promotion, contract, receipts);
        // The appendix renderer has its own input contract. A graph path alone cannot authorize release.
        if ("KG".equals(kind)) {
            assertThat(release.releaseStatus()).isEqualTo("HOLD");
            assertThat(release.knowledgeWriteAllowed()).isFalse();
            assertThat(release.releasedEvidence()).isEmpty();
        } else {
            assertThat(release.releaseStatus()).isEqualTo("APPROVE");
            assertThat(release.content()).isEqualTo(draft);
            assertThat(release.releasedEvidence()).containsExactlyElementsOf(promotion.evidence());
        }
        String answer = attribution.appendFinalEvidenceAppendix(draft, promotion.evidence());
        assertThat(answer).startsWith(draft).contains("### Sources", "- [W1] Pump manual - " + WEB_URL,
                "- [V1] Parts diagram - " + VECTOR_URL);
        assertThat(TraceStore.get("rerank.api.attempted")).isEqualTo(false);
        assertThat(TraceStore.get("rerank.chain.backend")).isEqualTo("embedding_cosine");
        assertThat(TraceStore.get("prompt.context.composer.failSoft")).isEqualTo(false);
        assertThat(TraceStore.get("prompt.context.composer.output.webCount")).isEqualTo(1);
        assertThat(TraceStore.get("prompt.context.composer.output.ragCount")).isEqualTo(1);
        assertThat(TraceStore.get("rag.evidence.appendix.count")).isEqualTo(2);
        assertThat(TraceStore.get("rag.evidence.appendix.dedupedCount")).isEqualTo(0);

        var trace = AnswerExecutionTrace.capture(TraceStore.getAll(), null, true, 1L);
        assertThat(trace.facts()).containsEntry("ragUsed", true)
                .containsEntry("rag.evidence.promotion.candidateCount", 2L)
                .containsEntry("rag.evidence.promotion.promotedCount", 2L)
                .containsEntry("prompt.citableEvidenceCount", 2L)
                .containsEntry("prompt.citableEvidenceRenderedCount", 2L);
    }

    private static List<Content> rerank(List<Content> web, Content graph) {
        var local = mock(EmbeddingModel.class);
        when(local.embed(TextSegment.from(QUERY))).thenReturn(Response.from(vector(1, 0)));
        when(local.embedAll(List.of(web.get(0).textSegment(), web.get(1).textSegment(), graph.textSegment())))
                .thenReturn(Response.from(List.of(vector(0, 1), vector(1, 1), vector(1, 0))));
        return new BiEncoderReranker(local, null, null, null, null, null, null, null)
                .rerank(QUERY, List.of(web.get(0), web.get(1), graph), 2);
    }

    private static Embedding vector(float x, float y) {
        return Embedding.from(new float[]{x, y});
    }
}
