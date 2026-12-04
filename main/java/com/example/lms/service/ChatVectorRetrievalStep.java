package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.RequestTrace;
import com.example.lms.search.TraceStore;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.QueryUtils;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.BooleanSupplier;
import java.util.function.Supplier;

import static com.example.lms.service.rag.LangChainRAGService.META_SID;

/** Selects and executes the vector path using the evidence available after Needle expansion. */
final class ChatVectorRetrievalStep {
    record Request(String query, boolean ragEnabled, boolean webEnabled, boolean ragOnlyCompleted,
                   List<Content> topDocs, boolean lowBudget, BooleanSupplier optionalVectorAllowed,
                   boolean lightMode, Supplier<Long> sessionId, String domain, Supplier<String> tile,
                   OrchestrationSignals signals, OrchestrationHints hints) {}

    record Result(List<Content> documents, List<Content> topDocs, String observation) {}

    private ChatVectorRetrievalStep() {}

    static Result run(Request request, Supplier<ContentRetriever> vectorRetriever) {
        List<Content> topDocs = request.topDocs();
        boolean lightModeWithWebEvidence = request.lightMode() && request.webEnabled()
                && topDocs != null && !topDocs.isEmpty();
        if (request.ragOnlyCompleted()) {
            TraceStore.put("retrieval.ragOnly.hybrid.reused", true);
            return new Result(topDocs, List.of(), "vector_reused");
        }
        if (!request.ragEnabled()) {
            return skipped(topDocs, "rag_disabled");
        }
        if (request.lowBudget() || !request.optionalVectorAllowed().getAsBoolean()) {
            try {
                TraceStore.put("retrieval.preLlm.vector.skipped", true);
                TraceStore.put("retrieval.preLlm.vector.skipReason", "request_budget_low");
            } catch (RuntimeException ignore) {
                ChatWorkflowTraceSuppressions.traceSuppressed("retrieval.preLlmVectorBudgetSkip", ignore);
            }
            return skipped(topDocs, "request_budget_low");
        }
        if (lightModeWithWebEvidence) {
            try {
                TraceStore.put("search.mode.lightVector.skipped", true);
                TraceStore.put("search.mode.lightVector.skipReason", "web_evidence_ready");
                TraceStore.put("search.mode.lightVector.webEvidenceCount", topDocs.size());
            } catch (RuntimeException ignore) {
                ChatWorkflowTraceSuppressions.traceSuppressed("searchMode.lightVectorBypass", ignore);
            }
            return skipped(topDocs, "web_evidence_ready");
        }

        Long sessionId = request.sessionId().get();
        OrchestrationSignals signals = request.signals();
        Map<String, Object> metadata = new HashMap<>();
        metadata.put(META_SID, sessionId == null ? "__TRANSIENT__" : sessionId);
        metadata.put("auxLlmDown", String.valueOf(signals.auxLlmDown()));
        metadata.put("auxDegraded", String.valueOf(signals.auxDegraded()));
        metadata.put("auxHardDown", String.valueOf(signals.auxHardDown()));
        metadata.put("strikeMode", String.valueOf(signals.strikeMode()));
        metadata.put("compressionMode", String.valueOf(signals.compressionMode()));
        metadata.put("bypassMode", String.valueOf(signals.bypassMode()));
        metadata.put("intent.domain", request.domain());
        metadata.put("vp.topTile", request.tile().get());
        OrchestrationHints hints = request.hints();
        if (hints != null && hints.getVecTopK() != null) {
            metadata.put("vecTopK", hints.getVecTopK());
            metadata.put("vectorTopK", hints.getVecTopK());
        }
        if (hints != null && hints.getVecMinScore() != null) {
            metadata.put("vecMinScore", hints.getVecMinScore());
        }
        ChatRunExecutionContext.reportRagStage("source_search_started", "source search started");
        List<Content> documents = vectorRetriever.get().retrieve(QueryUtils.buildQuery(request.query(), metadata));
        return new Result(documents, topDocs, "vector_complete");
    }

    private static Result skipped(List<Content> topDocs, String reason) {
        com.example.lms.service.rag.LangChainRAGService.observeVectorSkip(reason);
        RequestTrace.emit("retrieval", "vector_skipped", "reason=" + reason);
        return new Result(List.of(), topDocs, "vector_skipped");
    }
}
