package com.example.lms.service.rag;

import com.example.lms.prompt.PromptBuilder;
import com.example.lms.prompt.PromptContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.onnx.OnnxCrossEncoderReranker;
import com.example.lms.service.onnx.OnnxRuntimeService;
import com.example.lms.service.rag.fusion.ReciprocalRankFuser;
import com.example.lms.service.rag.fusion.RrfScoreBreakdown;
import com.example.lms.service.rag.fusion.WeightedReciprocalRankFuser;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.NoopCrossEncoderReranker;
import dev.langchain4j.data.document.Metadata;
import dev.langchain4j.data.segment.TextSegment;
import dev.langchain4j.rag.content.Content;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

import static org.assertj.core.api.Assertions.assertThat;

/**
 * Focused coverage for the W2E fixes:
 * - HybridRetriever reranker selection must probe real ONNX readiness so an
 *   unavailable ONNX runtime falls back to embedding/noop in auto/onnx modes.
 * - The triplicated fusion-mode dispatch (softmax | weighted-rrf | rrf) is
 *   consolidated into selectFusionMode/fuseByMode(WithProvenance) without
 *   changing ranking or RrfScoreBreakdown/source-provenance behaviour.
 * - ContextOrchestrator dedupes on SHA-256 (32-bit hash collisions no longer
 *   drop distinct chunks) and forwards upstream domain/intent signals.
 */
class HybridRetrieverSelectionFocusedTest {

    @AfterEach
    void clearTrace() {
        TraceStore.clear();
    }

    @Test
    void onnxUnavailableFallsBackToEmbeddingReranker() {
        HybridRetriever retriever = onnxConfiguredRetriever("onnx");
        OnnxCrossEncoderReranker onnx = new OnnxCrossEncoderReranker(new OnnxRuntimeService());
        assertThat(onnx.isReady()).isFalse();
        CrossEncoderReranker embedding = (query, candidates, topN) -> candidates;
        installRerankers(retriever, onnx, embedding);

        CrossEncoderReranker picked = invokeResolve(retriever, "onnx", true);
        assertThat(picked).isSameAs(embedding);
        assertThat(TraceStore.get("rerank.backend.selected")).isEqualTo("embeddingCrossEncoderReranker");
        assertThat(TraceStore.get("rerank.backend.fallbackReason")).isEqualTo("onnx_unusable");

        CrossEncoderReranker auto = invokeResolve(retriever, "auto", true);
        assertThat(auto).isSameAs(embedding);
        assertThat(TraceStore.get("rerank.backend.fallbackReason")).isEqualTo("onnx_unusable");
    }

    @Test
    void onnxUnavailableFallsBackToNoopWhenEmbeddingMissing() {
        HybridRetriever retriever = onnxConfiguredRetriever("onnx");
        OnnxCrossEncoderReranker onnx = new OnnxCrossEncoderReranker(new OnnxRuntimeService());
        NoopCrossEncoderReranker noop = new NoopCrossEncoderReranker();
        Map<String, CrossEncoderReranker> rerankers = new HashMap<>();
        rerankers.put("onnxCrossEncoderReranker", onnx);
        rerankers.put("noopCrossEncoderReranker", noop);
        ReflectionTestUtils.setField(retriever, "rerankers", rerankers);

        CrossEncoderReranker picked = invokeResolve(retriever, "onnx", true);
        assertThat(picked).isSameAs(noop);
        assertThat(TraceStore.get("rerank.backend.fallbackReason")).isEqualTo("onnx_unusable");
    }

    @Test
    void readyOnnxRuntimeIsSelectedInOnnxMode() {
        HybridRetriever retriever = onnxConfiguredRetriever("onnx");
        OnnxRuntimeService readyRuntime = new OnnxRuntimeService() {
            @Override
            public boolean available() {
                return true;
            }
        };
        OnnxCrossEncoderReranker onnx = new OnnxCrossEncoderReranker(readyRuntime);
        ReflectionTestUtils.setField(onnx, "enabled", true);
        assertThat(onnx.isReady()).isTrue();
        installRerankers(retriever, onnx, (query, candidates, topN) -> candidates);

        CrossEncoderReranker picked = invokeResolve(retriever, "onnx", true);
        assertThat(picked).isSameAs(onnx);
        assertThat(TraceStore.get("rerank.backend.selected")).isEqualTo("onnxCrossEncoderReranker");
        assertThat(TraceStore.get("rerank.backend.fallbackReason")).isEqualTo("requested");
    }

