package com.example.lms.service;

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
        Map<String, Object> metadata = new HashMap<>();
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
}
