package com.example.lms.service;

import com.abandonware.ai.addons.budget.TimeBudgetContext;
import com.example.lms.search.TraceStore;
import com.example.lms.service.rag.graph.GeneralGraphScope;
import dev.langchain4j.rag.content.Content;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CancellationException;

/** Runs the scoped hybrid lookup when the request enables RAG with web retrieval disabled. */
final class ChatRagOnlyRetrievalStep {
    private ChatRagOnlyRetrievalStep() {}

    record Result(List<Content> documents, Map<String, Object> metadata, boolean completed) {}

    static Result run(String query, int limit, Long sessionId, String domain, GeneralGraphScope scope,
                      Runnable checkCancellation, ChatWebRetrievalStep.HybridLookup hybrid) {
        return run(query, limit, sessionId, domain, scope, null, checkCancellation, hybrid);
    }

    static Result run(String query, int limit, Long sessionId, String domain, GeneralGraphScope scope,
                      Double vecMinScore, Runnable checkCancellation, ChatWebRetrievalStep.HybridLookup hybrid) {
        return run(query, limit, sessionId, domain, scope, vecMinScore, null, checkCancellation, hybrid);
    }

    static Result run(String query, int limit, Long sessionId, String domain, GeneralGraphScope scope,
                      Double vecMinScore, Map<String, Object> dynamicHints,
                      Runnable checkCancellation, ChatWebRetrievalStep.HybridLookup hybrid) {
        Map<String, Object> metadata = new HashMap<>();
        copyAllowedDynamicHints(metadata, dynamicHints);
        metadata.put("allowWeb", "false");
        metadata.put("useWebSearch", "false");
        metadata.put("allowRag", "true");
        metadata.put("enableSelfAsk", "false");
        metadata.put("enableAnalyze", "false");
        metadata.put("enableCrossEncoder", "false");
        metadata.put("intent.domain", domain);
        if (vecMinScore != null) {
            metadata.put("vecMinScore", vecMinScore);
        }
        if (scope != null && scope.matchesSession(sessionId)) {
            metadata.put(GeneralGraphScope.METADATA_KEY, scope);
        }
        List<Content> documents;
        boolean completed = false;
        try {
            checkCancellation.run();
            var budget = TimeBudgetContext.get();
            if (budget != null && budget.expired()) {
                TraceStore.put("retrieval.ragOnly.hybrid.failureClass", "budget_exhausted");
                return new Result(List.of(), metadata, false);
            }
            documents = hybrid.retrieve(List.of(query), Math.max(1, limit), sessionId, metadata);
            completed = documents != null && !documents.isEmpty();
            TraceStore.put("retrieval.ragOnly.hybrid.count", documents == null ? 0 : documents.size());
        } catch (CancellationException cancelled) {
            throw cancelled;
        } catch (RuntimeException failure) {
            documents = List.of();
            TraceStore.put("retrieval.ragOnly.hybrid.failureClass", "hybrid_retrieval_failed");
        }
        return new Result(documents, metadata, completed);
    }

    private static void copyAllowedDynamicHints(Map<String, Object> target, Map<String, Object> dynamicHints) {
        if (dynamicHints != null && !dynamicHints.isEmpty()) {
            copyIfPresent(dynamicHints, target, "rag.dynamic.route");
            copyIfPresent(dynamicHints, target, "retrieval.kg.enabled");
            copyIfPresent(dynamicHints, target, "retrieval.earlyStop.enabled");
            copyIfPresent(dynamicHints, target, "retrieval.order");
            return;
        }
        // Preserve caller-established dynamic route if request arrived without explicit hint map.
        Object traceRoute = TraceStore.get("rag.dynamic.route");
        if (traceRoute != null && !String.valueOf(traceRoute).isBlank()) {
            target.put("rag.dynamic.route", traceRoute);
        }
        Object kgEnabled = TraceStore.get("rag.dynamic.kgEnabled");
        if (kgEnabled != null) {
            target.put("retrieval.kg.enabled", kgEnabled);
        }
        Object earlyStopEnabled = TraceStore.get("rag.dynamic.earlyStopEnabled");
        if (earlyStopEnabled != null) {
            target.put("retrieval.earlyStop.enabled", earlyStopEnabled);
        }
    }

    private static void copyIfPresent(Map<String, Object> source, Map<String, Object> target, String key) {
        Object value = source.get(key);
        if (value != null) {
            target.put(key, value);
        }
    }
}