    @Test
    void fusionModeSelectionCoversSoftmaxWeightedAndRrf() {
        HybridRetriever retriever = newHybridRetriever();

        ReflectionTestUtils.setField(retriever, "fusionMode", "rrf");
        assertThat(String.valueOf(selectMode(retriever))).isEqualTo("RRF");

        // softmax requires a supported calibration
        ReflectionTestUtils.setField(retriever, "fusionMode", "softmax");
        ReflectionTestUtils.setField(retriever, "softmaxCalibration", "none");
        assertThat(String.valueOf(selectMode(retriever))).isEqualTo("RRF");
        ReflectionTestUtils.setField(retriever, "softmaxCalibration", "minmax");
        assertThat(String.valueOf(selectMode(retriever))).isEqualTo("SOFTMAX");

        // weighted aliases require an injected weightedFuser
        ReflectionTestUtils.setField(retriever, "fusionMode", "weighted-rrf");
        ReflectionTestUtils.setField(retriever, "weightedFuser", null);
        assertThat(String.valueOf(selectMode(retriever))).isEqualTo("RRF");
        ReflectionTestUtils.setField(retriever, "weightedFuser",
                new WeightedReciprocalRankFuser(60, null, ""));
        assertThat(String.valueOf(selectMode(retriever))).isEqualTo("WEIGHTED_RRF");
    }

    @Test
    void consolidatedRrfPreservesOrderAndSourceProvenance() {
        HybridRetriever retriever = newHybridRetriever();
        ReflectionTestUtils.setField(retriever, "fusionMode", "rrf");
        ReciprocalRankFuser fuser =
                (ReciprocalRankFuser) ReflectionTestUtils.getField(retriever, "fuser");

        Content a = urlContent("shared text", "https://a.example/x");
        Content b = urlContent("shared text", "https://b.example/y");
        Content c = Content.from("vector hit");
        List<List<Content>> sources = List.of(List.of(a, c), List.of(b));

        // Progressive-path dispatch must match the plain RRF fuser exactly.
        List<Content> fused = ReflectionTestUtils.invokeMethod(
                retriever, "fuseByMode", sources, 10, "q");
        List<Content> expected = fuser.fuse(sources, 10);
        assertThat(fused).containsExactlyElementsOf(expected);
        assertThat(fused).hasSize(2);

        // retrieveAll dispatch keeps per-source provenance + RrfScoreBreakdown.
        AtomicReference<RrfScoreBreakdown> breakdown = new AtomicReference<>();
        Object mode = selectMode(retriever);
        List<Content> provenance = ReflectionTestUtils.invokeMethod(
                retriever, "fuseByModeWithProvenance",
                mode, sources, 10, "q", (Consumer<RrfScoreBreakdown>) breakdown::set);
        assertThat(provenance).hasSize(3);
        assertThat(provenance).contains(a, b);
        assertThat(breakdown.get()).isNotNull();
    }

    @Test
    void weightedModeDelegatesToWeightedFuserWithBreakdown() {
        HybridRetriever retriever = newHybridRetriever();
        ReflectionTestUtils.setField(retriever, "fusionMode", "weighted-rrf");
        ReflectionTestUtils.setField(retriever, "weightedFuser",
                new WeightedReciprocalRankFuser(60, null, ""));

        AtomicReference<RrfScoreBreakdown> breakdown = new AtomicReference<>();
        List<Content> fused = ReflectionTestUtils.invokeMethod(
                retriever, "fuseByModeWithProvenance",
                selectMode(retriever),
                List.of(List.of(Content.from("one"), Content.from("two"))),
                10, "q", (Consumer<RrfScoreBreakdown>) breakdown::set);
        assertThat(fused).hasSize(2);
        assertThat(breakdown.get()).isNotNull();
    }

