package com.example.lms.g2.agent;

import com.example.lms.search.TraceStore;
import com.example.lms.service.knowledge.KnowledgeBaseService;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient;
import com.example.lms.service.rag.kg.Neo4jKnowledgeGraphClient.Neo4jKgEntry;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Retrieves published graph relations for the G2 answer pipeline without model calls.
 * <p>Uses the chat path's PUBLIC/manual Neo4j query. This query-only contract cannot
 * authorize private conversation chunks or prepared materials. Two daemon workers
 * and no backlog bound concurrent reads even when a driver ignores cancellation.
 * Returned text is untrusted evidence; the pipeline must pass it through its sanitizer.
 */
@Component
public final class G2GraphRagEvidenceSource implements G2EvidenceSource {
    private static final Logger log = LoggerFactory.getLogger(G2GraphRagEvidenceSource.class);
    private static final Duration MAX_BUDGET = Duration.ofSeconds(7);
    private static final int MAX_ITEMS = 20;
    private static final String PUBLISHED_SOURCE = "graphdb_manual_learning";

    private final Neo4jKnowledgeGraphClient graph;
    private final KnowledgeBaseService knowledge;
    private final ThreadPoolExecutor workers;

    /** Creates a bounded reader using the already configured chat graph collaborators. */
    public G2GraphRagEvidenceSource(Neo4jKnowledgeGraphClient graph, KnowledgeBaseService knowledge) {
        this.graph = graph;
        this.knowledge = knowledge;
        var sequence = new AtomicInteger();
        this.workers = new ThreadPoolExecutor(0, 2, 30, TimeUnit.SECONDS,
                new SynchronousQueue<>(), task -> {
                    var thread = new Thread(task, "g2-graph-rag-" + sequence.incrementAndGet());
                    thread.setDaemon(true);
                    return thread;
                }, new ThreadPoolExecutor.AbortPolicy());
    }

    /** Returns the pipeline's stable graph source name. */
    @Override
    public String name() {
        return "graph-rag";
    }

    /**
     * Returns at most {@code maxItems} published relations, or an empty list on failure.
     * @param query user query; null/blank produces no work
     * @param maxItems positive result bound, capped at twenty
     * @param budget positive wall-clock allowance, capped at seven seconds; null disables work
     * @return immutable evidence; no private-store fallback or model generation occurs
     */
    @Override
    public List<G2Evidence> fetch(String query, int maxItems, Duration budget) {
        long started = System.nanoTime();
        if (query == null || query.isBlank() || maxItems <= 0 || budget == null
                || budget.isZero() || budget.isNegative() || Thread.currentThread().isInterrupted()) {
            return List.of();
        }
        long allowance = (budget.compareTo(MAX_BUDGET) > 0 ? MAX_BUDGET : budget).toNanos();
        Future<List<G2Evidence>> pending = null;
        try {
            String boundedQuery = cap(query.trim(), 2048);
            int limit = Math.min(maxItems, MAX_ITEMS);
            pending = workers.submit(() -> retrieve(boundedQuery, limit));
            long remaining = allowance - (System.nanoTime() - started);
            if (remaining <= 0) return List.of();
            return pending.get(remaining, TimeUnit.NANOSECONDS);
        } catch (InterruptedException cancelled) {
            // fail-soft: caller cancellation returns no evidence and preserves its interrupt.
            Thread.currentThread().interrupt();
            recordFailure("interrupted");
        } catch (TimeoutException exhausted) {
            recordFailure("timeout");
        } catch (RejectedExecutionException saturated) {
            // fail-soft: saturation/shutdown never executes a graph read on the caller.
            recordFailure("unavailable");
        } catch (ExecutionException failed) {
            recordFailure("retrieval_failed");
        } finally {
            if (pending != null && !pending.isDone()) pending.cancel(true);
        }
        return List.of();
    }

    private List<G2Evidence> retrieve(String query, int limit) {
        TraceStore.clear();
        try {
            if (graph == null || knowledge == null || graph.disabledReason() != null) {
                recordFailure("disabled");
                return List.of();
            }
            String inferred = knowledge.inferDomain(query);
            String domain = inferred == null || inferred.isBlank() ? "GENERAL" : inferred;
            // Existing lookup enforces PUBLIC endpoints + relationship and manual source.
            return mapRelations(domain, graph.lookupMentioned(domain, query, limit), limit);
        } finally {
            // Dedicated workers must not retain the legacy client's request-local diagnostics.
            TraceStore.clear();
        }
    }

    private static List<G2Evidence> mapRelations(String domain, List<Neo4jKgEntry> rows, int limit) {
        if (rows == null || rows.isEmpty()) return List.of();
        var out = new ArrayList<G2Evidence>();
        for (var row : rows) {
            if (Thread.currentThread().isInterrupted()) return List.of();
            if (row == null || row.entity() == null || row.entity().isBlank() || row.relationships() == null) continue;
            double score = Double.isFinite(row.confidence()) ? Math.max(0, Math.min(1, row.confidence())) : 0;
            for (Map.Entry<String, Set<String>> relation : row.relationships().entrySet()) {
                if (relation.getKey() == null || relation.getKey().isBlank() || relation.getValue() == null) continue;
                for (String target : relation.getValue()) {
                    if (target == null || target.isBlank()) continue;
                    String snippet = cap(row.entity(), 400) + " -[" + cap(relation.getKey(), 200) + "]-> " + cap(target, 400);
                    out.add(new G2Evidence("graph", PUBLISHED_SOURCE + " · " + cap(row.entity(), 240),
                            reference(domain, row.entity(), relation.getKey(), target), snippet, score));
                    if (out.size() >= limit) return List.copyOf(out);
                }
            }
        }
        return List.copyOf(out);
    }

    private static String reference(String domain, String entity, String kind, String target) {
        try {
            byte[] identity = String.join("\u0000", domain, entity, kind, target).getBytes(StandardCharsets.UTF_8);
            return "graph://" + HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(identity));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException("graph_reference_unavailable");
        }
    }

    private static String cap(String text, int maxChars) {
        return text.length() <= maxChars ? text : text.substring(0, maxChars);
    }

    private static void recordFailure(String reason) {
        // Fixed reason codes only: never query text, graph content or provider exception messages.
        log.debug("[AWX][g2-graph] reason={}", reason);
    }

    /** Cancels task-owned reads when Spring disposes this source. */
    @PreDestroy
    public void close() {
        workers.shutdownNow();
    }
}
