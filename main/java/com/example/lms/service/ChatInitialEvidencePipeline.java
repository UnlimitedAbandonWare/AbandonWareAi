package com.example.lms.service;

import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.service.chat.ChatRunExecutionContext;
import com.example.lms.service.rag.RagEvidenceAttributionService;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import com.example.lms.service.rag.rerank.CrossEncoderReranker;
import com.example.lms.service.rag.rerank.RerankKnobResolver;
import dev.langchain4j.rag.content.Content;
import dev.langchain4j.rag.content.retriever.ContentRetriever;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.BiFunction;
import java.util.function.BooleanSupplier;
import java.util.function.Function;
import java.util.function.IntSupplier;

/** Selects the initial evidence source and ranks its results before optional expansion. */
final class ChatInitialEvidencePipeline {
    private ChatInitialEvidencePipeline() {}

    record Request(String query, boolean webEnabled, boolean reusePriorEvidence,
                   ChatWebRetrievalStep.Request web, RagOnlyRequest ragOnly,
                   List<Content> priorEvidence, Map<String, Object> metadata,
                   OrchestrationSignals signals, OrchestrationHints hints, boolean rerankDisabledByPlan) {}

    record RagOnlyRequest(int limit, Long sessionId, String domain, GeneralGraphScope scope, Double vecMinScore) {
        RagOnlyRequest(int limit, Long sessionId, String domain, GeneralGraphScope scope) {
            this(limit, sessionId, domain, scope, null);
        }
    }

    record RetrievalAccess(ChatWebRetrievalStep.HybridLookup hybrid, ContentRetriever analyzeWeb,
                           ContentRetriever webSearch, BooleanSupplier optionalWebFallback) {}

    record Result(List<Content> fused, List<Content> topDocs, Map<String, Object> metadata,
                  Map<String, Set<String>> rules, RerankKnobResolver.Resolved rerankKnobs,
                  int keepN, boolean ragOnlyCompleted) {}

    static Result run(Request request, RetrievalAccess retrieval, Runnable checkCancellation,
                      Function<String, Map<String, Set<String>>> rulesForQuery, IntSupplier defaultKeepN,
                      BiFunction<String, Boolean, CrossEncoderReranker> selectReranker) {
        List<Content> admittedPriorEvidence = request.reusePriorEvidence() && request.priorEvidence() != null
                ? request.priorEvidence() : List.of();
        List<Content> fused = admittedPriorEvidence;
        Map<String, Object> metadata = request.metadata();
        // The RAG-only retrieval can replace metadata before the ranking step.
        boolean disableRerank = request.rerankDisabledByPlan()
                || Boolean.FALSE.equals(RerankKnobResolver.resolve(metadata).crossEncoderEnabled());
        boolean ragOnlyCompleted = false;
        if (request.web() != null) {
            ChatRunExecutionContext.reportRagStage("source_search_started", "source search started");
            fused = ChatWebRetrievalStep.run(request.web(), retrieval.hybrid(), retrieval.analyzeWeb(),
                    retrieval.webSearch(), retrieval.optionalWebFallback());
            if (!admittedPriorEvidence.isEmpty()) {
                fused = java.util.stream.Stream.concat(fused.stream(), admittedPriorEvidence.stream())
                        .distinct().toList();
            }
        } else if (request.ragOnly() != null) {
            ChatRunExecutionContext.reportRagStage("source_search_started", "source search started");
            var rag = request.ragOnly();
            var result = ChatRagOnlyRetrievalStep.run(request.query(), rag.limit(), rag.sessionId(),
                    rag.domain(), rag.scope(), rag.vecMinScore(),
                    checkCancellation, retrieval.hybrid());
            fused = result.documents();
            metadata = result.metadata();
            ragOnlyCompleted = result.completed();
        }
        checkCancellation.run();
        var rules = rulesForQuery.apply(request.query());
        int requestedKeepN = defaultKeepN.getAsInt();
        var knobs = RerankKnobResolver.resolve(metadata);
        if (disableRerank && !Boolean.FALSE.equals(knobs.crossEncoderEnabled())) {
            knobs = new RerankKnobResolver.Resolved(false, knobs.backend(), knobs.topK(),
                    knobs.ceTopK(), knobs.onnxEnabled());
        }
        if (request.webEnabled()) RagEvidenceAttributionService.traceWebLineage("retrieval", fused);
        var rerank = ChatRerankStep.run(request.query(), fused,
                request.webEnabled() || ragOnlyCompleted || request.reusePriorEvidence(),
                request.reusePriorEvidence(), requestedKeepN, knobs, request.signals(), request.hints(),
                rules, selectReranker, request.web() != null);
        if (request.webEnabled()) RagEvidenceAttributionService.traceWebLineage("rerank", rerank.topDocs());
        return new Result(fused, rerank.topDocs(), metadata, rules, knobs, rerank.keepN(), ragOnlyCompleted);
    }
}