    @Test
    void orchestratorKeepsDistinctChunksOn32BitHashCollision() {
        // "FB" and "Ea" share the same 32-bit String.hashCode() (2236).
        assertThat("FB".hashCode()).isEqualTo("Ea".hashCode());
        String h1 = ReflectionTestUtils.invokeMethod(ContextOrchestrator.class, "hashOf", "FB");
        String h2 = ReflectionTestUtils.invokeMethod(ContextOrchestrator.class, "hashOf", "Ea");
        assertThat(h1).isNotEqualTo(h2);
        assertThat(h1).hasSize(64);

        AtomicReference<PromptContext> captured = new AtomicReference<>();
        ContextOrchestrator orchestrator = new ContextOrchestrator(capture(captured));
        ReflectionTestUtils.setField(orchestrator, "maxDocs", 10);

        orchestrator.orchestrate("q",
                List.of(Content.from("FB"), Content.from("Ea")),
                List.of(), Map.of(), null, null);

        PromptContext ctx = captured.get();
        assertThat(ctx).isNotNull();
        assertThat(ctx.rag()).hasSize(2);
    }

    @Test
    void orchestratorForwardsUpstreamDomainAndIntent() {
        AtomicReference<PromptContext> captured = new AtomicReference<>();
        ContextOrchestrator orchestrator = new ContextOrchestrator(capture(captured));
        ReflectionTestUtils.setField(orchestrator, "maxDocs", 10);

        Content tagged = Content.from(TextSegment.from("game evidence",
                Metadata.from(Map.of("domain", "GAME", "intent", "SEARCH"))));
        orchestrator.orchestrate("q", List.of(tagged), List.of(), Map.of(), null, null);
        assertThat(captured.get().domain()).isEqualTo("GAME");
        assertThat(captured.get().intent()).isEqualTo("SEARCH");

        // Absent upstream signals keep the GENERAL default.
        orchestrator.orchestrate("q", List.of(Content.from("plain")), List.of(), Map.of(), null, null);
        assertThat(captured.get().domain()).isEqualTo("GENERAL");
        assertThat(captured.get().intent()).isEqualTo("GENERAL");
    }

    private static HybridRetriever onnxConfiguredRetriever(String backend) {
        HybridRetriever retriever = newHybridRetriever();
        ReflectionTestUtils.setField(retriever, "onnxRuntimeEnabled", true);
        ReflectionTestUtils.setField(retriever, "onnxAutoSelectionEnabled", true);
        ReflectionTestUtils.setField(retriever, "rerankerBackend", backend);
        return retriever;
    }

    private static void installRerankers(
            HybridRetriever retriever,
            CrossEncoderReranker onnx,
            CrossEncoderReranker embedding) {
        Map<String, CrossEncoderReranker> rerankers = new HashMap<>();
        rerankers.put("onnxCrossEncoderReranker", onnx);
        rerankers.put("embeddingCrossEncoderReranker", embedding);
        rerankers.put("noopCrossEncoderReranker", new NoopCrossEncoderReranker());
        ReflectionTestUtils.setField(retriever, "rerankers", rerankers);
    }

    private static CrossEncoderReranker invokeResolve(
            HybridRetriever retriever, String backend, boolean crossEncoderEnabled) {
        return ReflectionTestUtils.invokeMethod(
                retriever, "resolveCrossEncoderReranker",
                new HashMap<String, Object>(), backend, null, crossEncoderEnabled);
    }

    private static Object selectMode(HybridRetriever retriever) {
        return ReflectionTestUtils.invokeMethod(retriever, "selectFusionMode");
    }

    private static PromptBuilder capture(AtomicReference<PromptContext> captured) {
        return new PromptBuilder() {
            @Override
            public String build(List<PromptContext> contexts, String question) {
                captured.set(contexts == null || contexts.isEmpty() ? null : contexts.get(0));
                return "prompt";
            }
        };
    }

    private static Content urlContent(String text, String url) {
        return Content.from(TextSegment.from(text, Metadata.from(Map.of("url", url))));
    }

    private static HybridRetriever newHybridRetriever() {
        // RequiredArgsConstructor declaration order; only the fuser is used here.
        return new HybridRetriever(
                null, null, null, null,
                new ReciprocalRankFuser(),
                null, null, null, null, null, null, null, null, null,
                null, null, null, null, null, null, null, null);
    }
}
