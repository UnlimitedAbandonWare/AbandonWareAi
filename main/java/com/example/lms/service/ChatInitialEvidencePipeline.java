package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.orchestration.OrchestrationHints;
import com.example.lms.orchestration.OrchestrationSignals;
import com.example.lms.search.TraceStore;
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
    private static final long TERMINAL_RESERVE_MS = 5_000L;
    private static final long MIN_RERANK_BUDGET_MS = 80L;

    private ChatInitialEvidencePipeline() {}

    record Request(String query, boolean webEnabled, boolean reusePriorEvidence,
                   ChatWebRetrievalStep.Request web, RagOnlyRequest ragOnly,
                   List<Content> priorEvidence, Map<String, Object> metadata,
                   OrchestrationSignals signals, OrchestrationHints hints, boolean rerankDisabledByPlan) {}

    record RagOnlyRequest(int limit, Long sessionId, String domain, GeneralGraphScope scope, Double vecMinScore,
                          Map<String, Object> dynamicHints) {
        RagOnlyRequest(int limit, Long sessionId, String domain, GeneralGraphScope scope) {
            this(limit, sessionId, domain, scope, null, null);
        }

        RagOnlyRequest(int limit, Long sessionId, String domain, GeneralGraphScope scope, Double vecMinScore) {
            this(limit, sessionId, domain, scope, vecMinScore, null);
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
            var webMetadata = request.web().metadata();
            long searchLimitMs = webMetadata != null && webMetadata.get("plan.webBudgetMs") instanceof Number limit
                    ? limit.longValue() : Long.MAX_VALUE;
            var budget = TimeBudgetContext.get();
            long searchBudgetMs = budget == null ? searchLimitMs
                    : TimeBudgetContext.capOptionalWaitMillis(searchLimitMs, TERMINAL_RESERVE_MS);
            if (searchLimitMs <= 0L || (budget != null && (budget.expired() || searchBudgetMs <= 0L))) {
                TraceStore.put("retrieval.web.admission", "skipped_budget_exhausted");
                TraceStore.put("retrieval.web.failureClass", "budget_exhausted");
                // The reserve rules out new I/O, including fallback. The supplier may already have finished.
                if (request.webEnabled() && searchLimitMs > 0 && budget != null && !budget.expired()) {
                    fused = alreadyAcquired(request.web());
                    if (!fused.isEmpty()) TraceStore.put("retrieval.web.reserveReuseCount", fused.size());
                }
            } else {
                TraceStore.put("retrieval.web.admission", "admitted");
                ChatRunExecutionContext.reportRagStage("source_search_started", "source search started");
                var previousBudget = TimeBudgetContext.scopedBudget();
                Object previousReserve = TraceStore.get("web.answerReserveMs");
                if (budget != null) {
                    TimeBudgetContext.set(budget.cappedTo(searchBudgetMs));
                    TraceStore.putInternal("web.answerReserveMs", 0L);
                }
                try {
                    fused = ChatWebRetrievalStep.run(request.web(), retrieval.hybrid(), retrieval.analyzeWeb(),
                            retrieval.webSearch(), retrieval.optionalWebFallback());
                } finally {
                    if (budget != null) {
                        TraceStore.putInternal("web.answerReserveMs", previousReserve);
                        TimeBudgetContext.set(previousBudget);
                    }
                }
                TraceStore.put("retrieval.web.admittedCount", fused == null ? 0 : fused.size());
            }
            if (!admittedPriorEvidence.isEmpty() && fused != admittedPriorEvidence) {
                fused = fused.isEmpty() ? admittedPriorEvidence
                        : java.util.stream.Stream.concat(fused.stream(), admittedPriorEvidence.stream())
                                .distinct().toList();
            }
        } else if (request.ragOnly() != null) {
            ChatRunExecutionContext.reportRagStage("source_search_started", "source search started");
            var rag = request.ragOnly();
            var result = ChatRagOnlyRetrievalStep.run(request.query(), rag.limit(), rag.sessionId(),
                    rag.domain(), rag.scope(), rag.vecMinScore(), rag.dynamicHints(),
                    checkCancellation, retrieval.hybrid());
            fused = result.documents();
            metadata = result.metadata();
            ragOnlyCompleted = result.completed();
        }
        checkCancellation.run();
        var rules = rulesForQuery.apply(request.query());
        int requestedKeepN = defaultKeepN.getAsInt();
        var knobs = RerankKnobResolver.resolve(metadata);
        boolean rankRetrieved = request.webEnabled() || ragOnlyCompleted || request.reusePriorEvidence();
        boolean optionalRerank = rankRetrieved && !disableRerank && !request.reusePriorEvidence()
                && fused != null && fused.size() > 1 && ChatRerankStep.isEnabled(knobs, request.hints());
        long rerankBudgetMs = TimeBudgetContext.capOptionalWaitMillis(Long.MAX_VALUE, TERMINAL_RESERVE_MS);
        boolean skipForBudget = optionalRerank && rerankBudgetMs < MIN_RERANK_BUDGET_MS;
        if (disableRerank && !Boolean.FALSE.equals(knobs.crossEncoderEnabled())) {
            knobs = new RerankKnobResolver.Resolved(false, knobs.backend(), knobs.topK(),
                    knobs.ceTopK(), knobs.onnxEnabled());
        }
        if (request.webEnabled()) RagEvidenceAttributionService.traceWebLineage("retrieval", fused);
        var budget = TimeBudgetContext.get();
        var previousBudget = TimeBudgetContext.scopedBudget();
        boolean scopedRerank = optionalRerank && !skipForBudget && budget != null;
        if (scopedRerank) TimeBudgetContext.set(budget.cappedTo(rerankBudgetMs));
        ChatRerankStep.Result rerank;
        try {
            rerank = ChatRerankStep.run(request.query(), fused, rankRetrieved, request.reusePriorEvidence(),
                    requestedKeepN, knobs, request.signals(), request.hints(), rules, selectReranker,
                    request.web() != null, skipForBudget);
        } finally {
            if (scopedRerank) TimeBudgetContext.set(previousBudget);
        }
        if (request.webEnabled()) RagEvidenceAttributionService.traceWebLineage("rerank", rerank.topDocs());
        return new Result(fused, rerank.topDocs(), metadata, rules, knobs, rerank.keepN(), ragOnlyCompleted);
    }

    private static List<Content> alreadyAcquired(ChatWebRetrievalStep.Request web) {
        if (web.hints() == null || !web.hints().isAllowWeb()) return List.of();
        // An explicit empty supplier result is authoritative too.
        if (web.approvedEvidence() != null) return web.approvedEvidence();
        int limit = Math.min(web.limit(), web.lightMode() ? 8 : 12);
        String primary = web.planned() == null ? web.query()
                : web.planned().stream().filter(java.util.Objects::nonNull).findFirst().orElse(web.query());
        var matched = ChatWebRetrievalStep.matchingPrefetchedWebContents(web.metadata(), primary, limit);
        if (!matched.isEmpty() || java.util.Objects.equals(primary, web.query())) return matched;
        return ChatWebRetrievalStep.matchingPrefetchedWebContents(web.metadata(), web.query(), limit);
    }
}
