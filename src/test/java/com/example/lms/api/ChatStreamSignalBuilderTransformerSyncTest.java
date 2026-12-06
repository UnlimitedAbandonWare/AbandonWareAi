package com.example.lms.api;

import com.example.lms.dto.ChatStreamEvent;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.codec.ServerSentEvent;

import java.time.Duration;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

class ChatStreamSignalBuilderTransformerSyncTest {
    private static final String REQUEST_ID = "test-request-transformer";
    private static final String SEARCH_ID = "hash:0123456789ab";

    @Test
    void directAnswerSkipsRetrievalAndDoesNotFabricateOptionalStages() {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "DIRECT_ANSWER");
        meta.put("rag.dynamic.routeReason", "simple_query");
        meta.put("prompt.memory.compressor.enabled", true);
        meta.put("finalAnswer.verificationStatus", "not_required");
        meta.put("finalAnswer.releaseStatus", "NOT_REQUIRED");
        meta.put("finalAnswer.releaseReason", "verification_not_required");

        var blocks = blocksFor(meta, "complete", null);

        assertThat(block(blocks, "route").status()).isEqualTo("done");
        assertThat(block(blocks, "route").reason()).contains("DIRECT_ANSWER");
        assertThat(block(blocks, "retrieve").status()).isEqualTo("skipped");
        assertThat(block(blocks, "retrieve").reason()).isEqualTo("direct_answer");
        assertThat(ids(blocks)).doesNotContain("rewrite", "compress", "rerank", "agent-verify");
        assertThat(block(blocks, "recover").status()).isEqualTo("skipped");
    }

    @Test
    void unconfirmedVectorReceiptIsNeverAnExecutedEmptyResult() {
        var meta = baseMeta();
        meta.put("vector.retrieval.executions.v1", List.of(Map.of("outcome", "UNKNOWN", "storeAttempts", 1,
                "storeResponses", 0)));
        var snapshot = ChatStreamSignalBuilder.buildPipelineSnapshot(meta, null, null, null);
        assertThat(snapshot.vectorRetrievals()).hasSize(1);
        assertThat(snapshot.vectorRetrievals().get(0).outcome()).isEqualTo("UNKNOWN");

        for (var pipeline : java.util.Arrays.asList(snapshot, null)) {
            String lane = org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                    ChatStreamSignalBuilder.class, "vectorLaneState", meta, pipeline, 0);
            assertThat(lane).isNull();
        }
    }

    @Test
    void unverifiedTerminalAnswerKeepsRecoveryWarningEvenWhenReleaseAndFallbackAreAllowed() {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        meta.put("finalAnswer.verificationStatus", "not_run");
        meta.put("finalAnswer.releaseStatus", "UNVERIFIED");
        meta.put("finalAnswer.releaseReason", "evidence_unverified_release");
        meta.put("finalAnswer.releaseAllowed", true);
        meta.put("chat.subsystem.overallState", "RECOVERED_BY_FALLBACK");
        meta.put(ChatStreamSignalBuilder.REQUEST_ATTEMPT_SUMMARY_KEY, List.of(
                Map.of("trusted", true, "lane", "primary", "outcome", "failed", "terminal", "timeout",
                        "attemptObserved", true, "deliveryObserved", false),
                Map.of("trusted", true, "lane", "fallback", "outcome", "success", "terminal", "success",
                        "attemptObserved", true, "deliveryObserved", true)));

        var blocks = blocksFor(meta, "complete", null);

        assertThat(block(blocks, "recover").status()).isEqualTo("warn");
        assertThat(block(blocks, "recover").reason()).isEqualTo("evidence_unverified_release");
    }

    @Test
    void agentVerificationBlocksRequireRealInvocationAndAnAllowlistedVerdict() {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "HYBRID_AGENTIC_RAG");
        meta.put("chat.agentOrch.executedAgents", "nova-core");
        meta.put("chat.agentOrch.stage", "defense_verify");
        meta.put("chat.agentOrch.verifyVerdict", "FAILED");
        meta.put("chat.agentOrch.synergyApplied", false);
        meta.put("chat.agentOrch.roleSwapReason", "http_429");
        assertThat(ids(blocksFor(meta, "complete", null))).doesNotContain("agent-verify");
        meta.put("rag.dynamic.agentCalls", 1);
        var publicBlocks = ChatStreamSignalBuilder.projectPublicTransformerBlocks(blocksFor(meta, "complete", null));
        assertThat(block(publicBlocks, "agent-verify").status()).isEqualTo("warn");
        assertThat(block(publicBlocks, "agent-verify").reason())
                .isEqualTo("nova-core:defense_verify:FAILED:synergy_off:http_429");
        meta.put("chat.agentOrch.verifyVerdict", "private verdict");
        assertThat(ids(blocksFor(meta, "complete", null))).doesNotContain("agent-verify");
    }

    @Test
    void webSearchProviderFallbackIsAWarnInsteadOfCleanSuccess() {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        meta.put("rag.dynamic.routeReason", "freshness_required");
        meta.put("agent.webSearch.prompt.status", "OK");
        meta.put("web.brave.attempt.runs", List.of(providerRow("FAIL_SOFT", 429, "exa")));
        meta.put("web.exa.attempt.runs", List.of(providerRow("OK", 200, null)));
        var pipeline = ChatStreamSignalBuilder.buildPipelineSnapshot(meta, null, null, null);

        var blocks = blocksFor(meta, "complete", pipeline);

        assertThat(block(blocks, "route").status()).isEqualTo("done");
        assertThat(block(blocks, "retrieve").status()).isEqualTo("warn");
        assertThat(block(blocks, "retrieve").reason()).contains("web:fallback");
    }

    @Test
    void graphCompressionRewriteAndWeightedRrfAppearOnlyFromObservedReceipts() {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "GRAPH_RAG");
        meta.put("chat.subsystem.graphRagState", "VERIFIED_OK");
        meta.put("chat.search.transformReason", "query_rewrite");
        meta.put("rag.compress.applied", true);
        meta.put("rag.compress.beforeDocs", 8);
        meta.put("rag.compress.afterDocs", 3);
        meta.put("retrieval.fusion.completed.v1", Map.of(
                "method", "WEIGHTED_RRF",
                "nonemptyInputs", 2,
                "outputCount", 4));
        var pipeline = ChatStreamSignalBuilder.buildPipelineSnapshot(meta, null, null, null);

        var blocks = blocksFor(meta, "complete", pipeline);

        assertThat(block(blocks, "retrieve").status()).isEqualTo("done");
        assertThat(block(blocks, "retrieve").reason()).contains("kg:ok");
        assertThat(block(blocks, "rewrite").status()).isEqualTo("done");
        assertThat(block(blocks, "compress").status()).isEqualTo("done");
        assertThat(block(blocks, "compress").reason()).contains("docs:8-3");
        assertThat(block(blocks, "rerank").status()).isEqualTo("done");
        assertThat(block(blocks, "rerank").reason()).contains("weighted_rrf");
        assertThat(blocks).extracting(ChatStreamEvent.TransformerBlockSignal::order)
                .isSorted();
    }

    @Test
    void enableFlagsAloneDoNotMarkCompressionOrRerankDone() {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        meta.put("prompt.memory.compressor.enabled", true);
        addOrdinaryTraceMetadata(meta);

        var blocks = blocksFor(meta, "started", null);

        assertThat(ids(blocks)).doesNotContain("rewrite", "compress", "rerank");
        assertThat(block(blocks, "retrieve").status()).isEqualTo("active");
    }

    @Test
    void superTokenEnabledWithoutVariantsIsNotARewriteExecution() {
        var meta = baseMeta();
        meta.put("queryTransformer.subQueries.superTokens.enabled", true);

        var blocks = blocksFor(meta, "complete", null);

        assertThat(ids(blocks)).doesNotContain("rewrite");
    }

    @Test
    void observedSuperTokenVariantsRemainRewriteEvidence() {
        var meta = baseMeta();
        meta.put("queryTransformer.subQueries.superTokens.branchCount", 2);

        var blocks = blocksFor(meta, "complete", null);

        assertThat(block(blocks, "rewrite").status()).isEqualTo("done");
    }

    @Test
    void rerankRequestMetadataWithoutExecutionDoesNotBecomeDone() {
        var meta = baseMeta();
        meta.put("rerank.backend.requested", "api");
        meta.put("rerank.ce.executed", false);

        var blocks = blocksFor(meta, "started", null);

        assertThat(ids(blocks)).doesNotContain("rerank");
    }

    @Test
    void memoryCompressionObservedButNotAppliedIsSkippedNotDone() {
        var meta = baseMeta();
        meta.put("prompt.memory.compressor.activated", false);
        meta.put("prompt.memory.compressor.reason", "below_threshold");

        var blocks = blocksFor(meta, "complete", null);

        assertThat(block(blocks, "compress").status()).isEqualTo("skipped");
    }

    @Test
    void documentCompressionFalseIsAnObservedSkipNotDone() {
        var meta = baseMeta();
        meta.put("rag.compress.applied", false);

        var blocks = blocksFor(meta, "complete", null);

        assertThat(block(blocks, "compress").status()).isEqualTo("skipped");
        assertThat(block(blocks, "compress").reason()).contains("not_applied");
    }

    @Test
    void finalizingDoesNotImplyModelOrRecoveryCompletion() {
        var meta = baseMeta();
        addOrdinaryTraceMetadata(meta);
        var blocks = blocksFor(meta, "finalizing", null);

        assertThat(ids(blocks)).contains("route").doesNotContain("plan", "anchor", "rerank");
        assertThat(block(blocks, "model").status()).isNotEqualTo("done");
        assertThat(block(blocks, "recover").status()).isEqualTo("active");
    }

    @Test
    void richDebugFinalizingKeepsRecoveryActiveEvenWithReleaseEvidence() {
        var meta = baseMeta();
        addOrdinaryTraceMetadata(meta);
        meta.put("finalAnswer.releaseAllowed", true);
        var status = ChatStreamEvent.StatusSignal.of("stream", "finalizing", "finalizing", null, 10L, false);
        var blocks = ChatStreamSignalBuilder.buildTransformerBlocks(meta, status, null, null, null, debugSignal());

        assertThat(ids(blocks)).contains("plan", "anchor");
        assertThat(block(blocks, "recover").status()).isEqualTo("active");
        assertThat(block(blocks, "recover").reason()).isEqualTo("verification_pending");
    }

    @Test
    void publicSubscriberKeepsObservedTransformerStages() throws Exception {
        var meta = baseMeta();
        addOrdinaryTraceMetadata(meta);
        meta.put("rag.dynamic.route", "GRAPH_RAG");
        meta.put("chat.subsystem.graphRagState", "VERIFIED_OK");
        meta.put("chat.search.transformReason", "query_rewrite");
        meta.put("rag.compress.applied", true);
        meta.put("dpp.rerank.outputCount", 2);
        var event = ServerSentEvent.builder(ChatStreamEvent.transformer(blocksFor(meta, "complete", null)))
                .event("transformer").id("event-1").retry(Duration.ofSeconds(1)).comment("progress").build();

        var projected = ChatApiController.projectTraceForSubscriber(event, false);
        assertThat(projected.event()).isEqualTo(event.event());
        assertThat(projected.id()).isEqualTo(event.id());
        assertThat(projected.retry()).isEqualTo(event.retry());
        assertThat(projected.comment()).isEqualTo(event.comment());
        assertThat(projected.data()).isNotNull();
        assertThat(projected.data().html()).isNull();
        assertThat(projected.data().debugFxSignal()).isNull();
        var blocks = projected.data().transformerBlocks();
        assertThat(ids(blocks)).containsExactly("intake", "route", "rewrite", "retrieve", "compress",
                "rerank", "compose", "model", "recover");
        assertThat(block(blocks, "route").reason()).contains("GRAPH_RAG");
        assertThat(block(blocks, "retrieve").reason()).contains("kg:ok");
        assertThat(blocks).extracting(ChatStreamEvent.TransformerBlockSignal::order)
                .containsExactly(0, 1, 2, 3, 4, 5, 6, 7, 8);
        assertThat(new ObjectMapper().writeValueAsBytes(blocks).length).isLessThan(8 * 1024);
    }

    @Test
    void publicSubscriberProjectsRichDebugToPublicStagesAndClearsRestrictedPayloads() {
        var meta = baseMeta();
        addOrdinaryTraceMetadata(meta);
        meta.put("llm.localEndpoint.reason", "test");
        meta.put("chat.harmony.status", "test");
        meta.put("queryTransformer.subQueries.superTokens.enabled", true);
        var debug = debugSignal();
        var blocks = ChatStreamSignalBuilder.buildTransformerBlocks(meta, null, null, null, null, debug);
        var data = new ChatStreamEvent("transformer", null, "<p>diagnostics</p>", null, null,
                null, null, null, null, List.of(), null, null, null, null, debug, blocks);
        var event = ServerSentEvent.builder(data).event("transformer").build();

        assertThat(ids(blocks)).contains("plan", "rewrite", "anchor", "gateway", "harmony", "cfvm", "supabase");
        assertThat(block(blocks, "rerank").reason()).isEqualTo("rerank-pending");
        assertThat(ChatApiController.projectTraceForSubscriber(event, true)).isSameAs(event);

        var projected = ChatApiController.projectTraceForSubscriber(event, false).data();
        assertThat(projected).isNotNull();
        assertThat(projected.html()).isNull();
        assertThat(projected.debugFxSignal()).isNull();
        var publicBlocks = projected.transformerBlocks();
        assertThat(ids(publicBlocks)).containsExactly("intake", "route", "retrieve", "compose", "model", "recover");
        assertThat(block(publicBlocks, "route").label()).isEqualTo("MoE Route");
        assertThat(publicBlocks).extracting(ChatStreamEvent.TransformerBlockSignal::order)
                .containsExactly(0, 1, 2, 3, 4, 5);
    }

    @Test
    void transformerSerializationStaysBoundedAndDoesNotLeakRawQueryOrSecrets() throws Exception {
        var meta = baseMeta();
        meta.put("rag.dynamic.route", "WEB_SEARCH_RAG");
        meta.put("rag.dynamic.routeReason", "private raw query Authorization: Bearer private-marker-12345");
        meta.put("chat.subsystem.legacyWebState", "VERIFIED_OK");
        meta.put("finalAnswer.releaseAllowed", true);
        meta.put("finalAnswer.releaseReason", "verified_release");
        meta.put("rawQuery", "private raw query private-marker-12345");
        var pipeline = ChatStreamSignalBuilder.buildPipelineSnapshot(meta, null, null, null);

        var blocks = blocksFor(meta, "complete", pipeline);
        String json = new ObjectMapper().writeValueAsString(blocks);

        assertThat(json.length()).isLessThan(8 * 1024);
        assertThat(json).doesNotContain("private raw query", "private-marker-12345", "Authorization", "Bearer");
        assertThat(block(blocks, "retrieve").status()).isEqualTo("done");
        assertThat(block(blocks, "recover").status()).isEqualTo("done");
    }

    private static LinkedHashMap<String, Object> baseMeta() {
        var meta = new LinkedHashMap<String, Object>();
        meta.put("requestId", REQUEST_ID);
        meta.put("searchExecutionId", SEARCH_ID);
        return meta;
    }

    private static void addOrdinaryTraceMetadata(Map<String, Object> meta) {
        meta.put("rerank.backend.requested", "api");
        meta.put("dpp.rerank.skipped", false);
        meta.put("mla.breadcrumb.step.search", Map.of("status", "queued"));
    }

    private static ChatStreamEvent.DebugFxSignal debugSignal() {
        return new ChatStreamEvent.DebugFxSignal("stream", "ok", "test", null, null, Map.of());
    }

    private static Map<String, Object> providerRow(String outcome, int httpStatus, String maskedBy) {
        var row = new LinkedHashMap<String, Object>();
        row.put("requestId", REQUEST_ID);
        row.put("searchExecutionId", SEARCH_ID);
        row.put("providerAttemptId", "hash:fedcba987654");
        row.put("outcome", outcome);
        row.put("clientAttemptObserved", true);
        row.put("providerReceiptObserved", true);
        row.put("httpStatus", httpStatus);
        row.put("cacheHit", false);
        row.put("returnedCount", "OK".equals(outcome) ? 2 : 0);
        if (maskedBy != null) {
            row.put("maskedBy", maskedBy);
        }
        return row;
    }

    private static List<ChatStreamEvent.TransformerBlockSignal> blocksFor(
            Map<String, Object> meta, String code, ChatStreamEvent.PipelineSnapshot pipeline) {
        var status = ChatStreamEvent.StatusSignal.of("stream", code, code, null, 10L, false);
        return ChatStreamSignalBuilder.buildTransformerBlocks(meta, status, pipeline, null, null, null);
    }

    private static ChatStreamEvent.TransformerBlockSignal block(
            List<ChatStreamEvent.TransformerBlockSignal> blocks, String id) {
        return blocks.stream().filter(block -> id.equals(block.id())).findFirst()
                .orElseThrow(() -> new AssertionError("missing transformer block " + id + " in " + ids(blocks)));
    }

    private static List<String> ids(List<ChatStreamEvent.TransformerBlockSignal> blocks) {
        return blocks.stream().map(ChatStreamEvent.TransformerBlockSignal::id).toList();
    }
}
